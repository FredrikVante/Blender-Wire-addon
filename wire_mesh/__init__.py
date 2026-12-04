# SPDX-License-Identifier: GPL-3.0-or-later
"""Wire Mesh: wrap quad-only expanded metal and wire patterns onto surfaces."""

import math

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from . import core


class WIREMESH_OT_generate(bpy.types.Operator):
    """Wrap a wire mesh pattern onto the active object"""

    bl_idname = "wire_mesh.generate"
    bl_label = "Add Wire Mesh"
    bl_options = {"REGISTER", "UNDO"}

    # Pattern
    pattern: EnumProperty(name="Pattern", items=core.PATTERNS, default="DIAMOND")
    cell_width: FloatProperty(name="Cell Width (mm)", default=6.0, min=0.05, soft_max=100.0,
                              precision=3, description="Cell width in millimetres")
    cell_height: FloatProperty(name="Cell Height (mm)", default=4.0, min=0.05, soft_max=100.0,
                               precision=3, description="Cell height in millimetres")
    rib_width: FloatProperty(name="Rib Width (mm)", default=0.6, min=0.01, soft_max=10.0,
                             precision=3, description="Rib width in millimetres")
    rib_depth: FloatProperty(name="Rib Depth (mm)", default=0.5, min=0.01, soft_max=10.0,
                             precision=3, description="Rib depth (thickness) in millimetres")
    segments: IntProperty(name="Rib Segments", default=3, min=1, max=16,
                          description="Subdivisions along each rib, so ribs bend smoothly over curves")
    pattern_rotation: FloatProperty(name="Rotation", default=0.0, subtype="ANGLE")

    # Placement
    mode: EnumProperty(
        name="Mode",
        items=(("CUT", "Cut Through", "Ribs replace the wall (centred on the surface)"),
               ("RELIEF", "Relief", "Ribs sit on top of the surface")),
        default="CUT")
    surface_gap: FloatProperty(name="Offset (mm)", default=0.0, soft_min=-10.0, soft_max=10.0,
                               precision=3,
                               description="Extra distance from the surface along its normal, in millimetres")

    # Region
    region_mode: EnumProperty(
        name="Region",
        items=(("ALL", "Whole Object", "Use every face"),
               ("MATERIAL", "Material", "Use the faces with one material"),
               ("SELECTED", "Selected Faces", "Use the faces selected in Edit Mode")),
        default="ALL")
    material_name: StringProperty(name="Material")
    side_mode: EnumProperty(
        name="Side",
        items=(("AUTO", "Outer Side", "For thick shells, keep only the outside surface"),
               ("ALL", "As Is", "Use the region exactly as it is")),
        default="AUTO")

    # Frame
    add_frame: BoolProperty(name="Frame", default=True,
                            description="Add a tube along open edges so rib ends are hidden inside it")
    frame_radius: FloatProperty(name="Frame Radius (mm)", default=3.0, min=0.05, soft_max=20.0,
                                precision=3)
    frame_sides: IntProperty(name="Frame Sides", default=12, min=4, max=64)

    # Advanced
    unwrap_iterations: IntProperty(name="Flatten Iterations", default=20, min=1, max=200)
    merge_distance: FloatProperty(name="Weld Distance (mm)", default=0.01, min=0.0, soft_max=1.0,
                                  precision=4)
    units: EnumProperty(
        name="Object Units",
        items=(("AUTO", "Auto", "Detect whether the object is modelled in metres or millimetres"),
               ("SCENE", "Scene Units", "Use the scene's unit settings (metres by default)"),
               ("MM", "1 Unit = 1 mm", "The object was modelled or imported with 1 unit per millimetre")),
        default="AUTO")
    hide_source: BoolProperty(name="Hide Source", default=False,
                              description="Hide the source object in the viewport and in renders")

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        return ob is not None and ob.type == "MESH"

    def invoke(self, context, event):
        ob = context.active_object
        if ob.active_material is not None and not self.material_name:
            self.material_name = ob.active_material.name
        return self.execute(context)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        col = layout.column(heading="Pattern")
        col.prop(self, "pattern", text="")
        col.prop(self, "cell_width")
        col.prop(self, "cell_height")
        col.prop(self, "rib_width")
        col.prop(self, "rib_depth")
        col.prop(self, "segments")
        col.prop(self, "pattern_rotation")
        col = layout.column(heading="Placement")
        col.prop(self, "mode")
        col.prop(self, "surface_gap")
        col = layout.column(heading="Region")
        col.prop(self, "region_mode", text="")
        if self.region_mode == "MATERIAL":
            ob = context.active_object
            if ob is not None:
                col.prop_search(self, "material_name", bpy.data, "materials")
        col.prop(self, "side_mode")
        col = layout.column(heading="Frame")
        col.prop(self, "add_frame", text="")
        sub = col.column()
        sub.active = self.add_frame
        sub.prop(self, "frame_radius")
        sub.prop(self, "frame_sides")
        col = layout.column(heading="Advanced")
        col.prop(self, "units")
        col.prop(self, "unwrap_iterations")
        col.prop(self, "merge_distance")
        col.prop(self, "hide_source")

    def execute(self, context):
        src = context.active_object
        if src.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        try:
            result = core.generate(src, self)
        except core.WireError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        if self.hide_source:
            src.hide_set(True)
            src.hide_render = True
        for ob in context.view_layer.objects:
            ob.select_set(False)
        for ob in result["objects"]:
            ob.select_set(True)
        context.view_layer.objects.active = src if not self.hide_source else result["objects"][0]
        msg = (f"Wire mesh: {result['faces']:,} faces in {result['seconds']:.1f} s "
               f"({result['units_label']})")
        if result["non_quads"]:
            msg += f" ({result['non_quads']} non-quad faces)"
            self.report({"WARNING"}, msg)
        else:
            self.report({"INFO"}, msg)
        return {"FINISHED"}


class WIREMESH_PT_panel(bpy.types.Panel):
    bl_label = "Wire Mesh"
    bl_idname = "WIREMESH_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Wire Mesh"

    def draw(self, context):
        layout = self.layout
        ob = context.active_object
        if ob is None or ob.type != "MESH":
            layout.label(text="Select a mesh object", icon="INFO")
            return
        layout.label(text=ob.name, icon="MESH_DATA")
        layout.operator(WIREMESH_OT_generate.bl_idname, icon="MOD_LATTICE")
        layout.label(text="Adjust in the Adjust Last Operation panel", icon="INFO")


def _menu(self, context):
    self.layout.operator(WIREMESH_OT_generate.bl_idname, icon="MOD_LATTICE")


classes = (WIREMESH_OT_generate, WIREMESH_PT_panel)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.VIEW3D_MT_object.append(_menu)


def unregister():
    bpy.types.VIEW3D_MT_object.remove(_menu)
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
