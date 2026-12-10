# SPDX-License-Identifier: GPL-3.0-or-later
"""Woven wire cloth: two families of round wires going over and under each
other, built as closed quad-only tubes that follow the surface.

Warp wires run up the flat sheet (along V) and sit `spacing_u` apart; weft
wires run across it (along U) and sit `spacing_v` apart. Each wire's height
above the surface changes between crossings following the pattern's profile,
and the wire is clipped where it leaves the sheet, with a flat cap.
"""

import math

import bpy
from mathutils import Vector

from .core import DEFAULT_FACE_LIMIT, TooDense, WireError, fix_uv_mirroring, inside_tolerance

# order: which wire is on top at a crossing. profile: shape between crossings.
# dutch: warp wires stay straight and the weft wraps around them.
SPECS = {
    "PLAIN_WEAVE": dict(order="PLAIN", profile="WAVE"),
    "TWILL_WEAVE": dict(order="TWILL", profile="WAVE"),
    "LOCK_CRIMP": dict(order="PLAIN", profile="CRIMP"),
    "INTER_CRIMP": dict(order="PLAIN", profile="INTER"),
    "PLAIN_DUTCH": dict(order="PLAIN", profile="WAVE", dutch=True),
    "TWILL_DUTCH": dict(order="TWILL", profile="WAVE", dutch=True),
    "STRANDED": dict(order="PLAIN", profile="WAVE", stranded=True),
    # Welded mesh: straight wires in two layers, the cross wires lying on top
    # and sunk a little into the line wires where they are welded.
    "WELDED": dict(order="WELDED", profile="WAVE", welded=True),
}

WELD_SINK = 0.15  # how far the two layers sink into each other, in diameters


def warp_over(order, i, j):
    """True when warp wire i passes over weft wire j."""
    if order == "TWILL":
        return ((i + j) % 4) < 2
    if order == "WELDED":
        return False
    return (i + j) % 2 == 0


class _Profile:
    """Height of a wire between two crossings, as a function of t in [0, 1]."""

    def __init__(self, kind, amp, plateau=0.0, ramp=0.5):
        self.kind = kind
        self.amp = amp
        self.p = plateau
        self.r = ramp

    def height(self, t, h0, h1):
        if self.kind == "CRIMP":
            p, r = self.p, self.r
            if t <= p:
                return h0
            if t >= 1.0 - p:
                return h1
            if t < p + r:
                return h0 * (1.0 + math.cos(math.pi * (t - p) / r)) * 0.5
            if t > 1.0 - p - r:
                return h1 * (1.0 - math.cos(math.pi * (t - (1.0 - p - r)) / r)) * 0.5
            return 0.0
        h = h0 + (h1 - h0) * (1.0 - math.cos(math.pi * t)) * 0.5
        if self.kind == "INTER" and h0 != h1:
            h += 0.3 * self.amp * math.sin(2.0 * math.pi * t)
        return h

    def samples(self, n, h0, h1):
        """Parameters t in [0, 1) at which to place rings, for detail n."""
        if self.kind == "CRIMP" and self.amp > 0.0:
            p, r = self.p, self.r
            ts = [0.0]
            if p > 0.0:
                ts.append(p)
            ts += [p + r * k / (n + 1) for k in range(1, n + 2)]
            mid0, mid1 = p + r, 1.0 - p - r
            ts += [mid0 + (mid1 - mid0) * k / n for k in range(1, n)]
            ts += [mid1 + r * k / (n + 1) for k in range(n + 1)]
            if p > 0.0:
                ts.append(1.0 - p)
            return sorted(set(t for t in ts if t < 1.0))
        if h0 == h1 or self.amp == 0.0:
            m = n
        elif self.kind == "INTER":
            m = 3 * n + 3
        else:
            m = 2 * n + 2
        return [k / m for k in range(m)]

    def max_samples(self, n):
        if self.amp == 0.0:
            return n
        if self.kind == "CRIMP":
            return 3 * n + 5
        if self.kind == "INTER":
            return 3 * n + 3
        return 2 * n + 2


def build_weave(sheet, pattern, spacing_u, spacing_v, d_warp, d_weft, strands,
                sides, detail, relief=False, gap=0.0, offset=(0.0, 0.0),
                name="Wire Mesh", max_faces=DEFAULT_FACE_LIMIT, period=None):
    """Return a new quad-only mesh of woven wire covering the sheet.

    With `period` (a PeriodicSheet wrapped around a ring), the weave repeats
    every `period` along U: each warp wire is made once, and weft wires go
    once around, closing on themselves where the whole loop is on the sheet.
    """
    spec = SPECS[pattern]
    d_weft = d_weft if d_weft > 0.0 else d_warp
    count = max(1, int(strands)) if spec.get("stranded") else 1
    sides = max(4, int(sides))
    sides += sides % 2  # even, so the end caps are quads
    if spacing_u < d_warp * count * 0.999 or spacing_v < d_weft * count * 0.999:
        what = "strand" if count > 1 else "wire"
        raise WireError(f"The wire spacing is smaller than the {what} width. "
                        f"Use a larger spacing or thinner wires.")
    if spec.get("welded"):
        sink = WELD_SINK * min(d_warp, d_weft)
        a_warp = a_weft = ((d_warp + d_weft) * 0.5 - sink) * 0.5
    elif spec.get("dutch"):
        a_warp, a_weft = 0.0, (d_warp + d_weft) * 0.5
    else:
        a_warp, a_weft = d_weft * 0.5, d_warp * 0.5
    if relief:
        base = gap + max(a_warp + d_warp * 0.5, a_weft + d_weft * 0.5)
    else:
        base = gap

    def make_profile(amp, d_self, d_other, pitch):
        if spec["profile"] != "CRIMP":
            return _Profile(spec["profile"], amp)
        plateau = min(0.5 * d_other / pitch, 0.2)
        ramp = min(max(0.12, 1.2 * d_self / pitch), 0.45 - plateau)
        return _Profile("CRIMP", amp, plateau, max(ramp, 0.05))

    prof_warp = make_profile(a_warp, d_warp, d_weft, spacing_v)
    prof_weft = make_profile(a_weft, d_weft, d_warp, spacing_u)

    u0, v0, u1, v1 = sheet.bounds
    sheet_area = sum(abs((t[1] - t[0]).cross(t[2] - t[0]).z) * 0.5 for t in sheet.tris_uv)
    n_max = detail.max_segments
    estimate = int(sheet_area * count * sides * (
        prof_warp.max_samples(n_max) + prof_weft.max_samples(n_max)) / (spacing_u * spacing_v))
    if estimate > max_faces:
        raise TooDense(estimate, max_faces)

    ou, ov = offset
    order = spec["order"]
    mesh = _TubeMesh(sides)
    tol_w = inside_tolerance(sheet, min(d_warp, d_weft))

    # Warp wires: fixed u, running along v; crossings at weft positions.
    i0 = math.floor((u0 - ou) / spacing_u) - 1
    i1 = math.ceil((u1 - ou) / spacing_u) + 1
    j0 = math.floor((v0 - ov) / spacing_v) - 1
    j1 = math.ceil((v1 - ov) / spacing_v) + 1

    def strand_offsets(d):
        return [(k - (count - 1) * 0.5) * d for k in range(count)]

    turns = 0
    if period:
        turns = round(period / spacing_u)
        if abs(turns * spacing_u - period) > 1e-6 * period or turns % {"TWILL": 4, "WELDED": 1}.get(order, 2):
            raise WireError("Internal error: the ring length is not a whole number of repeats")
        # One period of warp wires; the weft runs once around.
        i0 = math.ceil((0.0 - ou) / spacing_u - 1e-9)
        i1 = i0 + turns - 1
    for i in range(i0, i1 + 1):
        c = ou + i * spacing_u
        heights = {j: (a_warp if warp_over(order, i, j) else -a_warp) for j in range(j0, j1 + 1)}
        _wire(sheet, mesh, detail, prof_warp, heights, j0, j1, ov, spacing_v,
              c, strand_offsets(d_warp), d_warp * 0.5, base, tol_w,
              flat=lambda x, cc: (cc, x))
    for j in range(j0, j1 + 1):
        c = ov + j * spacing_v
        if period:
            k0, k1 = i0, i0 + turns
            hi = i0 + 2 * turns
        else:
            k0, k1 = i0, i1
            hi = i1
        heights = {i: (-a_weft if warp_over(order, i, j) else a_weft) for i in range(k0, hi + 1)}
        _wire(sheet, mesh, detail, prof_weft, heights, k0, k1, ou, spacing_u,
              c, strand_offsets(d_weft), d_weft * 0.5, base, tol_w,
              flat=lambda x, cc: (x, cc), period=period)
    if not mesh.faces:
        raise WireError("No wire fits on the surface. Use a smaller spacing.")
    return mesh.to_mesh(name)


def _wire(sheet, mesh, detail, prof, heights, k0, k1, x0, pitch, c, strand_offs,
          radius, base, tol, flat, period=None):
    """Add one wire (or one strand bundle) running along x at cross position c.

    With `period`, x0 + k0 * pitch .. x0 + k1 * pitch is once around a ring
    and `heights` covers two turns (k0 .. k0 + 2 * (k1 - k0))."""
    reach = pitch + radius * 2.0

    # Sample the centre line once; all strands of a bundle share it.
    xs = []
    for k in range(k0, k1):
        xa = x0 + k * pitch
        pa, pb = flat(xa, c), flat(xa + pitch, c)
        mid = flat(xa + pitch * 0.5, c)
        if not sheet.inside(*mid, reach):
            xs.append(xa)
            continue
        n = max(1, int(detail(pa, pb)))
        for t in prof.samples(n, heights[k], heights[k + 1]):
            xs.append(xa + t * pitch)
    xs.append(x0 + k1 * pitch)

    k_last = k1 - 1 if not period else k0 + 2 * (k1 - k0) - 1

    def height(x):
        k = min(max(math.floor((x - x0) / pitch), k0), k_last)
        xa = x0 + k * pitch
        t = min(max((x - xa) / pitch, 0.0), 1.0)
        return prof.height(t, heights[k], heights[k + 1])

    for off in strand_offs:
        cc = c + off

        def is_in(x):
            return sheet.inside(*flat(x, cc), tol)

        def border(xa, xb):
            # xa inside, xb outside.
            for _ in range(24):
                xm = (xa + xb) * 0.5
                if is_in(xm):
                    xa = xm
                else:
                    xb = xm
            return xa

        seq = xs
        if period:
            loop = xs[:-1]
            flags = [is_in(x) for x in loop]
            if all(flags):
                # All the way around on the sheet: one closed ring of wire.
                centre, normals = [], []
                for x in loop:
                    p, n = sheet.to_surface(*flat(x, cc))
                    centre.append(p + n * (base + height(x)))
                    normals.append(n)
                mesh.add_tube(centre, normals, radius, closed=True)
                continue
            # Start where the wire is off the sheet, so no run is cut in two.
            o = flags.index(False)
            seq = loop[o:] + [x + period for x in loop[:o + 1]]

        runs, run = [], None
        prev = None
        for x in seq:
            inside = is_in(x)
            if inside and run is None:
                run = []
                if prev is not None:
                    xb = border(x, prev)
                    run.append((xb, height(xb)))
            elif not inside and run is not None:
                xb = border(prev, x)
                run.append((xb, height(xb)))
                runs.append(run)
                run = None
            if inside:
                run.append((x, height(x)))
            prev = x
        if run is not None:
            runs.append(run)

        for run in runs:
            pts = _clean_run(run, radius * 0.25)
            if len(pts) < 2 or pts[-1][0] - pts[0][0] < radius:
                continue
            centre, normals = [], []
            for x, h in pts:
                p, n = sheet.to_surface(*flat(x, cc))
                centre.append(p + n * (base + h))
                normals.append(n)
            mesh.add_tube(centre, normals, radius)


def _clean_run(run, min_step):
    """Drop samples that crowd the run's ends (from the border clipping)."""
    if len(run) <= 2:
        return run
    out = [run[0]]
    for p in run[1:-1]:
        if p[0] - out[-1][0] >= min_step:
            out.append(p)
    if run[-1][0] - out[-1][0] < min_step and len(out) > 1:
        out.pop()
    out.append(run[-1])
    return out


class _TubeMesh:
    """Collects closed round tubes as quads, with per-corner UVs."""

    def __init__(self, sides):
        self.sides = sides
        self.verts = []
        self.faces = []
        self.uvs = []

    def add_tube(self, centre, normals, radius, closed=False):
        k = self.sides
        n = len(centre)
        base = len(self.verts)
        rings_cos = [math.cos(2.0 * math.pi * q / k) for q in range(k)]
        rings_sin = [math.sin(2.0 * math.pi * q / k) for q in range(k)]
        arc = [0.0]
        for a in range(1, n):
            arc.append(arc[-1] + (centre[a] - centre[a - 1]).length)
        for a in range(n):
            if closed:
                t = centre[(a + 1) % n] - centre[a - 1]
            else:
                t = centre[min(a + 1, n - 1)] - centre[max(a - 1, 0)]
            if t.length_squared < 1e-30:
                t = Vector((1.0, 0.0, 0.0))
            t.normalize()
            side = t.cross(normals[a])
            if side.length_squared < 1e-20:
                side = t.orthogonal()
            side.normalize()
            up = side.cross(t)
            up.normalize()
            p = centre[a]
            for q in range(k):
                self.verts.append(p + (up * rings_cos[q] + side * rings_sin[q]) * radius)

        circ = 2.0 * math.pi * radius
        v0 = 0.0
        if closed:
            arc.append(arc[-1] + (centre[0] - centre[-1]).length)
        for a in range(n if closed else n - 1):
            ra, rb = base + a * k, base + ((a + 1) % n) * k
            for q in range(k):
                q1 = (q + 1) % k
                self.faces.append((ra + q, ra + q1, rb + q1, rb + q))
                va, vb = v0 + circ * q / k, v0 + circ * (q + 1) / k
                self.uvs.append(((arc[a], va), (arc[a], vb), (arc[a + 1], vb), (arc[a + 1], va)))

        if closed:
            return

        # Flat end caps as a fan of quads (k is even).
        def cap_uv(q, u_shift):
            return (u_shift + radius * (1.0 + rings_cos[q]), v0 + circ + radius * (1.0 + rings_sin[q]))

        last = base + (n - 1) * k
        for q in range(1, k - 2, 2):
            self.faces.append((base, base + q + 2, base + q + 1, base + q))
            self.uvs.append(tuple(cap_uv(x, -2.5 * radius) for x in (0, q + 2, q + 1, q)))
            self.faces.append((last, last + q, last + q + 1, last + q + 2))
            self.uvs.append(tuple(cap_uv(x, arc[-1] + 0.5 * radius) for x in (0, q, q + 1, q + 2)))

    def to_mesh(self, name):
        me = bpy.data.meshes.new(name)
        me.from_pydata([tuple(v) for v in self.verts], [], self.faces)
        uv = me.uv_layers.new(name="UVMap")
        uv.data.foreach_set("uv", [c for f in self.uvs for p in f for c in p])
        fix_uv_mirroring(me)
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
        # Round wires stay smooth; only the caps get a hard edge.
        me.set_sharp_from_angle(angle=math.radians(80.0))
        me.validate(clean_customdata=False)
        me.update()
        return me
