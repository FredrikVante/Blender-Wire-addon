# SPDX-License-Identifier: GPL-3.0-or-later
import bpy

from . import core, presets
from .props import wire_object_for


def _context_info(context):
    """(settings, wire object or None, source object or None)."""
    ob = context.active_object
    wire = wire_object_for(ob)
    if wire is not None:
        return wire.wire_mesh, wire, wire.wire_mesh.source
    src = ob if ob is not None and ob.type == "MESH" else None
    return context.scene.wire_mesh, None, src


class WIREMESH_MT_presets(bpy.types.Menu):
    bl_label = "Presets"
    bl_idname = "WIREMESH_MT_presets"

    def draw(self, context):
        layout = self.layout
        for name in presets.BUILTIN:
            layout.operator("wire_mesh.apply_preset", text=name).name = name
        user = presets.user_presets()
        if user:
            layout.separator()
            for name in user:
                layout.operator("wire_mesh.apply_preset", text=name, icon="USER").name = name


class WIREMESH_MT_delete_preset(bpy.types.Menu):
    bl_label = "Delete Preset"
    bl_idname = "WIREMESH_MT_delete_preset"

    def draw(self, context):
        layout = self.layout
        user = presets.user_presets()
        if not user:
            layout.label(text="No saved presets")
        for name in user:
            layout.operator("wire_mesh.delete_preset", text=name, icon="X").name = name


class WIREMESH_PT_main(bpy.types.Panel):
    bl_label = "Wire Mesh"
    bl_idname = "WIREMESH_PT_main"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Wire Mesh"

    def draw(self, context):
        layout = self.layout
        s, wire, src = _context_info(context)
        if src is None:
            layout.label(text="Select a mesh object", icon="INFO")
            return

        box = layout.box()
        if wire is not None:
            box.label(text=f"Wire mesh on: {src.name}", icon="MOD_LATTICE")
        else:
            box.label(text=f"Object: {src.name}", icon="MESH_DATA")
        dims, label = core.object_size_mm(src, s.units)
        box.label(text="Size: " + " × ".join(f"{d:.1f}" for d in dims) + " mm")
        box.label(text=f"Units: {label}")
        scale = context.scene.unit_settings.scale_length
        if label == "detected 1 unit = 1 mm" and abs(scale - 0.001) > 1e-9:
            col = box.column(align=True)
            col.alert = True
            col.label(text="Object is in mm but the scene is not", icon="ERROR")
            col.operator("wire_mesh.set_scene_mm", icon="DRIVER_DISTANCE")

        row = layout.row(align=True)
        row.menu("WIREMESH_MT_presets", icon="PRESET")
        row.operator("wire_mesh.save_preset", text="", icon="ADD")
        row.menu("WIREMESH_MT_delete_preset", text="", icon="REMOVE")

        col = layout.column()
        col.scale_y = 1.5
        if wire is not None:
            col.operator("wire_mesh.rebuild", icon="FILE_REFRESH")
        else:
            col.operator("wire_mesh.generate", icon="MOD_LATTICE")
            layout.label(text="Settings below apply to new wire meshes", icon="INFO")


class _Sub:
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Wire Mesh"
    bl_parent_id = "WIREMESH_PT_main"

    @classmethod
    def poll(cls, context):
        return _context_info(context)[2] is not None

    def setup(self):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        return layout


class WIREMESH_PT_pattern(_Sub, bpy.types.Panel):
    bl_label = "Pattern"
    bl_idname = "WIREMESH_PT_pattern"

    def draw(self, context):
        layout = self.setup()
        s = _context_info(context)[0]
        layout.prop(s, "pattern")
        col = layout.column(align=True)
        col.prop(s, "cell_width", text="Cell Width (mm)")
        col.prop(s, "cell_height", text="Height (mm)")
        col = layout.column(align=True)
        col.prop(s, "rib_width", text="Rib Width (mm)")
        col.prop(s, "rib_depth", text="Depth (mm)")
        layout.prop(s, "pattern_scale")
        layout.prop(s, "segments")
        layout.prop(s, "pattern_rotation")
        col = layout.column(align=True)
        col.prop(s, "offset_x", text="Offset X (mm)")
        col.prop(s, "offset_y", text="Y (mm)")


class WIREMESH_PT_placement(_Sub, bpy.types.Panel):
    bl_label = "Placement"
    bl_idname = "WIREMESH_PT_placement"

    def draw(self, context):
        layout = self.setup()
        s, _, src = _context_info(context)
        layout.prop(s, "mode")
        layout.prop(s, "surface_gap", text="Surface Offset (mm)")
        layout.prop(s, "region_mode")
        if s.region_mode == "MATERIAL":
            layout.prop_search(s, "material_name", bpy.data, "materials")
        layout.prop(s, "side_mode")
        layout.prop(s, "hide_source")


class WIREMESH_PT_edge(_Sub, bpy.types.Panel):
    bl_label = "Edge"
    bl_idname = "WIREMESH_PT_edge"

    def draw(self, context):
        layout = self.setup()
        s = _context_info(context)[0]
        layout.prop(s, "trim_top")
        sub = layout.column()
        sub.active = s.trim_top
        sub.prop(s, "trim_distance", text="Trim Below Top (mm)")
        layout.prop(s, "edge_style")
        if s.edge_style == "TUBE":
            layout.prop(s, "frame_radius", text="Tube Radius (mm)")
            layout.prop(s, "frame_sides")
        elif s.edge_style == "BAND":
            layout.prop(s, "band_width", text="Band Width (mm)")
            layout.prop(s, "band_thickness", text="Band Thickness (mm)")


class WIREMESH_PT_advanced(_Sub, bpy.types.Panel):
    bl_label = "Advanced"
    bl_idname = "WIREMESH_PT_advanced"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.setup()
        s, wire, _ = _context_info(context)
        layout.prop(s, "units")
        layout.prop(s, "unwrap_iterations")
        layout.prop(s, "merge_distance", text="Weld Distance (mm)")
        if wire is not None:
            layout.operator("wire_mesh.copy_to_defaults", icon="COPYDOWN")


def menu_func(self, context):
    self.layout.operator("wire_mesh.generate", icon="MOD_LATTICE")


classes = (
    WIREMESH_MT_presets,
    WIREMESH_MT_delete_preset,
    WIREMESH_PT_main,
    WIREMESH_PT_pattern,
    WIREMESH_PT_placement,
    WIREMESH_PT_edge,
    WIREMESH_PT_advanced,
)
