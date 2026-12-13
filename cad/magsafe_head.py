"""[v1, superseded by cad/head_v2.py: kept for the trimmed bracket, sweep helpers and history]

MagSafe head for the SO-101: Ishaan's Ambrane charger collar on the gripper servo (motor 6) horn.

All six motors stay:
- wrist_roll (5) turns the phone portrait <-> landscape.
- motor 6 (was the gripper, now "tilt") pitches the head about its own axis.

Parts produced (in stl/):
  magsafe_head.stl               moving-jaw U-yoke (exact vendor geometry, finger removed) + strut + collar
  wrist_roll_follower_nofinger.stl  the fixed-jaw bracket with its finger cut off (reprint it: the finger
                                    would otherwise go straight through the collar)

Frame (mm) = URDF gripper_link: origin on the wrist_roll axis at the roll horn, +z = toward the wrist,
-z = tool direction (where the phone faces). Motor 6 axis: parallel to y through (x=20.2, z=-23.4).
URDF gripper angle q (deg): + = the old "open" direction.

The head is built at q = Q0 (the "tilt zero"). At that angle the charger face is perpendicular to the roll
axis and centred on it. Q0 sits mid-range so the head can tilt both ways.

    .venv/bin/python cad/magsafe_head.py               # build + collision sweep -> tilt limits
    .venv/bin/python cad/magsafe_head.py --zb -58 --q0 40
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
import trimesh
from trimesh.transformations import rotation_matrix

ROOT = Path(__file__).resolve().parent.parent
REF = ROOT / "cad" / "ref"
OUT = ROOT / "stl"

AXIS_PT = np.array([20.2, 0.0, -23.4])  # motor 6 axis passes through here (y free)
AXIS_DIR = np.array([0.0, -1.0, 0.0])   # +q rotates about -y (URDF)
FIXED_CUT_Z = -37.0                     # fixed bracket body ends here; below is only the finger
YOKE_CUT_Z = -45.0                      # moving jaw U-yoke ends here; below is only the finger

# Payload envelope for the collision sweep.
PHONE = dict(long=150.0, short=71.9, thick=8.75)  # iPhone 18 Pro (Apple spec)
CASE_MARGIN = 0.0                                 # add ~2 mm per side if a case is used


def rot_q(q_deg: float) -> np.ndarray:
    return rotation_matrix(math.radians(q_deg), AXIS_DIR, AXIS_PT)


def box(lo, hi) -> trimesh.Trimesh:
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    b = trimesh.creation.box(extents=hi - lo)
    b.apply_translation((lo + hi) / 2)
    return b


def union(meshes):
    return trimesh.boolean.union(meshes, engine="manifold")


def build(q0: float, zb: float, protrude: float, strut_w: float):
    fixed = trimesh.load(REF / "fixed_in_gripper_frame.stl")
    servo = trimesh.load(REF / "servo6_in_gripper_frame.stl")
    jaw = trimesh.load(REF / "moving_in_gripper_frame.stl")
    collar = trimesh.load(REF / "ambrane_collar.stl")

    # 1. Trim the fixed bracket's finger.
    fixed_nofinger = trimesh.boolean.intersection([fixed, box([-60, -60, FIXED_CUT_Z], [60, 60, 10])],
                                                  engine="manifold")

    # 2. Yoke = moving jaw above its finger, moved to q0.
    yoke = trimesh.boolean.intersection([jaw, box([-60, -60, YOKE_CUT_Z], [60, 60, 10])], engine="manifold")
    yoke.apply_transform(rot_q(q0))

    # 3. Collar: the flat magnetic face (local z=0) faces the phone (gripper -z) at z = zf; the lip and
    #    notch (local +z) face the arm. So local +z = gripper +z: no flip. The collar spans zf..zf+7.
    #    The notch is turned to -y (the side of the head, along the tilt axis), so the cable leaves its open
    #    end at (0, ~-40) and runs up beside the arm, clear of the strut (+x), barely swinging on tilt.
    zf = zb - 7.0
    c = collar.copy()
    c.apply_transform(rotation_matrix(math.pi / 2, [0, 0, 1]))  # notch -x -> -y
    c.apply_translation([0, 0, zf])

    # 4. Strut from the yoke's bottom down to the collar's back rim on the +x side. It lands only on the
    #    rim annulus (r 30.5..35.6) and only behind the flat face, so the phone side stays flat and the
    #    charger's back (poking through the Ø55 lip) stays clear.
    yb = yoke.bounds
    yoke_foot = box([max(yb[0][0], 8), -strut_w / 2, yb[0][2]], [yb[1][0], strut_w / 2, yb[0][2] + 6])
    rim_pad = box([30.6, -strut_w / 2, zf + 2.0], [36.5, strut_w / 2, zb + 3.0])
    strut = trimesh.convex.convex_hull(np.vstack([yoke_foot.vertices, rim_pad.vertices]))
    keep_out = trimesh.creation.cylinder(radius=30.4, height=protrude + 30, sections=128)
    keep_out.apply_translation([0, 0, zf + (protrude + 30) / 2])  # bore + the charger's back behind the lip
    phone_side = box([-80, -80, zf - 50], [80, 80, zf])         # nothing may stick out past the flat face
    strut = trimesh.boolean.difference([strut, keep_out, phone_side], engine="manifold")

    head = union([yoke, strut, c])
    return head, fixed_nofinger, servo, keep_out


def payload_envelope(zb: float, protrude: float) -> trimesh.Trimesh:
    """Charger back + phone, in the head frame at q0.

    Placement rule: in portrait the phone's long side runs ACROSS motor 6's axis (along x), so motor 6 is
    a pitch for the portrait face. (After a 90 deg roll it acts as yaw; the motion code accounts for that.)"""
    zf = zb - 7.0  # flat magnetic face
    charger = trimesh.creation.cylinder(radius=27.4, height=protrude, sections=96)  # back, through the Ø55 lip
    charger.apply_translation([0, 0, zb + protrude / 2])
    m = CASE_MARGIN
    phone = box([-PHONE["long"] / 2 - m, -PHONE["short"] / 2 - m, zf - PHONE["thick"] - m],
                [PHONE["long"] / 2 + m, PHONE["short"] / 2 + m, zf])
    # Cable leaving the notch's open end toward the arm (first 25 mm; past that it's flexible).
    cable = trimesh.creation.cylinder(radius=2.5, height=25.0, sections=32)
    cable.apply_translation([0, -41.0, zf + 4.0 + 12.5])
    return union([charger, phone, cable])


def wrist_envelope() -> trimesh.Trimesh:
    """The wrist link (roll motor + wrist_roll_pitch part) spins relative to the head, so treat its swept
    volume as a solid: radius 41 mm about the roll axis, from the roll horn (z=0) to z=+57
    (measured from the URDF meshes, cad/ref/wrist_link_in_gripper_frame_roll0.stl)."""
    w = trimesh.creation.cylinder(radius=41.0, height=57.0, sections=128)
    w.apply_translation([0, 0, 57.0 / 2])
    return w


def sweep(head, payload, obstacles, q0, step=2.0, max_rel=60.0):
    obs = union(obstacles)
    free = {}
    for rel in np.arange(-max_rel, max_rel + 1e-6, step):
        moving = union([head, payload]).copy()
        moving.apply_transform(rot_q(rel))  # rotation about the axis by `rel` from the q0 build pose
        hit = trimesh.boolean.intersection([moving, obs], engine="manifold")
        free[float(rel)] = hit.volume < 1.0  # mm3; ignore mesh-noise slivers
    lo = hi = 0.0
    for rel in sorted(k for k in free if k <= 0)[::-1]:
        if not free[rel]:
            break
        lo = rel
    for rel in sorted(k for k in free if k >= 0):
        if not free[rel]:
            break
        hi = rel
    return lo, hi


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--q0", type=float, default=40.0, help="URDF gripper angle (deg) at which the head is level")
    ap.add_argument("--zb", type=float, default=-58.0,
                    help="z of the collar's back (lip side), mm; the flat magnetic face is at zb-7")
    ap.add_argument("--protrude", type=float, default=6.0,
                    help="clearance kept for the charger's back behind the Ø55 lip (mm, generous)")
    ap.add_argument("--strut-w", type=float, default=28.0)
    ap.add_argument("--no-sweep", action="store_true")
    a = ap.parse_args()

    head, fixed_nf, servo, _ = build(a.q0, a.zb, a.protrude, a.strut_w)
    OUT.mkdir(exist_ok=True)
    head.export(ROOT / "cad" / "ref" / "magsafe_head_v1.stl")  # superseded by cad/head_v2.py
    fixed_nf.export(OUT / "wrist_roll_follower_nofinger.stl")
    print(f"head: extents {head.extents.round(1)} vol {head.volume / 1000:.1f} cm3 "
          f"(~{head.volume / 1000 * 1.24 * 0.45:.0f} g PLA at ~45% effective fill) watertight {head.is_watertight}")
    print(f"fixed bracket (no finger): vol {fixed_nf.volume / 1000:.1f} cm3 watertight {fixed_nf.is_watertight}")
    zf = a.zb - 7.0
    print(f"flat magnetic face at z={zf:.1f}; phone COM ~ z={zf - PHONE['thick'] / 2:.1f} "
          f"-> {61 - (zf - PHONE['thick'] / 2):.0f} mm past wrist_flex")

    if a.no_sweep:
        return
    payload = payload_envelope(a.zb, a.protrude)
    # Overlap at the build pose itself means a design error, not a tilt limit.
    obs = union([fixed_nf, servo])
    clash0 = trimesh.boolean.intersection([union([head, payload]), obs], engine="manifold").volume
    print(f"overlap at tilt 0 (head+payload vs bracket+servo): {clash0:.1f} mm3")
    self_clash = trimesh.boolean.intersection([head, payload], engine="manifold").volume
    print(f"overlap charger/phone vs head itself: {self_clash:.1f} mm3")
    if clash0 > 5 or self_clash > 5:
        raise SystemExit("design clash at tilt 0: change --zb / --protrude")
    lo, hi = sweep(head, payload, [fixed_nf, servo, wrist_envelope()], a.q0)
    margin = 4.0
    limits = {"q0_urdf_deg": a.q0, "tilt_min_deg": lo + margin if lo < 0 else 0.0,
              "tilt_max_deg": hi - margin if hi > 0 else 0.0, "zb_mm": a.zb, "protrude_mm": a.protrude,
              "note": "tilt is relative to q0; limits from a CAD sweep against the trimmed bracket, minus 4 deg"}
    # v1 limits are history only; cad/head_v2.py owns cad/tilt_limits.json now.
    print(f"collision-free tilt (head + charger + phone vs bracket + servo + wrist link): {lo:+.0f} .. {hi:+.0f} deg "
          f"-> software limits {limits['tilt_min_deg']:+.0f} .. {limits['tilt_max_deg']:+.0f} (cad/tilt_limits.json)")


if __name__ == "__main__":
    main()
