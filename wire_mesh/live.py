# SPDX-License-Identifier: GPL-3.0-or-later
"""Auto Rebuild: rebuild the active wire mesh shortly after its settings
change, so edits show on the model without clicking Rebuild.

A timer checks the active wire a few times a second. It waits until the
settings have stopped changing (a slider is let go) before rebuilding, and
won't retry settings that just failed, so an error isn't repeated forever.
"""

import bpy

from .props import settings_hash, wire_for_context

INTERVAL = 0.3   # seconds between checks
SETTLE = 0.6     # settings must be unchanged this long before a rebuild

_seen = None     # (wire name, hash) seen at the last check
_since = 0.0     # how long _seen has been unchanged
_failed = None   # (wire name, hash) whose rebuild failed


def _view3d_override(context):
    for win in context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                for region in area.regions:
                    if region.type == "WINDOW":
                        return dict(window=win, area=area, region=region)
    return None


def _tick():
    global _seen, _since, _failed
    context = bpy.context
    scene = getattr(context, "scene", None)
    if scene is None or not scene.wire_mesh.auto_rebuild:
        _seen = None
        return INTERVAL
    ob = context.view_layer.objects.active if context.view_layer else None
    wire = wire_for_context(ob)
    if wire is None or ob.mode != "OBJECT" or wire.wire_mesh.source is None:
        _seen = None
        return INTERVAL
    s = wire.wire_mesh
    h = settings_hash(s)
    state = (wire.name, h)
    if h == s.built_hash or state == _failed:
        _seen = None
        return INTERVAL
    if state != _seen:
        _seen, _since = state, 0.0
        return INTERVAL
    _since += INTERVAL
    if _since < SETTLE:
        return INTERVAL
    override = _view3d_override(context) or {}
    try:
        with context.temp_override(active_object=wire, object=wire, **override):
            result = bpy.ops.wire_mesh.rebuild()
    except RuntimeError:
        result = {"CANCELLED"}
    if "FINISHED" not in result:
        _failed = state
    _seen = None
    return INTERVAL


def register():
    if not bpy.app.timers.is_registered(_tick):
        bpy.app.timers.register(_tick, first_interval=INTERVAL, persistent=True)


def unregister():
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
