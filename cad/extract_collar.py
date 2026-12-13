"""Isolate the charger collar from Ishaan's "Ambrane Magsafe Mount v2" (in Ambrane+Magsafe+Mount+v2.3mf).

The collar is the ring the Ambrane charger presses into. Faces, as Ishaan designed them:
- z=0 is the FLAT, MAGNETIC side (on the print bed; the phone goes here). Bore Ø60.1 with a small entry
  chamfer: the charger is pressed in from this side, its face flush with the flat face.
- At the back (z 6-7.2) a lip narrows to Ø55, so the charger can't push through.
- The notch at the back is a pocket (~10 x 7.5 mm, 2.6 mm floor) running radially out of the bore toward
  the old neck. The charger's strain relief tucks in there and the cable leaves behind the charger.
We keep that exact geometry and drop the plate, honeycomb and monitor-clip neck.

Output: cad/ref/ambrane_collar.stl, in a local frame:
    origin = bore centre on the flat magnetic face (z=0), +z = toward the back (lip + notch side),
    notch toward -x, open at its outer end (r ~ 40) so the cable can leave toward the arm.

    .venv/bin/python cad/extract_collar.py
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import trimesh

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "Ambrane+Magsafe+Mount+v2.3mf"
OUT = ROOT / "cad" / "ref" / "ambrane_collar.stl"
PLATE_NAME = "3"          # geometry key of "Ambrane Magsafe Mount v2" inside the 3MF
CROP_R = 35.6             # just past the ring's outer radius (35.0) so the outer skin is kept whole


def load_plate() -> trimesh.Trimesh:
    scene = trimesh.load(SRC)
    for node in scene.graph.nodes_geometry:
        transform, geom = scene.graph[node]
        if geom == PLATE_NAME:
            mesh = scene.geometry[geom].copy()
            mesh.apply_transform(transform)
            return mesh
    raise SystemExit("plate object not found in 3MF")


def box_mesh(lo, hi) -> trimesh.Trimesh:
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    b = trimesh.creation.box(extents=hi - lo)
    b.apply_translation((lo + hi) / 2)
    return b


def fit_circle(xy: np.ndarray):
    a = np.c_[2 * xy[:, 0], 2 * xy[:, 1], np.ones(len(xy))]
    c = np.linalg.lstsq(a, (xy ** 2).sum(1), rcond=None)[0]
    return c[:2], float(np.sqrt(c[2] + c[0] ** 2 + c[1] ** 2))


def main():
    plate = load_plate()
    plate.apply_translation([0, 0, -plate.bounds[0][2]])
    # Bore centre from the z=1 mm section (the only closed circle in the collar region).
    sec = plate.section(plane_origin=[0, 0, 1.0], plane_normal=[0, 0, 1])
    loops = [e for e in sec.discrete if e[:, 0].min() > plate.bounds[0][0] + 60]
    centre, r = fit_circle(np.vstack(loops)[:, :2])
    print(f"bore centre {centre.round(2)}  D at z=1: {2 * r:.2f}")

    cutter = trimesh.creation.cylinder(radius=CROP_R, height=30, sections=256)
    cutter.apply_translation([centre[0], centre[1], 5])
    # Keep Ishaan's cable notch whole: the pocket for the charger's strain relief runs radially out of the
    # bore at the back (local x -40..-30, y +/-3.75, floor 2.6 mm) toward the old neck (-x).
    pocket_keep = box_mesh([centre[0] - 40.0, centre[1] - 7.5, -1], [centre[0] - 29.0, centre[1] + 7.5, 10])
    collar = trimesh.boolean.intersection(
        [plate, trimesh.boolean.union([cutter, pocket_keep], engine="manifold")], engine="manifold")
    collar.apply_translation([-centre[0], -centre[1], 0])
    # Report the profile so it can be checked against the original.
    for z in (0.3, 2.0, 4.5, 6.0, 7.0):
        s = collar.section(plane_origin=[0, 0, z], plane_normal=[0, 0, 1])
        if s is None:
            continue
        pts = np.vstack(s.discrete)[:, :2]
        rr = np.hypot(*pts.T)
        print(f"z={z:>3}: inner D {2 * rr.min():.2f}  outer D {2 * rr.max():.2f}")
    print(f"collar extents {collar.extents.round(2)}  watertight {collar.is_watertight}  "
          f"vol {collar.volume / 1000:.2f} cm3")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    collar.export(OUT)
    print("->", OUT.relative_to(ROOT))


if __name__ == "__main__":
    main()
