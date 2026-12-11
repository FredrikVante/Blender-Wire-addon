# SPDX-License-Identifier: GPL-3.0-or-later
"""Draws every panel and menu against a recording layout, to catch errors in
UI code paths without a window. Also checks that every icon name exists."""
import os
import re
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

import bpy  # noqa: E402
import run_tests as rt  # noqa: E402
from wire_mesh import ui  # noqa: E402

icons = {i.identifier for i in bpy.types.UILayout.bl_rna.functions["operator"].parameters["icon"].enum_items}
src = open(os.path.join(ROOT, "wire_mesh", "ui.py")).read()
bad = [i for i in re.findall(r'icon="([A-Z0-9_]+)"', src) if i not in icons]
print("unknown icons:", bad)

rt.reset()
ob = rt.make_tub()
bpy.context.view_layer.objects.active = ob


class StrictLayout:
    """Stands in for UILayout: every call returns another layout, and an
    unknown icon name raises, as it does in Blender (which then stops
    drawing the rest of the panel)."""

    def __getattr__(self, name):
        def call(*args, **kwargs):
            icon = kwargs.get("icon")
            if str(kwargs.get("text", "")).startswith("Display error"):
                raise RuntimeError(kwargs["text"])
            if icon is not None and icon not in icons:
                raise TypeError(f"{name}(): icon '{icon}' not found")
            if name == "prop" and args:
                getattr(args[0], args[1])  # property must exist
            return StrictLayout()
        return call

    def __setattr__(self, name, value):
        pass


def draw_all(label):
    for cls in ui.classes:
        fake = SimpleNamespace(layout=StrictLayout())
        if hasattr(cls, "setup"):
            fake.setup = lambda f=fake: f.layout
        cls.draw(fake, bpy.context)
    print("drew all panels:", label)


draw_all("source selected")
rt.run_case("smoke", ob)
draw_all("wire selected")
wire = bpy.context.active_object
# Source of an existing wire: offers to select it instead of a duplicate.
ob.hide_set(False)
bpy.context.view_layer.objects.active = ob
draw_all("source with a wire")
assert bpy.ops.wire_mesh.select_wire(name=wire.name) == {"FINISHED"}
assert bpy.context.active_object is wire
for mode in ("FIXED", "AUTO", "WEIGHT"):
    wire.wire_mesh.detail_mode = mode
    for pattern in ("DIAMOND", "STRANDED"):
        wire.wire_mesh.pattern = pattern
        draw_all(f"{mode} {pattern}")
wire.wire_mesh.pattern = "DIAMOND"

# Paint Detail flow: weight paint the source, then rebuild from there.
assert bpy.ops.wire_mesh.paint_detail() == {"FINISHED"}
assert bpy.context.active_object is ob and ob.mode == "WEIGHT_PAINT"
assert "Wire Detail" in ob.vertex_groups and wire.wire_mesh.detail_mode == "WEIGHT"
draw_all("painting detail")
ob.vertex_groups["Wire Detail"].add([v.index for v in ob.data.vertices if v.co.z < 0], 1.0, "REPLACE")
before = len(wire.data.polygons)
assert bpy.ops.wire_mesh.finish_paint() == {"FINISHED"}
assert bpy.context.active_object is wire and ob.mode == "OBJECT"
print(f"paint flow ok: {before:,} -> {len(wire.data.polygons):,} faces after painting")
# Preset gallery: categories, picking a thumbnail applies the preset and
# records it; the status turns red after a change and green after Rebuild.
from wire_mesh import presets, previews  # noqa: E402
from wire_mesh.props import needs_rebuild  # noqa: E402
wm = bpy.context.window_manager
missing = [n for n, v in presets.all_presets().items()
           if previews._pcoll.get(presets.thumbnail_key(n, v)) is None
           or previews._pcoll[presets.thumbnail_key(n, v)].image_size[0] == 0]
print("presets without a thumbnail:", missing)
bad += missing
s = wire.wire_mesh
assert not needs_rebuild(s), "fresh build should be up to date"
wm.wire_mesh_category = str(presets.categories().index("Woven wire"))
items = previews._gallery_items(wm, bpy.context)
assert all(presets.category_of(presets.all_presets()[i[1]]) == "Woven wire" for i in items[1:])
wm.wire_mesh_gallery = items[2][0]
assert s.preset_name == items[2][1] and wm.wire_mesh_gallery == items[2][0]
assert needs_rebuild(s), "applying a preset should need a rebuild"
draw_all("preset applied, stale")
assert bpy.ops.wire_mesh.rebuild() == {"FINISHED"}
assert not needs_rebuild(s)
print("status:", previews.preset_status(s), "|", s.built_info)
s.cell_width += 1.0
assert wm.wire_mesh_gallery == items[2][0] and previews.preset_status(s)[1] and needs_rebuild(s)
print("status after edit:", previews.preset_status(s))
draw_all("preset edited")

# User preset in a new category.
presets.save("Smoke basket", s, "Baskets")
assert "Baskets" in presets.categories()
assert presets.category_of(presets.all_presets()["Smoke basket"]) == "Baskets"
presets.delete("Smoke basket")
assert "Baskets" not in presets.categories()

# Too dense: a clear message that names the scale to use.
s.pattern_scale = 10.0
try:
    bpy.ops.wire_mesh.rebuild()
    raise AssertionError("expected an error")
except RuntimeError as exc:
    print("too dense message:", str(exc).strip())
    assert "Scale is 10%" in str(exc)
bpy.context.scene.unit_settings.scale_length = 1.0
sys.exit(1 if bad else 0)
