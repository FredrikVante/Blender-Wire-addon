# SPDX-License-Identifier: GPL-3.0-or-later
"""Basket wrap: ring-shaped regions (the walls of a bin or basket that is
open at the top and bottom) are mapped *around* instead of being flattened
into one sheet.

A flat sheet needs a cut to lie flat, and the pattern never lines up across
that cut. Here every point gets a coordinate around the ring (its position
along the rim, scaled so a whole number of pattern repeats fits) and a
coordinate down the wall (its distance over the surface from the rim). The
resulting sheet is periodic: going once around lands on the same pattern,
so the wires close up with no seam.
"""

import heapq
import math

import bmesh
from mathutils import Vector
from mathutils.kdtree import KDTree

from .core import WEIGHT_LAYER, FlatSheet


class PeriodicSheet(FlatSheet):
    """A FlatSheet whose U coordinate repeats every `period`."""

    def __init__(self, tris_uv, tris_pos, tris_nrm, boundary, tris_w, period):
        super().__init__(tris_uv, tris_pos, tris_nrm, boundary, tris_w)
        self.period = period
        u0, v0, u1, v1 = self.bounds
        # Lattices and weaves are built over exactly one period.
        self.bounds = (0.0, v0, period, v1)

    def _candidates(self, u):
        r = u - math.floor(u / self.period) * self.period
        return (r, r + self.period, r - self.period)

    def inside(self, u, v, tolerance):
        return any(FlatSheet.inside(self, c, v, tolerance) for c in self._candidates(u))

    def _best(self, u, v):
        best = None
        for c in self._candidates(u):
            hit = self.bvh.find_nearest(Vector((c, v, 0.0)))
            if hit[0] is not None and (best is None or hit[3] < best[1][3]):
                best = (c, hit)
        return best

    def nearest(self, u, v):
        c, hit = self._best(u, v)
        return (hit[0].x + (u - c), hit[0].y), hit[3]

    def to_surface(self, u, v):
        c, _ = self._best(u, v)
        return FlatSheet.to_surface(self, c, v)

    def weight(self, u, v):
        c, _ = self._best(u, v)
        return FlatSheet.weight(self, c, v)


def _vert_loops(bm):
    """Open boundary loops of `bm` as lists of BMVerts, longest first."""
    bm.verts.index_update()
    order = sorted((e for e in bm.edges if e.is_boundary),
                   key=lambda e: (min(e.verts[0].index, e.verts[1].index),
                                  max(e.verts[0].index, e.verts[1].index)))
    edges = set(order)
    loops = []
    for e in order:
        if e not in edges:
            continue
        edges.discard(e)
        start, v = sorted(e.verts, key=lambda x: x.index)
        chain = [start, v]
        closed = False
        while True:
            nxt = min((e2 for e2 in v.link_edges if e2 in edges),
                      key=lambda e2: e2.other_vert(v).index, default=None)
            if nxt is None:
                break
            edges.discard(nxt)
            v = nxt.other_vert(v)
            if v is start:
                closed = True
                break
            chain.append(v)
        length = sum((chain[i].co - chain[i - 1].co).length
                     for i in range(0 if closed else 1, len(chain)))
        loops.append((length, closed, chain))
    loops.sort(key=lambda x: -x[0])
    return loops


def _rim_chain(bm, up):
    """The rim: the longest run of open-edge vertices at the top (along
    `up`). Returns (vertices, closed, all_loops)."""
    loops = _vert_loops(bm)
    if not loops:
        return [], False, loops
    hs = [v.co.dot(up) for v in bm.verts]
    hmax, hmin = max(hs), min(hs)
    band = max(0.03 * (hmax - hmin), 1e-9)
    best, best_len, best_closed = [], -1.0, False
    for _length, closed, chain in loops:
        top = [v.co.dot(up) >= hmax - band for v in chain]
        n = len(chain)
        if all(top):
            run, cyc = chain, closed
        else:
            # Longest cyclic run of top vertices.
            start = top.index(False)
            run, cur = [], []
            for k in range(1, n + 1):
                i = (start + k) % n
                if top[i]:
                    cur.append(chain[i])
                else:
                    if len(cur) > len(run):
                        run = cur
                    cur = []
            if len(cur) > len(run):
                run = cur
            cyc = False
        length = sum((run[i].co - run[i - 1].co).length for i in range(1, len(run)))
        if cyc and len(run) > 1:
            length += (run[0].co - run[-1].co).length
        if length > best_len:
            best, best_len, best_closed = run, length, cyc
    return best, best_closed, loops


def _frame(up):
    e1 = up.orthogonal().normalized()
    return e1, up.cross(e1).normalized()


def wraps(bm, up):
    """True for walls that go all the way around (a bin or basket open at
    the top), whether the wall is closed, has a lapped seam or a slit. A cup
    (walls and floor in one piece, open only at the top) is not."""
    rim, closed, loops = _rim_chain(bm, up)
    if len(rim) < 3:
        return False
    if closed and len(loops) == 1:
        return False  # a cup: flattening it as one sheet has no seam
    e1, e2 = _frame(up)
    pts = [(v.co.dot(e1), v.co.dot(e2)) for v in rim]
    cx = sum(p[0] for p in pts) / len(pts)
    cy = sum(p[1] for p in pts) / len(pts)
    sweep = 0.0
    angles = [math.atan2(p[1] - cy, p[0] - cx) for p in pts]
    for i in range(1, len(angles)):
        d = angles[i] - angles[i - 1]
        d = (d + math.pi) % (2.0 * math.pi) - math.pi
        sweep += d
    return abs(sweep) >= 1.75 * math.pi


def _geodesic(bm, sources):
    """Approximate surface distance from `sources` for every vertex:
    Dijkstra over edges, refined by sweeping the triangle (eikonal) update so
    the result does not follow the mesh's zigzag edges."""
    dist = {v: math.inf for v in bm.verts}
    heap = []
    for v in sources:
        dist[v] = 0.0
        heapq.heappush(heap, (0.0, v.index, v))
    while heap:
        d, _, v = heapq.heappop(heap)
        if d > dist[v]:
            continue
        for e in v.link_edges:
            o = e.other_vert(v)
            nd = d + e.calc_length()
            if nd < dist[o]:
                dist[o] = nd
                heapq.heappush(heap, (nd, o.index, o))

    tris = [tuple(f.verts) for f in bm.faces]
    fixed = set(sources)
    for _ in range(12):
        changed = 0
        for tri in tris:
            for k in range(3):
                c, a, b = tri[k], tri[(k + 1) % 3], tri[(k + 2) % 3]
                if c in fixed:
                    continue
                nd = _eikonal(a.co, b.co, c.co, dist[a], dist[b])
                if nd < dist[c] - 1e-12:
                    dist[c] = nd
                    changed += 1
        if not changed:
            break
    return dist


def _eikonal(A, B, C, da, db):
    """Distance at C from a front that reached A at da and B at db."""
    ab = (B - A).length
    if ab < 1e-12 or math.isinf(da) or math.isinf(db):
        return min(da + (C - A).length, db + (C - B).length)
    # Lay the triangle flat: A at the origin, B on +x, C above the x axis.
    ex = (B - A) / ab
    cx = (C - A).dot(ex)
    cy = ((C - A) - ex * cx).length
    # Virtual source S below the x axis with |SA| = da and |SB| = db.
    sx = (da * da - db * db + ab * ab) / (2.0 * ab)
    sy2 = da * da - sx * sx
    if sy2 >= 0.0 and cy > 1e-12:
        sy = -math.sqrt(sy2)
        # The straight path S -> C must cross the edge AB.
        t = -sy / (cy - sy)
        xcross = sx + (cx - sx) * t
        if 0.0 <= xcross <= ab:
            return math.hypot(cx - sx, cy - sy)
    return min(da + (C - A).length, db + (C - B).length)


def ring_sheet(bm, up, repeat):
    """Map a ring-shaped region around. Returns (PeriodicSheet, notes).

    `repeat` is the pattern's repeat length along the rim; the rim length is
    rounded to a whole number of repeats so the pattern closes on itself.
    """
    work = bm.copy()
    bmesh.ops.triangulate(work, faces=work.faces[:])
    work.normal_update()
    work.verts.index_update()

    rim, closed, loops = _rim_chain(work, up)
    e1, e2 = _frame(up)

    # Position along the rim: project onto the plane of the rim and take the
    # nearest point of the rim outline.
    def flat(p):
        return Vector((p.dot(e1), p.dot(e2), 0.0))

    pts = [flat(v.co) for v in rim]
    if not closed:
        # A lapped seam: the rim runs on past its start. Stop it where it
        # comes back to the start, so the outline goes around exactly once.
        n = len(pts)
        k_best, d_best = n - 1, (pts[-1] - pts[0]).length
        for k in range(n * 2 // 3, n):
            d = (pts[k] - pts[0]).length
            if d < d_best:
                k_best, d_best = k, d
        pts = pts[:k_best + 1]
    pts.append(pts[0])
    seg = [(pts[i + 1] - pts[i]).length for i in range(len(pts) - 1)]
    outline_len = sum(seg) or 1.0
    rim_length = outline_len
    step = outline_len / 4000.0
    kd = KDTree(4100 + len(pts) * 2)
    samples = []
    acc = 0.0
    for i, s_ in enumerate(seg):
        n = max(1, int(math.ceil(s_ / step)))
        for k in range(n):
            f = k / n
            kd.insert(pts[i].lerp(pts[i + 1], f), len(samples))
            samples.append((acc + s_ * f) / outline_len)
        acc += s_
    kd.balance()

    count = max(1, round(rim_length / repeat))
    period = count * repeat

    dist = _geodesic(work, rim)
    t_of = {}
    for v in work.verts:
        _, idx, _ = kd.find(flat(v.co))
        t_of[v] = samples[idx]

    layer = work.verts.layers.float.get(WEIGHT_LAYER)

    def build(sign):
        tris_uv, tris_pos, tris_nrm, tris_w = [], [], [], ([] if layer else None)
        flipped = 0.0
        for f in work.faces:
            vs = f.verts[:]
            us = [(t_of[v] if sign > 0 else 1.0 - t_of[v]) * period for v in vs]
            if max(us) - min(us) > period * 0.5:
                us = [u + period if u < period * 0.5 else u for u in us]
            uv = tuple(Vector((u, -dist[v], 0.0)) for u, v in zip(us, vs))
            area = (uv[1] - uv[0]).cross(uv[2] - uv[0]).z
            if abs(area) < 1e-10 * period * period:
                continue  # collapsed when mapped around (along a lap seam's edge)
            if area < 0.0:
                flipped += f.calc_area()
            tris_uv.append(uv)
            tris_pos.append(tuple(v.co.copy() for v in vs))
            tris_nrm.append(tuple(v.normal.copy() for v in vs))
            if layer:
                tris_w.append(tuple(v[layer] for v in vs))
        return tris_uv, tris_pos, tris_nrm, tris_w, flipped

    total = sum(f.calc_area() for f in work.faces) or 1.0
    tris_uv, tris_pos, tris_nrm, tris_w, flipped = build(1)
    if flipped > 0.5 * total:
        # Keep the mapping orientation-preserving (as seen from outside).
        tris_uv, tris_pos, tris_nrm, tris_w, flipped = build(-1)
        sign = -1
    else:
        sign = 1

    notes = []
    if flipped > 0.05 * total:
        notes.append("Part of this shape folds over when wrapped around; try Wrap: Flat Sheet")

    boundary = []
    for loop in loops[:4]:
        chain = []
        for v in loop[2]:
            t = t_of[v] if sign > 0 else 1.0 - t_of[v]
            chain.append((t * period, -dist[v]))
        # Follow the loop in order, unwrapping u across the seam.
        for i in range(1, len(chain)):
            du = chain[i][0] - chain[i - 1][0]
            shift = round(du / period) * period
            if shift:
                chain[i] = (chain[i][0] - shift, chain[i][1])
        turns = round((chain[-1][0] - chain[0][0]) / period)
        if turns:
            # Goes once around: open at the seam, reaching fully around.
            if turns < 0:
                chain.reverse()
            chain.append((chain[0][0] + period, chain[0][1]))
            boundary.append((chain, False))
        else:
            boundary.append((chain, True))  # a hole or notch in the wall
    work.free()
    return PeriodicSheet(tris_uv, tris_pos, tris_nrm, boundary, tris_w, period), notes


# ---------------------------------------------------------------------------
# Splitting the region into parts
# ---------------------------------------------------------------------------

FLOOR_ANGLE = math.radians(20.0)   # faces this close to facing up/down are floor
FLAT_ANGLE = math.radians(25.0)    # a part mostly this flat lines up with its plane


def components(bm, faces=None):
    """Connected pieces of `faces` (default: all), as lists of faces."""
    pool = set(bm.faces if faces is None else faces)
    seen = set()
    out = []
    for f in (bm.faces if faces is None else faces):
        if f in seen:
            continue
        stack, comp = [f], []
        seen.add(f)
        while stack:
            x = stack.pop()
            comp.append(x)
            for e in x.edges:
                for g in e.link_faces:
                    if g in pool and g not in seen:
                        seen.add(g)
                        stack.append(g)
        out.append(comp)
    return out


def sub_bmesh(bm, faces):
    """A new bmesh holding a copy of only `faces`."""
    bm.faces.index_update()
    keep = {f.index for f in faces}
    part = bm.copy()
    part.faces.ensure_lookup_table()
    drop = [f for f in part.faces if f.index not in keep]
    if drop:
        bmesh.ops.delete(part, geom=drop, context="FACES_ONLY")
    loose = [v for v in part.verts if not v.link_faces]
    if loose:
        bmesh.ops.delete(part, geom=loose, context="VERTS")
    part.normal_update()
    return part


def _area(faces):
    return sum(f.calc_area() for f in faces)


def mean_normal(faces):
    n = Vector((0.0, 0.0, 0.0))
    for f in faces:
        n += f.normal * f.calc_area()
    return n.normalized() if n.length > 1e-20 else None


def is_planar(faces):
    """Mostly flat: 90% of the area within FLAT_ANGLE of the mean normal
    (a bottom plate with a rounded edge counts)."""
    n = mean_normal(faces)
    if n is None:
        return False
    c = math.cos(FLAT_ANGLE)
    bent = sum(f.calc_area() for f in faces if f.normal.dot(n) < c)
    return bent <= 0.1 * (_area(faces) or 1.0)


def split_parts(bm, up, wrap, repeat=None, cups=False):
    """Split the region into parts that each get their own sheet.

    Returns a list of (kind, faces) with kind "RING" (wrapped around),
    "PLANE" (projected straight) or "SHEET" (flattened). With `wrap`, a
    ring-shaped piece (a bin open at the top with a hole or plate in the
    bottom) is split into its walls, wrapped around, and its floor, projected
    flat so it lines up with a separate bottom plate in the same plane.
    """
    parts = []
    c = math.cos(FLOOR_ANGLE)
    for comp in components(bm):
        if is_planar(comp):
            parts.append(("PLANE", comp))
            continue
        if not wrap:
            parts.append(("SHEET", comp))
            continue
        if not _faces_wrap(bm, comp, up):
            # A tray or tub in one piece (walls and floor joined). By default
            # it is flattened as one sheet, like metal pressed into shape;
            # with `cups` its walls are wrapped around and the floor gets its
            # own straight pattern.
            split = _split_cup(bm, comp, up, repeat) if cups else None
            parts.extend(split if split else [("SHEET", comp)])
            continue
        floor = [f for f in comp if abs(f.normal.dot(up)) >= c]
        walls = [f for f in comp if abs(f.normal.dot(up)) < c]
        floor_pieces = components(bm, floor) if floor else []
        wall_pieces = components(bm, walls) if walls else []
        main = max(wall_pieces, key=_area) if wall_pieces else None
        if main is None or not _faces_wrap(bm, main, up):
            # Splitting off the floor broke the ring: wrap it whole.
            parts.append(("RING", comp))
            continue
        # Small slivers on either side go back to the piece they touch most.
        rest = [p for p in wall_pieces if p is not main]
        parts.append(("RING", main + [f for p in rest for f in p if not is_planar(p)]))
        for p in floor_pieces + [p for p in rest if is_planar(p)]:
            parts.append(("PLANE" if is_planar(p) else "SHEET", p))
    return parts


CUP_MAX_DISTORTION = 0.12  # share of wall area whose cells may be squashed 1.5:1


_RING_CACHE = {}


def ring_sheet_cached(bm, up, repeat):
    """ring_sheet(), reused for the same walls and repeat (a Rebuild that
    only changed other settings, or the trial wrap in _split_cup)."""
    from .core import _bm_key
    key = _bm_key(bm, tuple(round(c, 9) for c in up), round(repeat, 9))
    hit = _RING_CACHE.get(key)
    if hit is None:
        hit = ring_sheet(bm, up, repeat)
        if len(_RING_CACHE) >= 6:
            _RING_CACHE.pop(next(iter(_RING_CACHE)))
        _RING_CACHE[key] = hit
    return hit


def distortion(sheet, limit=1.5):
    """Share of the surface (by area) whose cells come out squashed more
    than `limit` to 1 in the sheet."""
    bad = total = 0.0
    for uv, pos in zip(sheet.tris_uv, sheet.tris_pos):
        e1, e2 = pos[1] - pos[0], pos[2] - pos[0]
        n = e1.cross(e2)
        area = n.length / 2.0
        if area < 1e-16:
            continue
        x = e1.normalized()
        y = n.normalized().cross(x)
        p11, p12, p21, p22 = e1.dot(x), e2.dot(x), e1.dot(y), e2.dot(y)
        det = p11 * p22 - p12 * p21
        if abs(det) < 1e-20:
            continue
        u11, u12 = uv[1].x - uv[0].x, uv[2].x - uv[0].x
        u21, u22 = uv[1].y - uv[0].y, uv[2].y - uv[0].y
        # J = U * P^-1; its singular values give the stretch either way.
        j11 = (u11 * p22 - u12 * p21) / det
        j12 = (-u11 * p12 + u12 * p11) / det
        j21 = (u21 * p22 - u22 * p21) / det
        j22 = (-u21 * p12 + u22 * p11) / det
        a = j11 * j11 + j21 * j21
        b = j11 * j12 + j21 * j22
        c = j12 * j12 + j22 * j22
        root = math.sqrt(max(0.0, (a - c) ** 2 / 4.0 + b * b))
        s1 = math.sqrt(max(0.0, (a + c) / 2.0 + root))
        s2 = math.sqrt(max(0.0, (a + c) / 2.0 - root))
        total += area
        if s1 > limit * max(s2, 1e-12):
            bad += area
    return bad / total if total else 0.0


def _split_cup(bm, comp, up, repeat=None):
    """Walls and floor of a one-piece tray, or None when it isn't one.

    The walls are the largest piece of steep faces; they must go all the way
    around. Everything else (the floor, with any ribs or embossing pressed
    into it) is the floor."""
    c = math.cos(FLOOR_ANGLE)
    steep = [f for f in comp if abs(f.normal.dot(up)) < c]
    if not steep:
        return None
    main = max(components(bm, steep), key=_area)
    if _area(main) < 0.25 * _area(comp) or not _faces_wrap(bm, main, up):
        return None
    if repeat is not None:
        # Tight corners on a tapered tub can twist a wrapped pattern; such a
        # tub looks better flattened as one sheet.
        part = sub_bmesh(bm, main)
        try:
            sheet, _ = ring_sheet_cached(part, up, repeat)
            if distortion(sheet) > CUP_MAX_DISTORTION:
                return None
        finally:
            part.free()
    in_main = set(main)
    rest = [f for f in comp if f not in in_main]
    parts = [("RING", main)]
    for p in components(bm, rest) if rest else []:
        parts.append(("PLANE" if is_planar(p) else "SHEET", p))
    return parts


def _faces_wrap(bm, faces, up):
    part = sub_bmesh(bm, faces)
    try:
        return wraps(part, up)
    finally:
        part.free()


def plane_frame(normal, up, align_axis=Vector((1.0, 0.0, 0.0))):
    """Two in-plane axes for a flat part. Parts facing (nearly) the same way
    as `up` share exactly the same axes, so their patterns line up."""
    n = normal
    if up is not None and abs(n.dot(up)) > math.cos(math.radians(30.0)):
        n = up if n.dot(up) > 0.0 else -up
    e1 = align_axis - n * align_axis.dot(n)
    if e1.length < 1e-6:
        e1 = n.orthogonal()
    e1.normalize()
    return e1, n.cross(e1).normalized()


def anchor_sheet(sheet, bm, up, rotation=0.0):
    """Move a flattened flat-ish part so it sits where the straight
    projection onto its plane puts it. Separate parts in one plane (a bin's
    floor and its bottom plate) then share one continuous pattern."""
    n = mean_normal(list(bm.faces))
    if n is None:
        return sheet
    e1, e2 = plane_frame(n, up)
    cr, sr = math.cos(rotation), math.sin(rotation)

    def target(p):
        x, y = p.dot(e1), p.dot(e2)
        return (x * cr - y * sr, x * sr + y * cr)

    src, dst, wts = [], [], []
    signed_src = signed_dst = 0.0
    for uv, ps in zip(sheet.tris_uv, sheet.tris_pos):
        tg = [target(p) for p in ps]
        a_src = (uv[1] - uv[0]).cross(uv[2] - uv[0]).z
        a_dst = ((tg[1][0] - tg[0][0]) * (tg[2][1] - tg[0][1])
                 - (tg[1][1] - tg[0][1]) * (tg[2][0] - tg[0][0]))
        signed_src += a_src
        signed_dst += a_dst
        w = abs(a_dst)
        for k in range(3):
            src.append((uv[k].x, uv[k].y))
            dst.append(tg[k])
            wts.append(w)
    total = sum(wts)
    if total <= 0.0:
        return sheet
    flip = -1.0 if signed_src * signed_dst < 0.0 else 1.0
    src = [(x, y * flip) for x, y in src]
    # Best rotation and translation from the flattened sheet onto the plane.
    sx = sum(w * p[0] for w, p in zip(wts, src)) / total
    sy = sum(w * p[1] for w, p in zip(wts, src)) / total
    dx = sum(w * p[0] for w, p in zip(wts, dst)) / total
    dy = sum(w * p[1] for w, p in zip(wts, dst)) / total
    num = den = 0.0
    for w, (x0, y0), (x1, y1) in zip(wts, src, dst):
        x0, y0, x1, y1 = x0 - sx, y0 - sy, x1 - dx, y1 - dy
        num += w * (x0 * y1 - y0 * x1)
        den += w * (x0 * x1 + y0 * y1)
    ang = math.atan2(num, den)
    ca, sa = math.cos(ang), math.sin(ang)

    def xf(x, y):
        y *= flip
        x, y = x - sx, y - sy
        return x * ca - y * sa + dx, x * sa + y * ca + dy

    tris_uv = [tuple(Vector((*xf(p.x, p.y), 0.0)) for p in t) for t in sheet.tris_uv]
    boundary = [([xf(x, y) for x, y in pts], cyc) for pts, cyc in sheet.boundary]
    return FlatSheet(tris_uv, sheet.tris_pos, sheet.tris_nrm, boundary, sheet.tris_w)
