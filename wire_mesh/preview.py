# SPDX-License-Identifier: GPL-3.0-or-later
"""Pattern preview in the 3D viewport: the centre lines of the ribs or wires
drawn on the surface, before any mesh is built.

It is much quicker than building (no solid is made), and the flattening it
does is cached, so the Add Wire Mesh that follows is quicker too.
"""

import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from . import core

COLOR = (1.0, 0.55, 0.1, 0.9)
WIDTH = 1.5

_previews = {}   # object name -> dict(points, key, batch)
_handle = None


def preview_key(ob, settings):
    from .props import settings_hash
    return (settings_hash(settings), len(ob.data.vertices) if ob.data else 0)


def has_preview(ob):
    return ob is not None and ob.name in _previews


def is_current(ob, settings):
    p = _previews.get(ob.name) if ob is not None else None
    return p is not None and p["key"] == preview_key(ob, settings)


def make(ob, settings):
    points, notes = core.preview_lines(ob, settings)
    _previews[ob.name] = dict(points=points, key=preview_key(ob, settings), batch=None,
                              lines=len(points) // 2)
    _ensure_handler()
    _redraw()
    return len(points) // 2, notes


def clear(ob=None):
    if ob is None:
        _previews.clear()
    else:
        _previews.pop(ob.name, None)
    _redraw()


def _redraw():
    wm = getattr(bpy.context, "window_manager", None)
    if wm is None:
        return
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _draw():
    if not _previews:
        return
    try:
        shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    except (ValueError, SystemError):
        return
    region = bpy.context.region
    gpu.state.blend_set("ALPHA")
    gpu.state.depth_test_set("LESS_EQUAL")
    shader.uniform_float("viewportSize", (region.width, region.height))
    shader.uniform_float("lineWidth", WIDTH)
    for name, p in list(_previews.items()):
        ob = bpy.data.objects.get(name)
        if ob is None:
            _previews.pop(name, None)
            continue
        if not ob.visible_get():
            continue
        if p["batch"] is None:
            p["batch"] = batch_for_shader(shader, "LINES", {"pos": p["points"]})
        gpu.matrix.push()
        gpu.matrix.multiply_matrix(ob.matrix_world)
        shader.uniform_float("color", COLOR)
        p["batch"].draw(shader)
        gpu.matrix.pop()
    gpu.state.depth_test_set("NONE")
    gpu.state.blend_set("NONE")


def _ensure_handler():
    global _handle
    if _handle is None:
        _handle = bpy.types.SpaceView3D.draw_handler_add(_draw, (), "WINDOW", "POST_VIEW")


def register():
    pass


def unregister():
    global _handle
    if _handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, "WINDOW")
        _handle = None
    _previews.clear()
