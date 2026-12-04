# SPDX-License-Identifier: GPL-3.0-or-later
import bpy

from . import core, presets, previews
from .props import wire_for_context


def _context_info(context):
    """(settings, wire object or None, source object or None)."""
    ob = context.active_object
    wire = wire_for_context(ob)
    if wire is not None:
        return wire.wire_mesh, wire, wire.wire_mesh.source
    src = ob if ob is not None and ob.type == "MESH" else None
    return context.scene.wire_mesh, None, src


class WIREMESH_MT_presets(bpy.types.Menu):
    bl_label = "Presets"
    bl_idname = "WIREMESH_MT_presets"

    def draw(self, context):
        layout = self.layout
        for name, values in presets.BUILTIN.items():
            layout.operator("wire_mesh.apply_preset", text=name,
                            icon_value=previews.icon_id(name, values)).name = name
        user = presets.user_presets()
        if user:
            layout.separator()
            for name, values in user.items():
                layout.operator("wire_mesh.apply_preset", text=name,
                                icon_value=previews.icon_id(name, values)).name = name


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

        status, edited = previews.preset_status(s)
        row = layout.row()
        row.template_icon_view(context.window_manager, "wire_mesh_gallery",
                               show_labels=True, scale=5.0, scale_popup=6.0)
        col = row.column(align=True)
        col.label(text="Preset:")
        sub = col.row()
        sub.alert = edited
        sub.label(text=status, icon="PRESET" if not edited else "GREASEPENCIL")
        col.separator()
        buttons = col.row(align=True)
        buttons.menu("WIREMESH_MT_presets", text="List", icon="COLLAPSEMENU")
        buttons.operator("wire_mesh.save_preset", text="", icon="ADD")
        buttons.menu("WIREMESH_MT_delete_preset", text="", icon="REMOVE")

        col = layout.column()
        col.scale_y = 1.5
        if wire is not None and context.active_object is src:
            info = layout.box().column(align=True)
            info.label(text="Painting detail on the source", icon="BRUSH_DATA")
            info.label(text="Red = most segments, blue = fewest")
            col.operator("wire_mesh.finish_paint", icon="FILE_REFRESH")
        elif wire is not None:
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
        if core.is_woven(s.pattern):
            col = layout.column(align=True)
            col.prop(s, "cell_width", text="Warp Spacing (mm)")
            col.prop(s, "cell_height", text="Weft Spacing (mm)")
            col = layout.column(align=True)
            col.prop(s, "rib_width", text="Warp Diameter (mm)")
            col.prop(s, "weft_diameter", text="Weft Diameter (mm)")
            if s.pattern == "STRANDED":
                layout.prop(s, "strand_count")
            layout.prop(s, "wire_sides")
        else:
            col = layout.column(align=True)
            col.prop(s, "cell_width", text="Cell Width (mm)")
            col.prop(s, "cell_height", text="Height (mm)")
            col = layout.column(align=True)
            col.prop(s, "rib_width", text="Rib Width (mm)")
            col.prop(s, "rib_depth", text="Depth (mm)")
        layout.prop(s, "pattern_scale")
        layout.prop(s, "pattern_rotation")
        col = layout.column(align=True)
        col.prop(s, "offset_x", text="Offset X (mm)")
        col.prop(s, "offset_y", text="Y (mm)")


class WIREMESH_PT_detail(_Sub, bpy.types.Panel):
    bl_label = "Detail"
    bl_idname = "WIREMESH_PT_detail"

    def draw(self, context):
        layout = self.setup()
        s, _, src = _context_info(context)
        layout.prop(s, "detail_mode")
        if s.detail_mode == "FIXED":
            layout.prop(s, "segments")
            return
        col = layout.column(align=True)
        col.prop(s, "segments_min", text="Segments Min")
        col.prop(s, "segments_max", text="Max")
        if s.detail_mode == "AUTO":
            layout.prop(s, "detail_angle")
        else:
            layout.prop_search(s, "detail_group", src, "vertex_groups")
            if context.mode != "PAINT_WEIGHT":
                layout.operator("wire_mesh.paint_detail", icon="BRUSH_DATA")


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
    WIREMESH_PT_detail,
    WIREMESH_PT_placement,
    WIREMESH_PT_edge,
    WIREMESH_PT_advanced,
)
