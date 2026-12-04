# SPDX-License-Identifier: GPL-3.0-or-later
"""Wire Mesh: wrap quad-only expanded metal and wire patterns onto surfaces."""

# When the extension is updated or re-enabled, Blender re-runs this file but
# keeps the submodules it imported before. Reload them so old and new code
# never mix (that mix caused "KeyError: 'units_label'" after the 0.1.1 update).
if "core" in locals():
    import importlib

    core = importlib.reload(core)  # noqa: F821
    props = importlib.reload(props)  # noqa: F821
    presets = importlib.reload(presets)  # noqa: F821
    operators = importlib.reload(operators)  # noqa: F821
    ui = importlib.reload(ui)  # noqa: F821
else:
    from . import core, props, presets, operators, ui

import bpy


def register():
    props.register()
    for cls in operators.classes + ui.classes:
        bpy.utils.register_class(cls)
    bpy.types.VIEW3D_MT_object.append(ui.menu_func)


def unregister():
    bpy.types.VIEW3D_MT_object.remove(ui.menu_func)
    for cls in reversed(operators.classes + ui.classes):
        bpy.utils.unregister_class(cls)
    props.unregister()
