"""Generate the face app icons (no dependencies: zlib + struct only).

    python3 face/tools/make_icons.py

Writes face/icon.svg, face/apple-touch-icon.png (180), face/icon-192.png, face/icon-512.png.
The icon is the neutral face: two warm ivory capsule eyes on black. iOS needs PNG for
apple-touch-icon (it ignores SVG there) and rounds the corners itself, so the PNG is a full square.
"""
import struct
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent
INK = (241, 230, 208)
BG = (0, 0, 0)

# geometry in a 100x100 box: eye capsules + a small smile
EYES = [(-18.5, -4.0), (18.5, -4.0)]      # centres relative to (50, 50)
EYE_W, EYE_H, EYE_R = 21.0, 29.0, 9.6


def inside_eye(x, y):
    for cx, cy in EYES:
        dx = abs(x - (50 + cx)) - (EYE_W / 2 - EYE_R)
        dy = abs(y - (50 + cy)) - (EYE_H / 2 - EYE_R)
        ox, oy = max(dx, 0), max(dy, 0)
        if (ox * ox + oy * oy) ** 0.5 + min(max(dx, dy), 0) <= EYE_R:
            return True
    return False


def inside_mouth(x, y):
    # a short smile arc: y = 75 + 0.022 * (x - 50)^2 flipped, thickness ~3.2
    if abs(x - 50) > 7.5:
        return False
    yc = 73.0 + 2.6 * (1 - ((x - 50) / 7.5) ** 2)
    return abs(y - yc) <= 1.6


def render(size, ss=4):
    rows = []
    for py in range(size):
        row = bytearray([0])                  # filter: none
        for px in range(size):
            hits = 0
            for sy in range(ss):
                for sx in range(ss):
                    x = (px + (sx + 0.5) / ss) * 100 / size
                    y = (py + (sy + 0.5) / ss) * 100 / size
                    if inside_eye(x, y) or inside_mouth(x, y):
                        hits += 1
            a = hits / (ss * ss)
            row += bytes(round(BG[i] + (INK[i] - BG[i]) * a) for i in range(3))
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")


SVG = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">
  <rect width="100" height="100" rx="22" fill="#000"/>
  <g fill="rgb{INK}">
    <rect x="{50 + EYES[0][0] - EYE_W / 2}" y="{50 + EYES[0][1] - EYE_H / 2}" width="{EYE_W}" height="{EYE_H}" rx="{EYE_R}"/>
    <rect x="{50 + EYES[1][0] - EYE_W / 2}" y="{50 + EYES[1][1] - EYE_H / 2}" width="{EYE_W}" height="{EYE_H}" rx="{EYE_R}"/>
  </g>
  <path d="M42.5 73 Q50 78.2 57.5 73" fill="none" stroke="rgb{INK}" stroke-width="3.2" stroke-linecap="round"/>
</svg>
"""

if __name__ == "__main__":
    (OUT / "icon.svg").write_text(SVG)
    for name, size in [("apple-touch-icon.png", 180), ("icon-192.png", 192), ("icon-512.png", 512)]:
        (OUT / name).write_bytes(render(size, ss=4 if size < 400 else 3))
        print("wrote", OUT / name)
