# SPDX-License-Identifier: GPL-3.0-or-later
"""Geometry core of the Wire Mesh add-on.

Pipeline:
1. Extract the target region of the source object (all faces, a material, or
   the selected faces), clean it, and optionally keep only its outer side.
2. Flatten the region into one 2D sheet with a minimum-stretch (SLIM) unwrap,
   scaled to real size, like the flat metal sheet before it is pressed.
3. Build the pattern in that flat space as a quad-only lattice: grid lines at
   every rib edge, with the hole cells left out.
4. Wrap every lattice vertex back onto the surface and extrude it to a closed,
   quad-only solid.
5. Optionally add a frame tube along the region's open boundary, so rib ends
   are buried inside it instead of being cut.

Everything here works on data, not on the UI, so it can run headless.
"""

import math
import time

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import barycentric_transform


class WireError(Exception):
    """A problem the user can fix (shown as an error report)."""


class TooDense(WireError):
    """The pattern would produce more faces than the limit allows."""

    def __init__(self, estimate, limit):
        super().__init__(f"The wire mesh would have about {estimate:,} faces "
                         f"(limit {limit:,})")
        self.estimate = estimate
        self.limit = limit


DEFAULT_FACE_LIMIT = 4_000_000

WEIGHT_LAYER = "wire_weight"


# ---------------------------------------------------------------------------
# 1. Region
# ---------------------------------------------------------------------------

REGION_ATTR = "wire_mesh_region"


def save_region(obj):
    """Store the object's selected faces as the wire mesh region (a face
    attribute), so Rebuild uses the same faces whatever is selected later.
    Returns the number of faces saved."""
    me = obj.data
    attr = me.attributes.get(REGION_ATTR)
    if attr is not None and (attr.domain != "FACE" or attr.data_type != "INT"):
        me.attributes.remove(attr)
        attr = None
    if attr is None:
        attr = me.attributes.new(REGION_ATTR, "INT", "FACE")
    sel = [0] * len(me.polygons)
    me.polygons.foreach_get("select", sel)
    attr.data.foreach_set("value", [1 if x else 0 for x in sel])
    me.update()
    return sum(1 for x in sel if x)


def extract_region(obj, depsgraph, region_mode="ALL", material_name="",
                   side_mode="AUTO", merge_distance=1e-5, trim_distance=None,
                   weight_group=None, notes=None, trim_axis="AUTO", seam_gap=0.0):
    """Return a cleaned bmesh in world space holding only the target region.

    With `weight_group`, that vertex group's weights are copied into a float
    layer named WEIGHT_LAYER, which follows the vertices through clean-up.
    """
    eval_obj = obj.evaluated_get(depsgraph)
    me = eval_obj.to_mesh()
    bm = bmesh.new()
    bm.from_mesh(me)
    eval_obj.to_mesh_clear()
    if weight_group is not None:
        vg = obj.vertex_groups.get(weight_group)
        if vg is None:
            bm.free()
            raise WireError(f"'{obj.name}' has no vertex group '{weight_group}'. "
                            f"Click Paint Detail to create and paint it.")
        layer = bm.verts.layers.float.new(WEIGHT_LAYER)
        deform = bm.verts.layers.deform.active
        if deform is not None:
            gi = vg.index
            for v in bm.verts:
                v[layer] = v[deform].get(gi, 0.0)
    bm.transform(obj.matrix_world)

    if region_mode == "MATERIAL":
        slots = {i for i, s in enumerate(obj.material_slots)
                 if s.material is not None and s.material.name == material_name}
        if not slots:
            bm.free()
            raise WireError(f"Material '{material_name}' is not used by '{obj.name}'")
        drop = [f for f in bm.faces if f.material_index not in slots]
    elif region_mode == "SELECTED":
        # The faces saved when the wire mesh was added (see save_region), so a
        # later change of selection doesn't move the wire; else the selection.
        saved = bm.faces.layers.int.get(REGION_ATTR)
        if saved is not None and any(f[saved] for f in bm.faces):
            drop = [f for f in bm.faces if not f[saved]]
        else:
            drop = [f for f in bm.faces if not f.select]
    else:
        drop = []
    if drop:
        bmesh.ops.delete(bm, geom=drop, context="FACES_ONLY")
    _delete_loose(bm)
    if not bm.faces:
        bm.free()
        raise WireError("The chosen region has no faces")

    # CAD exports often split vertices along hard edges; weld them so the
    # region is one connected surface.
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=merge_distance)
    bmesh.ops.dissolve_degenerate(bm, dist=merge_distance * 0.1, edges=bm.edges)
    _delete_loose(bm)

    if side_mode == "AUTO":
        _keep_outer_side(bm)
    if seam_gap > merge_distance:
        close_slits(bm, seam_gap)
    dropped = _drop_small_components(bm)
    if trim_distance is not None and bm.verts:
        _trim_top(bm, trim_distance, trim_up_axis(bm, obj, trim_axis))
        dropped_after_trim = _drop_small_components(bm)
    else:
        dropped_after_trim = 0.0
    if notes is not None:
        if dropped > 0.02:
            notes.append(f"{dropped:.0%} of the surface was left out: small loose pieces. "
                         f"Try a larger Weld Distance (Advanced)")
        if dropped_after_trim > 0.02:
            notes.append(f"{dropped_after_trim:.0%} of the surface was left out because the "
                         f"Straight Top Edge cut it into small pieces. Try turning it off")
    bm.normal_update()
    if len(bm.faces) == 0:
        bm.free()
        raise WireError("Nothing left of the region after clean-up")
    return bm


def _delete_loose(bm):
    loose_e = [e for e in bm.edges if not e.link_faces]
    if loose_e:
        bmesh.ops.delete(bm, geom=loose_e, context="EDGES")
    loose_v = [v for v in bm.verts if not v.link_faces]
    if loose_v:
        bmesh.ops.delete(bm, geom=loose_v, context="VERTS")


def _keep_outer_side(bm):
    """For thin shells (inner and outer wall), keep the faces facing outward.

    A face counts as outer when its normal agrees with the normal of the
    nearest convex-hull face. Single-sided sheets whose normals point inward
    are detected and kept as they are.
    """
    hull = bmesh.new()
    for v in bm.verts:
        hull.verts.new(v.co)
    try:
        bmesh.ops.convex_hull(hull, input=hull.verts[:])
    except Exception:  # degenerate (flat) input
        hull.free()
        return
    _delete_loose(hull)
    if len(hull.faces) < 4:
        hull.free()
        return
    bmesh.ops.recalc_face_normals(hull, faces=hull.faces[:])
    hull.normal_update()
    bvh = BVHTree.FromBMesh(hull)

    bm.normal_update()
    pos, neg = [], []
    pos_area = neg_area = 0.0
    for f in bm.faces:
        hit = bvh.find_nearest(f.calc_center_median())
        if hit[0] is None:
            continue
        d = f.normal.dot(hit[1])
        a = f.calc_area()
        if d > 0.25:
            pos.append(f)
            pos_area += a
        elif d < -0.25:
            neg.append(f)
            neg_area += a
    hull.free()

    total = pos_area + neg_area
    if total == 0.0:
        return
    if pos_area < 0.1 * total:
        # One-sided sheet with inward normals: keep it and flip it outward.
        keep = set(neg)
        bmesh.ops.reverse_faces(bm, faces=neg)
    else:
        keep = set(pos)
    drop = [f for f in bm.faces if f not in keep]
    if drop:
        bmesh.ops.delete(bm, geom=drop, context="FACES_ONLY")
    _delete_loose(bm)


def _trim_top(bm, distance, up):
    """Cut the region with a plane `distance` below its top, square to `up`.

    This gives the pattern a perfectly straight top edge, instead of
    following the uneven border of the CAD triangles near a rim.
    """
    heights = [v.co.dot(up) for v in bm.verts]
    top, bottom = max(heights), min(heights)
    if distance <= 0.0 or top - distance <= bottom:
        return
    bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:],
                           plane_co=up * (top - distance), plane_no=up,
                           clear_outer=True)
    _delete_loose(bm)


def trim_up_axis(bm, obj, mode="AUTO"):
    """Which way is "up" for the straight top edge, as a world-space unit vector.

    AUTO fits a plane through the region's longest open edge (the rim of a
    basket) and points away from the rest of the surface, so it works however
    the object is rotated. OBJECT uses the object's own Z axis, WORLD the
    world Z axis.
    """
    world_z = Vector((0.0, 0.0, 1.0))
    if mode == "WORLD":
        return world_z
    if mode == "OBJECT":
        v = obj.matrix_world.to_3x3() @ world_z
        return v.normalized() if v.length > 1e-12 else world_z
    import numpy as np

    loops = boundary_loops(bm)
    if not loops:
        return world_z

    def loop_length(lp):
        pts, cyclic = lp
        n = len(pts)
        return sum((pts[(i + 1) % n] - pts[i]).length for i in range(n if cyclic else n - 1))

    def plane_of(pts):
        arr = np.array([tuple(p) for p in pts])
        centre = arr.mean(axis=0)
        vals, vecs = np.linalg.eigh(np.cov((arr - centre).T))
        return Vector(centre), Vector(vecs[:, 0]), vals

    area_sum, mass = 0.0, Vector((0.0, 0.0, 0.0))
    for f in bm.faces:
        a = f.calc_area()
        mass += f.calc_center_median() * a
        area_sum += a
    if area_sum > 0.0:
        mass /= area_sum

    # 1. The longest flat open edge: the rim of a basket.
    lengths = [loop_length(lp) for lp in loops]
    longest = max(lengths)
    for lp, length in sorted(zip(loops, lengths), key=lambda x: -x[1]):
        if length < 0.5 * longest or len(lp[0]) < 3:
            break
        centre, normal, vals = plane_of(lp[0])
        if vals[0] <= (0.01 ** 2) * vals[1] and normal.length > 1e-12:
            normal.normalize()
            if (centre - mass).dot(normal) < 0.0:
                normal = -normal
            return normal

    # 2. No flat rim (a seam runs down from it, or a rolled lip): of a few
    # likely axes, the one the open edges sit highest along, since a rim is
    # at the top of a basket. Candidates are the object and world axes and
    # the axes of the surface normals (the least-used one is up for walls
    # with no floor).
    cov = np.zeros((3, 3))
    for f in bm.faces:
        n = np.array(tuple(f.normal))
        cov += f.calc_area() * np.outer(n, n)
    _, vecs = np.linalg.eigh(cov)
    m3 = obj.matrix_world.to_3x3()
    cands = [Vector(vecs[:, k]) for k in range(3)]
    cands += [m3 @ Vector(ax) for ax in ((1, 0, 0), (0, 1, 0), (0, 0, 1))]
    cands += [Vector((1.0, 0.0, 0.0)), Vector((0.0, 1.0, 0.0)), world_z]
    rim = [lp for lp, length in zip(loops, lengths) if length >= 0.5 * longest]
    coords = np.array([tuple(v.co) for v in bm.verts])
    best, best_score = world_z, -1.0
    for axis in cands:
        if axis.length < 1e-12:
            continue
        axis = axis.normalized()
        for a in (axis, -axis):
            h = coords @ np.array(tuple(a))
            lo, span = h.min(), h.max() - h.min()
            if span <= 0.0:
                continue
            total, weight = 0.0, 0.0
            for pts, cyclic in rim:
                n = len(pts)
                for i in range(n if cyclic else n - 1):
                    p, q = pts[i], pts[(i + 1) % n]
                    w = (q - p).length
                    total += w * (((p + q) * 0.5).dot(a) - lo) / span
                    weight += w
            if weight <= 0.0:
                continue
            # Ties (a flat sheet) go to the axis nearest world Z.
            score = total / weight + 0.02 * a.dot(world_z)
            if score > best_score:
                best, best_score = a, score
    return best


def _pieces(bm):
    """Connected piece number of every vertex."""
    piece = {}
    pid = 0
    for v0 in bm.verts:
        if v0 in piece:
            continue
        piece[v0] = pid
        stack = [v0]
        while stack:
            v = stack.pop()
            for e in v.link_edges:
                o = e.other_vert(v)
                if o not in piece:
                    piece[o] = pid
                    stack.append(o)
        pid += 1
    return piece


def close_slits(bm, gap):
    """Fill thin slits: open edges of one piece that run side by side less
    than `gap` apart, such as the seam of a rolled sheet-metal bin that the
    CAD model leaves open. New faces bridge the slit, so the pattern runs
    across it; nothing else moves. A lapped seam (the ends laid over each
    other) is left alone: basket wrap handles it. Returns the number of faces
    added."""
    from mathutils.bvhtree import BVHTree
    from mathutils.geometry import intersect_point_line
    from mathutils.kdtree import KDTree

    edges = [e for e in bm.edges if e.is_boundary]
    if not edges:
        return 0
    piece = _pieces(bm)

    verts = {v for e in edges for v in e.verts}
    nbr = {v: [e.other_vert(v) for e in v.link_edges if e.is_boundary] for v in verts}

    def near_along(v):
        """Vertices less than 3 * gap away from v along the open edge."""
        seen = {v: 0.0}
        frontier = [v]
        while frontier:
            nxt = []
            for x in frontier:
                for o in nbr.get(x, ()):
                    d = seen[x] + (o.co - x.co).length
                    if d < 3.0 * gap and d < seen.get(o, math.inf):
                        seen[o] = d
                        nxt.append(o)
            frontier = nxt
        return seen

    def tangent(v):
        ns = nbr[v]
        if len(ns) != 2:
            return None
        t = ns[1].co - ns[0].co
        return t.normalized() if t.length > 1e-12 else None

    kd_items = []
    for i, e in enumerate(edges):
        a, b = e.verts[0].co, e.verts[1].co
        n = max(1, int(math.ceil((b - a).length / gap)))
        for k in range(n + 1):
            kd_items.append((a.lerp(b, k / n), i))
    kd = KDTree(len(kd_items))
    for co, i in kd_items:
        kd.insert(co, i)
    kd.balance()

    tree = BVHTree.FromBMesh(bm)
    bm.verts.index_update()
    partner = {}
    splits = {}
    for v in sorted(verts, key=lambda x: x.index):
        tv = tangent(v)
        if tv is None:
            continue
        close = near_along(v)
        best = None
        for _co, i, _d in kd.find_range(v.co, gap * 1.5):
            e = edges[i]
            a, b = e.verts
            if a in close or b in close or piece[a] != piece[v]:
                continue
            d_edge = b.co - a.co
            if d_edge.length < 1e-12 or abs(tv.dot(d_edge.normalized())) < 0.7:
                continue  # not running alongside
            p, t = intersect_point_line(v.co, a.co, b.co)
            if not -0.02 <= t <= 1.02:
                continue  # beyond the edge's end: the edges only line up end to end
            t = min(max(t, 0.0), 1.0)
            off = a.co.lerp(b.co, t) - v.co
            dist = off.length
            if dist > gap or dist < 1e-12:
                continue
            if abs(off.normalized().dot(v.normal)) > 0.5:
                continue  # across the thickness, not across the surface
            hit = tree.find_nearest(v.co + off * 0.5)
            if hit[0] is not None and hit[3] < 0.25 * dist:
                continue  # surface in between: the edges overlap (a lap), no slit
            if best is None or dist < best[0]:
                best = (dist, e, t)
        if best is None:
            continue
        _, e, t = best
        length = e.calc_length()
        snap = min(gap * 0.25, length * 0.3)
        if t * length <= snap:
            partner[v] = e.verts[0]
        elif (1.0 - t) * length <= snap:
            partner[v] = e.verts[1]
        else:
            splits.setdefault(e, []).append((t, v))

    # Split edges where a vertex across the slit meets them.
    for e, items in splits.items():
        items.sort(key=lambda x: x[0])
        a, b = e.verts
        cur, done = e, 0.0
        for t, v in items:
            f = (t - done) / (1.0 - done) if done < 1.0 else 0.0
            if not 1e-6 < f < 1.0 - 1e-6:
                continue
            _e, new_v = bmesh.utils.edge_split(cur, a, f)
            piece[new_v] = piece[a]
            partner[v] = new_v
            partner[new_v] = v
            cur = next((x for x in new_v.link_edges if x.other_vert(new_v) is b), None)
            if cur is None:
                break
            a, done = new_v, t
    if not partner:
        return 0
    # Endpoints snapped to keep their own partner; give the others one back.
    for v, w in list(partner.items()):
        partner.setdefault(w, v)

    made = 0
    done_sets = set()
    for e in [e for e in bm.edges if e.is_boundary]:
        x, y = e.verts
        px, py = partner.get(x), partner.get(y)
        if px is None or py is None:
            continue
        if px is py:
            ring = [x, y, px]
        else:
            link = bm.edges.get((px, py))
            if link is None or not link.is_boundary:
                continue
            ring = [x, y, py, px]
        if len(set(ring)) != len(ring):
            continue
        key = frozenset(ring)
        if key in done_sets or bm.faces.get(ring) is not None:
            continue
        # Match the winding of the face already on the edge x-y.
        lp = e.link_loops[0]
        if lp.vert is x:  # that face runs x -> y, so the new one runs y -> x
            ring = [y, x] + ring[2:][::-1]
        try:
            bm.faces.new(ring)
        except ValueError:
            continue
        done_sets.add(key)
        made += 1
    if made:
        bm.normal_update()
    return made


MIN_PART = 0.03  # pieces smaller than this share of the area are left out


def _drop_small_components(bm, min_fraction=MIN_PART):
    """Delete connected pieces smaller than `min_fraction` of the total area
    (loose bits of CAD exports). Every larger piece is kept and gets its own
    pattern, like the walls and the bottom plate of a bin. Returns the
    fraction of the area that was deleted."""
    seen = set()
    comps = []
    for f in bm.faces:
        if f in seen:
            continue
        stack, comp, area = [f], [], 0.0
        seen.add(f)
        while stack:
            x = stack.pop()
            comp.append(x)
            area += x.calc_area()
            for e in x.edges:
                for g in e.link_faces:
                    if g not in seen:
                        seen.add(g)
                        stack.append(g)
        comps.append((area, comp))
    if len(comps) <= 1:
        return 0.0
    total = sum(a for a, _ in comps)
    if total <= 0.0:
        return 0.0
    drop = [f for a, c in comps if a < min_fraction * total for f in c]
    if not drop:
        return 0.0
    bmesh.ops.delete(bm, geom=drop, context="FACES_ONLY")
    _delete_loose(bm)
    return sum(a for a, c in comps if a < min_fraction * total) / total


# ---------------------------------------------------------------------------
# 2. Flatten
# ---------------------------------------------------------------------------

class FlatSheet:
    """The region as triangles, with a real-size UV for every corner."""

    def __init__(self, tris_uv, tris_pos, tris_nrm, boundary=(), tris_w=None):
        self.tris_uv = tris_uv      # list of 3-tuples of Vector (u, v, 0)
        self.tris_pos = tris_pos    # list of 3-tuples of Vector (world)
        self.tris_nrm = tris_nrm    # list of 3-tuples of Vector (vertex normals)
        self.boundary = boundary    # list of ([(u, v), ...], cyclic)
        self.tris_w = tris_w        # list of 3-tuples of painted weights, or None
        verts, polys = [], []
        for tri in tris_uv:
            base = len(verts)
            verts.extend(tri)
            polys.append((base, base + 1, base + 2))
        self.bvh = BVHTree.FromPolygons(verts, polys, all_triangles=True)
        us = [p.x for t in tris_uv for p in t]
        vs = [p.y for t in tris_uv for p in t]
        self.bounds = (min(us), min(vs), max(us), max(vs))

    def inside(self, u, v, tolerance):
        hit = self.bvh.find_nearest(Vector((u, v, 0.0)), max(tolerance, 1e-9))
        return hit[0] is not None

    def nearest(self, u, v):
        """Closest point of the sheet (on its border when outside)."""
        hit = self.bvh.find_nearest(Vector((u, v, 0.0)))
        return (hit[0].x, hit[0].y), hit[3]

    def to_surface(self, u, v):
        """Map a flat (u, v) point to a world position and unit normal."""
        p = Vector((u, v, 0.0))
        hit = self.bvh.find_nearest(p)
        i = hit[2]
        a, b, c = self.tris_uv[i]
        pa, pb, pc = self.tris_pos[i]
        na, nb, nc = self.tris_nrm[i]
        if abs((b - a).cross(c - a).z) <= 1e-12 * max((b - a).length_squared, 1e-30):
            # Collapsed in flat space: no way to interpolate, use the corner.
            k = min(range(3), key=lambda j: ((a, b, c)[j] - p).length_squared)
            nrm = (na, nb, nc)[k].normalized()
            return (pa, pb, pc)[k].copy(), nrm if nrm.length > 0.5 else Vector((0.0, 0.0, 1.0))
        if hit[3] > 0.0:
            # Outside the sheet: extrapolate only a little past the nearest
            # triangle. A thin triangle on the border would fling the point
            # far away, so far outside use the nearest point on it instead.
            area = (b - a).cross(c - a).z
            wts = ((b - p).cross(c - p).z / area, (c - p).cross(a - p).z / area,
                   (a - p).cross(b - p).z / area)
            if min(wts) < -0.5:
                p = hit[0]
        pos = barycentric_transform(p, a, b, c, pa, pb, pc)
        nrm = barycentric_transform(p, a, b, c, na, nb, nc)
        if nrm.length_squared < 1e-20:
            nrm = (pb - pa).cross(pc - pa)
        nrm.normalize()
        return pos, nrm

    def weight(self, u, v):
        """Painted detail weight (0 to 1) at a flat point; 0 when not painted."""
        if self.tris_w is None:
            return 0.0
        p = Vector((u, v, 0.0))
        hit = self.bvh.find_nearest(p)
        i = hit[2]
        wa, wb, wc = self.tris_w[i]
        w = barycentric_transform(p, *self.tris_uv[i], Vector((wa, 0.0, 0.0)),
                                  Vector((wb, 0.0, 0.0)), Vector((wc, 0.0, 0.0))).x
        return min(max(w, 0.0), 1.0)


_FLATTEN_CACHE = {}
_FLATTEN_CACHE_SIZE = 6


def _bm_key(bm, *extra):
    """A hash of a bmesh's shape (positions, faces, detail weights)."""
    import hashlib
    h = hashlib.blake2b(digest_size=16)
    bm.verts.index_update()
    h.update(repr(extra).encode())
    h.update(b"".join(v.co.to_tuple(6).__repr__().encode() for v in bm.verts))
    h.update(b"".join(repr([v.index for v in f.verts]).encode() for f in bm.faces))
    layer = bm.verts.layers.float.get(WEIGHT_LAYER)
    if layer is not None:
        h.update(repr([round(v[layer], 4) for v in bm.verts]).encode())
    return h.hexdigest()


def flatten_cached(bm, iterations=20, rotation=0.0):
    """flatten(), reusing the result when the same surface is flattened again
    (a Rebuild that only changed pattern settings). Flattening is the slowest
    step on large one-piece parts."""
    key = _bm_key(bm, iterations, round(rotation, 9))
    sheet = _FLATTEN_CACHE.get(key)
    if sheet is None:
        sheet = flatten(bm, iterations, rotation=rotation)
        if len(_FLATTEN_CACHE) >= _FLATTEN_CACHE_SIZE:
            _FLATTEN_CACHE.pop(next(iter(_FLATTEN_CACHE)))
        _FLATTEN_CACHE[key] = sheet
    return sheet


def flatten(bm, iterations=20, align_axis=Vector((1.0, 0.0, 0.0)), rotation=0.0):
    """Unwrap the region into one sheet, scaled so 1 UV unit = 1 world unit."""
    work = bm.copy()
    bmesh.ops.triangulate(work, faces=work.faces[:])
    work.normal_update()

    me = bpy.data.meshes.new("_wire_flatten_tmp")
    work.to_mesh(me)
    work.free()
    tmp = bpy.data.objects.new("_wire_flatten_tmp", me)
    scene = bpy.context.scene
    scene.collection.objects.link(tmp)
    view_layer = bpy.context.view_layer
    prev_active = view_layer.objects.active
    prev_selected = [o for o in view_layer.objects if o.select_get()]
    try:
        for o in prev_selected:
            o.select_set(False)
        tmp.select_set(True)
        view_layer.objects.active = tmp
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.unwrap(method="MINIMUM_STRETCH", fill_holes=False,
                          correct_aspect=False, margin=0.0,
                          iterations=iterations)
        bpy.ops.object.mode_set(mode="OBJECT")

        uv_layer = me.uv_layers.active.data
        normals = [Vector(v.normal) for v in me.vertices]
        attr = me.attributes.get(WEIGHT_LAYER)
        weights = None
        if attr is not None and attr.domain == "POINT":
            weights = [0.0] * len(me.vertices)
            attr.data.foreach_get("value", weights)

        # Open border of the region, as chains of vertex indices.
        edge_faces = {}
        for poly in me.polygons:
            for key in poly.edge_keys:
                edge_faces[key] = edge_faces.get(key, 0) + 1
        vert_uv = {}
        for loop, luv in zip(me.loops, uv_layer):
            vert_uv.setdefault(loop.vertex_index, (luv.uv.x, luv.uv.y))
        border_loops = _chain_edges([k for k, n in edge_faces.items() if n == 1])
        tris_uv, tris_pos, tris_nrm = [], [], []
        tris_w = [] if weights is not None else None
        area3, area2 = 0.0, 0.0
        for poly in me.polygons:
            li = list(poly.loop_indices)
            vi = [me.loops[k].vertex_index for k in li]
            uvs = [Vector((uv_layer[k].uv.x, uv_layer[k].uv.y, 0.0)) for k in li]
            ps = [me.vertices[k].co.copy() for k in vi]
            tris_uv.append(tuple(uvs))
            tris_pos.append(tuple(ps))
            tris_nrm.append(tuple(normals[k] for k in vi))
            if tris_w is not None:
                tris_w.append(tuple(weights[k] for k in vi))
            area3 += (ps[1] - ps[0]).cross(ps[2] - ps[0]).length * 0.5
            area2 += abs((uvs[1] - uvs[0]).cross(uvs[2] - uvs[0]).z) * 0.5
    finally:
        if bpy.context.object is tmp and tmp.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        bpy.data.objects.remove(tmp)
        bpy.data.meshes.remove(me)
        for o in prev_selected:
            if o.name in view_layer.objects:
                o.select_set(True)
        view_layer.objects.active = prev_active

    if area2 <= 0.0:
        raise WireError("Unwrapping failed: the region could not be flattened")
    scale = math.sqrt(area3 / area2)

    # Orient the sheet: the world axis projected onto the surface should run
    # along +U on average (axis-averaged with angle doubling, since the
    # patterns are symmetric under a half turn).
    acc_x = acc_y = 0.0
    for uvs, ps in zip(tris_uv, tris_pos):
        n = (ps[1] - ps[0]).cross(ps[2] - ps[0])
        a = n.length
        if a < 1e-20:
            continue
        n /= a
        t = align_axis - n * align_axis.dot(n)
        if t.length_squared < 1e-12:
            continue
        c = (ps[0] + ps[1] + ps[2]) / 3.0
        q0 = barycentric_transform(c, *ps, *uvs)
        q1 = barycentric_transform(c + t * 1e-3, *ps, *uvs)
        d = q1 - q0
        if d.length_squared < 1e-30:
            continue
        ang = math.atan2(d.y, d.x)
        w = a * t.length_squared
        acc_x += w * math.cos(2 * ang)
        acc_y += w * math.sin(2 * ang)
    base_angle = 0.5 * math.atan2(acc_y, acc_x) if (acc_x or acc_y) else 0.0
    rot = rotation - base_angle
    cr, sr = math.cos(rot) * scale, math.sin(rot) * scale

    def xf(p):
        return Vector((p.x * cr - p.y * sr, p.x * sr + p.y * cr, 0.0))

    tris_uv = [tuple(xf(p) for p in t) for t in tris_uv]
    boundary = []
    for chain, cyclic in border_loops:
        pts = []
        for vi in chain:
            q = xf(Vector((*vert_uv[vi], 0.0)))
            pts.append((q.x, q.y))
        boundary.append((pts, cyclic))
    return FlatSheet(tris_uv, tris_pos, tris_nrm, boundary, tris_w)


def _chain_edges(edges):
    """Order (a, b) vertex-index edges into chains. Returns [(chain, cyclic)]."""
    adj = {}
    for a, b in edges:
        adj.setdefault(a, []).append(b)
        adj.setdefault(b, []).append(a)
    used = set()
    chains = []

    def key(a, b):
        return (a, b) if a < b else (b, a)

    # Start open chains at their ends first, then the remaining cycles.
    starts = [v for v, n in adj.items() if len(n) == 1] + list(adj)
    for start in starts:
        for nxt in adj[start]:
            if key(start, nxt) in used:
                continue
            chain = [start]
            prev, cur = start, nxt
            used.add(key(prev, cur))
            cyclic = False
            while True:
                if cur == start:
                    cyclic = True
                    break
                chain.append(cur)
                step = None
                for cand in adj[cur]:
                    if key(cur, cand) not in used:
                        step = cand
                        break
                if step is None:
                    break
                used.add(key(cur, step))
                prev, cur = cur, step
            chains.append((chain, cyclic))
    return chains


# ---------------------------------------------------------------------------
# 3. Lattice (flat, quad-only)
# ---------------------------------------------------------------------------

PATTERNS = (
    ("DIAMOND", "Diamond (expanded metal)",
     "Diamond cells; width and height are the two diagonals"),
    ("HEXAGON", "Hexagon (expanded metal)",
     "Hexagonal holes: a diamond whose nodes are stretched into straight bonds. Width and "
     "height are the long and short pitch; Strand Angle sets how long the bonds are"),
    ("SQUARE", "Square grid", "Rectangular cells; width and height are the cell sides"),
    ("PLAIN_WEAVE", "Plain weave", "Round wires, each going over one and under one"),
    ("TWILL_WEAVE", "Twill weave", "Over two, under two, shifted one wire per row (diagonal look)"),
    ("LOCK_CRIMP", "Lock crimp", "Straight wires with sharp locking crimps at every crossing"),
    ("INTER_CRIMP", "Inter-crimp", "Plain weave with an extra crimp between crossings"),
    ("PLAIN_DUTCH", "Plain dutch", "Thick straight warp wires, thin weft wires packed tight around them"),
    ("TWILL_DUTCH", "Twill dutch", "Dutch weave with a twill (over two, under two) weft"),
    ("STRANDED", "Stranded", "Plain weave of flat bundles of parallel wires"),
    ("WELDED", "Welded grid", "Straight round wires in two layers, welded where they cross"),
)

WOVEN_PATTERNS = {"PLAIN_WEAVE", "TWILL_WEAVE", "LOCK_CRIMP", "INTER_CRIMP",
                  "PLAIN_DUTCH", "TWILL_DUTCH", "STRANDED", "WELDED"}


def is_woven(pattern):
    return pattern in WOVEN_PATTERNS


def pattern_vectors(pattern, width, height):
    """The two lattice vectors spanning one cell."""
    if pattern == "SQUARE":
        return Vector((width, 0.0)), Vector((0.0, height))
    return Vector((width / 2, height / 2)), Vector((width / 2, -height / 2))


def hex_bond(width, height, angle):
    """Bond length of hexagonal expanded metal with pitches `width` (long)
    and `height` (short) whose strands run at `angle` to the long axis.
    0 when the strands can't be that steep (a plain diamond)."""
    if angle <= 0.0:
        return 0.0
    return max(0.0, width / 2 - (height / 2) / math.tan(angle))


def _angle(n0, n1):
    return math.acos(min(1.0, max(-1.0, n0.dot(n1))))


class Detail:
    """How many segments a rib (or a wire between two crossings) gets.

    FIXED: always `segments`.
    AUTO: from how much the surface bends under the span: one more segment
          per `angle` of bend, between `seg_min` and `seg_max`.
    WEIGHT: from a painted vertex group: weight 0 gives `seg_min`, weight 1
          gives `seg_max`.
    """

    def __init__(self, sheet, mode="FIXED", segments=3, seg_min=1, seg_max=4,
                 angle=math.radians(10.0)):
        self.sheet = sheet
        self.mode = mode
        self.fixed = max(1, int(segments))
        self.lo, self.hi = sorted((max(1, int(seg_min)), max(1, int(seg_max))))
        self.angle = max(float(angle), 1e-3)
        self._normals = {}
        self.spans = 0
        self.raised = 0

    @property
    def max_segments(self):
        return self.fixed if self.mode == "FIXED" else self.hi

    def _normal(self, p):
        n = self._normals.get(p)
        if n is None:
            n = self.sheet.to_surface(*p)[1]
            self._normals[p] = n
        return n

    def summary(self):
        """Short text on what the detail did, for the report and the panel."""
        if self.mode == "FIXED" or not self.spans:
            return f"{self.fixed} segments"
        pct = 100.0 * self.raised / self.spans
        return f"{self.lo}-{self.hi} segments, {pct:.0f}% above {self.lo}"

    def __call__(self, p0, p1):
        """Segment count for the flat span from p0 to p1."""
        n = self._count(p0, p1)
        self.spans += 1
        if n > self.lo:
            self.raised += 1
        return n

    def _count(self, p0, p1):
        if self.mode == "FIXED":
            return self.fixed
        pm = ((p0[0] + p1[0]) * 0.5, (p0[1] + p1[1]) * 0.5)
        if self.mode == "WEIGHT":
            w = max(self.sheet.weight(*p) for p in (p0, pm, p1))
            return int(round(self.lo + (self.hi - self.lo) * w))
        n0, nm, n1 = (self._normal(p) for p in (p0, pm, p1))
        bend = _angle(n0, nm) + _angle(nm, n1)
        return min(self.hi, max(self.lo, math.ceil(bend / self.angle - 1e-9)))


def inside_tolerance(sheet, rib_width):
    """Tolerance for FlatSheet.inside. The BVH stores single-precision floats,
    so a point inside a triangle can report a tiny non-zero distance that grows
    with the sheet's size; a too-strict tolerance dropped interior cells and
    left holes in the pattern."""
    u0, v0, u1, v1 = sheet.bounds
    return max(1e-3 * rib_width, 1e-6 * max(u1 - u0, v1 - v0))


def lattice_repeat(pattern, width, height, rotation=0.0):
    """Shortest lattice vector along +U (its length), or None when the
    rotated lattice has none: the pattern's repeat length around a ring."""
    a, b = _rotated_vectors(pattern, width, height, rotation)
    best = None
    for i in range(-8, 9):
        for j in range(-8, 9):
            if i == 0 and j == 0:
                continue
            w = a * i + b * j
            if w.x > 0.0 and abs(w.y) < 1e-6 * max(width, height) * 8:
                if best is None or w.x < best:
                    best = w.x
    return best


def _rotated_vectors(pattern, width, height, rotation):
    a, b = pattern_vectors(pattern, width, height)
    if rotation:
        c, s_ = math.cos(rotation), math.sin(rotation)
        a = Vector((a.x * c - a.y * s_, a.x * s_ + a.y * c))
        b = Vector((b.x * c - b.y * s_, b.x * s_ + b.y * c))
    return a, b


def build_lattice(sheet, pattern, width, height, rib_width, segments,
                  offset=(0.0, 0.0), max_faces=DEFAULT_FACE_LIMIT, detail=None,
                  rotation=0.0, period=None, rounding=0.0, round_segments=2,
                  hex_angle=0.0):
    """Return (flat_verts, quads, corner_flat) of the quad-only pattern
    covering the sheet. corner_flat holds every quad's corners in flat space
    (they differ from flat_verts across the seam of a periodic sheet).

    The lattice is made of nodes (one quad where ribs meet) and ribs (a strip
    one quad wide between two nodes). A rib only shares its two end edges with
    the nodes, so every rib can have its own number of segments along its
    length (from `detail`, or `segments`) without T-junctions.

    Cells touching the sheet are kept. Corners that fall outside are moved
    onto the sheet's border, so every rib ends flush with the edge instead of
    sticking out past it.

    With `period` (a PeriodicSheet's period), the lattice repeats every
    `period` along U: nodes one period apart are the same node, so the
    pattern closes on itself around a ring.

    With `rounding` (0 to 1), every hole gets rounded corners: a fillet
    patch fills each corner between two ribs, tangent to both at `rounding`
    times half the free rib length from the node. Equal tangent lengths give
    obtuse corners a large radius and sharp corners a small one, as on
    pressed expanded metal. The fillet's part of each rib gets its own
    segments, so the patches join the ribs without T-junctions.

    With `hex_angle`, every node is stretched into a straight bar (a bond)
    along the cell's long diagonal, just long enough that the strands run at
    that angle to it, turning diamond holes into hexagons (hexagonal
    expanded metal). The node is then two quads, and its top and bottom
    corners split in two.
    """
    a, b = _rotated_vectors(pattern, width, height, rotation)
    det = a.x * b.y - a.y * b.x
    area = abs(det)
    ws = rib_width * b.length / area
    wt = rib_width * a.length / area
    if ws >= 1.0 or wt >= 1.0:
        raise WireError("Rib width is too large for the cell size")
    segments = max(1, int(segments))
    ou, ov = offset
    hs, ht = ws / 2, wt / 2
    rounding = min(max(float(rounding), 0.0), 0.95)
    fp = max(1, int(round_segments)) if rounding > 0.0 else 0  # segments per half fillet
    # Fillet tangent length in lattice units along each rib axis.
    lf_s = rounding * 0.5 * (1.0 - ws)
    lf_t = rounding * 0.5 * (1.0 - wt)
    # Same length in flat units on both ribs, so arcs are true circles.
    # Half the bond, in lattice units along (1, 1) (the long diagonal a + b):
    # a strand then runs (1 - ws - 4 sig) * L/2 along and (1 - ws) * S/2
    # across, so its angle sets sig.
    sig = 0.0
    if hex_angle > 0.0:
        long_, short_ = (a + b).length, (a - b).length
        sig = max(0.0, (1.0 - ws) * (1.0 - short_ / (long_ * math.tan(hex_angle))) / 4.0)
    # Free rib length in flat units, between the node corners it joins.
    rib_s = ((1.0 - ws - 2 * sig) * a - (2 * sig) * b).length if sig else (1.0 - ws) * a.length
    rib_t = ((1.0 - wt - 2 * sig) * b - (2 * sig) * a).length if sig else (1.0 - wt) * b.length
    if sig and (1.0 - ws - 2 * sig <= 0.05 or 1.0 - wt - 2 * sig <= 0.05):
        raise WireError("The bond is too long for the cell size: use a steeper strand angle "
                        "or a narrower cell")
    lf_uv = min(lf_s * a.length, lf_t * b.length, rounding * 0.5 * min(rib_s, rib_t))
    frac_s = lf_uv / max(rib_s, 1e-12)
    frac_t = lf_uv / max(rib_t, 1e-12)

    def rail_f(i, n, lf):
        """Fraction along a rib of rail point i of n + 2 * fp."""
        if not fp:
            return i / n
        total = n + 2 * fp
        if i <= fp:
            return lf * i / fp
        if i >= total - fp:
            return 1.0 - lf * (total - i) / fp
        return lf + (1.0 - 2 * lf) * (i - fp) / n

    def to_st(u, v):
        u, v = u - ou, v - ov
        return (u * b.y - v * b.x) / det, (a.x * v - a.y * u) / det

    def uv_of(s, t):
        return a.x * s + b.x * t + ou, a.y * s + b.y * t + ov

    if period:
        s0, t0 = to_st(ou, ov)
        s1, t1 = to_st(ou + period, ov)
        dk, dm = round(s1 - s0), round(t1 - t0)
        if abs(s1 - s0 - dk) > 1e-4 or abs(t1 - t0 - dm) > 1e-4:
            raise WireError("Internal error: the ring length is not a whole number of cells")

        def shift_of(k, m):
            return math.floor(uv_of(k, m)[0] / period + 1e-9)
    else:
        dk = dm = 0

        def shift_of(k, m):
            return 0

    def canon(k, m):
        j = shift_of(k, m)
        return (k - j * dk, m - j * dm), j

    u0, v0, u1, v1 = sheet.bounds
    corners = [to_st(u, v) for u in (u0, u1) for v in (v0, v1)]
    smin = math.floor(min(c[0] for c in corners)) - 1
    smax = math.ceil(max(c[0] for c in corners)) + 1
    tmin = math.floor(min(c[1] for c in corners)) - 1
    tmax = math.ceil(max(c[1] for c in corners)) + 1

    sheet_area = sum(abs((t[1] - t[0]).cross(t[2] - t[0]).z) * 0.5 for t in sheet.tris_uv)
    # Top and bottom of every lattice quad, plus side walls.
    estimate = int(sheet_area / area * (2 * segments + 1 + 4 * fp + 2 * fp * fp) * 2.6)
    if estimate > max_faces:
        raise TooDense(estimate, max_faces)

    tol = inside_tolerance(sheet, rib_width)
    # Anything farther than this from a node centre belongs to no rib of it.
    reach = max(a.length, b.length) + rib_width

    st = {}           # vertex key -> lattice (s, t), in the first period
    inside_cache = {}

    def is_in(key):
        r = inside_cache.get(key)
        if r is None:
            r = sheet.inside(*uv_of(*st[key]), tol)
            inside_cache[key] = r
        return r

    def node_corner(k, m, ds, dt, axis=None):
        """(key, raw lattice coords) of one corner of node (k, m). With a
        bond, the left (0, 0) and right (1, 1) corners move out along the
        bar, and the top (1, 0) and bottom (0, 1) corners split into a
        left and a right copy; `axis` (the rib asking) picks the copy."""
        raw = (k + (hs if ds else -hs), m + (ht if dt else -ht))
        tag = ()
        if sig:
            if ds == dt:
                d = sig if ds else -sig
            else:
                # Ribs along s leave the top at its right end and reach the
                # bottom at its left end; ribs along t do the opposite.
                right = (axis == 0) == (ds == 1)
                d = sig if right else -sig
                tag = ("R" if right else "L",)
            raw = (raw[0] + d, raw[1] + d)
        (kc, mc), j = canon(k, m)
        key = ("n", kc, mc, ds, dt) + tag
        if key not in st:
            st[key] = (raw[0] - j * dk, raw[1] - j * dm)
        return key, raw

    def node_quad(k, m):
        if not sig:
            return [[node_corner(k, m, 0, 0), node_corner(k, m, 1, 0),
                     node_corner(k, m, 1, 1), node_corner(k, m, 0, 1)]]
        left, right = node_corner(k, m, 0, 0), node_corner(k, m, 1, 1)
        tl, tr = node_corner(k, m, 1, 0, axis=1), node_corner(k, m, 1, 0, axis=0)
        bl, br = node_corner(k, m, 0, 1, axis=0), node_corner(k, m, 0, 1, axis=1)
        return [[left, tl, br, bl], [tl, tr, right, br]]

    def _fillet_patch(k, m, ds, dt):
        """Quads filling the hole corner of node (k, m) in quadrant (ds, dt):
        between the rib along s (towards +s if ds else -s, on side dt) and
        the rib along t (towards +t if dt else -t, on side ds)."""
        es = rail_ends.get((k, m, 0, dt, 0) if ds else (k, m, 0, dt, 1))
        et = rail_ends.get((k, m, 1, ds, 0) if dt else (k, m, 1, ds, 1))
        if es is None or et is None:
            return []
        c_uv = Vector(uv_of(*es[0][1]))
        t1 = Vector(uv_of(*es[-1][1]))
        t2 = Vector(uv_of(*et[-1][1]))
        d1, d2 = (t1 - c_uv).normalized(), (t2 - c_uv).normalized()
        bis = d1 + d2
        if bis.length < 1e-9:
            return []
        bis.normalize()
        half = d1.angle(d2) / 2.0
        centre = c_uv + bis * (lf_uv / math.cos(half))
        r1, r2 = t1 - centre, t2 - centre
        sweep = r1.angle_signed(r2)  # the short way, through the corner side
        base_raw = es[0][1]
        (kc, mc), j = canon(k, m)

        def arc(x):
            ang = sweep * x
            c_, s_ = math.cos(-ang), math.sin(-ang)
            r = Vector((r1.x * c_ - r1.y * s_, r1.x * s_ + r1.y * c_))
            return centre + r

        def vert(i, jj, p_uv):
            key = ("f", kc, mc, ds, dt, i, jj)
            raw = to_st(*p_uv)
            if key not in st:
                st[key] = (raw[0] - j * dk, raw[1] - j * dm)
            return key, raw

        # Coons patch over corners C (0,0), T1 (fp,0), M (fp,fp), T2 (0,fp).
        side_a = [Vector(uv_of(*c[1])) for c in es]          # C -> T1
        side_b = [arc(0.5 * x / fp) for x in range(fp + 1)]  # T1 -> M
        side_c = [arc(1.0 - 0.5 * x / fp) for x in range(fp + 1)]  # T2 -> M
        side_d = [Vector(uv_of(*c[1])) for c in et]          # C -> T2
        grid = {}
        for i in range(fp + 1):
            for jj in range(fp + 1):
                if jj == 0:
                    grid[i, jj] = es[i]
                    continue
                if i == 0:
                    grid[i, jj] = et[jj]
                    continue
                x, y = i / fp, jj / fp
                p_uv = ((1 - y) * side_a[i] + y * side_c[i]
                        + (1 - x) * side_d[jj] + x * side_b[jj]
                        - ((1 - x) * (1 - y) * side_a[0] + x * (1 - y) * side_a[fp]
                           + x * y * side_b[fp] + (1 - x) * y * side_c[0]))
                grid[i, jj] = vert(i, jj, p_uv)
        quads_out = []
        for i in range(fp):
            for jj in range(fp):
                q = [grid[i, jj], grid[i + 1, jj], grid[i + 1, jj + 1], grid[i, jj + 1]]
                ps = [uv_of(*c[1]) for c in q]
                area2 = sum(ps[n_][0] * ps[(n_ + 1) % 4][1] - ps[(n_ + 1) % 4][0] * ps[n_][1]
                            for n_ in range(4))
                quads_out.append(q if area2 * det > 0 else q[::-1])
        return quads_out

    kept = []
    kept_nodes = set()
    near = set()
    rail_ends = {}  # (node k, m, axis, side, at end) -> rail points leaving the node
    for k in range(smin, smax + 1):
        for m in range(tmin, tmax + 1):
            if shift_of(k, m) != 0:
                continue  # another period's copy of a node handled here
            c0 = uv_of(k, m)
            if not sheet.inside(*c0, reach):
                continue
            near.add((k, m))
            for axis in (0, 1):
                k1, m1 = (k + 1, m) if axis == 0 else (k, m + 1)
                n = segments if detail is None else max(1, int(detail(c0, uv_of(k1, m1))))
                rails = []
                total = n + 2 * fp
                for side in (0, 1):
                    rail = []
                    rail_ends_raw = (
                        (node_corner(k, m, 1, side, axis) if axis == 0
                         else node_corner(k, m, side, 1, axis))[1],
                        (node_corner(k1, m1, 0, side, axis) if axis == 0
                         else node_corner(k1, m1, side, 0, axis))[1])
                    for i in range(total + 1):
                        if i == 0:
                            corner = (node_corner(k, m, 1, side, axis) if axis == 0
                                      else node_corner(k, m, side, 1, axis))
                        elif i == total:
                            corner = (node_corner(k1, m1, 0, side, axis) if axis == 0
                                      else node_corner(k1, m1, side, 0, axis))
                        else:
                            key = ("r", axis, k, m, i, side)
                            f = rail_f(i, n, frac_s if axis == 0 else frac_t)
                            r0_ = rail_ends_raw[0]
                            r1_ = rail_ends_raw[1]
                            raw = (r0_[0] + (r1_[0] - r0_[0]) * f,
                                   r0_[1] + (r1_[1] - r0_[1]) * f)
                            st[key] = raw
                            corner = (key, raw)
                        rail.append(corner)
                    rails.append(rail)
                    if fp:
                        rail_ends[(k, m, axis, side, 0)] = rail[:fp + 1]
                        (kc1, mc1), j1 = canon(k1, m1)
                        rail_ends[(kc1, mc1, axis, side, 1)] = [
                            (key_, (raw_[0] - j1 * dk, raw_[1] - j1 * dm))
                            for key_, raw_ in rail[::-1][:fp + 1]]
                r0, r1 = rails
                for i in range(total):
                    q = [r0[i], r0[i + 1], r1[i + 1], r1[i]]
                    if any(is_in(c[0]) for c in q):
                        kept.append(q)
                        # Never let two ribs touch only at a corner: keep the
                        # node at the end of every kept rib piece.
                        if i == 0:
                            kept_nodes.add((k, m))
                        if i == total - 1:
                            kept_nodes.add(canon(k1, m1)[0])
    for (k, m) in near:
        qs = node_quad(k, m)
        if (k, m) in kept_nodes or any(is_in(c[0]) for q in qs for c in q):
            kept.extend(qs)
    for (k, m) in kept_nodes - near:
        kept.extend(node_quad(k, m))
    if fp:
        for (k, m) in kept_nodes | near:
            for ds in (0, 1):
                for dt in (0, 1):
                    if sig and ds != dt:
                        continue  # a bond's straight edge: no corner to round
                    for q in _fillet_patch(k, m, ds, dt):
                        if any(is_in(c[0]) for c in q):
                            kept.append(q)
    if not kept:
        raise WireError("The pattern cells are larger than the surface")

    # Final flat position of every lattice point used: inside points stay,
    # outside points snap to the nearest point of the border.
    pos = {}

    def position(key):
        p = pos.get(key)
        if p is None:
            p = uv_of(*st[key])
            if not is_in(key):
                p, _ = sheet.nearest(*p)
            pos[key] = p
        return p

    def corner_flat(key, raw):
        # The canonical position, moved to where this quad sees the corner.
        p = position(key)
        cu, cv = uv_of(*st[key])
        ru, rv = uv_of(*raw)
        return (p[0] + ru - cu, p[1] + rv - cv)

    def quad_area(ps):
        return 0.5 * abs(sum(ps[k][0] * ps[(k + 1) % 4][1] - ps[(k + 1) % 4][0] * ps[k][1]
                             for k in range(4)))

    index = {}
    verts = []
    quads = []
    corners_out = []
    for q in kept:
        ps = [corner_flat(*c) for c in q]
        full = quad_area([uv_of(*c[1]) for c in q])
        if full <= 0.0 or quad_area(ps) < 0.15 * full:
            continue  # cell almost entirely outside: drop the sliver
        if any(math.dist(ps[k], ps[(k + 1) % 4]) < tol for k in range(4)):
            continue
        ids = []
        for (key, _raw) in q:
            n = index.get(key)
            if n is None:
                n = len(verts)
                index[key] = n
                verts.append(position(key))
            ids.append(n)
        if len(set(ids)) < 4:
            continue  # a cell meeting itself around a very short ring
        quads.append(tuple(ids))
        corners_out.append(ps)
    if not quads:
        raise WireError("The pattern cells are larger than the surface")
    _split_corner_contacts(verts, quads)
    return verts, quads, corners_out


def _split_corner_contacts(verts, quads):
    """Where cells touch only at a corner (after border clean-up), give each
    touching piece its own copy of that vertex, so the extruded solid stays
    manifold. Edits `verts` and `quads` in place."""
    vert_faces = {}
    for fi, q in enumerate(quads):
        for v in q:
            vert_faces.setdefault(v, []).append(fi)
    for v, faces in vert_faces.items():
        if len(faces) < 2:
            continue
        # Group the faces around v that share an edge through v.
        groups = []
        remaining = set(faces)
        while remaining:
            seed = remaining.pop()
            group, stack = {seed}, [seed]
            while stack:
                f = stack.pop()
                q = quads[f]
                k = q.index(v)
                nbrs = {q[k - 1], q[(k + 1) % 4]}
                for g in list(remaining):
                    qg = quads[g]
                    kg = qg.index(v)
                    if nbrs & {qg[kg - 1], qg[(kg + 1) % 4]}:
                        remaining.discard(g)
                        group.add(g)
                        stack.append(g)
            groups.append(group)
        for group in groups[1:]:
            nv = len(verts)
            verts.append(verts[v])
            for f in group:
                quads[f] = tuple(nv if x == v else x for x in quads[f])


def build_band(sheet, width, step):
    """A quad strip of `width` running inward along the sheet's open border."""
    verts, quads = [], []
    for pts, cyclic in sheet.boundary:
        pts = _resample_2d(pts, cyclic, step)
        n = len(pts)
        if n < 3:
            continue
        pts = _smooth_2d(pts, cyclic, 2)
        normals = []
        for i in range(n):
            if cyclic:
                p0, p1 = pts[i - 1], pts[(i + 1) % n]
            else:
                p0, p1 = pts[max(i - 1, 0)], pts[min(i + 1, n - 1)]
            tx, ty = p1[0] - p0[0], p1[1] - p0[1]
            ln = math.hypot(tx, ty) or 1.0
            normals.append((-ty / ln, tx / ln))
        votes = 0
        probe = width * 0.25
        for p, nn in zip(pts, normals):
            inside = sheet.inside(p[0] + nn[0] * probe, p[1] + nn[1] * probe, probe * 1e-3)
            votes += 1 if inside else -1
        sign = 1.0 if votes >= 0 else -1.0
        base = len(verts)
        for p, nn in zip(pts, normals):
            verts.append(p)
            verts.append((p[0] + sign * nn[0] * width, p[1] + sign * nn[1] * width))
        count = n if cyclic else n - 1
        for i in range(count):
            i2 = (i + 1) % n
            quads.append((base + 2 * i, base + 2 * i2, base + 2 * i2 + 1, base + 2 * i + 1))
    if not quads:
        return None, None
    return verts, quads


def _resample_2d(pts, cyclic, step):
    seq = list(pts) + ([pts[0]] if cyclic else [])
    lengths = [math.dist(seq[i], seq[i + 1]) for i in range(len(seq) - 1)]
    total = sum(lengths)
    if total <= 0.0:
        return list(pts)
    count = max(3, int(round(total / step)))
    out = []
    targets = [total * k / count for k in range(count + (0 if cyclic else 1))]
    acc, seg = 0.0, 0
    for t in targets:
        while seg < len(lengths) - 1 and acc + lengths[seg] < t:
            acc += lengths[seg]
            seg += 1
        f = 0.0 if lengths[seg] == 0 else (t - acc) / lengths[seg]
        f = min(max(f, 0.0), 1.0)
        p, q = seq[seg], seq[seg + 1]
        out.append((p[0] + (q[0] - p[0]) * f, p[1] + (q[1] - p[1]) * f))
    return out


def _smooth_2d(pts, cyclic, iterations):
    n = len(pts)
    for _ in range(iterations):
        new = []
        for i in range(n):
            if not cyclic and (i == 0 or i == n - 1):
                new.append(pts[i])
                continue
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % n]
            new.append(((a[0] + 2 * b[0] + c[0]) / 4, (a[1] + 2 * b[1] + c[1]) / 4))
        pts = new
    return pts


# ---------------------------------------------------------------------------
# 4. Wrap and extrude
# ---------------------------------------------------------------------------

def rib_lift(flat_verts, pattern, width, height, rib_width, offset=(0.0, 0.0),
             rotation=0.0, tilt=0.0):
    """Per-vertex shift along the surface normal that tilts every strand of
    expanded metal by `tilt` (radians), like louvres: the strands are turned
    so their tops face the same way (along the cell height), which is what
    makes real expanded metal glint. Smooth across rib/node joins."""
    if not tilt:
        return None
    a, b = _rotated_vectors(pattern, width, height, rotation)
    det = a.x * b.y - a.y * b.x
    area = abs(det)
    hs = rib_width * b.length / area / 2
    ht = rib_width * a.length / area / 2
    d = Vector((-math.sin(rotation), math.cos(rotation)))
    ad, bd = a.dot(d), b.dot(d)
    k = math.tan(tilt)
    ou, ov = offset

    def part(x, h):
        x -= round(x)
        ax = abs(x)
        if ax <= h:
            return x
        # Fade out past the rib edge, so a rib's far side doesn't jump.
        return math.copysign(h * max(0.0, 1.0 - (ax - h) / h), x)

    out = []
    for u, v in flat_verts:
        u, v = u - ou, v - ov
        s_ = (u * b.y - v * b.x) / det
        t_ = (a.x * v - a.y * u) / det
        out.append(k * (part(s_, hs) * ad + part(t_, ht) * bd))
    return out


def _cross2(a, b, c):
    """Turn at b going a -> b -> c: positive for a left (convex) turn."""
    return (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])


def _round_profile(depth, radius, sides):
    """(inset, height) points across a strand's side, from the bottom face's
    edge to the top face's edge: a quarter circle at the bottom, a straight
    wall, and a quarter circle at the top."""
    if radius <= 0.0:
        return [(0.0, 0.0), (0.0, depth)]
    radius = min(radius, depth / 2)
    sides = max(1, int(sides))
    pts = []
    for j in range(sides + 1):
        b = math.pi / 2 * j / sides
        pts.append((radius - radius * math.sin(b), radius - radius * math.cos(b)))
    if depth - 2 * radius > depth * 1e-3:
        pts.append((0.0, depth - radius))
    for j in range(1, sides + 1):
        g = math.pi / 2 * j / sides
        pts.append((radius - radius * math.cos(g), depth - radius + radius * math.sin(g)))
    return pts


def wrap_and_solidify(sheet, flat_verts, quads, depth, offset, uv_scale=1.0,
                      name="Wire Mesh", corner_flat=None, lift=None,
                      round_radius=0.0, round_sides=2):
    """Map flat vertices onto the surface and extrude them to a closed solid.

    `offset` is the distance of the bottom face from the surface along the
    normal (use -depth/2 to centre the ribs on the surface). `corner_flat`
    gives each quad's corners in flat space when they differ from
    `flat_verts` (across the seam of a periodic sheet).

    With `round_radius`, the strands' outer edges are rounded in the mesh
    itself: border vertices of the top and bottom faces move inward by the
    radius, and the side wall becomes quarter circles of `round_sides`
    segments joined by a straight part.
    """
    if corner_flat is None:
        corner_flat = [[flat_verts[x] for x in q] for q in quads]
    # Give every quad the same (counter-clockwise) winding in flat space.
    oriented, oriented_flat = [], []
    for q, ps in zip(quads, corner_flat):
        area2 = sum(ps[k][0] * ps[(k + 1) % 4][1] - ps[(k + 1) % 4][0] * ps[k][1]
                    for k in range(4))
        if area2 >= 0.0:
            oriented.append(q)
            oriented_flat.append(list(ps))
        else:
            oriented.append(tuple(reversed(q)))
            oriented_flat.append(list(reversed(ps)))
    quads = oriented

    # Boundary edges of the flat quad mesh get side walls.
    edge_count = {}
    for q in quads:
        for k in range(4):
            a, b = q[k], q[(k + 1) % 4]
            key = (a, b) if a < b else (b, a)
            edge_count[key] = edge_count.get(key, 0) + 1

    profile = _round_profile(depth, round_radius, round_sides)
    inward = {}
    if len(profile) > 2:
        # Inward direction of every border vertex in flat space: the sum of
        # its border edges' inward normals (quads wind counter-clockwise, so
        # the solid is on the left), lengthened at corners like a miter.
        normals = {}
        for q, ps in zip(quads, oriented_flat):
            for k in range(4):
                a, b = q[k], q[(k + 1) % 4]
                key = (a, b) if a < b else (b, a)
                if edge_count[key] != 1:
                    continue
                dx, dy = ps[(k + 1) % 4][0] - ps[k][0], ps[(k + 1) % 4][1] - ps[k][1]
                ln = math.hypot(dx, dy)
                if ln <= 0.0:
                    continue
                nrm = (-dy / ln, dx / ln)
                for vtx in (a, b):
                    normals.setdefault(vtx, []).append(nrm)
        for vtx, ns in normals.items():
            sx = sum(x for x, _ in ns)
            sy = sum(y for _, y in ns)
            ln = math.hypot(sx, sy)
            if ln < 1e-9:
                # A spike: no inward side. It still gets its rings, unmoved,
                # so the side wall stays closed.
                inward[vtx] = (0.0, 0.0)
                continue
            dx, dy = sx / ln, sy / ln
            cos_half = min(dx * x + dy * y for x, y in ns)
            scale = 1.0 / max(cos_half, 0.5)  # at most twice as far at sharp corners
            inward[vtx] = (dx * scale, dy * scale)
        # Where the mesh is narrower than the rounding (node tips, rounded
        # hole corners), shorten that vertex's inset so it stops short of the
        # next row of vertices instead of folding over it.
        radius_in = profile[0][0]
        for (a, b), c in edge_count.items():
            if c == 1:
                continue
            for i, j in ((a, b), (b, a)):
                d = inward.get(i)
                if d is None:
                    continue
                pi, pj = flat_verts[i], flat_verts[j]
                ln = math.hypot(*d)
                if ln == 0.0:
                    continue
                reach = ((pj[0] - pi[0]) * d[0] + (pj[1] - pi[1]) * d[1]) / ln
                if reach <= 0.0:
                    continue
                room = reach * (0.45 if j in inward else 0.8)
                if room < radius_in * ln:
                    k = room / (radius_in * ln)
                    inward[i] = (d[0] * k, d[1] * k)
        # Then make sure no face turns over: halve the insets of any face that
        # would turn over or all but vanish, a few rounds at most.
        touched = [qi for qi, q in enumerate(quads) if any(x in inward for x in q)]
        for _ in range(6):
            shrink = set()
            for qi in touched:
                q, ps = quads[qi], oriented_flat[qi]
                moved = []
                for x, p0 in zip(q, ps):
                    d = inward.get(x)
                    moved.append((p0[0] + d[0] * radius_in, p0[1] + d[1] * radius_in)
                                 if d is not None else p0)
                before = sum(ps[k][0] * ps[(k + 1) % 4][1] - ps[(k + 1) % 4][0] * ps[k][1]
                             for k in range(4))
                after = sum(moved[k][0] * moved[(k + 1) % 4][1]
                            - moved[(k + 1) % 4][0] * moved[k][1] for k in range(4))
                if after < 0.05 * before or any(
                        _cross2(moved[k - 1], moved[k], moved[(k + 1) % 4]) <= 0.0
                        and _cross2(ps[k - 1], ps[k], ps[(k + 1) % 4]) > 0.0
                        for k in range(4)):
                    shrink.update(x for x in q if x in inward)
            if not shrink:
                break
            for x in shrink:
                d = inward[x]
                inward[x] = (d[0] * 0.5, d[1] * 0.5)

    def place(i, inset, height):
        u, v = flat_verts[i]
        d = inward.get(i)
        if d is not None and inset > 0.0:
            u, v = u + d[0] * inset, v + d[1] * inset
        p, n = sheet.to_surface(u, v)
        o = offset + (lift[i] if lift is not None else 0.0)
        return p + n * (o + height)

    bottom, top = [], []
    r_face = profile[0][0]
    for i in range(len(flat_verts)):
        bottom.append(place(i, r_face, 0.0))
        top.append(place(i, r_face, depth))
    nv = len(flat_verts)
    verts = bottom + top
    # Extra rings of the rounded side wall, for border vertices only.
    rings = [None]
    for inset, height in profile[1:-1]:
        ring = {}
        for i in inward:
            ring[i] = len(verts)
            verts.append(place(i, inset, height))
        rings.append(ring)
    rings.append(None)
    heights = [0.0]
    for j in range(1, len(profile)):
        heights.append(heights[-1] + math.dist(profile[j - 1], profile[j]))

    def ring_index(j, i):
        if j == 0:
            return i
        if j == len(profile) - 1:
            return nv + i
        return rings[j].get(i, i if profile[j][1] < depth / 2 else nv + i)

    faces, face_uv = [], []
    for q, ps in zip(quads, oriented_flat):
        faces.append(tuple(nv + x for x in q))                     # top
        face_uv.append(list(ps))
        faces.append(tuple(reversed(q)))                            # bottom
        face_uv.append(list(reversed(ps)))
        for k in range(4):
            a, b = q[k], q[(k + 1) % 4]
            key = (a, b) if a < b else (b, a)
            if edge_count[key] == 1:
                ua, ub = ps[k], ps[(k + 1) % 4]
                length = math.hypot(ub[0] - ua[0], ub[1] - ua[1])
                for j in range(len(profile) - 1):                  # side
                    a0, b0 = ring_index(j, a), ring_index(j, b)
                    a1, b1 = ring_index(j + 1, a), ring_index(j + 1, b)
                    if len({a0, b0, b1, a1}) < 4:
                        continue
                    faces.append((a0, b0, b1, a1))
                    face_uv.append([(0.0, heights[j]), (length, heights[j]),
                                    (length, heights[j + 1]), (0.0, heights[j + 1])])

    # Make the top faces point away from the surface: a vote over a spread
    # of quads, so one odd quad (on a seam or a fold) can't turn it inside out.
    votes = 0.0
    step = max(1, len(quads) // 400)
    for q in quads[::step]:
        p0, p1, p2 = (top[q[0]], top[q[1]], top[q[2]])
        _, n_ref = sheet.to_surface(*flat_verts[q[0]])
        votes += 1.0 if (p1 - p0).cross(p2 - p0).dot(n_ref) >= 0.0 else -1.0
    if votes < 0.0:
        faces = [tuple(reversed(f)) for f in faces]
        face_uv = [list(reversed(f)) for f in face_uv]

    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(v) for v in verts], [], faces)
    _mark_bevel_edges(me, [e for (a, b), c in edge_count.items() if c == 1
                           for e in ((nv + a, nv + b), (a, b))])
    uv = me.uv_layers.new(name="UVMap")
    flat_uv = [c / uv_scale for f in face_uv for p in f for c in p]
    uv.data.foreach_set("uv", flat_uv)
    fix_uv_mirroring(me)
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.set_sharp_from_angle(angle=math.radians(40.0 if len(profile) <= 2 else 60.0))
    me.validate(clean_customdata=False)
    me.update()
    return me


BEVEL_ATTR = "bevel_weight_edge"   # Blender's own bevel weight attribute
BEVEL_MODIFIER = "Wire Bevel"


def _mark_bevel_edges(me, edges):
    """Give the ribs' outer edges (top and bottom) a bevel weight of 1, so a
    Bevel modifier limited to weights rounds only those (always quads)."""
    if not edges:
        return
    want = {(a, b) if a < b else (b, a) for a, b in edges}
    n = len(me.edges)
    vs = [0] * (2 * n)
    me.edges.foreach_get("vertices", vs)
    weights = [0.0] * n
    for i in range(n):
        a, b = vs[2 * i], vs[2 * i + 1]
        if ((a, b) if a < b else (b, a)) in want:
            weights[i] = 1.0
    attr = me.attributes.get(BEVEL_ATTR) or me.attributes.new(BEVEL_ATTR, "FLOAT", "EDGE")
    attr.data.foreach_set("value", weights)


def apply_bevel(wire):
    """Add, update or remove the wire's bevel modifier to match its settings.
    Cheap, so it runs live while the Bevel values change."""
    s = wire.wire_mesh
    mod = wire.modifiers.get(BEVEL_MODIFIER)
    src = s.source
    upm = units_per_mm(src, getattr(s, "units", "AUTO"))[0] if src is not None else 0.001
    # Strand rounding is built into the mesh now; this modifier is only for
    # the older Bevel setting, still honoured in files that use it.
    width_mm = s.bevel_width
    segments = s.bevel_segments
    if (width_mm <= 0.0 or is_woven(s.pattern) or wire.data is None
            or BEVEL_ATTR not in wire.data.attributes):
        if mod is not None:
            wire.modifiers.remove(mod)
        return
    if mod is None:
        mod = wire.modifiers.new(BEVEL_MODIFIER, "BEVEL")
        mod.limit_method = "WEIGHT"
        mod.miter_outer = "MITER_ARC"
        mod.use_clamp_overlap = True
    mod.width = width_mm * upm * 0.999  # a hair under half, so opposite rounds don't meet
    mod.segments = segments


def fix_uv_mirroring(me):
    """Make every face's UVs read the right way round from the outside.

    A face is mirrored when its UV winding runs against its 3D winding (text
    in a texture would read backwards). Those faces get their U flipped,
    which keeps the real-size scale. Returns the number of faces fixed.
    """
    import numpy as np

    uv_layer = me.uv_layers.active
    if uv_layer is None or not me.polygons:
        return 0
    n_loops = len(me.loops)
    co = np.empty(len(me.vertices) * 3, dtype=np.float64)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    lv = np.empty(n_loops, dtype=np.int64)
    me.loops.foreach_get("vertex_index", lv)
    uv = np.empty(n_loops * 2, dtype=np.float64)
    uv_layer.data.foreach_get("uv", uv)
    uv = uv.reshape(-1, 2)
    start = np.empty(len(me.polygons), dtype=np.int64)
    me.polygons.foreach_get("loop_start", start)
    total = np.empty(len(me.polygons), dtype=np.int64)
    me.polygons.foreach_get("loop_total", total)

    # Area-weighted UV winding over the face's fan (works for any n-gon).
    det = np.zeros(len(start))
    for k in range(1, int(total.max()) - 1):
        ok = total > k + 1
        i0, i1, i2 = start[ok], start[ok] + k, start[ok] + k + 1
        d1, d2 = uv[i1] - uv[i0], uv[i2] - uv[i0]
        det[ok] += d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]
    bad = np.nonzero(det < 0.0)[0]
    if len(bad) == 0:
        return 0
    loops = np.concatenate([np.arange(start[f], start[f] + total[f]) for f in bad])
    uv[loops, 0] *= -1.0
    uv_layer.data.foreach_set("uv", uv.ravel())
    return len(bad)


# ---------------------------------------------------------------------------
# 5. Frame
# ---------------------------------------------------------------------------

def boundary_loops(bm):
    """Ordered world-space point loops along the region's open boundary."""
    edges = {e for e in bm.edges if e.is_boundary}
    loops = []
    while edges:
        e = edges.pop()
        v_start, v = e.verts
        chain = [v_start.co.copy(), v.co.copy()]
        cyclic = False
        while True:
            nxt = None
            for e2 in v.link_edges:
                if e2 in edges:
                    nxt = e2
                    break
            if nxt is None:
                break
            edges.discard(nxt)
            v = nxt.other_vert(v)
            if v is v_start:
                cyclic = True
                break
            chain.append(v.co.copy())
        loops.append((chain, cyclic))
    return loops


def _smooth_loop(pts, cyclic, iterations=4):
    n = len(pts)
    for _ in range(iterations):
        new = []
        for i in range(n):
            if not cyclic and (i == 0 or i == n - 1):
                new.append(pts[i])
                continue
            new.append((pts[i - 1] + pts[i] * 2.0 + pts[(i + 1) % n]) / 4.0)
        pts = new
    return pts


def build_frame(bm, radius, sides=8, name="Wire Frame", min_points=6):
    """A quad-only round tube along every open boundary loop of the region."""
    loops = [l for l in boundary_loops(bm) if len(l[0]) >= min_points]
    if not loops:
        return None
    cu = bpy.data.curves.new(name, "CURVE")
    cu.dimensions = "3D"
    cu.twist_mode = "MINIMUM"
    cu.bevel_mode = "ROUND"
    cu.bevel_depth = radius
    cu.bevel_resolution = max(0, sides // 2 - 2)
    cu.use_fill_caps = False
    for pts, cyclic in loops:
        pts = _smooth_loop(pts, cyclic)
        sp = cu.splines.new("POLY")
        sp.points.add(len(pts) - 1)
        for p, co in zip(sp.points, pts):
            p.co = (co.x, co.y, co.z, 1.0)
        sp.use_cyclic_u = cyclic
    ob = bpy.data.objects.new(name, cu)
    bpy.context.scene.collection.objects.link(ob)
    try:
        dg = bpy.context.evaluated_depsgraph_get()
        dg.update()
        me = bpy.data.meshes.new_from_object(ob.evaluated_get(dg))
    finally:
        bpy.data.objects.remove(ob)
        bpy.data.curves.remove(cu)
    me.name = name
    fix_uv_mirroring(me)
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.update()
    return me


# ---------------------------------------------------------------------------
# Top level
# ---------------------------------------------------------------------------

def units_per_mm(obj, mode="AUTO", scene=None):
    """Blender units per millimetre for `obj`, and a short label.

    SCENE trusts the scene's unit scale (1 unit = 1 m by default). MM means
    the object was modelled or imported with 1 unit per millimetre. AUTO uses
    the scene scale unless that would make the object larger than 20 m, which
    almost always means a millimetre import (common with CAD and STEP files).
    """
    scene = scene or bpy.context.scene
    scale_length = scene.unit_settings.scale_length or 1.0
    scene_upm = 0.001 / scale_length
    if mode == "MM":
        return 1.0, "1 unit = 1 mm"
    if mode == "SCENE":
        return scene_upm, "scene units"
    corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    size = max((max(c[i] for c in corners) - min(c[i] for c in corners)) for i in range(3))
    size_m = size * scale_length
    if size_m > 20.0:
        return 1.0, "detected 1 unit = 1 mm"
    if size_m < 0.002 and size >= 0.01:
        # The scene says mm, but the object is clearly modelled in metres.
        return 0.001, "detected 1 unit = 1 m"
    return scene_upm, "scene units"


class _Scaled:
    """The settings with every millimetre value converted to Blender units,
    and the pattern scale applied to the pattern sizes."""

    MM_FIELDS = ("seam_gap", "cell_width", "cell_height", "rib_width", "rib_depth",
                 "surface_gap", "frame_radius", "merge_distance", "band_width",
                 "band_thickness", "trim_distance", "offset_x", "offset_y",
                 "weft_diameter", "strand_radius")
    SCALED_FIELDS = ("cell_width", "cell_height", "rib_width", "weft_diameter")

    def __init__(self, settings, upm):
        self._s = settings
        self._upm = upm

    def __getattr__(self, name):
        value = getattr(self._s, name)
        if name in self.MM_FIELDS:
            value = value * self._upm
            if name in self.SCALED_FIELDS:
                value *= getattr(self._s, "pattern_scale", 100.0) / 100.0
        return value


def object_size_mm(obj, mode="AUTO"):
    """World bounding-box size of `obj` in millimetres, and the units label."""
    upm, label = units_per_mm(obj, mode)
    corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    dims = [(max(c[i] for c in corners) - min(c[i] for c in corners)) / upm for i in range(3)]
    return dims, label


class Result:
    """Meshes built by `generate`, plus statistics."""

    def __init__(self):
        self.wire_mesh = None
        self.edge_mesh = None
        self.faces = 0
        self.non_quads = 0
        self.seconds = 0.0
        self.units_label = ""
        self.detail_info = ""
        self.notes = []


def generate(obj, settings):
    """Run the whole pipeline for `obj` and return a `Result` with new meshes.

    `settings` is any object with the WireMeshSettings attributes; sizes are
    in millimetres. Objects are created or updated by the caller.
    """
    t0 = time.perf_counter()
    if obj is None or obj.type != "MESH":
        raise WireError("Select a mesh object")
    upm, units_label = units_per_mm(obj, getattr(settings, "units", "AUTO"))
    s = _Scaled(settings, upm)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    trim = s.trim_distance if s.trim_top else None
    detail_mode = getattr(s, "detail_mode", "FIXED")
    weight_group = None
    if detail_mode == "WEIGHT":
        weight_group = s.detail_group.strip()
        if not weight_group:
            raise WireError("Pick the vertex group that holds the painted detail")
    res = Result()
    bm = extract_region(obj, depsgraph, s.region_mode, s.material_name,
                        s.side_mode, s.merge_distance, trim, weight_group, res.notes,
                        getattr(s, "trim_axis", "AUTO"), getattr(s, "seam_gap", 0.0))
    max_faces = int(getattr(s, "face_limit", DEFAULT_FACE_LIMIT / 1e6) * 1e6)
    from . import wrap  # imported here: wrap imports from core
    woven = is_woven(s.pattern)
    detail = Detail(None, detail_mode, s.segments,
                    getattr(s, "segments_min", 1), getattr(s, "segments_max", 4),
                    getattr(s, "detail_angle", math.radians(10.0)))
    wires, edges = [], []
    try:
        up = trim_up_axis(bm, obj, getattr(s, "trim_axis", "AUTO"))
        wrap_on = getattr(s, "wrap_mode", "AUTO") in ("AUTO", "ALL")
        cups = getattr(s, "wrap_mode", "AUTO") == "ALL"
        repeat, why_not = _wrap_repeat(s, woven)
        if wrap_on and repeat is None:
            wrap_on = False
        parts = wrap.split_parts(bm, up, wrap_on, repeat if wrap_on else None, cups)
        if why_not and any(kind == "RING" for kind, _ in parts):
            res.notes.append(why_not)
        total_area = sum(f.calc_area() for f in bm.faces) or 1.0
        for kind, faces in parts:
            part = wrap.sub_bmesh(bm, faces)
            try:
                share = sum(f.calc_area() for f in part.faces) / total_area
                limit = max(1000, int(max_faces * share * 1.5))
                sheet, lattice_rot, notes = _part_sheet(wrap, part, kind, s, up, repeat)
                res.notes.extend(n for n in notes if n not in res.notes)
                detail.sheet = sheet
                detail._normals = {}
                try:
                    wire = _build_part(sheet, s, detail, woven, lattice_rot,
                                       f"{obj.name} Wire", limit)
                except TooDense as exc:
                    # Report for the whole object against the user's limit.
                    raise TooDense(int(exc.estimate / max(share, 1e-6)), max_faces) from None
                if wire is not None:
                    wires.append(wire)
                edge = _build_edge(sheet, part, s, f"{obj.name} Edge")
                if edge is not None:
                    edges.append(edge)
            finally:
                part.free()
        if not wires:
            raise WireError("No pattern fits on the surface. Use a smaller cell size.")
        if sum(len(w.polygons) for w in wires) > max_faces:
            raise TooDense(sum(len(w.polygons) for w in wires), max_faces)
        res.wire_mesh = _join_meshes(wires, f"{obj.name} Wire")
        res.edge_mesh = _join_meshes(edges, f"{obj.name} Edge") if edges else None
    except TooDense as exc:
        for m in wires + edges:
            if m.name in bpy.data.meshes:
                bpy.data.meshes.remove(m)
        raise WireError(_too_dense_message(exc, getattr(settings, "pattern_scale", 100.0))) from None
    except BaseException:
        for m in wires + edges:
            if m.name in bpy.data.meshes:
                bpy.data.meshes.remove(m)
        raise
    finally:
        bm.free()
    res.faces = len(res.wire_mesh.polygons)
    res.non_quads = sum(1 for p in res.wire_mesh.polygons if p.loop_total != 4)
    res.seconds = time.perf_counter() - t0
    res.units_label = units_label
    res.detail_info = detail.summary()
    return res


def _wrap_repeat(s, woven):
    """(repeat length around a ring, note) for the pattern; repeat is None
    when the pattern can't be wrapped around and a flat sheet is used."""
    if woven:
        from . import weave
        order = weave.SPECS[s.pattern]["order"]
        if s.pattern_rotation:
            return None, ("Basket Wrap is off because woven patterns can't be rotated "
                          "around a ring. Set Rotation to 0 to use it.")
        return s.cell_width * {"TWILL": 4, "WELDED": 1}.get(order, 2), ""
    rep = lattice_repeat(s.pattern, s.cell_width, s.cell_height, s.pattern_rotation)
    if rep is None:
        return None, ("Basket Wrap is off because this Rotation doesn't repeat around a "
                      "ring. Use 0 or 90 degrees to use it.")
    return rep, ""


def _part_sheet(wrap, part, kind, s, up, repeat):
    """(sheet, rotation left for the lattice, notes) for one part."""
    if kind == "PLANE":
        sheet = flatten_cached(part, s.unwrap_iterations, rotation=s.pattern_rotation)
        return wrap.anchor_sheet(sheet, part, up, s.pattern_rotation), 0.0, []
    if kind == "RING" and repeat is not None:
        sheet, notes = wrap.ring_sheet_cached(part, up, repeat)
        return sheet, s.pattern_rotation, notes
    return flatten_cached(part, s.unwrap_iterations, rotation=s.pattern_rotation), 0.0, []


def _build_part(sheet, s, detail, woven, rotation, name, max_faces):
    period = getattr(sheet, "period", None)
    if woven:
        from . import weave  # imported here: weave imports from core
        return weave.build_weave(
            sheet, s.pattern, s.cell_width, s.cell_height, s.rib_width,
            s.weft_diameter, s.strand_count, s.wire_sides, detail,
            relief=(s.mode == "RELIEF"), gap=s.surface_gap,
            offset=(s.offset_x, s.offset_y), name=name, max_faces=max_faces,
            period=period)
    try:
        flat_verts, quads, corners = build_lattice(
            sheet, s.pattern, s.cell_width, s.cell_height, s.rib_width,
            detail.max_segments, offset=(s.offset_x, s.offset_y), detail=detail,
            max_faces=max_faces, rotation=rotation, period=period,
            rounding=getattr(s, "corner_round", 0.0) / 100.0,
            round_segments=getattr(s, "corner_segments", 2),
            hex_angle=getattr(s, "strand_angle", 0.785398) if s.pattern == "HEXAGON" else 0.0)
    except WireError as exc:
        if "larger than the surface" in str(exc):
            return None  # a part too small for even one cell
        raise
    if s.mode == "RELIEF":
        offset = s.surface_gap
    else:
        offset = -s.rib_depth / 2 + s.surface_gap
    lift = None
    if s.pattern in ("DIAMOND", "HEXAGON") and getattr(s, "rib_tilt", 0.0) > 0.0:
        lift = rib_lift(flat_verts, s.pattern, s.cell_width, s.cell_height, s.rib_width,
                        offset=(s.offset_x, s.offset_y), rotation=rotation, tilt=s.rib_tilt)
    radius = min(getattr(s, "strand_radius", 0.0), max_strand_radius(s.rib_width, s.rib_depth))
    return wrap_and_solidify(sheet, flat_verts, quads, s.rib_depth, offset,
                             name=name, corner_flat=corners, lift=lift,
                             round_radius=radius, round_sides=getattr(s, "strand_sides", 2))


def max_strand_radius(rib_width, rib_depth):
    """Largest strand rounding that still leaves the strand a clean solid:
    a little under half the thinner side, so the two rounds don't touch."""
    return 0.45 * min(rib_width, rib_depth)


def _build_edge(sheet, part, s, name):
    if s.edge_style == "TUBE":
        return build_frame(part, s.frame_radius, s.frame_sides, name=name)
    if s.edge_style == "BAND":
        step = max(s.band_width * 0.5, min(s.cell_width, s.cell_height) / 3.0)
        bverts, bquads = build_band(sheet, s.band_width, step)
        if bverts:
            if s.mode == "RELIEF":
                boff = s.surface_gap - s.band_thickness * 0.1
            else:
                boff = -s.band_thickness / 2 + s.surface_gap
            return wrap_and_solidify(sheet, bverts, bquads, s.band_thickness, boff,
                                     name=name)
    return None


def _join_meshes(meshes, name):
    """One mesh from several, keeping UVs and sharp edges. The inputs are
    removed."""
    meshes = [m for m in meshes if m is not None]
    if not meshes:
        return None
    if len(meshes) == 1:
        meshes[0].name = name
        return meshes[0]
    bm = bmesh.new()
    for m in meshes:
        bm.from_mesh(m)
    out = bpy.data.meshes.new(name)
    bm.to_mesh(out)
    bm.free()
    for m in meshes:
        bpy.data.meshes.remove(m)
    out.update()
    return out


def _too_dense_message(exc, scale):
    # Face count grows with 1 / scale squared.
    need = scale * math.sqrt(exc.estimate / exc.limit) * 1.05
    need = int(math.ceil(need / 5.0) * 5)
    return (f"This would make about {exc.estimate / 1e6:.1f} million faces, more than the "
            f"limit of {exc.limit / 1e6:g} million. Scale is {scale:.0f}%: try {need}% or "
            f"more, or use larger spacing, fewer wire sides or less detail. "
            f"The limit can be raised under Advanced.")


def preview_lines(obj, settings, max_lines=400000):
    """Rib (or wire) centre lines of the pattern on the surface, for a quick
    look before building. Returns (points in the object's local space, two
    per line, notes). Uses the same region, wrap and flattening as
    `generate`, so it also warms the flatten cache for the build that follows.
    """
    if obj is None or obj.type != "MESH":
        raise WireError("Select a mesh object")
    upm, _ = units_per_mm(obj, getattr(settings, "units", "AUTO"))
    s = _Scaled(settings, upm)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    trim = s.trim_distance if s.trim_top else None
    notes = []
    bm = extract_region(obj, depsgraph, s.region_mode, s.material_name,
                        s.side_mode, s.merge_distance, trim, None, notes,
                        getattr(s, "trim_axis", "AUTO"), getattr(s, "seam_gap", 0.0))
    from . import wrap
    woven = is_woven(s.pattern)
    to_local = obj.matrix_world.inverted()
    lift = (s.rib_width if woven else s.rib_depth) * 0.6 + s.surface_gap
    out = []
    try:
        up = trim_up_axis(bm, obj, getattr(s, "trim_axis", "AUTO"))
        wrap_on = getattr(s, "wrap_mode", "AUTO") in ("AUTO", "ALL")
        cups = getattr(s, "wrap_mode", "AUTO") == "ALL"
        repeat, _why = _wrap_repeat(s, woven)
        if wrap_on and repeat is None:
            wrap_on = False
        parts = wrap.split_parts(bm, up, wrap_on, repeat if wrap_on else None, cups)
        for kind, faces in parts:
            part = wrap.sub_bmesh(bm, faces)
            try:
                sheet, rot, _n = _part_sheet(wrap, part, kind, s, up, repeat)
            finally:
                part.free()
            if woven:
                a = Vector((s.cell_width, 0.0))
                b = Vector((0.0, s.cell_height))
            else:
                a, b = _rotated_vectors(s.pattern, s.cell_width, s.cell_height, rot)
            det = a.x * b.y - a.y * b.x
            ou, ov = s.offset_x, s.offset_y
            for uvs, pos, nrm in zip(sheet.tris_uv, sheet.tris_pos, sheet.tris_nrm):
                st = []
                for p in uvs:
                    u, v = p.x - ou, p.y - ov
                    st.append(((u * b.y - v * b.x) / det, (a.x * v - a.y * u) / det))
                pts = [pos[i] + nrm[i] * lift for i in range(3)]
                for f in (0, 1):
                    vals = [c[f] for c in st]
                    lo, hi = min(vals), max(vals)
                    for level in range(math.ceil(lo), math.floor(hi) + 1):
                        cut = []
                        for i, j in ((0, 1), (1, 2), (2, 0)):
                            vi, vj = vals[i], vals[j]
                            if (vi - level) * (vj - level) < 0.0 or (vi == level and vj != level):
                                t = (level - vi) / (vj - vi)
                                cut.append(pts[i].lerp(pts[j], t))
                        if len(cut) >= 2:
                            out.append(to_local @ cut[0])
                            out.append(to_local @ cut[1])
                if len(out) > max_lines * 2:
                    raise WireError("The pattern is too fine to preview here. "
                                    "Use a larger Scale or add the wire mesh directly.")
    finally:
        bm.free()
    if not out:
        raise WireError("No pattern fits on the surface. Use a smaller cell size.")
    return out, notes
