# SPDX-License-Identifier: GPL-3.0-or-later
"""A live swatch of the current pattern, drawn flat at true scale.

The swatch is painted in Python from the pattern settings alone (no mesh is
built), so it updates the moment a setting changes. Every swatch shows the
same 40 x 40 mm patch as the preset thumbnails, so sizes compare directly.
"""

import math

import bpy
import bpy.utils.previews

from . import core

FIELD_MM = 40.0
SIZE = 80          # pixels; Blender scales the icon up in the panel
ICON = 32

_pcoll = None
_key = None
_min_half = 0.0  # half a pixel in mm, so thin ribs never vanish from the swatch

METAL = (0.78, 0.79, 0.81)
SWATCH_FIELDS = ("pattern", "cell_width", "cell_height", "rib_width", "pattern_scale",
                 "weft_diameter", "strand_count", "pattern_rotation", "offset_x",
                 "offset_y", "rib_tilt", "corner_round", "strand_angle")


def _shade(b, alpha=1.0):
    return (METAL[0] * b, METAL[1] * b, METAL[2] * b, alpha)


def _round(r):
    """Brightness across a round wire, r in [-1, 1] from one side to the other."""
    return 0.35 + 0.65 * math.sqrt(max(0.0, 1.0 - r * r)) * (0.8 + 0.2 * (1.0 - r) / 2.0)


def _seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    ln = dx * dx + dy * dy
    f = 0.0 if ln <= 0.0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / ln))
    return math.hypot(px - ax - dx * f, py - ay - dy * f)


def _hex_pixel(s, x, y, k):
    w, h = s.cell_width * k, s.cell_height * k
    rib = max(s.rib_width * k, 2.0 * _min_half)
    half_b = core.hex_bond(w, h, s.strand_angle) / 2
    ax, ay, bx, by = w / 2, h / 2, w / 2, -h / 2
    det = ax * by - ay * bx
    s0 = math.floor((x * by - y * bx) / det)
    t0 = math.floor((ax * y - ay * x) / det)
    # Half the bar's thickness: the node's top corner above its centre.
    area = abs(det)
    la = math.hypot(ax, ay)
    hs = ht = rib * la / area / 2
    bar = (hs + ht) * h / 2
    tilt = min(1.0, s.rib_tilt / math.radians(30.0))
    best = None
    for kk in (s0 - 1, s0, s0 + 1):
        for mm in (t0 - 1, t0, t0 + 1):
            cx, cy = ax * kk + bx * mm, ay * kk + by * mm
            if abs(y - cy) <= bar and abs(x - cx) <= half_b:
                return _shade(0.85)
            for ox, oy, along_a in ((ax, ay, True), (bx, by, False)):
                d = _seg_dist(x, y, cx + half_b, cy, cx + ox - half_b, cy + oy)
                if d <= rib / 2 and (best is None or d < best[0]):
                    best = (d, along_a)
    if best is None:
        return None
    along_a = best[1]
    if tilt:
        return _shade(0.82 + (0.15 if along_a else -0.2) * tilt)
    return _shade(0.88 if along_a else 0.76)


def _sheet_pixel(s, x, y, k):
    if s.pattern == "HEXAGON":
        return _hex_pixel(s, x, y, k)
    w, h = s.cell_width * k, s.cell_height * k
    rib = max(s.rib_width * k, 2.0 * _min_half)
    if s.pattern == "SQUARE":
        ax, ay, bx, by = w, 0.0, 0.0, h
    else:
        ax, ay, bx, by = w / 2, h / 2, w / 2, -h / 2
    det = ax * by - ay * bx
    area = abs(det)
    la, lb = math.hypot(ax, ay), math.hypot(bx, by)
    s_ = (x * by - y * bx) / det
    t_ = (ax * y - ay * x) / det
    hs, ht = rib * lb / area / 2, rib * la / area / 2
    ls, lt = s_ - round(s_), t_ - round(t_)
    on_a = abs(lt) <= ht   # on a rib running along a (constant t)
    on_b = abs(ls) <= hs
    tilt = min(1.0, s.rib_tilt / math.radians(30.0)) if s.pattern == "DIAMOND" else 0.0

    def colour(along_a):
        if tilt:
            return _shade(0.82 + (0.15 if along_a else -0.2) * tilt)
        return _shade(0.88 if along_a else 0.76)

    if on_a or on_b:
        return colour(on_a and not on_b if on_a != on_b else abs(lt) / ht < abs(ls) / hs)
    rounding = min(max(getattr(s, "corner_round", 0.0) / 100.0, 0.0), 0.95)
    if rounding <= 0.0:
        return None
    lf = rounding * 0.5 * min((1.0 - 2 * hs) * la, (1.0 - 2 * ht) * lb)
    # The hole corner at the nearest node, in the quadrant of this point.
    sx, sy = math.copysign(1.0, ls), math.copysign(1.0, lt)
    cs, ct = round(s_) + sx * hs, round(t_) + sy * ht
    cx, cy = ax * cs + bx * ct, ay * cs + by * ct
    d1 = (sx * ax / la, sx * ay / la)
    d2 = (sy * bx / lb, sy * by / lb)
    px, py = x - cx, y - cy
    p1, p2 = px * d1[0] + py * d1[1], px * d2[0] + py * d2[1]
    if p1 > lf or p2 > lf:
        return None
    bis = (d1[0] + d2[0], d1[1] + d2[1])
    bl = math.hypot(*bis)
    if bl < 1e-9:
        return None
    cos_half = max(1e-6, min(1.0, bl / 2.0))
    half = math.acos(cos_half)
    dist = lf / cos_half
    ox, oy = bis[0] / bl * dist, bis[1] / bl * dist
    radius = lf * math.tan(half)
    if math.hypot(px - ox, py - oy) > radius:
        return colour(p1 < p2)
    return None


def _woven_pixel(s, x, y, k):
    from . import weave
    spec = weave.SPECS[s.pattern]
    order = spec["order"]
    su, sv = s.cell_width * k, s.cell_height * k
    dw = s.rib_width * k
    df = (s.weft_diameter if s.weft_diameter > 0.0 else s.rib_width) * k
    count = max(1, int(s.strand_count)) if spec.get("stranded") else 1

    def hit(c, spacing, d):
        i = round(c / spacing)
        off = c - i * spacing
        width = max(d * count, 2.0 * _min_half)
        if abs(off) > width * 0.5:
            return i, None
        if count > 1:
            local = (off + width * 0.5) / d
            r = (local - math.floor(local)) * 2.0 - 1.0
        else:
            r = max(-1.0, min(1.0, off / (width * 0.5)))
        return i, r

    i, r_warp = hit(x, su, dw)     # warp wires run along y, sit at x = i * su
    j, r_weft = hit(y, sv, df)     # weft wires run along x, sit at y = j * sv
    if r_warp is None and r_weft is None:
        return None

    def height_warp():
        t = y / sv - math.floor(y / sv)
        j0 = math.floor(y / sv)
        h0 = 1.0 if weave.warp_over(order, i, j0) else -1.0
        h1 = 1.0 if weave.warp_over(order, i, j0 + 1) else -1.0
        return h0 + (h1 - h0) * (1.0 - math.cos(math.pi * t)) * 0.5

    def height_weft():
        t = x / su - math.floor(x / su)
        i0 = math.floor(x / su)
        h0 = -1.0 if weave.warp_over(order, i0, j) else 1.0
        h1 = -1.0 if weave.warp_over(order, i0 + 1, j) else 1.0
        return h0 + (h1 - h0) * (1.0 - math.cos(math.pi * t)) * 0.5

    if spec.get("welded"):
        hw, hf = -1.0, 1.0
    elif spec.get("dutch"):
        hw, hf = 0.0, height_weft()
    else:
        hw = height_warp() if r_warp is not None else -2.0
        hf = height_weft() if r_weft is not None else -2.0
    if r_weft is not None and (r_warp is None or hf >= hw):
        return _shade(_round(r_weft) * (0.85 + 0.15 * max(-1.0, hf)))
    return _shade(_round(r_warp) * (0.85 + 0.15 * max(-1.0, hw)))


def pixels(s, size=SIZE, aa=True):
    """RGBA floats, bottom row first, for a size x size swatch of `s`."""
    k = s.pattern_scale / 100.0
    rot = s.pattern_rotation
    cr, sr = math.cos(-rot), math.sin(-rot)
    woven = core.is_woven(s.pattern)
    px = _woven_pixel if woven else _sheet_pixel
    global _min_half
    mm = FIELD_MM / size
    _min_half = mm * 0.5
    subs = ((0.25, 0.25), (0.75, 0.25), (0.25, 0.75), (0.75, 0.75)) if aa else ((0.5, 0.5),)
    out = []
    for row in range(size):
        for col in range(size):
            r = g = b = a = 0.0
            for fx, fy in subs:
                x0 = (col + fx) * mm - FIELD_MM / 2
                y0 = (row + fy) * mm - FIELD_MM / 2
                x = x0 * cr - y0 * sr - s.offset_x
                y = x0 * sr + y0 * cr - s.offset_y
                try:
                    c = px(s, x, y, k)
                except (ZeroDivisionError, ValueError):
                    c = None
                if c:
                    r += c[0]
                    g += c[1]
                    b += c[2]
                    a += 1.0
            n = len(subs)
            # Straight (not premultiplied) colour, so edges don't darken.
            out.extend((r / a, g / a, b / a, a / n) if a else (0.0, 0.0, 0.0, 0.0))
    return out


def _settings_key(s):
    return repr(tuple(getattr(s, f) for f in SWATCH_FIELDS))


def icon_id(s):
    """The icon id of the swatch for settings `s`, repainted when they change."""
    global _key
    if _pcoll is None:
        return 0
    key = _settings_key(s)
    prev = _pcoll.get("swatch") or _pcoll.new("swatch")
    if key != _key:
        prev.image_size = (SIZE, SIZE)
        prev.image_pixels_float = pixels(s, SIZE)
        prev.icon_size = (ICON, ICON)
        prev.icon_pixels_float = pixels(s, ICON)
        _key = key
    return prev.icon_id


def register():
    global _pcoll, _key
    _pcoll = bpy.utils.previews.new()
    _key = None


def unregister():
    global _pcoll
    if _pcoll is not None:
        bpy.utils.previews.remove(_pcoll)
        _pcoll = None
