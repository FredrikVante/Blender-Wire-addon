# SPDX-License-Identifier: GPL-3.0-or-later
"""Wire Mesh: wrap quad-only expanded metal and wire patterns onto surfaces."""

# When the extension is updated or re-enabled, Blender re-runs this file but
# keeps the submodules it imported before. Reload them so old and new code
# never mix (that mix caused "KeyError: 'units_label'" after the 0.1.1 update).
if "core" in locals():
    import importlib

    from . import core, weave, wrap, props, presets, previews, operators, ui

    # Order matters: each module is reloaded after the ones it imports from.
    core = importlib.reload(core)
    weave = importlib.reload(weave)
    wrap = importlib.reload(wrap)
    props = importlib.reload(props)
    presets = importlib.reload(presets)
    previews = importlib.reload(previews)
    operators = importlib.reload(operators)
    ui = importlib.reload(ui)
else:
    from . import core, weave, wrap, props, presets, previews, operators, ui

import bpy


def register():
    props.register()
    previews.register()
    for cls in operators.classes + ui.classes:
        bpy.utils.register_class(cls)
    bpy.types.VIEW3D_MT_object.append(ui.menu_func)


def unregister():
    bpy.types.VIEW3D_MT_object.remove(ui.menu_func)
    for cls in reversed(operators.classes + ui.classes):
        bpy.utils.unregister_class(cls)
    previews.unregister()
    props.unregister()
