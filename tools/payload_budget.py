"""Static torque budget for the SO-101 follower carrying a phone on a MagSafe mount.

Planar (side-view) model of the lift chain: shoulder_lift -> elbow_flex -> wrist_flex -> payload.
Link lengths and masses come from vendor/SO-ARM100/Simulation/SO101/so101_new_calib.urdf.
Gravity torque only (holding still); add ~30% margin for slow moves.

Usage:
    .venv/bin/python tools/payload_budget.py                 # default phone list, all poses
    .venv/bin/python tools/payload_budget.py --phone 221 --puck 50 --mount 45 --reach 70
"""
from __future__ import annotations

import argparse
import math

G = 9.81

# --- From the URDF (metres, kg). Link masses include the servo inside each link. ---
L_UPPER = math.hypot(0.11257, 0.028)   # shoulder_lift axis -> elbow axis
L_LOWER = math.hypot(0.1349, 0.0052)   # elbow axis -> wrist_flex axis
M_UPPER, C_UPPER = 0.103, 0.093        # mass, COM distance from shoulder_lift axis
M_LOWER, C_LOWER = 0.104, 0.098        # lower arm incl. wrist_flex servo; COM near the wrist end
M_WRIST, C_WRIST = 0.079, 0.039        # wrist link incl. wrist_roll servo; COM from wrist_flex axis
WRIST_TO_ROLL_FACE = 0.061             # wrist_flex axis -> wrist_roll horn
M_GRIP, C_GRIP = 0.087, 0.061 + 0.025  # gripper body incl. gripper servo, from wrist_flex axis

# --- STS3215 7.4 V (C001, 1/345). 16.5 kg.cm stall at 6 V (SO-ARM100 README); stall ~ proportional to V. ---
KGCM = 0.0980665  # N.m per kg.cm


def stall_nm(volts: float, kgcm_at_6v: float = 16.5) -> float:
    return kgcm_at_6v * KGCM * volts / 6.0


def rated_nm(volts: float, kgcm_at_6v: float = 4.0) -> float:
    """Datasheet rated (continuous) torque: 4 kg.cm at 6 V, scaled linearly. Estimate below 6 V."""
    return kgcm_at_6v * KGCM * volts / 6.0


PHONES = {  # grams (Apple spec sheets)
    "iPhone 13/14": 172,
    "iPhone 15 Pro": 187,
    "iPhone 16 Pro": 199,
    "iPhone 17 Pro": 204,
    "iPhone 15 Pro Max": 221,
    "iPhone 16 Pro Max": 227,
    "iPhone 17 Pro Max": 233,
}

# Poses as absolute link angles from horizontal (deg, + = up): (upper, lower, wrist/payload direction)
POSES = {
    "worst: everything horizontal": (0, 0, 0),
    "desk: upper vertical, forearm level": (90, 0, 0),
    "desk: upper vertical, forearm 30 up": (90, 30, 0),
    "compact: upper 60, forearm -10, phone up": (60, -10, 70),
    "sleep fold (approx)": (90, -90, 0),
}


def torques(pose, payload_kg, reach_m, payload_mode="with_gripper"):
    """Return gravity torque (N.m) at shoulder_lift, elbow_flex, wrist_flex.

    reach_m: horizontal-equivalent distance from the wrist_flex axis to the phone+mount COM
             along the wrist direction.
    payload_mode: 'with_gripper' keeps the gripper servo/body on (mount clamps/bolts to the jaw);
                  'no_gripper' removes the gripper servo and jaw (custom part on the roll horn).
    """
    a1, a2, a3 = (math.radians(a) for a in pose)
    c1, c2, c3 = math.cos(a1), math.cos(a2), math.cos(a3)

    # Moments about the wrist_flex axis (horizontal lever arms).
    w_items = [(M_WRIST, C_WRIST * c3), (payload_kg, reach_m * c3)]
    if payload_mode == "with_gripper":
        w_items.append((M_GRIP, C_GRIP * c3))
    m_wrist_total = sum(m for m, _ in w_items)
    tau_wrist = G * sum(m * x for m, x in w_items)

    # Elbow: lower arm + everything beyond the wrist.
    tau_elbow = G * (M_LOWER * C_LOWER * c2 + m_wrist_total * L_LOWER * c2) + tau_wrist

    # Shoulder: upper arm + everything beyond the elbow.
    m_beyond_elbow = M_LOWER + m_wrist_total
    tau_shoulder = G * (M_UPPER * C_UPPER * c1 + m_beyond_elbow * L_UPPER * c1) + tau_elbow
    return abs(tau_shoulder), abs(tau_elbow), abs(tau_wrist)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--phone", type=float, help="phone mass in g (default: table of iPhones)")
    ap.add_argument("--puck", type=float, default=45, help="MagSafe puck mass in g (cable excluded)")
    ap.add_argument("--mount", type=float, default=40, help="printed mount mass in g")
    ap.add_argument("--reach", type=float, default=95,
                    help="mm from wrist_flex axis to phone COM (jaw-clamp mount ~95, roll-horn mount ~75)")
    ap.add_argument("--volts", type=float, default=5.0)
    ap.add_argument("--mode", choices=["with_gripper", "no_gripper"], default="with_gripper")
    a = ap.parse_args()

    stall = stall_nm(a.volts)
    sustain = rated_nm(a.volts)  # continuous holds must stay under datasheet rated torque
    print(f"STS3215 C001 @ {a.volts} V: stall ~{stall:.2f} N.m ({stall / KGCM:.1f} kg.cm); "
          f"rated (continuous) ~{sustain:.2f} N.m")
    print(f"payload = phone + puck {a.puck:.0f} g + mount {a.mount:.0f} g, COM {a.reach:.0f} mm past wrist_flex,"
          f" mode={a.mode}\n")

    phones = {"custom": a.phone} if a.phone else PHONES
    for name, grams in phones.items():
        payload = (grams + a.puck + a.mount) / 1000
        print(f"{name} ({grams:.0f} g) -> payload {payload * 1000:.0f} g")
        for pname, pose in POSES.items():
            ts = torques(pose, payload, a.reach / 1000, a.mode)
            flags = ["OVER STALL" if t > stall else "hot" if t > sustain else "ok" for t in ts]
            cells = "  ".join(f"{j}={t:.2f} {f:<10}" for j, t, f in zip(("sh", "el", "wr"), ts, flags))
            print(f"   {pname:<42} {cells}")
        print()


if __name__ == "__main__":
    main()
