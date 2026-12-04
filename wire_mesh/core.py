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


# ---------------------------------------------------------------------------
# 1. Region
# ---------------------------------------------------------------------------

def extract_region(obj, depsgraph, region_mode="ALL", material_name="",
                   side_mode="AUTO", merge_distance=1e-5):
    """Return a cleaned bmesh in world space holding only the target region."""
    eval_obj = obj.evaluated_get(depsgraph)
    me = eval_obj.to_mesh()
    bm = bmesh.new()
    bm.from_mesh(me)
    eval_obj.to_mesh_clear()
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
    _keep_largest_component(bm)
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


def _keep_largest_component(bm):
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
        comps.append(comp)
        if area > best_area:
            best, best_area = comp, area
    if len(comps) > 1:
        keep = set(best)
        bmesh.ops.delete(bm, geom=[f for f in bm.faces if f not in keep],
                         context="FACES_ONLY")
        _delete_loose(bm)


# ---------------------------------------------------------------------------
# 2. Flatten
# ---------------------------------------------------------------------------

class FlatSheet:
    """The region as triangles, with a real-size UV for every corner."""

    def __init__(self, tris_uv, tris_pos, tris_nrm):
        self.tris_uv = tris_uv      # list of 3-tuples of Vector (u, v, 0)
        self.tris_pos = tris_pos    # list of 3-tuples of Vector (world)
        self.tris_nrm = tris_nrm    # list of 3-tuples of Vector (vertex normals)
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
        tris_uv, tris_pos, tris_nrm = [], [], []
        area3, area2 = 0.0, 0.0
        for poly in me.polygons:
            li = list(poly.loop_indices)
            vi = [me.loops[k].vertex_index for k in li]
            uvs = [Vector((uv_layer[k].uv.x, uv_layer[k].uv.y, 0.0)) for k in li]
            ps = [me.vertices[k].co.copy() for k in vi]
            tris_uv.append(tuple(uvs))
            tris_pos.append(tuple(ps))
            tris_nrm.append(tuple(normals[k] for k in vi))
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
    return FlatSheet(tris_uv, tris_pos, tris_nrm)


# ---------------------------------------------------------------------------
# 3. Lattice (flat, quad-only)
# ---------------------------------------------------------------------------

PATTERNS = (
    ("DIAMOND", "Diamond (expanded metal)",
     "Diamond cells; width and height are the two diagonals"),
    ("SQUARE", "Square grid", "Rectangular cells; width and height are the cell sides"),
)


def pattern_vectors(pattern, width, height):
    """The two lattice vectors spanning one cell."""
    if pattern == "SQUARE":
        return Vector((width, 0.0)), Vector((0.0, height))
    return Vector((width / 2, height / 2)), Vector((width / 2, -height / 2))


def _line_values(kmin, kmax, band, segments):
    """Grid line positions along one lattice axis.

    Per period k: one line at each rib edge (k -/+ band/2) and segments-1
    extra lines across the gap, so rib segments bend smoothly. The interval
    after value index j is a rib band when j % (segments + 1) == 0.
    """
    vals = []
    step = (1.0 - band) / segments
    for k in range(kmin, kmax + 1):
        vals.append(k - band / 2)
        for i in range(segments):
            vals.append(k + band / 2 + step * i)
    return vals


def build_lattice(sheet, pattern, width, height, rib_width, segments,
                  extend=0.0, max_quads=4_000_000):
    """Return (flat_verts, quads) of the quad-only pattern covering the sheet."""
    a, b = pattern_vectors(pattern, width, height)
    det = a.x * b.y - a.y * b.x
    area = abs(det)
    ws = rib_width * b.length / area
    wt = rib_width * a.length / area
    if ws >= 1.0 or wt >= 1.0:
        raise WireError("Rib width is too large for the cell size")
    segments = max(1, int(segments))

    def to_st(u, v):
        return (u * b.y - v * b.x) / det, (a.x * v - a.y * u) / det

    u0, v0, u1, v1 = sheet.bounds
    corners = [to_st(u, v) for u in (u0, u1) for v in (v0, v1)]
    smin = math.floor(min(c[0] for c in corners)) - 1
    smax = math.ceil(max(c[0] for c in corners)) + 1
    tmin = math.floor(min(c[1] for c in corners)) - 1
    tmax = math.ceil(max(c[1] for c in corners)) + 1

    s_vals = _line_values(smin, smax, ws, segments)
    t_vals = _line_values(tmin, tmax, wt, segments)
    period = segments + 1
    cells_total = (len(s_vals) - 1) * (len(t_vals) - 1)
    kept_ratio = (2 * segments + 1) / (period * period)
    sheet_area = (u1 - u0) * (v1 - v0)
    estimate = int(cells_total * kept_ratio *
                   min(1.0, 1.0 if sheet_area <= 0 else 1.0))
    if estimate > max_quads:
        raise WireError(
            f"The pattern would need about {estimate:,} quads before extrusion "
            f"(limit {max_quads:,}). Use larger cells or fewer segments.")

    def uv_of(s, t):
        return a.x * s + b.x * t, a.y * s + b.y * t

    # Pick cells: rib cells (in one band) and node cells (in both bands)
    # whose centre lies on the sheet (or within `extend` of it).
    keep = set()
    ns, nt = len(s_vals) - 1, len(t_vals) - 1
    for i in range(ns):
        in_s = (i % period) == 0
        sc = 0.5 * (s_vals[i] + s_vals[i + 1])
        for j in range(nt):
            in_t = (j % period) == 0
            if not (in_s or in_t):
                continue
            tc = 0.5 * (t_vals[j] + t_vals[j + 1])
            u, v = uv_of(sc, tc)
            if sheet.inside(u, v, extend):
                keep.add((i, j))

    # Never let two ribs touch only at a corner: add the node cell between
    # them if it was dropped.
    extra = set()
    for (i, j) in keep:
        in_s = (i % period) == 0
        in_t = (j % period) == 0
        if in_s and not in_t:
            for dj in (-1, 1):
                jj = j + dj
                if 0 <= jj < nt and (jj % period) == 0:
                    extra.add((i, jj))
        elif in_t and not in_s:
            for di in (-1, 1):
                ii = i + di
                if 0 <= ii < ns and (ii % period) == 0:
                    extra.add((ii, j))
    keep |= extra
    if not keep:
        raise WireError("The pattern cells are larger than the surface")

    index = {}
    verts = []

    def vid(i, j):
        k = (i, j)
        n = index.get(k)
        if n is None:
            n = len(verts)
            index[k] = n
            verts.append(uv_of(s_vals[i], t_vals[j]))
        return n

    quads = []
    for (i, j) in sorted(keep):
        quads.append((vid(i, j), vid(i + 1, j), vid(i + 1, j + 1), vid(i, j + 1)))
    return verts, quads


# ---------------------------------------------------------------------------
# 4. Wrap and extrude
# ---------------------------------------------------------------------------

def wrap_and_solidify(sheet, flat_verts, quads, depth, offset, uv_scale=1.0,
                      name="Wire Mesh"):
    """Map flat vertices onto the surface and extrude them to a closed solid.

    `offset` is the distance of the bottom face from the surface along the
    normal (use -depth/2 to centre the ribs on the surface).
    """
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
    me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    me.set_sharp_from_angle(angle=math.radians(40.0))
    me.validate(clean_customdata=False)
    me.update()
    return me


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
    return scene_upm, "scene units"


class _Scaled:
    """The operator settings with every millimetre value converted to units."""

    MM_FIELDS = ("cell_width", "cell_height", "rib_width", "rib_depth",
                 "surface_gap", "frame_radius", "merge_distance")

    def __init__(self, settings, upm):
        self._s = settings
        self._upm = upm

    def __getattr__(self, name):
        value = getattr(self._s, name)
        if name in self.MM_FIELDS:
            return value * self._upm
        return value


def generate(obj, settings, collection=None):
    """Run the whole pipeline for `obj`. Returns a dict with created objects
    and statistics. `settings` is any object with the operator's attributes;
    sizes are in millimetres.
    """
    t0 = time.perf_counter()
    if obj is None or obj.type != "MESH":
        raise WireError("Select a mesh object")
    upm, units_label = units_per_mm(obj, getattr(settings, "units", "AUTO"))
    s = _Scaled(settings, upm)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    bm = extract_region(obj, depsgraph, s.region_mode, s.material_name,
                        s.side_mode, s.merge_distance)
    try:
        sheet = flatten(bm, s.unwrap_iterations, rotation=s.pattern_rotation)
        extend = s.frame_radius * 0.5 if s.add_frame else 0.0
        flat_verts, quads = build_lattice(
            sheet, s.pattern, s.cell_width, s.cell_height, s.rib_width,
            s.segments, extend=extend)
        if s.mode == "RELIEF":
            offset = s.surface_gap
        else:
            offset = -s.rib_depth / 2 + s.surface_gap
        wire_me = wrap_and_solidify(sheet, flat_verts, quads, s.rib_depth,
                                    offset, name=f"{obj.name} Wire")
        frame_me = None
        if s.add_frame:
            frame_me = build_frame(bm, s.frame_radius, s.frame_sides,
                                   name=f"{obj.name} Frame")
    finally:
        bm.free()

    if collection is None:
        collection = bpy.data.collections.new(f"{obj.name} Wire Mesh")
        bpy.context.scene.collection.children.link(collection)
    created = []
    wire_ob = bpy.data.objects.new(wire_me.name, wire_me)
    collection.objects.link(wire_ob)
    created.append(wire_ob)
    if frame_me is not None:
        frame_ob = bpy.data.objects.new(frame_me.name, frame_me)
        collection.objects.link(frame_ob)
        created.append(frame_ob)
    for ob in created:
        if obj.active_material is not None:
            ob.data.materials.append(obj.active_material)

    tris = sum(1 for p in wire_me.polygons if p.loop_total != 4)
    return {
        "objects": created,
        "collection": collection,
        "faces": len(wire_me.polygons),
        "non_quads": tris,
        "seconds": time.perf_counter() - t0,
        "units_label": units_label,
    }
