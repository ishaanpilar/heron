"""Parametric MagSafe puck cup (build123d) + clearance test rings.

The cup holds the puck with its charging face flush with the cup rim, a cable slot out the side,
and a back plate that will later be fused to the wrist-roll interface (see docs/RESEARCH.md, Option B).

Defaults are the Apple 25 W MagSafe puck (A2580 / A3502): ~55.4 mm x 4.5 mm (ChargerLab teardown).
MEASURE YOUR OWN PUCK and pass the numbers in; nothing here is final until Ishaan's dimensions arrive.

    .venv/bin/python cad/magsafe_cup.py                      # defaults -> stl/
    .venv/bin/python cad/magsafe_cup.py --puck-d 55.9 --puck-t 5.5 --cable-w 6
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

from build123d import Align, Box, Cylinder, Pos, export_stl

OUT = Path(__file__).resolve().parent.parent / "stl"


@dataclass
class CupParams:
    puck_d: float = 55.4       # measured puck diameter (mm)
    puck_t: float = 4.5        # puck thickness (mm)
    clearance: float = 0.2     # added to diameter; pick from the test-ring print
    wall: float = 2.4          # side wall (mm), 6 perimeters at 0.4
    back: float = 3.0          # back plate under the puck (mm)
    rim_recess: float = 0.0    # >0 sinks the puck face below the rim (adds distance -> weaker magnet hold)
    cable_w: float = 5.0       # cable / strain-relief slot width (mm)
    cable_d: float = 3.0       # slot depth into the back plate (mm), cable lies in it


def magsafe_cup(p: CupParams):
    pocket_d = p.puck_d + p.clearance
    outer_d = pocket_d + 2 * p.wall
    height = p.back + p.puck_t + p.rim_recess
    body = Cylinder(outer_d / 2, height, align=(Align.CENTER, Align.CENTER, Align.MIN))
    pocket = Pos(0, 0, p.back) * Cylinder(pocket_d / 2, height, align=(Align.CENTER, Align.CENTER, Align.MIN))
    # Cable slot from the centre (A2580 cable exits the back centre) out through the side wall.
    slot = Pos(outer_d / 4, 0, p.back - p.cable_d) * Box(outer_d / 2 + 1, p.cable_w, p.cable_d + p.puck_t,
                                                       align=(Align.CENTER, Align.CENTER, Align.MIN))
    # Finger notch opposite the cable so the puck can be pushed out.
    notch = Pos(-outer_d / 2, 0, p.back) * Box(p.wall * 3, 14, height, align=(Align.CENTER, Align.CENTER, Align.MIN))
    return body - pocket - slot - notch


def fit_rings(p: CupParams, clearances=(0.0, 0.1, 0.2, 0.3, 0.4)):
    """Thin rings, one per clearance, laid out in a row. Print, try the puck, pick the snug one.
    Each ring has 1..n small tabs on the outside so you can tell them apart."""
    parts = []
    for i, c in enumerate(clearances):
        d = p.puck_d + c
        ring = Cylinder(d / 2 + 1.6, 3, align=(Align.CENTER, Align.CENTER, Align.MIN)) - \
            Cylinder(d / 2, 3, align=(Align.CENTER, Align.CENTER, Align.MIN))
        for k in range(i + 1):
            ring += Pos(d / 2 + 2.4, -6 + 4 * k, 0) * Box(2.5, 2, 3, align=(Align.CENTER, Align.CENTER, Align.MIN))
        pitch = p.puck_d + 10  # 3 per row -> ~192 x 124 mm: fits A1/P1/X1, NOT an A1 mini
        parts.append(Pos((i % 3) * pitch, (i // 3) * pitch, 0) * ring)
    out = parts[0]
    for r in parts[1:]:
        out += r
    return out


def main():
    ap = argparse.ArgumentParser()
    for f, v in CupParams().__dict__.items():
        ap.add_argument("--" + f.replace("_", "-"), type=float, default=v)
    a = ap.parse_args()
    p = CupParams(**{k: getattr(a, k) for k in CupParams().__dict__})
    OUT.mkdir(exist_ok=True)
    cup, rings = magsafe_cup(p), fit_rings(p)
    export_stl(cup, str(OUT / "magsafe_cup_preview.stl"))
    export_stl(rings, str(OUT / "magsafe_fit_test_rings.stl"))
    bb = cup.bounding_box().size
    print(f"cup {bb.X:.1f} x {bb.Y:.1f} x {bb.Z:.1f} mm, vol {cup.volume / 1000:.1f} cm3 -> {OUT}")
    print(f"rings: clearances 0.0/0.1/0.2/0.3/0.4 mm (1..5 tabs), vol {rings.volume / 1000:.1f} cm3")


if __name__ == "__main__":
    main()
