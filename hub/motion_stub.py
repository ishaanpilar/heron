"""A dry-run stand-in for motion.controller.MotionController.

Implements every method in the MotionController table of docs/PROTOCOL.md. Nothing here
touches hardware: each call returns immediately, is logged, and is recorded in `calls`
so tests can assert on it. `status()` returns a plausible dict.

Also: `load_motion_controller()`, which prefers the real motion/ package when it exists.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

log = logging.getLogger("hub.motion")

ORIENTATIONS = ("portrait", "landscape_left", "landscape_right")
_ORIENT_ROLL = {"portrait": 0.0, "landscape_left": 90.0, "landscape_right": -90.0}

# Folded sleep pose (CLAUDE.md, read unpowered). Motor 6 is `tilt` in new code.
SLEEP_POSE = {
    "shoulder_pan": 6.3, "shoulder_lift": -89.1, "elbow_flex": 98.0,
    "wrist_flex": -86.4, "wrist_roll": -93.7, "tilt": 3.2,
}
# A rough "tower" home pose for display only: the stub has no kinematics.
HOME_POSE = {
    "shoulder_pan": 0.0, "shoulder_lift": 0.0, "elbow_flex": -90.0,
    "wrist_flex": 0.0, "wrist_roll": 0.0, "tilt": 0.0,
}


class StubMotionController:
    """Same interface as MotionController; never talks to a servo."""

    is_stub = True

    def __init__(self, dry_run: bool = True) -> None:
        if not dry_run:
            raise ValueError("StubMotionController is dry-run only")
        self.dry_run = True
        self.sleeping = True  # the real arm starts folded
        self.pose: dict[str, float] = dict(SLEEP_POSE)
        self.orientation = "portrait"
        self.idle_enabled = False
        self.fault: str | None = None
        self.calls: list[tuple[str, tuple, dict]] = []
        self._lock = threading.Lock()

    # -- helpers -----------------------------------------------------------
    def _record(self, name: str, *args: Any, **kwargs: Any) -> None:
        with self._lock:
            self.calls.append((name, args, kwargs))
        arg_txt = ", ".join([repr(a) for a in args] + [f"{k}={v!r}" for k, v in kwargs.items()])
        log.info("[dry-run] motion.%s(%s)", name, arg_txt)

    def call_names(self) -> list[str]:
        with self._lock:
            return [c[0] for c in self.calls]

    def clear_calls(self) -> None:
        with self._lock:
            self.calls.clear()

    # -- PROTOCOL.md MotionController API ----------------------------------
    def wake(self) -> None:
        self._record("wake")
        self.sleeping = False
        self.pose = dict(HOME_POSE)

    def sleep(self) -> None:
        self._record("sleep")
        self.sleeping = True
        self.idle_enabled = False
        self.pose = dict(SLEEP_POSE)

    def home(self) -> None:
        self._record("home")
        self.sleeping = False
        self.pose = dict(HOME_POSE)

    def set_orientation(self, value: str) -> None:
        if value not in ORIENTATIONS:
            raise ValueError(f"orientation must be one of {ORIENTATIONS}")
        self._record("set_orientation", value)
        self.orientation = value
        self.pose["wrist_roll"] = _ORIENT_ROLL[value]

    def look_at(self, yaw_deg: float, pitch_deg: float) -> None:
        self._record("look_at", float(yaw_deg), float(pitch_deg))

    def nod(self, times: int = 2) -> None:
        self._record("nod", times=int(times))

    def shake(self, times: int = 2) -> None:
        self._record("shake", times=int(times))

    def tilt_curious(self, side: int = 1) -> None:
        self._record("tilt_curious", side=int(side))

    def attention(self) -> None:
        self._record("attention")

    def idle(self, enabled: bool) -> None:
        self._record("idle", bool(enabled))
        self.idle_enabled = bool(enabled)

    def clear_fault(self) -> None:
        self._record("clear_fault")
        self.fault = None

    def stop(self) -> None:
        self._record("stop")

    def readiness(self) -> dict[str, bool]:
        return {"real": False, "home": True, "sleep": True, "orientation": True}

    def status(self) -> dict[str, Any]:
        return {
            "connected": False,
            "dry_run": True,
            "stub": True,
            "sleeping": self.sleeping,
            "pose": dict(self.pose),
            "temps": None,
            "loads": None,
            "fault": self.fault,
            "t": time.time(),
        }

    def close(self) -> None:
        self._record("close")


def load_motion_controller(arm: bool = False):
    """Return (controller, description).

    Dry-run (the default): use motion.controller.MotionController(dry_run=True) if the
    package exists and constructs; otherwise the stub.
    --arm: MotionController(dry_run=False). No fallback: if the real controller can't
    be built, raise, so the user never thinks the arm is live when it isn't.
    """
    try:
        from motion.controller import MotionController  # type: ignore[import-not-found]
    except Exception as exc:  # noqa: BLE001 - ImportError, or a half-written controller.py
        if arm:
            raise RuntimeError(f"--arm needs motion/controller.py: {exc}") from exc
        log.warning("motion.controller not importable (%s): using the dry-run stub", exc)
        return StubMotionController(dry_run=True), "stub (motion/ not available)"

    if arm:
        return MotionController(dry_run=False), "MotionController (REAL ARM)"
    try:
        return MotionController(dry_run=True), "MotionController (dry-run)"
    except Exception as exc:  # noqa: BLE001 - any failure in dry-run means: use the stub
        log.warning("MotionController(dry_run=True) failed (%r): using the dry-run stub", exc)
        return StubMotionController(dry_run=True), "stub (MotionController failed in dry-run)"
