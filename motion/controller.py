"""MotionController: the API in docs/PROTOCOL.md. Every call returns immediately; moves run on a thread.

Safety built in:
- All targets are clamped to calibrated joint limits; tilt to the CAD collision sweep (motion/config.py).
- Speed is capped at 20 deg/s (phone mounted).
- Stall: a joint more than STALL_LAG deg behind its target -> stop, hold, fault.
- Watchdog: load-bearing joints over TEMP_FAULT_C, or over LOAD_FAULT_PCT for LOAD_FAULT_S -> fault.
- A fault stops the queue and holds position (torque stays on: releasing would drop the phone).
  It then goes to `sleep` only if that pose is verified.
- On the real arm, unverified poses are refused.
"""
from __future__ import annotations

import logging
import math
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from . import config as C
from .arm import SimArm

log = logging.getLogger("motion")


@dataclass
class Move:
    keyframes: list[dict]          # each: joint targets (absolute deg); joints not listed keep their value
    speed: float = C.MAX_SPEED
    hold_s: list[float] = field(default_factory=list)  # pause after each keyframe
    name: str = "move"
    priority: bool = False


class MotionController:
    def __init__(self, dry_run: bool = True, on_fault: Callable[[str], None] | None = None,
                 on_event: Callable[[str, dict], None] | None = None, arm=None, watchdog: bool = True):
        self.dry_run = dry_run
        if arm is not None:
            self.arm = arm
        elif dry_run:
            self.arm = SimArm()
        else:
            from .arm import RealArm
            self.arm = RealArm()
        self.on_fault = on_fault or (lambda reason: None)
        self.on_event = on_event or (lambda kind, data: None)
        self.poses = C.load_poses()
        orient = self.poses["_orientation"]
        # Until portrait is taught, "upright" is whatever roll the home pose has.
        self.portrait_roll = orient["portrait_roll"] if orient.get("verified") else \
            self.poses["home"]["joints"]["wrist_roll"]
        self.orientation = "portrait"
        self.sleeping = True
        self.pose_name = "sleep"
        self.fault: str | None = None
        self._idle = False
        self.moving = False
        self._q: queue.Queue[Move] = queue.Queue()
        self._stop = threading.Event()
        self._abort = threading.Event()
        self._lock = threading.Lock()
        self._arm_lock = threading.RLock()  # the serial bus is not thread-safe
        self._health: dict = {}
        self._over_since: dict[str, float] = {}
        self.connected = False
        self.arm.connect()
        self.connected = True
        self.target = self.arm.read()
        self.arm.write(self.target)  # hold exactly where it is
        self._thread = threading.Thread(target=self._run, name="motion", daemon=True)
        self._thread.start()
        self._watch = None
        if watchdog:
            self._watch = threading.Thread(target=self._watchdog, name="motion-watchdog", daemon=True)
            self._watch.start()

    # ---------------- public API (PROTOCOL.md) ----------------
    def wake(self):
        self._enqueue_pose("home", name="wake")
        self.sleeping = False

    def sleep(self):
        if not self._pose_allowed("sleep"):
            log.warning("sleep pose unverified on the real arm: going home and holding instead")
            self._enqueue_pose("home", name="sleep(home)", priority=True)
        else:
            self._enqueue_pose("home", name="sleep:home", priority=True)
            self._enqueue_pose("sleep", name="sleep")
        self.sleeping = True

    def home(self):
        self._enqueue_pose("home")
        self.sleeping = False

    def readiness(self) -> dict:
        """What the real arm may do yet. Both moves below send ABSOLUTE targets built from `home` /
        `portrait_roll`, so on the real arm they need those taught first (dry-run: always True)."""
        return {"real": not self.dry_run, "home": self._pose_allowed("home"),
                "sleep": self._pose_allowed("sleep"),
                "orientation": self.dry_run or bool(self.poses["_orientation"].get("verified"))}

    def _refuse(self, what: str, needs: str) -> None:
        msg = f"{what} refused on the real arm: teach {needs} first (python -m motion --arm teach {needs})"
        log.error(msg)
        self.on_event("refused", {"action": what, "reason": msg})

    def set_orientation(self, value: str):
        offsets = {"portrait": 0.0, "landscape_left": 90.0, "landscape_right": -90.0}
        if value not in offsets:
            raise ValueError(f"orientation must be one of {list(offsets)}")
        ready = self.readiness()
        if not (ready["home"] and ready["orientation"]):
            return self._refuse("set_orientation", "portrait_roll" if ready["home"] else "home")
        self.orientation = value
        self._submit(Move([{"wrist_roll": self.portrait_roll + offsets[value]}], name=f"orient:{value}"))
        self.on_event("orientation", {"value": value})

    def look_at(self, yaw_deg: float, pitch_deg: float):
        if not self._pose_allowed("home"):
            return self._refuse("look_at", "home")
        h = self.poses["home"]["joints"]
        yaw = max(-40.0, min(40.0, yaw_deg))
        pitch = max(-20.0, min(20.0, pitch_deg))
        # Pitch: in portrait, motor 6's axis runs across the phone (docs/BUILD.md placement rule), so tilt
        # is a pitch and takes what it can; wrist_flex does the rest. After a 90 deg roll, motor 6 would be
        # a yaw, so in landscape tilt stays level and wrist_flex does all of it.
        # Negative wrist_flex tips the head up.
        t_lo, t_hi = C.tilt_limits()
        use_tilt = self.orientation == "portrait" and C.TILT_SIGN is not None
        tilt = max(t_lo, min(t_hi, pitch)) if use_tilt else 0.0
        self._submit(Move([{"shoulder_pan": h["shoulder_pan"] + yaw, "tilt": tilt,
                            "wrist_flex": h["wrist_flex"] - (pitch - tilt)}], name="look_at"))

    def nod(self, times: int = 2):
        base = self._base()
        a = 8.0
        frames = []
        for _ in range(times):
            frames += [{"wrist_flex": base["wrist_flex"] + a}, {"wrist_flex": base["wrist_flex"] - a / 2}]
        frames.append({"wrist_flex": base["wrist_flex"]})
        self._submit(Move(frames, speed=C.GESTURE_SPEED, name="nod"))

    def shake(self, times: int = 2):
        base = self._base()
        a = 10.0
        frames = []
        for _ in range(times):
            frames += [{"shoulder_pan": base["shoulder_pan"] + a}, {"shoulder_pan": base["shoulder_pan"] - a}]
        frames.append({"shoulder_pan": base["shoulder_pan"]})
        self._submit(Move(frames, speed=C.GESTURE_SPEED, name="shake"))

    def tilt_curious(self, side: int = 1):
        base = self._base()
        self._submit(Move([{"wrist_roll": base["wrist_roll"] + 12.0 * (1 if side >= 0 else -1)},
                           {"wrist_roll": base["wrist_roll"]}], hold_s=[1.5, 0.0], name="tilt_curious"))

    def attention(self):
        base = self._base()
        self._submit(Move([{"wrist_flex": base["wrist_flex"] - 6.0, "wrist_roll": base["wrist_roll"] + 8.0},
                           {"wrist_flex": base["wrist_flex"], "wrist_roll": base["wrist_roll"]}],
                          hold_s=[0.8, 0.0], name="attention"))

    def idle(self, enabled: bool = True):
        self._idle = bool(enabled)

    def stop(self):
        self._abort.set()
        self._drain()
        with self._lock, self._arm_lock:
            self.target = self.arm.read()
            self.arm.write(self.target)

    def status(self) -> dict:
        return {"connected": self.connected, "dry_run": self.dry_run, "sleeping": self.sleeping,
                "pose": self.pose_name, "orientation": self.orientation,
                "temps": self._health.get("temps"), "loads": self._health.get("loads"), "fault": self.fault,
                "queued": self._q.qsize(), "moving": self.moving}

    def clear_fault(self):
        self.fault = None
        self._over_since.clear()

    def close(self, fold: bool = True, timeout: float = 30.0):
        """Stop. On the real arm, fold to the verified sleep pose first (lowest load), then close the port
        WITH TORQUE STILL ON. Releasing would drop the phone, so it's never automatic."""
        if fold and not self.dry_run and self.connected and self._pose_allowed("sleep") and not (
                self.fault and "stall" in self.fault):
            self.fault = None
            self.sleep()
            end = time.monotonic() + timeout
            while time.monotonic() < end and (self._q.qsize() or self.moving):
                time.sleep(0.1)
        if not self.dry_run:
            log.warning("!" * 60 + "\n  Motion stopped. The servos are STILL TORQUED and holding the phone,\n"
                        "  with no watchdog running. Support the arm, or restart the hub.\n" + "!" * 60)
        self._stop.set()
        self._abort.set()
        self._thread.join(timeout=2)
        if self._watch:
            self._watch.join(timeout=2)
        self.arm.disconnect()  # keeps torque on (RealArm)
        self.connected = False

    # ---------------- internals ----------------
    def _pose_allowed(self, name: str) -> bool:
        return self.dry_run or bool(self.poses[name].get("verified"))

    def _enqueue_pose(self, pose: str, name: str | None = None, priority: bool = False):
        label, name = name or pose, pose
        if not self._pose_allowed(name):
            msg = f"pose '{name}' is not verified; teach it first (python -m motion teach {name})"
            log.error(msg)
            self.on_event("refused", {"pose": name, "reason": msg})
            return
        joints = dict(self.poses[name]["joints"])
        if name != "sleep":  # same roll reference as set_orientation, so wake lands upright
            joints["wrist_roll"] = self.portrait_roll + self._orientation_offset()
        self._submit(Move([joints], name=label, priority=priority))
        self.pose_name = name

    def _orientation_offset(self) -> float:
        return {"portrait": 0.0, "landscape_left": 90.0, "landscape_right": -90.0}[self.orientation]

    def _base(self) -> dict:
        """Where gestures start from: the last commanded target."""
        with self._lock:
            return dict(self.target)

    def _submit(self, move: Move):
        if self.fault and move.name not in ("sleep", "sleep:home", "sleep(home)"):
            log.warning("motion fault active (%s): ignoring %s", self.fault, move.name)
            return
        if move.priority:
            self._abort.set()
            self._drain()
        self._q.put(move)

    def _drain(self):
        try:
            while True:
                self._q.get_nowait()
        except queue.Empty:
            pass

    def _run(self):
        idle_phase = 0.0
        while not self._stop.is_set():
            try:
                move = self._q.get(timeout=0.1)
            except queue.Empty:
                if self._idle and not self.sleeping and not self.fault:
                    idle_phase += 0.1
                    with self._lock:
                        t = dict(self.target)
                    sway = 1.5 * math.sin(idle_phase * 2 * math.pi / 6.0)
                    with self._arm_lock:
                        self.arm.write({"wrist_flex": t["wrist_flex"] + sway})
                continue
            self._abort.clear()
            self.moving = True
            self.on_event("move", {"name": move.name})
            try:
                self._execute(move)
            finally:
                self.moving = self._q.qsize() > 0

    def _execute(self, move: Move):
        for i, frame in enumerate(move.keyframes):
            with self._lock:
                start = dict(self.target)
            goal = dict(start)
            goal.update(frame)
            goal = {j: min(self.arm.limits[j][1], max(self.arm.limits[j][0], v)) for j, v in goal.items()}
            largest = max(abs(goal[j] - start[j]) for j in goal)
            duration = max(largest * 1.5 / min(move.speed, C.MAX_SPEED), 0.15)
            begun = time.monotonic()
            while True:
                if self._abort.is_set() or self._stop.is_set():
                    return
                tick = time.monotonic()
                p = min(1.0, (tick - begun) / duration)
                eased = p * p * (3 - 2 * p)
                cmd = {j: start[j] + (goal[j] - start[j]) * eased for j in goal}
                with self._arm_lock:
                    present = self.arm.read()
                # Compare with what we commanded last tick: a joint that far behind is blocked.
                blocked = [j for j in C.BODY if abs(self.target.get(j, cmd[j]) - present.get(j, cmd[j])) > C.STALL_LAG]
                if blocked:
                    self._raise_fault(f"stall on {', '.join(blocked)}")
                    return
                with self._lock:
                    self.target = cmd
                with self._arm_lock:
                    self.arm.write(cmd)
                if p >= 1.0:
                    break
                time.sleep(max(0.0, C.TICK - (time.monotonic() - tick)))
            hold = move.hold_s[i] if i < len(move.hold_s) else 0.0
            end = time.monotonic() + hold
            while time.monotonic() < end:
                if self._abort.is_set() or self._stop.is_set():
                    return
                time.sleep(0.05)

    def _raise_fault(self, reason: str):
        if self.fault:
            return
        self.fault = reason
        log.error("MOTION FAULT: %s", reason)
        self._abort.set()
        self._drain()
        with self._lock, self._arm_lock:
            self.target = self.arm.read()
            self.arm.write(self.target)  # hold where it is; torque stays on
        self.on_fault(reason)
        self.on_event("fault", {"reason": reason})
        if self._pose_allowed("sleep") and "stall" not in reason:
            # Overheat / overload: ease down to the fold, where the load is lowest.
            self._q.put(Move([self.poses["home"]["joints"]], name="sleep:home"))
            self._q.put(Move([self.poses["sleep"]["joints"]], name="sleep"))
            self.sleeping = True

    def _watchdog(self):
        while not self._stop.is_set():
            try:
                with self._arm_lock:
                    h = self.arm.health()
                self._health = h
                now = time.monotonic()
                for j in C.LOAD_BEARING:
                    t = h["temps"].get(j, 0)
                    if t >= C.TEMP_FAULT_OVERRIDE_C.get(j, C.TEMP_FAULT_C):
                        self._raise_fault(f"{j} at {t} C")
                    elif t >= C.TEMP_WARN_C:
                        self.on_event("warn", {"joint": j, "temp": t})
                    load = h["loads"].get(j, 0.0)
                    if load >= C.LOAD_FAULT_PCT:
                        since = self._over_since.setdefault(j, now)
                        if now - since >= C.LOAD_FAULT_S:
                            self._raise_fault(f"{j} load {load:.0f}% for {C.LOAD_FAULT_S:.0f}s")
                    else:
                        self._over_since.pop(j, None)
            except Exception as exc:  # a missed health read must not kill the watchdog
                log.warning("health read failed: %s", exc)
            self._stop.wait(C.WATCH_PERIOD_S)
