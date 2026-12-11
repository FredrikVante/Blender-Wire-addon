# SPDX-License-Identifier: GPL-3.0-or-later
import bpy

from . import core, presets, preview, previews, swatch
from .props import needs_rebuild, wire_for_context, wires_on


_ICONS = None


def _icon(*names):
    """First of `names` that this Blender version has. Icon names change
    between versions, and an unknown name stops the whole panel drawing."""
    global _ICONS
    if _ICONS is None:
        _ICONS = {i.identifier for i in
                  bpy.types.UILayout.bl_rna.functions["label"].parameters["icon"].enum_items}
    for name in names:
        if name in _ICONS:
            return name
    return "NONE"


def _ok_icon():
    return _icon("STRIP_COLOR_04", "SEQUENCE_COLOR_04", "CHECKMARK")


def _stale_icon():
    return _icon("STRIP_COLOR_01", "SEQUENCE_COLOR_01", "ERROR")


def _context_info(context):
    """(settings, wire object or None, source object or None)."""
    ob = context.active_object
    wire = wire_for_context(ob)
    if wire is not None:
        return wire.wire_mesh, wire, wire.wire_mesh.source
    src = ob if ob is not None and ob.type == "MESH" else None
    return context.scene.wire_mesh, None, src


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
            col = layout.column(align=True)
            ob = context.active_object
            if ob is None:
                col.label(text="Select a mesh object", icon="INFO")
            else:
                col.label(text=f"'{ob.name}' is not a mesh ({ob.type.title()})", icon="INFO")
                col.label(text="Click the mesh itself, for example in the Outliner")
            return

        box = layout.box().column(align=True)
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

        # Main action first, so nothing below can push it out of view.
        stale = wire is not None and needs_rebuild(s)
        painting = wire is not None and context.active_object is src
        existing = wires_on(src) if wire is None else []
        col = layout.column(align=True)
        col.scale_y = 1.5
        if painting:
            col.operator("wire_mesh.finish_paint", icon="FILE_REFRESH")
            info = layout.box().column(align=True)
            info.label(text="Painting detail on the source", icon="BRUSH_DATA")
            info.label(text="Red = most segments, blue = fewest")
        elif wire is not None:
            col.alert = stale
            col.operator("wire_mesh.rebuild", icon="FILE_REFRESH")
            layout.prop(context.scene.wire_mesh, "auto_rebuild")
        elif existing:
            col.operator("wire_mesh.select_wire", text="Select Its Wire Mesh",
                         icon="RESTRICT_SELECT_OFF").name = existing[0].name
            row = layout.row()
            row.operator("wire_mesh.generate", text="Add Another Wire Mesh", icon="ADD")
        else:
            col.operator("wire_mesh.generate", text="Add Wire Mesh", icon="MOD_LATTICE")
        if wire is None and not painting:
            shown = preview.is_current(src, s)
            row = layout.row()
            row.operator("wire_mesh.preview", text="Hide Preview" if shown else "Preview Pattern",
                         icon="HIDE_ON" if shown else "HIDE_OFF")
            if preview.has_preview(src) and not shown:
                layout.label(text="Preview shows older settings", icon="INFO")

        try:
            _draw_status(layout, s, wire, stale)
            _draw_presets(context, layout)
        except Exception as exc:  # never let a display problem break the panel
            layout.label(text=f"Display error: {exc}", icon="ERROR")
        if wire is None:
            layout.label(text="Settings below apply to new wire meshes", icon="INFO")


def _draw_status(layout, s, wire, stale):
    """Green when the mesh matches its settings, red when a setting changed
    since the last build and Rebuild is needed."""
    status, edited = previews.preset_status(s)
    box = layout.box().column(align=True)
    if stale:
        box.alert = True
        box.label(text=f"Preset: {status}", icon=_stale_icon())
        box.label(text="Settings changed: click Rebuild")
    elif wire is not None:
        box.label(text=f"Preset: {status}", icon=_ok_icon())
        if s.built_info:
            box.label(text=f"Built: {s.built_info}")
    elif s.preset_name and not edited:
        box.label(text=f"Preset: {status}", icon=_ok_icon())
    else:
        box.label(text=f"Preset: {status}", icon="PRESET")


def _draw_presets(context, layout):
    wm = context.window_manager
    box = layout.box()
    box.label(text="Presets", icon="PRESET")
    if len(presets.categories()) <= 4:
        box.row(align=True).prop(wm, "wire_mesh_category", expand=True)
    else:
        box.prop(wm, "wire_mesh_category", text="")
    box.template_icon_view(wm, "wire_mesh_gallery", show_labels=True,
                           scale=8.0, scale_popup=6.0)
    row = box.row(align=True)
    row.operator("wire_mesh.save_preset", text="Save", icon="ADD")
    row.menu("WIREMESH_MT_delete_preset", text="Delete", icon="REMOVE")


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
        icon = swatch.icon_id(s)
        if icon:
            col = layout.column(align=True)
            col.template_icon(icon_value=icon, scale=6.0)
            col.label(text=f"{swatch.FIELD_MM:.0f} × {swatch.FIELD_MM:.0f} mm, true scale")
        if core.is_woven(s.pattern):
            col = layout.column(align=True)
            welded = s.pattern == "WELDED"
            col.prop(s, "cell_width", text="Line Wire Spacing (mm)" if welded else "Warp Spacing (mm)")
            col.prop(s, "cell_height", text="Cross Wire Spacing (mm)" if welded else "Weft Spacing (mm)")
            col = layout.column(align=True)
            col.prop(s, "rib_width", text="Line Wire Diameter (mm)" if welded else "Warp Diameter (mm)")
            col.prop(s, "weft_diameter", text="Cross Wire Diameter (mm)" if welded else "Weft Diameter (mm)")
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
            layout.prop(s, "corner_round")
            if s.corner_round > 0.0:
                layout.prop(s, "corner_segments")
            if s.pattern == "HEXAGON":
                layout.prop(s, "strand_angle")
            if s.pattern in ("DIAMOND", "HEXAGON"):
                layout.prop(s, "rib_tilt")
            col = layout.column(align=True)
            col.prop(s, "strand_radius", text="Strand Rounding (mm)")
            if s.strand_radius > 0.0:
                col.prop(s, "strand_sides")
                most = core.max_strand_radius(s.rib_width * s.pattern_scale / 100.0,
                                              s.rib_depth)
                if s.strand_radius > most:
                    col.label(text=f"Capped at {most:.2f} mm (fully round)", icon="INFO")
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
        layout.prop(s, "wrap_mode")
        layout.prop(s, "mode")
        layout.prop(s, "surface_gap", text="Surface Offset (mm)")
        layout.prop(s, "region_mode")
        if s.region_mode == "MATERIAL":
            layout.prop_search(s, "material_name", bpy.data, "materials")
        elif s.region_mode == "SELECTED" and s.is_wire:
            layout.operator("wire_mesh.save_region", icon=_icon("RESTRICT_SELECT_OFF", "NONE"))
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
        sub.prop(s, "trim_axis")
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
        layout.prop(s, "seam_gap", text="Close Gaps (mm)")
        layout.prop(s, "face_limit")
        if wire is not None:
            layout.operator("wire_mesh.copy_to_defaults", icon="COPYDOWN")


def menu_func(self, context):
    self.layout.operator("wire_mesh.generate", icon="MOD_LATTICE")


classes = (
    WIREMESH_MT_delete_preset,
    WIREMESH_PT_main,
    WIREMESH_PT_pattern,
    WIREMESH_PT_detail,
    WIREMESH_PT_placement,
    WIREMESH_PT_edge,
    WIREMESH_PT_advanced,
)
