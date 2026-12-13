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
LOAD_BEARING = ["shoulder_lift", "elbow_flex", "wrist_flex"]

# Motion. The phone is mounted, so keep it slow (CLAUDE.md: <= 20 deg/s).
MAX_SPEED = 20.0          # deg/s at the peak of an eased move
GESTURE_SPEED = 20.0
TICK = 1 / 30
STALL_LAG = 12.0          # deg behind target -> something is in the way
HARD_CAP = 15.0           # LeRobot max_relative_target backstop per command

# Watchdog (STS3215 cuts torque at 70 C by itself; we act well before that).
TEMP_WARN_C = 50
TEMP_FAULT_C = 58
LOAD_FAULT_PCT = 85.0     # |Present_Load| in % of max torque...
LOAD_FAULT_S = 3.0        # ...sustained this long on a load-bearing joint
WATCH_PERIOD_S = 0.5

# Tilt (motor 6). LeRobot exposes it as gripper 0..100 %. The calibrated range is 1994..3491 ticks
# = 1497 ticks = 131.6 deg, so 1 % = 1.316 deg.
TILT_DEG_PER_PCT = 1497 * 360 / 4095 / 100
# The values below are set during the first supervised power-on (see motion/README.md):
TILT_ZERO_PCT = 50.0      # gripper % at which the charger face is perpendicular to the roll axis
TILT_SIGN = None          # +1 / -1 once seen which way +tilt goes. None = not verified -> tilt clamped to +/-8 deg
TILT_UNVERIFIED_LIMIT = 8.0


def tilt_limits() -> tuple[float, float]:
    """Collision-free tilt range from the CAD sweep (cad/magsafe_head.py)."""
    if TILT_SIGN is None:
        return -TILT_UNVERIFIED_LIMIT, TILT_UNVERIFIED_LIMIT
    data = json.loads(TILT_LIMITS_FILE.read_text())
    lo, hi = data["tilt_min_deg"], data["tilt_max_deg"]
    # The CAD sweep is in URDF +q; TILT_SIGN maps our +tilt onto it.
    return (lo, hi) if TILT_SIGN > 0 else (-hi, -lo)


def load_poses() -> dict:
    return json.loads(POSES_FILE.read_text())


def save_poses(poses: dict) -> None:
    POSES_FILE.write_text(json.dumps(poses, indent=2) + "\n")
