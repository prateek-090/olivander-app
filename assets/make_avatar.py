"""Draws the Olivander logo (bot profile photo + README image).

Run:  .venv/bin/python assets/make_avatar.py      → assets/olivander.jpg (640×640) and assets/olivander.png
Drawn at 4× size and scaled down for smooth edges.
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

OUT = Path(__file__).resolve().parent
S = 4                     # supersampling factor
W = 640 * S


def lerp(a, b, t):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def radial_background() -> Image.Image:
    """Violet radial gradient, brightest towards the upper left."""
    small = Image.new("RGB", (160, 160))
    px = small.load()
    stops = [(0.0, (124, 92, 255)), (0.5, (66, 34, 180)), (1.0, (18, 9, 56))]
    cx, cy, r = 160 * 0.36, 160 * 0.30, 160 * 0.95
    for y in range(160):
        for x in range(160):
            t = min(1.0, math.hypot(x - cx, y - cy) / r)
            for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
                if t <= t1:
                    px[x, y] = lerp(c0, c1, (t - t0) / (t1 - t0))
                    break
    return small.resize((W, W), Image.BICUBIC)


def bezier(p0, p1, p2, p3, n=40):
    pts = []
    for i in range(n + 1):
        t = i / n
        mt = 1 - t
        pts.append((mt**3 * p0[0] + 3 * mt**2 * t * p1[0] + 3 * mt * t**2 * p2[0] + t**3 * p3[0],
                    mt**3 * p0[1] + 3 * mt**2 * t * p1[1] + 3 * mt * t**2 * p2[1] + t**3 * p3[1]))
    return pts


def sc(points, dx=0, dy=0):
    return [((x + dx) * S, (y + dy) * S) for x, y in points]


def star(cx, cy, r_out, r_in, n=5, rot=-90):
    pts = []
    for i in range(n * 2):
        r = r_out if i % 2 == 0 else r_in
        a = math.radians(rot + i * 180 / n)
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def glow(img: Image.Image, cx, cy, radius, color, strength=1.0) -> Image.Image:
    layer = Image.new("RGB", img.size, (0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.ellipse([(cx - radius) * S, (cy - radius) * S, (cx + radius) * S, (cy + radius) * S],
              fill=tuple(round(c * strength) for c in color))
    layer = layer.filter(ImageFilter.GaussianBlur(radius * S * 0.45))
    return ImageChops.add(img, layer)


def main() -> None:
    img = radial_background()
    d = ImageDraw.Draw(img)

    # Background specks
    for x, y, r in [(140, 170, 3), (500, 120, 2.5), (530, 330, 2), (110, 340, 2), (210, 105, 2), (575, 215, 3)]:
        d.ellipse([(x - r) * S, (y - r) * S, (x + r) * S, (y + r) * S], fill=(225, 220, 255))

    # Open book
    ox, oy = 320, 462
    left = bezier((0, -8), (-60, -38), (-140, -40), (-205, -16)) + bezier((-205, 64), (-140, 42), (-60, 44), (0, 74))
    right = [(-x, y) for x, y in left]
    shadow = Image.new("L", img.size, 0)
    ImageDraw.Draw(shadow).polygon(sc(left, ox + 6, oy + 14), fill=120)
    ImageDraw.Draw(shadow).polygon(sc(right, ox + 6, oy + 14), fill=120)
    img.paste((14, 6, 40), mask=shadow.filter(ImageFilter.GaussianBlur(10 * S)))
    d = ImageDraw.Draw(img)
    d.polygon(sc(left, ox, oy), fill=(246, 243, 255))
    d.polygon(sc(right, ox, oy), fill=(234, 228, 255))
    d.line(sc([(0, -8), (0, 74)], ox, oy), fill=(150, 132, 232), width=4 * S)
    for side in (1, -1):
        for off in (8, 32):
            line = bezier((side * 30, off + 2), (side * 75, off - 14), (side * 125, off - 14), (side * 172, off))
            d.line(sc(line, ox, oy), fill=(180, 166, 240), width=5 * S, joint="curve")

    # Wand: from lower-left (handle) up to the star
    x0, y0, x1, y1 = 205, 400, 418, 214
    ang = math.atan2(y1 - y0, x1 - x0)
    nx, ny = -math.sin(ang) * 13, math.cos(ang) * 13

    def segment(t0, t1, color, widen=1.0):
        ax, ay = x0 + (x1 - x0) * t0, y0 + (y1 - y0) * t0
        bx, by = x0 + (x1 - x0) * t1, y0 + (y1 - y0) * t1
        d.polygon(sc([(ax + nx * widen, ay + ny * widen), (bx + nx, by + ny),
                      (bx - nx, by - ny), (ax - nx * widen, ay - ny * widen)]), fill=color)

    segment(0.0, 1.0, (92, 60, 38))
    segment(0.0, 0.30, (40, 24, 15), widen=1.15)          # handle
    segment(0.29, 0.33, (214, 172, 78), widen=1.2)        # gold band
    d.ellipse([(x0 - 15) * S, (y0 - 15) * S, (x0 + 15) * S, (y0 + 15) * S], fill=(40, 24, 15))
    # highlight along the shaft
    hx, hy = nx * 0.45, ny * 0.45
    d.line(sc([(x0 + (x1 - x0) * 0.34 - hx, y0 + (y1 - y0) * 0.34 - hy),
               (x0 + (x1 - x0) * 0.95 - hx, y0 + (y1 - y0) * 0.95 - hy)]), fill=(140, 98, 66), width=3 * S)

    # Glow and star at the tip
    img = glow(img, 436, 190, 120, (255, 190, 70), 0.9)
    img = glow(img, 436, 190, 55, (255, 236, 170), 0.8)
    d = ImageDraw.Draw(img)
    d.polygon(sc(star(436, 190, 66, 28)), fill=(255, 205, 64), outline=(255, 247, 214), width=4 * S)
    d.polygon(sc(star(436, 186, 38, 16)), fill=(255, 232, 150))

    # Sparkles (four-point)
    for cx, cy, r in [(250, 180, 30), (548, 289, 19), (330, 105, 15), (185, 255, 11)]:
        d.polygon(sc(star(cx, cy, r, r * 0.27, n=4)), fill=(255, 231, 160))

    final = img.resize((640, 640), Image.LANCZOS)
    final.save(OUT / "olivander.jpg", "JPEG", quality=93)
    final.save(OUT / "olivander.png")
    print(f"saved {OUT / 'olivander.jpg'}")


if __name__ == "__main__":
    main()
