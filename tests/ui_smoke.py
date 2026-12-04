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
bad = [i for i in re.findall(r'icon="([A-Z_]+)"', src) if i not in icons]
print("unknown icons:", bad)

rt.reset()
ob = rt.make_tub()
bpy.context.view_layer.objects.active = ob


def draw_all(label):
    for cls in ui.classes:
        fake = SimpleNamespace(layout=MagicMock())
        if hasattr(cls, "setup"):
            fake.setup = lambda f=fake: f.layout
        cls.draw(fake, bpy.context)
    print("drew all panels:", label)


draw_all("source selected")
rt.run_case("smoke", ob)
draw_all("wire selected")
wire = bpy.context.active_object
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
bpy.context.scene.unit_settings.scale_length = 1.0
sys.exit(1 if bad else 0)
