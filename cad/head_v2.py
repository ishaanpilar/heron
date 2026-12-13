"""MagSafe head v2: one part, designed for FDM (PLA, Bambu P1S), printed WITHOUT supports.

Print orientation: the flat magnetic face on the bed. Print-up = gripper +z (toward the arm).

Design rules applied:
- Every surface above the bed faces down at most 45 deg from vertical (checked automatically below),
  apart from a 4 mm bridge over the USB-C plug opening.
  Horizontal holes are small (Ø3.2) or have a 45 deg teardrop roof. Ishaan's collar lip is kept exactly:
  his monitor mount proved it prints unsupported.
- Chamfers, not fillets: 45 deg chamfers print cleanly on any face. Inside corners at the load-carrying
  junctions get 45 deg gussets, so there's no sharp notch for a fatigue crack to start from.
- Layer lines: the flange and collar are printed flat, so in-plane bending runs along the layers (strong).
  The two side plates and the cross-web rise from the flange as a box section. The weak direction (across
  layers) is at the plate-flange junction, which is checked for a 30 N pry at the far edge of the collar.
- Load path: phone -> collar -> flange -> two plates + web (box section) -> motor 6 horn and idler.
  No section in it is under 4 mm thick; at least 2.7 mm of material surrounds each screw counterbore.

Frame: URDF gripper_link (mm). Roll axis = z; the phone faces -z; motor 6 axis parallel to y through
(20.2, -23.4) (taken from the servo's horn holes). The head is built at tilt zero (URDF q = Q0).

    .venv/bin/python cad/head_v2.py        # -> stl/magsafe_head.stl, checks, tilt sweep, cad/tilt_limits.json
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import shapely
import trimesh
from build123d import (Axis, Box, Cylinder, Plane, Polygon, Pos, Rot, chamfer, export_stl, extrude, revolve)
from shapely.geometry import MultiPoint, Point, Polygon as SPoly

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import magsafe_head as v1  # noqa: E402  (sweep helpers, obstacles, payload envelope)

OUT = ROOT / "stl"
REF = ROOT / "cad" / "ref"

# ---- interface: motor 6 (from the servo mesh: both horn discs Ø20, 4 x Ø2.5 holes on a 9.8 mm square) ----
AX = (20.2, -23.4)          # motor 6 axis (x, z)
Q0 = 40.0                   # URDF gripper angle at which the head is level (tilt zero)
HOLE_SQ = 4.9               # holes at (+-4.9, +-4.9) from the axis at q = 0
HORN_Y = (18.8, 23.9)       # horn-side plate: inner face on the horn disc, outer face (vendor thickness)
IDLER_Y = (-24.1, -17.6)    # idler-side plate
CBORE = {"horn": (22.3, 23.9), "idler": (-24.1, -21.1)}  # screw-head counterbores (vendor depths)

# ---- collar: Ishaan's Ambrane collar, rebuilt from cad/ref/ambrane_collar.stl sections ----
ZF = -65.0                  # flat magnetic face (on the bed)
H = 7.0                     # collar / flange height
BORE_PROFILE = [            # (r, z) of the charger cavity, z from the flat face; his exact curve
    (0, -1), (32.05, -1), (31.05, 0.0), (30.05, 1.0), (30.05, 4.5), (30.02, 4.76), (29.92, 5.0),
    (29.76, 5.21), (29.55, 5.37), (29.31, 5.47), (29.02, 5.5), (28.5, 5.5), (27.5, 6.5), (27.5, 8.0), (0, 8.0)]
R_OUT = 34.97               # collar OD/2, 1.5 mm chamfers top and bottom
NOTCH_R = (29.0, 47.0)      # cable cradle runs from the bore toward +x (the arm side) out through the flange end
NOTCH_W, NOTCH_FLOOR = 8.0, 2.5
# His cradle section (measured from the 3MF): flat floor 2 mm wide at z 2.5, R3 arcs up to 8 mm wide at z 5.5,
# then straight walls to the top. Kept exactly, over the whole length, so the strain relief sits as in his mount.
NOTCH_ARC = (1.0, 5.5, 3.0)  # arc centres (+-1, 5.5), radius 3
# USB-C plug passage through the cross-web, ABOVE the cradle (floor = flange top), so the cradle under it
# stays his exact U. Typical USB-C overmold is ~12-13 x 6.5-7.5 mm; this opening clears 15 x 8.5.
PLUG_W, PLUG_H = 15.0, 8.5

# ---- body ----
FLANGE_X = 46.0             # flange reaches out to x = 46 on the +x side
FLANGE_Y = 29.0             # ... and +-29 in y
BASE_X = (21.5, 44.0)       # plates stand on the flange/collar over this x span
CHARGER_KEEP_R = 28.0       # behind the lip the charger's back needs r < 27.5: stay outside 28
CHARGER_KEEP_H = 6.5        # ... for this height above the collar back
GUSSET = 4.0
WEB_X = (34.0, 42.0)
WEB_TOP = -39.0
BOSS_HALF = 10.3            # square boss around the axis (+-10.3), corners chamfered 3 mm


def rot_xz(p, deg, about=AX):
    """Rotate (x, z) about the motor-6 axis by URDF +q (about -y)."""
    a = math.radians(deg)
    x, z = p[0] - about[0], p[1] - about[1]
    return (about[0] + x * math.cos(a) - z * math.sin(a), about[1] + x * math.sin(a) + z * math.cos(a))


def xz_prism(pts, y0, y1):
    """Extrude a polygon given in (x, z) along y from y0 to y1."""
    face = Plane.XZ * Polygon(*pts, align=None)
    solid = extrude(face, amount=-(y1 - y0))  # Plane.XZ's normal is -y
    bb = solid.bounding_box()
    return Pos(0, y0 - bb.min.Y, 0) * solid


def yz_prism(pts, x0, x1):
    face = Plane.YZ * Polygon(*pts, align=None)
    solid = extrude(face, amount=x1 - x0)
    bb = solid.bounding_box()
    return Pos(x0 - bb.min.X, 0, 0) * solid


def collar_and_flange():
    # Outline (XY): hull of the collar circle and the flange corners (chamfered). The collar is round all
    # the way round: the cable leaves toward +x, inside the flange, hidden behind the phone.
    circle = Point(0, 0).buffer(R_OUT, 128)
    c = 4.0
    corners = [(FLANGE_X, FLANGE_Y - c), (FLANGE_X - c, FLANGE_Y), (FLANGE_X, -FLANGE_Y + c), (FLANGE_X - c, -FLANGE_Y)]
    outline = MultiPoint(list(circle.exterior.coords) + corners).convex_hull.simplify(0.01)
    body = extrude(Polygon(*list(outline.exterior.coords)[:-1], align=None), amount=H)
    body = Pos(0, 0, -body.bounding_box().min.Z) * body  # the outline's winding may extrude downward
    # Chamfer the top and bottom outer edges (bottom = elephant-foot relief; the magnetic face stays flat).
    body = chamfer(body.edges().filter_by(Axis.Z, reverse=True), length=1.0)
    # Charger cavity: revolve his exact profile about z.
    prof = Plane.XZ * Polygon(*BORE_PROFILE, align=None)
    cavity = revolve(prof, Axis.Z)
    # Cable cradle (U-channel, rounded bottom as in his file), running toward -y, open at the far end.
    r = NOTCH_W / 2
    u = [(-r, H + 1)] + [(-r * math.cos(t), NOTCH_FLOOR + r - r * math.sin(t) * 0.75)
                         for t in np.linspace(0, math.pi, 13)] + [(r, H + 1)]
    cradle = Plane.XZ * Polygon(*[(x, z) for x, z in u], align=None)
    cradle = extrude(cradle, amount=NOTCH_R[1] - NOTCH_R[0])  # along -y from y=0
    cradle = Pos(0, -NOTCH_R[0], 0) * cradle
    part = body - cavity
    return Pos(0, 0, ZF) * part


def cable_cuts():
    """The cable route, cut after the plates/web are added: his U-cradle (open on top, toward the arm)
    from the bore out through the flange end, and a plug-sized opening under the cross-web."""
    yc, zc, rr = NOTCH_ARC
    left = [(-yc - rr * math.cos(t), zc - rr * math.sin(t)) for t in np.linspace(0, math.pi / 2, 10)]
    right = [(yc + rr * math.sin(t), zc - rr * math.cos(t)) for t in np.linspace(0, math.pi / 2, 10)]
    u = [(-NOTCH_W / 2, H + 1)] + left + right + [(NOTCH_W / 2, H + 1)]
    cradle = yz_prism([(y, ZF + z) for y, z in u], NOTCH_R[0], NOTCH_R[1])
    # Plug opening (YZ) through the web: floor at the flange top, vertical sides PLUG_H high, then a 45 deg
    # roof up to a 4 mm flat (a 4 mm bridge prints clean; nothing else in it faces down).
    w, zf = PLUG_W / 2, ZF + H
    zs = zf + PLUG_H
    arch = [(-w, zf), (w, zf), (w, zs), (2.0, zs + w - 2.0), (-2.0, zs + w - 2.0), (-w, zs)]
    opening = yz_prism(arch, WEB_X[0] - 1.0, WEB_X[1] + 1.0)
    return [cradle, opening]


def plate(y0, y1, side):
    """One side plate: a tower from the flange up to a square boss around the motor-6 axis."""
    b, cc = BOSS_HALF, 3.0
    boss = [(-b + cc, -b), (b - cc, -b), (b, -b + cc), (b, b - cc), (b - cc, b), (-b + cc, b), (-b, b - cc), (-b, -b + cc)]
    boss = [rot_xz((AX[0] + x, AX[1] + z), Q0) for x, z in boss]   # boss turns with the hole pattern
    z_base = ZF + H
    base = [(BASE_X[0], z_base), (BASE_X[1], z_base)]
    hull = MultiPoint(boss + base).convex_hull
    # Keep the plate's underside out of the charger zone (r < 27.6 behind the lip): a vertical step at
    # x = 21, then a 45 deg line up-left. Both print without support (no flat ceiling).
    x0, zk = 21.0, z_base + CHARGER_KEEP_H
    keep = SPoly([(-200, z_base - 20), (x0, z_base - 20), (x0, zk), (x0 - 200, zk + 200)])
    prof = hull.difference(keep)
    pts = list(prof.exterior.coords)[:-1]
    return xz_prism(pts, y0, y1)


def hole_centres():
    """(x, z, radius to exclude in the overhang check) for the 4 screw holes incl. counterbores."""
    out = []
    for sx in (-1, 1):
        for sz in (-1, 1):
            x, z = rot_xz((AX[0] + sx * HOLE_SQ, AX[1] + sz * HOLE_SQ), Q0)
            out.append((x, z, 3.0))
    return out


def hole_walls(mesh: trimesh.Trimesh):
    """Least material (mm) between each counterbore and the plate's outer edge, per plate."""
    res = {}
    for side, (y0, y1) in (("horn", HORN_Y), ("idler", IDLER_Y)):
        s = mesh.section(plane_origin=[0, (y0 + y1) / 2, 0], plane_normal=[0, 1, 0])
        loops = [e[:, [0, 2]] for e in s.discrete]
        outer = max(loops, key=lambda e: SPoly(e).area)
        ring = SPoly(outer).exterior
        res[side] = min(ring.distance(Point(x, z)) - 2.8 for x, z, _ in hole_centres())
    return res


def holes(side):
    y0, y1 = HORN_Y if side == "horn" else IDLER_Y
    cb0, cb1 = CBORE[side]
    cuts = []
    for sx in (-1, 1):
        for sz in (-1, 1):
            x, z = rot_xz((AX[0] + sx * HOLE_SQ, AX[1] + sz * HOLE_SQ), Q0)
            cuts.append(Pos(x, (y0 + y1) / 2, z) * Rot(90, 0, 0) * Cylinder(1.6, (y1 - y0) + 2))
            cuts.append(Pos(x, (cb0 + cb1) / 2, z) * Rot(90, 0, 0) * Cylinder(2.8, (cb1 - cb0) + 0.02))
    # Centre: the servo's centre boss (Ø5.4) needs a recess on the inner face; the horn side also gets
    # the Ø3.2 access hole for the horn screw. Teardrop roof on the Ø6.6 recess.
    r = 3.3
    circ = [(AX[0] + r * math.cos(t), AX[1] + r * math.sin(t)) for t in np.linspace(math.radians(135), math.radians(405), 28)]
    circ.append((AX[0], AX[1] + r * math.sqrt(2)))
    if side == "horn":
        cuts.append(xz_prism(circ, y0 - 0.01, y0 + 1.9))
        cuts.append(Pos(AX[0], (y0 + y1) / 2, AX[1]) * Rot(90, 0, 0) * Cylinder(1.6, (y1 - y0) + 2))
    else:
        cuts.append(xz_prism(circ, y1 - 2.0, y1 + 0.01))
    return cuts


def gussets():
    """45 deg gussets along the foot of each plate, both faces (no sharp inside corner at the junction)."""
    g, zb = GUSSET, ZF + H
    out = []
    for (y0, y1) in (HORN_Y, IDLER_Y):
        for face_y, sgn in ((y0, -1), (y1, +1)):
            tri = [(face_y, zb), (face_y + sgn * g, zb), (face_y, zb + g)]
            inner = sgn * face_y < 0
            x0 = 25.0 if inner else BASE_X[0] + 3      # inner gussets start where they clear the charger
            x1 = BASE_X[1] if inner else 41.0          # outer ones stop before the flange's chamfered corner
            out.append(yz_prism(tri, x0, x1))
    return out


def web():
    zb = ZF + H
    x0, x1 = WEB_X
    pts = [(x0, zb), (x1, zb), (x1, WEB_TOP - 2), (x1 - 2, WEB_TOP), (x0 + 2, WEB_TOP), (x0, WEB_TOP - 2)]
    return xz_prism(pts, IDLER_Y[1] - 0.2, HORN_Y[0] + 0.2)


def build():
    part = collar_and_flange()
    for (y0, y1), side in ((HORN_Y, "horn"), (IDLER_Y, "idler")):
        part = part + plate(y0, y1, side)
    for g in gussets():
        part = part + g
    part = part + web()
    # Keep the charger's back clear behind the lip (and keep the plates' undersides above it).
    keep = Pos(0, 0, ZF + H + CHARGER_KEEP_H / 2 - 0.01) * Cylinder(27.6, CHARGER_KEEP_H)
    part = part - keep
    for cut in cable_cuts():
        part = part - cut
    for side in ("horn", "idler"):
        for cut in holes(side):
            part = part - cut
    return part


# ---------------------------------------------------------------- checks
def overhang_report(mesh: trimesh.Trimesh):
    n, c, a = mesh.face_normals, mesh.triangles_center, mesh.area_faces
    down = n[:, 2] < -math.cos(math.radians(45)) - 1e-3
    above_bed = c[:, 2] > ZF + 0.3
    r_roll = np.hypot(c[:, 0], c[:, 1])
    his_lip = (r_roll < 31.5) & (c[:, 2] < ZF + H + 0.1)                      # his proven collar lip
    centres = hole_centres() + [(AX[0], AX[1], 4.8)]                              # + the centre recess
    small_holes = np.zeros(len(c), bool)
    for hx, hz, rr in centres:
        small_holes |= (np.abs(c[:, 1]) > 16) & (np.hypot(c[:, 0] - hx, c[:, 2] - hz) < rr)
    top = ZF + H + PLUG_H + PLUG_W / 2 - 2.0
    bridge = (n[:, 2] < -0.99) & (np.abs(c[:, 2] - top) < 0.05) & (np.abs(c[:, 1]) <= 2.01) & (c[:, 0] > WEB_X[0] - 1.1)
    bad = down & above_bed & ~his_lip & ~small_holes & ~bridge
    return (float(a[bad].sum()), float(a[down & above_bed & his_lip].sum()),
            float(a[down & above_bed & small_holes].sum()), float(a[bridge].sum()))


def section_stress(mesh: trimesh.Trimesh, z: float, force=30.0):
    """Stress across the layers at height z for a pry force at the far collar edge."""
    s = mesh.section(plane_origin=[0, 0, z], plane_normal=[0, 0, 1])
    poly = None
    for e in s.discrete:
        p = SPoly(e[:, :2])
        if not p.is_valid:
            p = p.buffer(0)
        poly = p if poly is None else poly.symmetric_difference(p)
    xs = np.arange(poly.bounds[0], poly.bounds[2], 0.25)
    ys = np.arange(poly.bounds[1], poly.bounds[3], 0.25)
    gx, gy = np.meshgrid(xs, ys)
    inside = shapely.contains_xy(poly, gx, gy)
    px, py = gx[inside], gy[inside]
    da = 0.25 * 0.25
    area = inside.sum() * da
    cx, cy = px.mean(), py.mean()
    ix = ((py - cy) ** 2).sum() * da   # about x (bending from forces at +-y)
    iy = ((px - cx) ** 2).sum() * da   # about y (bending from forces at -x)
    # Pry: force along -z at the far edge (x=-35, y=0) and at the side edge (x=0, y=+-35).
    s_far = force * (cx + R_OUT) * (cx - px.min()) / iy + force / area
    s_side = force * (abs(cy) + R_OUT) * (py.max() - cy) / ix + force / area
    return area, max(s_far, s_side), (cx, cy)


def payload_envelope():
    """Charger back + phone + cable, in the head frame at tilt zero. The cable lies in the cradle and
    leaves the flange end toward +x; its first 20 mm past the flange are modelled as stiff."""
    zb, zf = ZF + H, ZF
    charger = trimesh.creation.cylinder(radius=27.4, height=6.0, sections=96)
    charger.apply_translation([0, 0, zb + 3.0])
    ph = v1.PHONE
    phone = v1.box([-ph["long"] / 2, -ph["short"] / 2, zf - ph["thick"]], [ph["long"] / 2, ph["short"] / 2, zf])
    zc = ZF + NOTCH_FLOOR + 2.5   # cable centre in the cradle
    cable = trimesh.creation.cylinder(radius=2.5, height=FLANGE_X + 20 - NOTCH_R[0], sections=32)
    cable.apply_transform(trimesh.transformations.rotation_matrix(math.pi / 2, [0, 1, 0]))
    cable.apply_translation([(NOTCH_R[0] + FLANGE_X + 20) / 2, 0, zc])
    return v1.union([charger, phone, cable])


CARVE_RANGE = (-26.0, 38.0)   # tilt range (deg) the plates are carved clear of the bracket for


def carve_bracket(mesh: trimesh.Trimesh, bracket: trimesh.Trimesh) -> trimesh.Trimesh:
    """Remove plate material the fixed bracket passes through while the head tilts over CARVE_RANGE.
    In the head's frame the bracket turns by -theta about the motor-6 axis."""
    copies = []
    for th in np.arange(CARVE_RANGE[0], CARVE_RANGE[1] + 0.1, 1.5):
        b = bracket.copy()
        b.apply_transform(v1.rot_q(-th))
        copies.append(b)
    swept = v1.union(copies)
    return trimesh.boolean.difference([mesh, swept], engine="manifold")


def main():
    part = build()
    OUT.mkdir(exist_ok=True)
    path = OUT / "magsafe_head.stl"
    export_stl(part, str(path), tolerance=0.02, angular_tolerance=0.1)
    mesh = carve_bracket(trimesh.load(path), trimesh.load(OUT / "wrist_roll_follower_nofinger.stl"))
    mesh.export(path)
    bodies = mesh.split(only_watertight=False)
    print(f"head v2: extents {mesh.extents.round(1)} mm, vol {mesh.volume / 1000:.1f} cm3, "
          f"watertight {mesh.is_watertight}, bodies {len(bodies)}")
    print(f"  print height {mesh.bounds[1][2] - mesh.bounds[0][2]:.1f} mm, flat face z={mesh.bounds[0][2]:.2f}")

    walls = hole_walls(mesh)
    print("  material outside the screw counterbores: " + ", ".join(f"{k} {v:.1f} mm" for k, v in walls.items()))
    bad, lip, holes_a, bridge = overhang_report(mesh)
    print(f"  overhangs > 45 deg needing support: {bad:.1f} mm2  "
          f"(his collar lip {lip:.1f} mm2, Ø3.2 hole roofs {holes_a:.1f} mm2, 4 mm bridge over the plug "
          f"opening {bridge:.1f} mm2: print fine unsupported)")
    # Can the USB-C plug thread through? Push plug-sized blocks along the whole cable route.
    for pw, ph in ((12.5, 7.0), (14.5, 8.0)):
        zf = ZF + H + 0.1
        blk = v1.box([WEB_X[0] - 5, -pw / 2, zf], [FLANGE_X + 5, pw / 2, zf + ph])
        hit = trimesh.boolean.intersection([mesh, blk], engine="manifold").volume
        print(f"  USB-C plug {pw} x {ph} mm through the opening under the web: "
              f"{'passes' if hit < 0.5 else f'BLOCKED ({hit:.1f} mm3)'}")

    ref = trimesh.load(REF / "ambrane_collar.stl")
    ref.apply_transform(trimesh.transformations.rotation_matrix(math.pi, [0, 0, 1]))  # his notch -> +x
    ref.apply_translation([0, 0, ZF])
    for z in (0.5, 3.0, 5.2, 6.8):
        def bore_r(m):
            s = m.section(plane_origin=[0, 0, ZF + z], plane_normal=[0, 0, 1])
            p = np.vstack(s.discrete)[:, :2]
            r = np.hypot(*p.T)
            ang = np.degrees(np.arctan2(p[:, 1], p[:, 0]))
            return r[(r < 32) & (np.abs(ang) > 120)].min()   # away from the notch and flange
        print(f"  collar check z={z}: bore r v2 {bore_r(mesh):.2f} vs his {bore_r(ref):.2f}")

    for z in (ZF + H + 0.3, ZF + H + GUSSET + 0.5):
        area, sigma, c = section_stress(mesh, z)
        print(f"  layer section z={z:.1f}: area {area:.0f} mm2, centroid ({c[0]:.1f},{c[1]:.1f}); "
              f"30 N pry at collar edge -> {sigma:.2f} MPa across layers (PLA ~15-25 MPa)")

    # Tilt sweep against the trimmed bracket, motor 6 and the wrist link (head + charger + phone + cable).
    fixed = trimesh.load(OUT / "wrist_roll_follower_nofinger.stl")
    servo = trimesh.load(REF / "servo6_in_gripper_frame.stl")
    payload = payload_envelope()
    obs = v1.union([fixed, servo, v1.wrist_envelope()])
    clash = trimesh.boolean.intersection([v1.union([mesh, payload]), obs], engine="manifold").volume
    print(f"  overlap at tilt 0 with bracket/servo/wrist: {clash:.1f} mm3")
    lo, hi = v1.sweep(mesh, payload, [fixed, servo, v1.wrist_envelope()], Q0, step=2.0, max_rel=90.0)
    # plus the cable after it leaves the flange: it has to reach the arm, so check it runs up past the
    # servo without being pinched, i.e. the stub is free over the whole range (part of the sweep above)
    limits = {"q0_urdf_deg": Q0, "tilt_min_deg": lo + 4 if lo < 0 else 0.0, "tilt_max_deg": hi - 4 if hi > 0 else 0.0,
              "design": "head_v2", "note": "relative to q0; CAD sweep vs trimmed bracket, motor 6, wrist link; minus 4 deg"}
    (ROOT / "cad" / "tilt_limits.json").write_text(json.dumps(limits, indent=2) + "\n")
    print(f"  collision-free tilt {lo:+.0f}..{hi:+.0f} deg -> limits {limits['tilt_min_deg']:+.0f}..{limits['tilt_max_deg']:+.0f}")
    phone_com = ZF - v1.PHONE["thick"] / 2
    print(f"  phone COM z={phone_com:.1f} -> {61 - phone_com:.0f} mm past wrist_flex; "
          f"payload COM {math.hypot(AX[0], phone_com - AX[1]):.0f} mm from motor 6 axis")


if __name__ == "__main__":
    main()
