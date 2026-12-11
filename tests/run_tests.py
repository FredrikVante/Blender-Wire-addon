# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless tests for the Wire Mesh add-on.

Run with Blender:
    blender -b --factory-startup -P tests/run_tests.py -- [mesh files...]
or with the bpy module:
    python tests/run_tests.py [mesh files...]

Without arguments it runs on built-in test shapes. FBX/OBJ/GLB paths given on
the command line are imported and tested too. Each case checks that the
result is quad-only, closed (no open or non-manifold edges) and not empty.
Add --render DIR to save a Cycles preview of every case.
"""

import math
import os
import sys

import bpy  # noqa: I001  (bpy must load before bmesh when used as a module)
import bmesh

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import wire_mesh  # noqa: E402


def args():
    a = sys.argv
    a = a[a.index("--") + 1:] if "--" in a else a[1:]
    render_dir = None
    if "--render" in a:
        i = a.index("--render")
        render_dir = a[i + 1]
        a = a[:i] + a[i + 2:]
    return a, render_dir


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    try:
        wire_mesh.register()
    except ValueError:
        pass


def make_tub(open_top=True, bevel=0.015):
    """A tapered, rounded tub in metres, triangulated like a CAD export."""
    bpy.ops.mesh.primitive_cube_add(size=1)
    ob = bpy.context.active_object
    ob.scale = (0.28, 0.18, 0.09)
    bpy.ops.object.transform_apply(scale=True)
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    top = [f for f in bm.faces if f.normal.z > 0.9]
    for v in bm.verts:
        if v.co.z < 0:
            v.co.x *= 0.92
            v.co.y *= 0.9
    bmesh.ops.bevel(bm, geom=[e for e in bm.edges if not (open_top and any(f in top for f in e.link_faces))],
                    offset=bevel, segments=6, profile=0.5, affect="EDGES")
    if open_top:
        top = [f for f in bm.faces if f.normal.z > 0.99 and f.calc_center_median().z > 0.04]
        bmesh.ops.delete(bm, geom=top, context="FACES")
    bmesh.ops.subdivide_edges(bm, edges=[e for e in bm.edges if e.calc_length() > 0.03], cuts=3, use_grid_fill=True)
    bmesh.ops.triangulate(bm, faces=bm.faces[:])
    bm.to_mesh(ob.data)
    bm.free()
    ob.name = "TestTub"
    return ob


def import_file(path):
    ext = os.path.splitext(path)[1].lower()
    before = set(bpy.data.objects)
    if ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=path)
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=path)
    elif ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=path)
    else:
        raise RuntimeError(f"Unsupported file: {path}")
    new = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
    return max(new, key=lambda o: len(o.data.polygons))


def make_lapped_bin(overlap=0.006, offset=0.00025, plate=True):
    """An oval bin in metres like rolled sheet metal: open top, the wall's
    two ends laid over each other at the back (a lap seam), and a separate
    bottom plate. Basket wrap must close the pattern across the lap."""
    import bmesh as _bm
    me = bpy.data.meshes.new("LappedBin")
    bm = _bm.new()
    a, b, h = 0.16, 0.04, 0.2   # half length, end radius, height
    straight = 2 * a - 2 * b
    perim = 2 * straight + 2 * math.pi * b

    def outline(s):
        """Point on the stadium outline at arc length s (from the back middle)."""
        s %= perim
        if s < straight / 2:
            return (s, b)
        s -= straight / 2
        if s < math.pi * b:
            t = s / b
            return (a - b + b * math.sin(t), b * math.cos(t))
        s -= math.pi * b
        if s < straight:
            return (a - b - s, -b)
        s -= straight
        if s < math.pi * b:
            t = s / b
            return (-(a - b) - b * math.sin(t), -b * math.cos(t))
        s -= math.pi * b
        return (-(a - b) + s, b)

    n_around, n_up = 220, 24
    total = perim + overlap
    rows = []
    for j in range(n_up + 1):
        z = h * j / n_up
        row = []
        for i in range(n_around + 1):
            s = total * i / n_around
            x, y = outline(s)
            # The last `overlap` of the sheet lies just inside the first.
            k = 1.0 - (offset / b if s > perim else 0.0)
            row.append(bm.verts.new((x, y * k if abs(y) > 0 else y, z)))
        rows.append(row)
    for j in range(n_up):
        for i in range(n_around):
            bm.faces.new((rows[j][i], rows[j][i + 1], rows[j + 1][i + 1], rows[j + 1][i]))
    if plate:
        ring = [bm.verts.new((*outline(perim * i / 96), -0.002)) for i in range(96)]
        centre = [bm.verts.new((x * 0.5, y * 0.5, -0.002)) for x, y in (v.co.xy for v in ring)]
        for i in range(96):
            i2 = (i + 1) % 96
            bm.faces.new((centre[i], centre[i2], ring[i2], ring[i]))
        bm.faces.new(list(reversed(centre)))
    _bm.ops.recalc_face_normals(bm, faces=bm.faces[:])
    bm.normal_update()
    # Walls face outward.
    if sum(f.normal.dot(f.calc_center_median().to_2d().to_3d()) for f in bm.faces) < 0:
        _bm.ops.reverse_faces(bm, faces=bm.faces[:])
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new("LappedBin", me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def mirrored_uv_faces(me):
    """Faces whose UVs read backwards from the outside (UV winding against
    the face winding), summed over the face's fan."""
    uv = me.uv_layers.active.data
    bad = 0
    for p in me.polygons:
        li = list(p.loop_indices)
        det = 0.0
        for k in range(1, len(li) - 1):
            a, b, c = uv[li[0]].uv, uv[li[k]].uv, uv[li[k + 1]].uv
            det += (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x)
        bad += det < 0.0
    return bad


def check(ob):
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    non_quads = sum(1 for f in bm.faces if len(f.verts) != 4)
    open_edges = sum(1 for e in bm.edges if not e.is_manifold)
    # Normals must point outward (positive volume), or "mirrored UVs"
    # would mean nothing.
    if bm.calc_volume(signed=True) <= 0.0:
        open_edges += 1_000_000
    n = len(bm.faces)
    bm.free()
    return n, non_quads, open_edges, mirrored_uv_faces(ob.data)


def render(objs, path):
    sc = bpy.context.scene
    from mathutils import Vector
    pts = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
    mn = Vector([min(p[i] for p in pts) for i in range(3)])
    mx = Vector([max(p[i] for p in pts) for i in range(3)])
    ctr, size = (mn + mx) / 2, (mx - mn).length
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    cam.data.clip_start = size * 0.001
    cam.location = ctr + Vector((0.6, -1.0, 0.8)).normalized() * size * 1.25
    cam.rotation_euler = (ctr - cam.location).to_track_quat("-Z", "Y").to_euler()
    sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
    sun.data.energy = 3
    sun.rotation_euler = (0.6, 0.3, 0.8)
    sc.collection.objects.link(sun)
    w = bpy.data.worlds.new("w")
    sc.world = w
    w.color = (0.6, 0.6, 0.62)
    sc.render.engine = "CYCLES"
    sc.cycles.samples = 24
    sc.cycles.use_denoising = False
    sc.render.resolution_x, sc.render.resolution_y = 1200, 900
    sc.render.filepath = path
    bpy.ops.render.render(write_still=True)


def run_case(name, ob, render_dir=None, rebuild=None, **settings):
    """Generate a wire mesh on `ob` with `settings`, check it, optionally
    change settings with `rebuild` and rebuild, and check again."""
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    defaults = bpy.context.scene.wire_mesh
    preset = settings.pop("preset", None)
    if preset:
        from wire_mesh import presets
        presets.apply(defaults, presets.BUILTIN[preset])
    for k, v in settings.items():
        setattr(defaults, k, v)
    try:
        res = bpy.ops.wire_mesh.generate()
    except RuntimeError as exc:
        res = str(exc)
    if res != {"FINISHED"}:
        print(f"FAIL {name}: generate returned {res}")
        return False
    wire = bpy.context.active_object
    ok = check_wire(name, wire)
    if rebuild:
        for k, v in rebuild.items():
            setattr(wire.wire_mesh, k, v)
        res = bpy.ops.wire_mesh.rebuild()
        if res != {"FINISHED"}:
            print(f"FAIL {name}: rebuild returned {res}")
            return False
        ok &= check_wire(name + " (rebuilt)", wire)
    if render_dir:
        os.makedirs(render_dir, exist_ok=True)
        objs = [wire] + ([wire.wire_mesh.edge_object] if wire.wire_mesh.edge_object else [])
        render(objs, os.path.join(render_dir, f"{name}.png"))
    return ok


def check_coverage(name, ob, rib_width_mm=0.6):
    """Every point well inside the flattened sheet must count as inside, or
    the pattern gets holes. Uses triangle centroids, which are inside."""
    from wire_mesh import core
    upm, _ = core.units_per_mm(ob)
    dg = bpy.context.evaluated_depsgraph_get()
    bm = core.extract_region(ob, dg, "ALL", "", "AUTO", 0.01 * upm, 5.0 * upm)
    try:
        sheet = core.flatten(bm, 10)
    finally:
        bm.free()
    tol = core.inside_tolerance(sheet, rib_width_mm * upm)
    missed = 0
    for a, b, c in sheet.tris_uv:
        m = (a + b + c) / 3.0
        if not sheet.inside(m.x, m.y, tol):
            missed += 1
    good = missed == 0
    print(f"{'ok' if good else 'FAIL':4} {name}: coverage, {missed} of {len(sheet.tris_uv)} "
          f"inside points missed")
    return good


def check_wire(name, wire):
    ok = True
    objs = [wire] + ([wire.wire_mesh.edge_object] if wire.wire_mesh.edge_object else [])
    if wire.wire_mesh.edge_style != "NONE" and wire.wire_mesh.edge_object is None:
        print(f"FAIL {name}: no edge object for style {wire.wire_mesh.edge_style}")
        ok = False
    for o in objs:
        n, nq, oe, mu = check(o)
        good = bool(n) and nq == 0 and oe == 0 and mu == 0
        ok &= good
        print(f"{'ok' if good else 'FAIL':4} {name}: {o.name}: {n:,} faces, {nq} non-quads, "
              f"{oe} open/non-manifold edges, {mu} mirrored UV faces")
    for o in objs:
        stray = stray_vertices(wire, o)
        if stray:
            print(f"FAIL {name}: {o.name}: {stray} vertices are far off the surface")
            ok = False
    return ok


def stray_vertices(wire, ob=None, limit_mm=6.0):
    """Vertices of `ob` (default the wire) farther than `limit_mm` from the
    source surface (spikes)."""
    ob = ob or wire
    from mathutils.bvhtree import BVHTree
    from wire_mesh import core
    src = wire.wire_mesh.source
    if src is None:
        return 0
    upm, _ = core.units_per_mm(src)
    sb = bmesh.new()
    sb.from_mesh(src.data)
    sb.transform(src.matrix_world)
    tree = BVHTree.FromBMesh(sb)
    mw = ob.matrix_world
    limit = limit_mm * upm
    bad = sum(1 for v in ob.data.vertices if tree.find_nearest(mw @ v.co)[3] > limit)
    sb.free()
    return bad


def _world_bounds(ob):
    from mathutils import Vector
    pts = [ob.matrix_world @ Vector(c) for c in ob.bound_box]
    return (Vector([min(p[i] for p in pts) for i in range(3)]),
            Vector([max(p[i] for p in pts) for i in range(3)]))


def check_cup_wrap():
    """With Wrap set to "One-Piece Too", a one-piece tray (walls and floor
    joined) wraps its walls around the rim, unless the wrap would twist the
    pattern; then, and with plain Basket Wrap, it is one flattened sheet."""
    from wire_mesh import wrap
    out = []
    seen = []
    orig = wrap._split_cup

    def spy(bm, comp, up, repeat=None):
        r = orig(bm, comp, up, repeat)
        seen.append([k for k, _ in r] if r else None)
        return r

    wrap._split_cup = spy
    try:
        for name, bevel, mode, want_ring in (("cup_wrap", 0.03, "ALL", True),
                                             ("cup_fallback", 0.015, "ALL", False),
                                             ("cup_default_sheet", 0.03, "AUTO", False)):
            reset()
            seen.clear()
            ok = run_case(name, make_tub(bevel=bevel), preset="Expanded metal 6x4 mm",
                          wrap_mode=mode)
            ring = any(r and "RING" in r for r in seen)
            good = ok and ring == want_ring
            print(f"{'ok  ' if good else 'FAIL'} {name}: parts {seen}")
            out.append(good)
    finally:
        wrap._split_cup = orig
    return out


def check_0_7_features():
    """Swatch, viewport preview and Auto Rebuild."""
    from wire_mesh import live, preview, presets, swatch
    out = []

    reset()
    s = bpy.context.scene.wire_mesh
    empty = []
    for name, values in presets.BUILTIN.items():
        presets.apply(s, values)
        px = swatch.pixels(s)
        cover = sum(px[3::4]) / (swatch.SIZE * swatch.SIZE)
        if cover < 0.03:
            empty.append(f"{name} ({cover:.0%})")
    good = not empty
    print(f"{'ok  ' if good else 'FAIL'} swatch: every preset draws" + (f"; bad: {empty}" if empty else ""))
    out.append(good)

    tub = make_tub()
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    tub.select_set(True)
    bpy.context.view_layer.objects.active = tub
    r = bpy.ops.wire_mesh.preview()
    lines = preview._previews.get(tub.name, {}).get("lines", 0)
    current = preview.is_current(tub, s)
    s.cell_width += 1.0
    stale = not preview.is_current(tub, s)
    bpy.ops.wire_mesh.generate()
    cleared = not preview.has_preview(tub)
    good = "FINISHED" in r and lines > 100 and current and stale and cleared
    print(f"{'ok  ' if good else 'FAIL'} preview: {lines:,} lines, current {current}, "
          f"stale after edit {stale}, cleared by Add {cleared}")
    out.append(good)

    wire = bpy.context.active_object
    s.auto_rebuild = True
    before = len(wire.data.polygons)
    wire.wire_mesh.cell_width *= 1.5
    for _ in range(6):
        live._tick()
    after = len(wire.data.polygons)
    good = not props_needs_rebuild(wire) and after != before
    print(f"{'ok  ' if good else 'FAIL'} auto_rebuild: {before:,} -> {after:,} faces")
    out.append(good)
    s.auto_rebuild = False

    # Round Strands: a weighted Bevel modifier on the ribs' top and bottom
    # outer edges; the evaluated mesh must stay quads only and closed.
    reset()
    run_case("round_strands", make_tub(), preset="Expanded metal 6x4 mm")
    wire = bpy.context.active_object
    flat_faces = len(wire.data.polygons)
    wire.wire_mesh.strand_radius = 0.2
    wire.wire_mesh.strand_sides = 3
    stale = props_needs_rebuild(wire)  # strand rounding is part of the build now
    bpy.ops.wire_mesh.rebuild()
    bm = bmesh.new()
    bm.from_mesh(wire.data)
    nq = sum(1 for f in bm.faces if len(f.verts) != 4)
    bad = sum(1 for e in bm.edges if len(e.link_faces) != 2)
    grown = len(bm.faces) > flat_faces
    bm.free()
    good = (nq == 0 and bad == 0 and grown and stale and not props_needs_rebuild(wire)
            and not wire.modifiers)
    print(f"{'ok  ' if good else 'FAIL'} round_strands: {nq} non-quads, {bad} open edges, "
          f"grown {grown}, modifiers {[m.name for m in wire.modifiers]}")
    out.append(good)

    # Rounded hole corners: quads only and closed, also across the seam of
    # a wrapped wall (fillet patches meet ribs from the next period).
    reset()
    out.append(run_case("rounded_wrap", make_lapped_bin(),
                        preset="Rounded expanded metal 6x4 mm"))

    # Hexagons (bonds split the node corners) across a wrap seam, also with
    # rounding on the tips.
    reset()
    out.append(run_case("hexagon_wrap", make_lapped_bin(), preset="Hexagon 7.6x4.5 mm",
                        corner_round=40.0))
    return out


def props_needs_rebuild(wire):
    from wire_mesh.props import needs_rebuild
    return needs_rebuild(wire.wire_mesh)


def check_0_6_features():
    """Parenting, the saved region, the bevel modifier and the flatten cache."""
    from wire_mesh import core
    out = []

    # The wire follows its source when it is moved, and stays put on Rebuild.
    reset()
    tub = make_tub()
    ok = run_case("follow_source", tub, preset="Expanded metal 6x4 mm")
    wire = bpy.context.active_object
    before = _world_bounds(wire)[0].copy()
    tub.location.x += 0.5
    bpy.context.view_layer.update()
    moved = _world_bounds(wire)[0]
    good = ok and wire.parent == tub and abs(moved.x - before.x - 0.5) < 1e-4
    res = bpy.ops.wire_mesh.rebuild()
    bpy.context.view_layer.update()
    after = _world_bounds(wire)[0]
    good &= res == {"FINISHED"} and (after - moved).length < 1e-3
    print(f"{'ok' if good else 'FAIL':4} follow_source: wire moves with its source and stays put on Rebuild")
    out.append(good)

    # Selected Faces: Rebuild uses the faces saved on Add, not a later selection.
    reset()
    tub = make_tub()
    for p in tub.data.polygons:
        p.select = p.center.x > 0.0
    ok = run_case("saved_region", tub, region_mode="SELECTED", edge_style="NONE")
    wire = bpy.context.active_object
    n1 = len(wire.data.polygons)
    for p in tub.data.polygons:
        p.select = True
    bpy.ops.wire_mesh.rebuild()
    n2 = len(wire.data.polygons)
    good = ok and n1 == n2
    print(f"{'ok' if good else 'FAIL':4} saved_region: {n1:,} faces on Add, {n2:,} after Rebuild "
          f"with all faces selected (same expected)")
    out.append(good)

    # Bevel: a weighted modifier on the rib tops; output stays all quads.
    reset()
    tub = make_tub()
    ok = run_case("bevel", tub, preset="Expanded metal 6x4 mm")
    wire = bpy.context.active_object
    wire.wire_mesh.bevel_width = 0.1
    mod = wire.modifiers.get(core.BEVEL_MODIFIER)
    dg = bpy.context.evaluated_depsgraph_get()
    me = wire.evaluated_get(dg).to_mesh()
    nq = sum(1 for p in me.polygons if len(p.vertices) != 4)
    n_bev = len(me.polygons)
    wire.to_mesh_clear()
    wire.wire_mesh.bevel_width = 0.0
    good = ok and mod is not None and nq == 0 and n_bev > len(wire.data.polygons) \
        and wire.modifiers.get(core.BEVEL_MODIFIER) is None
    print(f"{'ok' if good else 'FAIL':4} bevel: {n_bev:,} faces with bevel, {nq} non-quads, "
          f"removed at 0")
    out.append(good)

    # Flatten cache: a pattern-only rebuild reuses the flattened sheet.
    reset()
    tub = make_tub(open_top=False)
    core._FLATTEN_CACHE.clear()
    ok = run_case("flatten_cache", tub, wrap_mode="FLAT", edge_style="NONE")
    wire = bpy.context.active_object
    cached = len(core._FLATTEN_CACHE)
    wire.wire_mesh.cell_width = 7.0
    bpy.ops.wire_mesh.rebuild()
    good = ok and cached >= 1 and len(core._FLATTEN_CACHE) == cached
    print(f"{'ok' if good else 'FAIL':4} flatten_cache: {cached} sheet(s) cached, reused on Rebuild")
    out.append(good)
    return out


def main():
    files, render_dir = args()
    results = []
    reset()
    results.append(run_case("tub_tube", make_tub(), render_dir, edge_style="TUBE",
                            rebuild={"rib_width": 0.9, "pattern_scale": 150.0, "offset_x": 1.5}))
    reset()
    results.append(run_case("tub_band", make_tub(), render_dir, edge_style="BAND",
                            rebuild={"edge_style": "NONE"}))
    reset()
    results.append(run_case("tub_relief_square", make_tub(), render_dir, mode="RELIEF",
                            pattern="SQUARE", cell_width=5.0, cell_height=5.0,
                            pattern_rotation=math.radians(45), edge_style="NONE",
                            rebuild={"edge_style": "BAND"}))
    reset()
    results.append(run_case("tub_fixed_detail", make_tub(), render_dir, detail_mode="FIXED",
                            segments=2, rebuild={"segments": 5}))
    reset()
    tub = make_tub()
    vg = tub.vertex_groups.new(name="Wire Detail")
    vg.add([v.index for v in tub.data.vertices if v.co.x > 0.0], 1.0, "REPLACE")
    results.append(run_case("tub_weight_paint", tub, render_dir, detail_mode="WEIGHT",
                            segments_min=1, segments_max=4))
    # Rotated object (like an import with a Y-up axis): the straight top edge
    # must follow the rim, not world Z, or whole walls get cut away.
    reset()
    tub = make_tub()
    tub.rotation_euler = (math.radians(90.0), 0.0, math.radians(30.0))
    results.append(run_case("tub_rotated", tub, render_dir))
    rotated_faces = len(bpy.context.active_object.data.polygons)
    reset()
    run_case("tub_upright", make_tub())
    upright_faces = len(bpy.context.active_object.data.polygons)
    good = abs(rotated_faces - upright_faces) <= 0.02 * upright_faces
    print(f"{'ok' if good else 'FAIL':4} tub_rotated: {rotated_faces:,} faces vs {upright_faces:,} "
          f"upright (same cut expected)")
    results.append(good)
    # Bin with a lapped seam and a separate bottom plate: the pattern must go
    # around with no seam, and the plate must get wires too.
    for preset in ("Expanded metal 6x4 mm", "Plain weave 5 mm"):
        reset()
        name = "lapped_bin_" + preset.split()[0].lower()
        ok = run_case(name, make_lapped_bin(), render_dir, preset=preset)
        wire = bpy.context.active_object
        zs = [(wire.matrix_world @ v.co).z for v in wire.data.vertices]
        on_plate = sum(1 for z in zs if z < 0.0)
        good = on_plate > 0.05 * len(zs)
        print(f"{'ok' if good else 'FAIL':4} {name}: {on_plate:,} vertices on the bottom plate")
        results.append(ok and good)
    results += check_0_6_features()
    results += check_cup_wrap()
    results += check_0_7_features()
    from wire_mesh import presets
    for preset in [k for k, v in presets.BUILTIN.items() if v["pattern"] not in ("DIAMOND", "SQUARE")]:
        reset()
        name = "tub_" + preset.lower().replace(" ", "_").replace("-", "_")
        results.append(run_case(name, make_tub(), render_dir, preset=preset))
    reset()
    results.append(run_case("tub_weave_relief_weight", make_tub(), render_dir,
                            preset="Plain weave 5 mm", mode="RELIEF", edge_style="BAND",
                            rebuild={"pattern": "TWILL_WEAVE", "detail_mode": "FIXED"}))
    reset()
    tub = make_tub()
    tub.scale = (1000.0, 1000.0, 1000.0)
    bpy.ops.object.transform_apply(scale=True)
    results.append(check_coverage("tub_mm_units", tub))
    results.append(run_case("tub_mm_units", tub, render_dir))
    for path in files:
        reset()
        ob = import_file(path)
        name = os.path.splitext(os.path.basename(path))[0].replace(" ", "_")
        kw = {}
        mats = [s.material.name for s in ob.material_slots if s.material]
        used = {p.material_index for p in ob.data.polygons}
        mesh_mats = [s.material.name for i, s in enumerate(ob.material_slots)
                     if s.material and "mesh" in s.material.name.lower() and i in used]
        if len(mats) > 1 and mesh_mats:
            kw = {"region_mode": "MATERIAL", "material_name": mesh_mats[0]}
        if not kw:
            results.append(check_coverage(name, ob))
        results.append(run_case(name, ob, render_dir, edge_style="BAND", **kw))
    print(f"{sum(results)}/{len(results)} cases passed")
    if not all(results):
        sys.exit(1)


if __name__ == "__main__":
    main()
