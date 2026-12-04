# SPDX-License-Identifier: GPL-3.0-or-later
"""Preset thumbnails and the preset gallery shown in the panel."""

import os

import bpy
import bpy.utils.previews
from bpy.props import EnumProperty

from . import presets

THUMB_DIR = os.path.join(os.path.dirname(__file__), "thumbnails")
_pcoll = None
_items = []  # Blender needs a lasting reference to dynamic enum items.


def icon_id(name, values):
    key = presets.thumbnail_key(name, values)
    if _pcoll is None or key is None or key not in _pcoll:
        return 0
    return _pcoll[key].icon_id


def target_settings(context):
    """Settings the panel is editing: the active wire's, or the scene defaults."""
    from .props import wire_for_context

    wire = wire_for_context(context.active_object)
    return wire.wire_mesh if wire is not None else context.scene.wire_mesh


def _gallery_items(self, context):
    global _items
    items = [("NONE", "Custom", "Settings that don't match a preset", "PRESET", 0)]
    for i, (name, values) in enumerate(presets.all_presets().items(), start=1):
        items.append((str(i), name, f"Apply the '{name}' preset", icon_id(name, values), i))
    _items = items
    return items


def _gallery_get(self):
    s = target_settings(bpy.context)
    all_p = presets.all_presets()
    name = s.preset_name
    if name in all_p and presets.matches(s, all_p[name]):
        return list(all_p).index(name) + 1
    return 0


def _gallery_set(self, value):
    if value <= 0:
        return
    all_p = presets.all_presets()
    names = list(all_p)
    if value - 1 < len(names):
        name = names[value - 1]
        presets.apply(target_settings(bpy.context), all_p[name], name)


def preset_status(settings):
    """(label, edited) describing the preset the settings came from."""
    name = settings.preset_name
    if not name:
        return "No preset", False
    values = presets.all_presets().get(name)
    if values is None:
        return f"{name} (deleted)", True
    if presets.matches(settings, values):
        return name, False
    return f"{name} (edited)", True


def register():
    global _pcoll
    _pcoll = bpy.utils.previews.new()
    if os.path.isdir(THUMB_DIR):
        for fn in sorted(os.listdir(THUMB_DIR)):
            if fn.endswith(".png"):
                _pcoll.load(fn[:-4], os.path.join(THUMB_DIR, fn), "IMAGE")
    bpy.types.WindowManager.wire_mesh_gallery = EnumProperty(
        name="Preset", description="Pick a preset by its picture",
        items=_gallery_items, get=_gallery_get, set=_gallery_set)


def unregister():
    global _pcoll
    del bpy.types.WindowManager.wire_mesh_gallery
    if _pcoll is not None:
        bpy.utils.previews.remove(_pcoll)
        _pcoll = None
