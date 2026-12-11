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


_chosen_category = None  # the category picked in this session, if any


def current_category(context):
    cats = presets.categories()
    if _chosen_category in cats:
        return _chosen_category
    values = presets.all_presets().get(target_settings(context).preset_name)
    return presets.category_of(values) if values else cats[0]


_cat_items = []
_cat_key = None
_gallery_key = None


def _category_items(self, context):
    # Blender keeps pointers into the strings of the list returned here while
    # it draws the tabs, and calls this again for each tab. A fresh list every
    # call frees the strings the other tabs still use, so the last tab
    # flickered or showed garbage. Hand back the same list until it changes.
    global _cat_items, _cat_key
    cats = tuple(presets.categories())
    if cats != _cat_key:
        _cat_key = cats
        _cat_items = [(str(i), c, f"Show the '{c}' presets", i) for i, c in enumerate(cats)]
    return _cat_items


def _category_get(self):
    cats = presets.categories()
    return cats.index(current_category(bpy.context))


def _category_set(self, value):
    global _chosen_category
    cats = presets.categories()
    if 0 <= value < len(cats):
        _chosen_category = cats[value]


def _gallery_items(self, context):
    """Presets of the current category. Values are global positions, so they
    stay the same whichever category is shown."""
    global _items, _gallery_key
    cat = current_category(context)
    pattern = target_settings(context).pattern
    base = presets.PATTERN_THUMB.get(pattern)
    none_icon = icon_id(base, presets.BUILTIN[base]) if base else 0
    entries = tuple((i, name, icon_id(name, values))
                    for i, (name, values) in enumerate(presets.all_presets().items(), start=1)
                    if presets.category_of(values) == cat)
    key = (cat, none_icon, entries)
    if key != _gallery_key:  # same list while nothing changes (see _category_items)
        _gallery_key = key
        _items = [("NONE", "Custom", "Your own settings, not one of the presets below",
                   none_icon or "PRESET", 0)]
        _items += [(str(i), name, f"Apply the '{name}' preset", icon, i)
                   for i, name, icon in entries]
    return _items


def _gallery_get(self):
    context = bpy.context
    s = target_settings(context)
    all_p = presets.all_presets()
    name = s.preset_name
    # Show the preset the settings came from, even after edits: the status
    # line says "(edited)".
    if name in all_p and presets.category_of(all_p[name]) == current_category(context):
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
    bpy.types.WindowManager.wire_mesh_category = EnumProperty(
        name="Category", description="Which group of presets to show",
        items=_category_items, get=_category_get, set=_category_set)
    bpy.types.WindowManager.wire_mesh_gallery = EnumProperty(
        name="Preset", description="Pick a preset by its picture",
        items=_gallery_items, get=_gallery_get, set=_gallery_set)


def unregister():
    global _pcoll
    del bpy.types.WindowManager.wire_mesh_gallery
    del bpy.types.WindowManager.wire_mesh_category
    if _pcoll is not None:
        bpy.utils.previews.remove(_pcoll)
        _pcoll = None
