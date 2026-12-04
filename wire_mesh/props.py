# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings stored on the scene (defaults for new wire meshes) and on every
generated wire object (so it can be rebuilt later)."""

import bpy
from bpy.props import (BoolProperty, EnumProperty, FloatProperty, IntProperty,
                       PointerProperty, StringProperty)

from . import core


def _mm(name, default, minimum, soft_max, description):
    return FloatProperty(name=name, default=default, min=minimum, soft_max=soft_max,
                         precision=3, description=description + " (millimetres)")


class WireMeshSettings(bpy.types.PropertyGroup):
    # Pattern
    pattern: EnumProperty(name="Pattern", items=core.PATTERNS, default="DIAMOND")
    cell_width: _mm("Cell Width", 6.0, 0.05, 100.0, "Cell width; for diamonds, the horizontal diagonal")
    cell_height: _mm("Cell Height", 4.0, 0.05, 100.0, "Cell height; for diamonds, the vertical diagonal")
    rib_width: _mm("Rib Width", 0.6, 0.01, 10.0, "Width of each rib, seen from the front")
    rib_depth: _mm("Rib Depth", 0.5, 0.01, 10.0, "Thickness of the ribs into the wall")
    pattern_scale: FloatProperty(
        name="Scale", default=100.0, min=5.0, soft_max=400.0, subtype="PERCENTAGE",
        description="Scales cell size and rib width together, keeping the proportions")
    segments: IntProperty(name="Rib Segments", default=3, min=1, max=16,
                          description="Subdivisions along each rib, so ribs bend smoothly over curves")
    pattern_rotation: FloatProperty(name="Rotation", default=0.0, subtype="ANGLE")
    offset_x: FloatProperty(name="Offset X", default=0.0, soft_min=-50.0, soft_max=50.0, precision=3,
                            description="Slide the pattern sideways on the surface (millimetres)")
    offset_y: FloatProperty(name="Offset Y", default=0.0, soft_min=-50.0, soft_max=50.0, precision=3,
                            description="Slide the pattern up or down on the surface (millimetres)")

    # Placement
    mode: EnumProperty(
        name="Mode",
        items=(("CUT", "Cut Through", "Ribs replace the wall (centred on the surface)"),
               ("RELIEF", "Relief", "Ribs sit on top of the surface")),
        default="CUT")
    surface_gap: FloatProperty(name="Surface Offset", default=0.0, soft_min=-10.0, soft_max=10.0,
                               precision=3,
                               description="Extra distance from the surface along its normal (millimetres)")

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

    # Edge
    trim_top: BoolProperty(name="Straight Top Edge", default=True,
                           description="Cut the pattern with a horizontal plane below the top, "
                                       "so the top edge is perfectly straight")
    trim_distance: _mm("Trim Below Top", 5.0, 0.0, 50.0, "How far below the highest point to cut")
    edge_style: EnumProperty(
        name="Edge",
        items=(("NONE", "None", "Ribs end flush at the edge"),
               ("TUBE", "Round Tube", "A round rim along the edge, like rolled wire"),
               ("BAND", "Flat Band", "A flat band along the edge, lying on the surface")),
        default="TUBE")
    frame_radius: _mm("Tube Radius", 3.0, 0.05, 20.0, "Radius of the rim tube")
    frame_sides: IntProperty(name="Tube Sides", default=12, min=4, max=64)
    band_width: _mm("Band Width", 5.0, 0.1, 50.0, "Width of the flat band")
    band_thickness: _mm("Band Thickness", 0.8, 0.01, 10.0, "Thickness of the flat band")

    # Advanced
    units: EnumProperty(
        name="Object Units",
        items=(("AUTO", "Auto", "Detect whether the object is modelled in metres or millimetres"),
               ("SCENE", "Scene Units", "Use the scene's unit settings"),
               ("MM", "1 Unit = 1 mm", "The object was modelled or imported with 1 unit per millimetre")),
        default="AUTO")
    unwrap_iterations: IntProperty(name="Flatten Iterations", default=20, min=1, max=200)
    merge_distance: _mm("Weld Distance", 0.01, 0.0, 1.0, "Weld split vertices closer than this")
    hide_source: BoolProperty(name="Hide Source", default=True,
                              description="Hide the source object in the viewport and in renders")

    # Set on generated wire objects only
    is_wire: BoolProperty(default=False, options={"HIDDEN"})
    source: PointerProperty(type=bpy.types.Object, name="Source",
                            description="The object this wire mesh was built on")
    edge_object: PointerProperty(type=bpy.types.Object, options={"HIDDEN"})


SETTING_FIELDS = (
    "pattern", "cell_width", "cell_height", "rib_width", "rib_depth", "pattern_scale",
    "segments", "pattern_rotation", "offset_x", "offset_y", "mode", "surface_gap",
    "region_mode", "material_name", "side_mode", "trim_top", "trim_distance",
    "edge_style", "frame_radius", "frame_sides", "band_width", "band_thickness",
    "units", "unwrap_iterations", "merge_distance", "hide_source",
)


def copy_settings(src, dst):
    for name in SETTING_FIELDS:
        setattr(dst, name, getattr(src, name))


def wire_object_for(ob):
    """The wire object `ob` belongs to (itself, or the wire whose edge it is)."""
    if ob is None:
        return None
    if ob.wire_mesh.is_wire:
        return ob
    for other in bpy.data.objects:
        if other.wire_mesh.is_wire and other.wire_mesh.edge_object == ob:
            return other
    return None


def register():
    bpy.utils.register_class(WireMeshSettings)
    bpy.types.Scene.wire_mesh = PointerProperty(type=WireMeshSettings)
    bpy.types.Object.wire_mesh = PointerProperty(type=WireMeshSettings)


def unregister():
    del bpy.types.Object.wire_mesh
    del bpy.types.Scene.wire_mesh
    bpy.utils.unregister_class(WireMeshSettings)
