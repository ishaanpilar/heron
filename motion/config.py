"""Settings for the SO-101 phone holder. Hardware facts live in CLAUDE.md; numbers here are the software side."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = "/dev/cu.usbmodem5AE60805401"  # may change if replugged: ls /dev/cu.usbmodem*
ROBOT_ID = "my_follower"
POSES_FILE = Path(__file__).resolve().parent / "poses.json"
TILT_LIMITS_FILE = ROOT / "cad" / "tilt_limits.json"

BODY = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll"]
JOINTS = BODY + ["tilt"]  # motor 6 was the gripper; it now carries the MagSafe head
LOAD_BEARING = ["shoulder_lift", "elbow_flex", "wrist_flex", "tilt"]  # tilt: payload COM ~50 mm off its axis

# Motion. The phone is mounted, so keep it slow (CLAUDE.md: <= 20 deg/s).
MAX_SPEED = 20.0          # deg/s at the peak of an eased move
GESTURE_SPEED = 20.0
TICK = 1 / 30
STALL_LAG = 12.0          # deg behind target -> something is in the way
HARD_CAP = 15.0           # LeRobot max_relative_target backstop per command

# Watchdog (STS3215 cuts torque at 70 C by itself; we act well before that).
TEMP_WARN_C = 50
TEMP_FAULT_C = 58
TEMP_FAULT_OVERRIDE_C = {"tilt": 50}  # motor 6 clamps the PLA head directly; PLA softens from ~55 C
LOAD_FAULT_PCT = 85.0     # |Present_Load| in % of max torque...
LOAD_FAULT_S = 3.0        # ...sustained this long on a load-bearing joint
WATCH_PERIOD_S = 0.5

# Tilt (motor 6). LeRobot exposes it as gripper 0..100 %. The calibrated range is 1994..3491 ticks
# = 1497 ticks = 131.6 deg, so 1 % = 1.316 deg.
TILT_DEG_PER_PCT = 1497 * 360 / 4095 / 100
# Tilt calibration is TAUGHT, unpowered, before any other pose: `python -m motion --arm teach tilt_zero`.
# It's stored in poses.json["_tilt"]:
#   zero_pct: gripper % with the charger face level
#   sign:     +1 if gripper % rising tips the face UP, else -1          (our +tilt = face up)
#   q_sign:   +1 if gripper % rising moves the way the old jaw OPENED  (URDF +q, the CAD sweep's frame)
# Until both signs are taught, tilt is clamped to +/-8 deg.
TILT_UNVERIFIED_LIMIT = 8.0
TILT_POWERED_CAP = 30.0   # the forearm and table aren't in the CAD sweep: widen only after a watched sweep


def _tilt_cal() -> dict:
    try:
        return json.loads(POSES_FILE.read_text()).get("_tilt", {})
    except (OSError, ValueError):
        return {}


_cal = _tilt_cal()
TILT_ZERO_PCT = float(_cal.get("zero_pct", 50.0))
TILT_SIGN = _cal.get("sign")      # None = not taught
TILT_Q_SIGN = _cal.get("q_sign")  # None = not taught


def tilt_limits() -> tuple[float, float]:
    """Collision-free tilt range from the CAD sweep (cad/magsafe_head.py), mapped into our tilt sign."""
    if TILT_SIGN is None or TILT_Q_SIGN is None:
        return -TILT_UNVERIFIED_LIMIT, TILT_UNVERIFIED_LIMIT
    data = json.loads(TILT_LIMITS_FILE.read_text())
    lo, hi = data["tilt_min_deg"], data["tilt_max_deg"]  # in URDF q, relative to the level head
    lo, hi = (lo, hi) if TILT_SIGN * TILT_Q_SIGN > 0 else (-hi, -lo)
    return max(lo, -TILT_POWERED_CAP), min(hi, TILT_POWERED_CAP)


def load_poses() -> dict:
    return json.loads(POSES_FILE.read_text())


def save_poses(poses: dict) -> None:
    POSES_FILE.write_text(json.dumps(poses, indent=2) + "\n")
