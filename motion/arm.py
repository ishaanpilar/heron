"""Arm drivers with one interface: SimArm (dry-run) and RealArm (LeRobot SOFollower over USB serial).

Units: body joints in degrees around the calibrated mid-range, `tilt` in degrees from the level head.
RealArm converts tilt <-> LeRobot's gripper 0..100 %, and clamps it to the CAD-derived limits, so motor 6
can never be driven to "open gripper".
"""
from __future__ import annotations

import time

from . import config as C

EDGE_MARGIN = 3.0


def _calibration():
    """Load my_follower's calibration (the file LeRobot itself uses)."""
    from lerobot.robots.so_follower.config_so_follower import SOFollowerRobotConfig
    from lerobot.robots.so_follower.so_follower import SOFollower

    return SOFollower(SOFollowerRobotConfig(port=C.PORT, id=C.ROBOT_ID)).calibration


def body_limits(calibration) -> dict[str, tuple[float, float]]:
    limits = {}
    for joint in C.BODY:
        cal = calibration[joint]
        half = (cal.range_max - cal.range_min) / 2 * 360 / 4095
        limits[joint] = (-half + EDGE_MARGIN, half - EDGE_MARGIN)
    return limits


def all_limits(calibration=None) -> dict[str, tuple[float, float]]:
    if calibration is None:
        limits = {j: (-95.0, 95.0) for j in C.BODY}
        limits["wrist_roll"] = (-170.0, 170.0)
    else:
        limits = body_limits(calibration)
    limits["tilt"] = C.tilt_limits()
    return limits


def clamp(targets: dict, limits: dict) -> dict:
    return {j: min(limits[j][1], max(limits[j][0], v)) for j, v in targets.items() if j in limits}


class SimArm:
    """Dry-run arm: present position follows the target with a lag; temps/loads from a gravity guess."""

    dry_run = True

    def __init__(self, start: dict | None = None):
        poses = C.load_poses()
        self.present = dict(start or poses["sleep"]["joints"])
        self.target = dict(self.present)
        self.limits = all_limits(None)
        self._t = time.monotonic()
        self.log: list[dict] = []  # every write, for tests

    def connect(self):
        pass

    def disconnect(self):
        pass

    def read(self) -> dict:
        now = time.monotonic()
        alpha = min(1.0, (now - self._t) / 0.08)  # ~80 ms first-order lag
        self._t = now
        for j in self.present:
            self.present[j] += (self.target[j] - self.present[j]) * alpha
        return dict(self.present)

    def write(self, targets: dict):
        targets = clamp(targets, self.limits)
        self.log.append(targets)
        self.target.update(targets)

    def health(self) -> dict:
        # Flat, plausible numbers. The real loads come from the servos; the watchdog is tested with fakes.
        return {"temps": {j: 30 for j in C.LOAD_BEARING}, "loads": {j: 40.0 for j in C.LOAD_BEARING}}


class RealArm:
    """The real SO-101 through LeRobot. Only ever constructed with dry_run=False by an explicit flag."""

    dry_run = False

    def __init__(self):
        from lerobot.robots.so_follower.config_so_follower import SOFollowerRobotConfig
        from lerobot.robots.so_follower.so_follower import SOFollower

        self.robot = SOFollower(SOFollowerRobotConfig(
            port=C.PORT, id=C.ROBOT_ID, max_relative_target=C.HARD_CAP, use_degrees=True))
        if not self.robot.calibration:
            raise RuntimeError(f"No calibration for '{C.ROBOT_ID}'. Do not calibrate with the phone mounted.")
        self.limits = all_limits(self.robot.calibration)

    # --- safety checks before torque comes on ---
    def out_of_range(self) -> dict:
        """Joints outside their calibrated range (deg past it). Reads only: torque stays off."""
        bus = self.robot.bus
        bus.connect(handshake=False)
        try:
            raw = bus.sync_read("Present_Position", normalize=False, num_retry=2)
        finally:
            bus.disconnect(disable_torque=False)
        past = {}
        for joint, value in raw.items():
            cal = self.robot.calibration[joint]
            ticks = max(cal.range_min - value, value - cal.range_max)
            if ticks > 0:
                past[joint] = ticks * 360 / 4095
        return past

    def read_unpowered_raw(self) -> dict:
        """LeRobot-normalised positions (deg, gripper %), torque untouched."""
        bus = self.robot.bus
        bus.connect(handshake=False)
        try:
            return bus.sync_read("Present_Position", num_retry=2)
        finally:
            bus.disconnect(disable_torque=False)

    def read_unpowered(self) -> dict:
        return self._from_lerobot(self.read_unpowered_raw())

    def connect(self):
        if past := self.out_of_range():
            raise RuntimeError(f"Joints past their range (deg): {past}. Move them back toward mid-range first.")
        for attempt in range(3):
            try:
                self.robot.connect(calibrate=False)
                break
            except ConnectionError:
                if attempt == 2:
                    raise
                if self.robot.is_connected:
                    self.robot.disconnect()
                time.sleep(0.5)
        if not self.robot.is_calibrated:
            self.robot.disconnect()
            raise RuntimeError("Motors don't match the saved calibration. Stop; don't recalibrate with the phone on.")

    def disconnect(self):
        """Close the port but KEEP TORQUE ON, so the phone isn't dropped. Releasing is a separate, manual act."""
        if self.robot.is_connected:
            self.robot.bus.disconnect(disable_torque=False)

    @staticmethod
    def _from_lerobot(values: dict) -> dict:
        out = {j: float(values[j]) for j in C.BODY if j in values}
        if "gripper" in values:
            sign = C.TILT_SIGN or 1
            out["tilt"] = sign * (float(values["gripper"]) - C.TILT_ZERO_PCT) * C.TILT_DEG_PER_PCT
        return out

    def read(self) -> dict:
        obs = self.robot.get_observation()
        return self._from_lerobot({k.removesuffix(".pos"): v for k, v in obs.items() if k.endswith(".pos")})

    def write(self, targets: dict):
        targets = clamp(targets, self.limits)
        action = {f"{j}.pos": v for j, v in targets.items() if j in C.BODY}
        if "tilt" in targets:
            sign = C.TILT_SIGN or 1
            pct = C.TILT_ZERO_PCT + sign * targets["tilt"] / C.TILT_DEG_PER_PCT
            action["gripper.pos"] = min(100.0, max(0.0, pct))
        self.robot.send_action(action)

    def health(self) -> dict:
        bus = self.robot.bus
        temps = bus.sync_read("Present_Temperature", normalize=False, num_retry=1)
        loads = bus.sync_read("Present_Load", normalize=False, num_retry=1)
        name = lambda j: "tilt" if j == "gripper" else j  # noqa: E731  motor 6 is the tilt joint now
        return {"temps": {name(j): int(temps[j]) for j in temps},
                "loads": {name(j): abs(int(loads[j])) / 10.0 for j in loads}}  # 0..1000 -> % of max torque
