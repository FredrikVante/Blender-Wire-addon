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

def extract_region(obj, depsgraph, region_mode="ALL", material_name="",
                   side_mode="AUTO", merge_distance=1e-5, trim_distance=None,
                   weight_group=None, notes=None, trim_axis="AUTO"):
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
    dropped = _keep_largest_component(bm)
    if trim_distance is not None and bm.verts:
        _trim_top(bm, trim_distance, trim_up_axis(bm, obj, trim_axis))
        dropped_after_trim = _keep_largest_component(bm)
    else:
        dropped_after_trim = 0.0
    if notes is not None:
        if dropped > 0.05:
            notes.append(f"{dropped:.0%} of the surface was left out because it isn't "
                         f"connected to the rest. Try a larger Weld Distance (Advanced)")
        if dropped_after_trim > 0.05:
            notes.append(f"{dropped_after_trim:.0%} of the surface was left out because the "
                         f"Straight Top Edge cut separated it. Try turning it off")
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

    pts = max(loops, key=loop_length)[0]
    if len(pts) < 3:
        return world_z
    arr = np.array([tuple(p) for p in pts])
    centre = arr.mean(axis=0)
    _, vecs = np.linalg.eigh(np.cov((arr - centre).T))
    normal = Vector(vecs[:, 0])  # smallest spread: the rim plane's normal
    if normal.length < 1e-12:
        return world_z
    normal.normalize()
    area_sum, mass = 0.0, Vector((0.0, 0.0, 0.0))
    for f in bm.faces:
        a = f.calc_area()
        mass += f.calc_center_median() * a
        area_sum += a
    if area_sum > 0.0 and (Vector(centre) - mass / area_sum).dot(normal) < 0.0:
        normal = -normal
    return normal


def _keep_largest_component(bm):
    """Delete all but the largest connected piece. Returns the fraction of
    the area that was deleted."""
    seen = set()
    best, best_area = None, -1.0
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
        comps.append(area)
        if area > best_area:
            best, best_area = comp, area
    if len(comps) <= 1:
        return 0.0
    keep = set(best)
    bmesh.ops.delete(bm, geom=[f for f in bm.faces if f not in keep],
                     context="FACES_ONLY")
    _delete_loose(bm)
    total = sum(comps)
    return (total - best_area) / total if total > 0.0 else 0.0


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
    ("SQUARE", "Square grid", "Rectangular cells; width and height are the cell sides"),
    ("PLAIN_WEAVE", "Plain weave", "Round wires, each going over one and under one"),
    ("TWILL_WEAVE", "Twill weave", "Over two, under two, shifted one wire per row (diagonal look)"),
    ("LOCK_CRIMP", "Lock crimp", "Straight wires with sharp locking crimps at every crossing"),
    ("INTER_CRIMP", "Inter-crimp", "Plain weave with an extra crimp between crossings"),
    ("PLAIN_DUTCH", "Plain dutch", "Thick straight warp wires, thin weft wires packed tight around them"),
    ("TWILL_DUTCH", "Twill dutch", "Dutch weave with a twill (over two, under two) weft"),
    ("STRANDED", "Stranded", "Plain weave of flat bundles of parallel wires"),
)

WOVEN_PATTERNS = {"PLAIN_WEAVE", "TWILL_WEAVE", "LOCK_CRIMP", "INTER_CRIMP",
                  "PLAIN_DUTCH", "TWILL_DUTCH", "STRANDED"}


def is_woven(pattern):
    return pattern in WOVEN_PATTERNS


def pattern_vectors(pattern, width, height):
    """The two lattice vectors spanning one cell."""
    if pattern == "SQUARE":
        return Vector((width, 0.0)), Vector((0.0, height))
    return Vector((width / 2, height / 2)), Vector((width / 2, -height / 2))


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


def build_lattice(sheet, pattern, width, height, rib_width, segments,
                  offset=(0.0, 0.0), max_faces=DEFAULT_FACE_LIMIT, detail=None):
    """Return (flat_verts, quads) of the quad-only pattern covering the sheet.

    The lattice is made of nodes (one quad where ribs meet) and ribs (a strip
    one quad wide between two nodes). A rib only shares its two end edges with
    the nodes, so every rib can have its own number of segments along its
    length (from `detail`, or `segments`) without T-junctions.

    Cells touching the sheet are kept. Corners that fall outside are moved
    onto the sheet's border, so every rib ends flush with the edge instead of
    sticking out past it.
    """
    a, b = pattern_vectors(pattern, width, height)
    det = a.x * b.y - a.y * b.x
    area = abs(det)
    ws = rib_width * b.length / area
    wt = rib_width * a.length / area
    if ws >= 1.0 or wt >= 1.0:
        raise WireError("Rib width is too large for the cell size")
    segments = max(1, int(segments))
    ou, ov = offset
    hs, ht = ws / 2, wt / 2

    def to_st(u, v):
        u, v = u - ou, v - ov
        return (u * b.y - v * b.x) / det, (a.x * v - a.y * u) / det

    def uv_of(s, t):
        return a.x * s + b.x * t + ou, a.y * s + b.y * t + ov

    u0, v0, u1, v1 = sheet.bounds
    corners = [to_st(u, v) for u in (u0, u1) for v in (v0, v1)]
    smin = math.floor(min(c[0] for c in corners)) - 1
    smax = math.ceil(max(c[0] for c in corners)) + 1
    tmin = math.floor(min(c[1] for c in corners)) - 1
    tmax = math.ceil(max(c[1] for c in corners)) + 1

    sheet_area = sum(abs((t[1] - t[0]).cross(t[2] - t[0]).z) * 0.5 for t in sheet.tris_uv)
    # Top and bottom of every lattice quad, plus side walls.
    estimate = int(sheet_area / area * (2 * segments + 1) * 2.6)
    if estimate > max_faces:
        raise TooDense(estimate, max_faces)

    tol = inside_tolerance(sheet, rib_width)
    # Anything farther than this from a node centre belongs to no rib of it.
    reach = max(a.length, b.length) + rib_width

    st = {}           # vertex key -> lattice (s, t)
    inside_cache = {}

    def is_in(key):
        r = inside_cache.get(key)
        if r is None:
            r = sheet.inside(*uv_of(*st[key]), tol)
            inside_cache[key] = r
        return r

    def node_key(k, m, ds, dt):
        key = ("n", k, m, ds, dt)
        if key not in st:
            st[key] = (k + (hs if ds else -hs), m + (ht if dt else -ht))
        return key

    def node_quad(k, m):
        return (node_key(k, m, 0, 0), node_key(k, m, 1, 0),
                node_key(k, m, 1, 1), node_key(k, m, 0, 1))

    kept = []
    kept_nodes = set()
    near = set()
    for k in range(smin, smax + 1):
        for m in range(tmin, tmax + 1):
            c0 = uv_of(k, m)
            if not sheet.inside(*c0, reach):
                continue
            near.add((k, m))
            for axis in (0, 1):
                k1, m1 = (k + 1, m) if axis == 0 else (k, m + 1)
                n = segments if detail is None else max(1, int(detail(c0, uv_of(k1, m1))))
                rails = []
                for side in (0, 1):
                    rail = []
                    for i in range(n + 1):
                        if i == 0:
                            key = (node_key(k, m, 1, side) if axis == 0
                                   else node_key(k, m, side, 1))
                        elif i == n:
                            key = (node_key(k1, m1, 0, side) if axis == 0
                                   else node_key(k1, m1, side, 0))
                        else:
                            key = ("r", axis, k, m, i, side)
                            f = i / n
                            if axis == 0:
                                st[key] = (k + hs + (1.0 - ws) * f, m + (ht if side else -ht))
                            else:
                                st[key] = (k + (hs if side else -hs), m + ht + (1.0 - wt) * f)
                        rail.append(key)
                    rails.append(rail)
                r0, r1 = rails
                for i in range(n):
                    q = (r0[i], r0[i + 1], r1[i + 1], r1[i])
                    if any(is_in(x) for x in q):
                        kept.append(q)
                        # Never let two ribs touch only at a corner: keep the
                        # node at the end of every kept rib piece.
                        if i == 0:
                            kept_nodes.add((k, m))
                        if i == n - 1:
                            kept_nodes.add((k1, m1))
    for (k, m) in near:
        q = node_quad(k, m)
        if (k, m) in kept_nodes or any(is_in(x) for x in q):
            kept.append(q)
    for (k, m) in kept_nodes - near:
        kept.append(node_quad(k, m))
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

    def quad_area(ps):
        return 0.5 * abs(sum(ps[k][0] * ps[(k + 1) % 4][1] - ps[(k + 1) % 4][0] * ps[k][1]
                             for k in range(4)))

    index = {}
    verts = []
    quads = []
    for ids in kept:
        ps = [position(k) for k in ids]
        full = quad_area([uv_of(*st[k]) for k in ids])
        if full <= 0.0 or quad_area(ps) < 0.15 * full:
            continue  # cell almost entirely outside: drop the sliver
        if any(math.dist(ps[k], ps[(k + 1) % 4]) < tol for k in range(4)):
            continue
        q = []
        for k, p in zip(ids, ps):
            n = index.get(k)
            if n is None:
                n = len(verts)
                index[k] = n
                verts.append(p)
            q.append(n)
        quads.append(tuple(q))
    if not quads:
        raise WireError("The pattern cells are larger than the surface")
    _split_corner_contacts(verts, quads)
    return verts, quads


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

def wrap_and_solidify(sheet, flat_verts, quads, depth, offset, uv_scale=1.0,
                      name="Wire Mesh"):
    """Map flat vertices onto the surface and extrude them to a closed solid.

    `offset` is the distance of the bottom face from the surface along the
    normal (use -depth/2 to centre the ribs on the surface).
    """
    # Give every quad the same (counter-clockwise) winding in flat space.
    oriented = []
    for q in quads:
        ps = [flat_verts[x] for x in q]
        area2 = sum(ps[k][0] * ps[(k + 1) % 4][1] - ps[(k + 1) % 4][0] * ps[k][1]
                    for k in range(4))
        oriented.append(q if area2 >= 0.0 else tuple(reversed(q)))
    quads = oriented

    bottom, top = [], []
    for (u, v) in flat_verts:
        p, n = sheet.to_surface(u, v)
        bottom.append(p + n * offset)
        top.append(p + n * (offset + depth))
    nv = len(flat_verts)
    verts = bottom + top

    # Boundary edges of the flat quad mesh get side walls.
    edge_count = {}
    for q in quads:
        for k in range(4):
            a, b = q[k], q[(k + 1) % 4]
            key = (a, b) if a < b else (b, a)
            edge_count[key] = edge_count.get(key, 0) + 1

    faces, face_uv = [], []
    for q in quads:
        faces.append(tuple(nv + x for x in q))                     # top
        face_uv.append([flat_verts[x] for x in q])
        faces.append(tuple(reversed(q)))                            # bottom
        face_uv.append([flat_verts[x] for x in reversed(q)])
        for k in range(4):
            a, b = q[k], q[(k + 1) % 4]
            key = (a, b) if a < b else (b, a)
            if edge_count[key] == 1:
                faces.append((a, b, nv + b, nv + a))               # side
                ua, ub = flat_verts[a], flat_verts[b]
                length = math.hypot(ub[0] - ua[0], ub[1] - ua[1])
                face_uv.append([(0.0, 0.0), (length, 0.0),
                                (length, depth), (0.0, depth)])

    # Make the top faces point away from the surface.
    q = quads[0]
    p0, p1, p2 = (top[q[0]], top[q[1]], top[q[2]])
    _, n_ref = sheet.to_surface(*flat_verts[q[0]])
    if (p1 - p0).cross(p2 - p0).dot(n_ref) < 0.0:
        faces = [tuple(reversed(f)) for f in faces]
        face_uv = [list(reversed(f)) for f in face_uv]

    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(v) for v in verts], [], faces)
    uv = me.uv_layers.new(name="UVMap")
    flat_uv = [c / uv_scale for f in face_uv for p in f for c in p]
    uv.data.foreach_set("uv", flat_uv)
    fix_uv_mirroring(me)
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.set_sharp_from_angle(angle=math.radians(40.0))
    me.validate(clean_customdata=False)
    me.update()
    return me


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

    MM_FIELDS = ("cell_width", "cell_height", "rib_width", "rib_depth",
                 "surface_gap", "frame_radius", "merge_distance", "band_width",
                 "band_thickness", "trim_distance", "offset_x", "offset_y",
                 "weft_diameter")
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
                        getattr(s, "trim_axis", "AUTO"))
    max_faces = int(getattr(s, "face_limit", DEFAULT_FACE_LIMIT / 1e6) * 1e6)
    try:
        sheet = flatten(bm, s.unwrap_iterations, rotation=s.pattern_rotation)
        detail = Detail(sheet, detail_mode, s.segments,
                        getattr(s, "segments_min", 1), getattr(s, "segments_max", 4),
                        getattr(s, "detail_angle", math.radians(10.0)))
        if is_woven(s.pattern):
            from . import weave  # imported here: weave imports from core
            res.wire_mesh = weave.build_weave(
                sheet, s.pattern, s.cell_width, s.cell_height, s.rib_width,
                s.weft_diameter, s.strand_count, s.wire_sides, detail,
                relief=(s.mode == "RELIEF"), gap=s.surface_gap,
                offset=(s.offset_x, s.offset_y), name=f"{obj.name} Wire",
                max_faces=max_faces)
        else:
            flat_verts, quads = build_lattice(
                sheet, s.pattern, s.cell_width, s.cell_height, s.rib_width,
                detail.max_segments, offset=(s.offset_x, s.offset_y), detail=detail,
                max_faces=max_faces)
            if s.mode == "RELIEF":
                offset = s.surface_gap
            else:
                offset = -s.rib_depth / 2 + s.surface_gap
            res.wire_mesh = wrap_and_solidify(sheet, flat_verts, quads, s.rib_depth,
                                              offset, name=f"{obj.name} Wire")
        if s.edge_style == "TUBE":
            res.edge_mesh = build_frame(bm, s.frame_radius, s.frame_sides,
                                        name=f"{obj.name} Edge")
        elif s.edge_style == "BAND":
            step = max(s.band_width * 0.5, min(s.cell_width, s.cell_height) / 3.0)
            bverts, bquads = build_band(sheet, s.band_width, step)
            if bverts:
                if s.mode == "RELIEF":
                    boff = s.surface_gap - s.band_thickness * 0.1
                else:
                    boff = -s.band_thickness / 2 + s.surface_gap
                res.edge_mesh = wrap_and_solidify(sheet, bverts, bquads,
                                                  s.band_thickness, boff,
                                                  name=f"{obj.name} Edge")
    except TooDense as exc:
        raise WireError(_too_dense_message(exc, getattr(settings, "pattern_scale", 100.0))) from None
    finally:
        bm.free()
    res.faces = len(res.wire_mesh.polygons)
    res.non_quads = sum(1 for p in res.wire_mesh.polygons if p.loop_total != 4)
    res.seconds = time.perf_counter() - t0
    res.units_label = units_label
    res.detail_info = detail.summary()
    return res


def _too_dense_message(exc, scale):
    # Face count grows with 1 / scale squared.
    need = scale * math.sqrt(exc.estimate / exc.limit) * 1.05
    need = int(math.ceil(need / 5.0) * 5)
    return (f"This would make about {exc.estimate / 1e6:.1f} million faces, more than the "
            f"limit of {exc.limit / 1e6:g} million. Scale is {scale:.0f}%: try {need}% or "
            f"more, or use larger spacing, fewer wire sides or less detail. "
            f"The limit can be raised under Advanced.")
