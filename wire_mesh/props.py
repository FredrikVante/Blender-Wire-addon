# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings stored on the scene (defaults for new wire meshes) and on every
generated wire object (so it can be rebuilt later)."""

import math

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
    cell_width: _mm("Cell Width", 6.0, 0.05, 100.0, "Cell width; for diamonds, the horizontal diagonal; "
                     "for weaves, the distance between warp wires")
    cell_height: _mm("Cell Height", 4.0, 0.05, 100.0, "Cell height; for diamonds, the vertical diagonal; "
                      "for weaves, the distance between weft wires")
    rib_width: _mm("Rib Width", 0.6, 0.01, 10.0, "Width of each rib, seen from the front; for weaves, the warp wire diameter")
    rib_depth: _mm("Rib Depth", 0.5, 0.01, 10.0, "Thickness of the ribs into the wall")
    pattern_scale: FloatProperty(
        name="Scale", default=100.0, min=5.0, soft_max=400.0, subtype="PERCENTAGE",
        description="Scales cell size and rib width together, keeping the proportions")
    weft_diameter: _mm("Weft Diameter", 0.0, 0.0, 10.0,
                       "Diameter of the weft (cross) wires of a weave; 0 uses the warp diameter")
    strand_count: IntProperty(name="Wires per Strand", default=6, min=2, max=16,
                              description="Parallel wires side by side in each strand (Stranded pattern)")
    wire_sides: IntProperty(name="Wire Sides", default=8, min=4, max=32,
                            description="Sides around each round wire of a weave (rounded up to even)")

    # Detail
    detail_mode: EnumProperty(
        name="Detail",
        items=(("FIXED", "Fixed", "The same number of segments everywhere"),
               ("AUTO", "Auto (Curvature)",
                "More segments where the surface bends, fewer on flat parts"),
               ("WEIGHT", "Weight Paint",
                "Paint where you want more segments on the source object")),
        default="AUTO",
        description="How many segments each rib, or each wire between crossings, gets")
    segments: IntProperty(name="Segments", default=3, min=1, max=16,
                          description="Subdivisions along each rib (or wire span), so it bends smoothly over curves")
    segments_min: IntProperty(name="Min Segments", default=1, min=1, max=16,
                              description="Segments on flat or unpainted parts")
    segments_max: IntProperty(name="Max Segments", default=4, min=1, max=16,
                              description="Segments on strongly curved or fully painted parts")
    detail_angle: FloatProperty(name="Angle per Segment", default=math.radians(6.0),
                                min=math.radians(1.0), max=math.radians(90.0), subtype="ANGLE",
                                description="Add one segment for every this much the surface "
                                            "bends under a rib. Smaller is smoother")
    detail_group: StringProperty(name="Vertex Group", default="Wire Detail",
                                 description="Vertex group on the source object that holds the "
                                             "painted detail (weight 1 = max segments)")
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

    wrap_mode: EnumProperty(
        name="Wrap",
        items=(("AUTO", "Basket Wrap",
                "Walls that go all the way around (a bin or basket) get the pattern wrapped "
                "around them with a whole number of cells, so it closes with no seam. "
                "Flat bottoms get a straight pattern"),
               ("ALL", "Basket Wrap, One-Piece Too",
                "Also wrap the walls of a tray made in one piece (walls and floor joined) "
                "around its rim, with the floor getting its own straight pattern. Keeps the "
                "cells level all the way round, but tight tapered corners can ripple; "
                "Basket Wrap presses such a tray from one sheet instead"),
               ("FLAT", "Flat Sheet", "Unwrap every part as one flat sheet")),
        default="AUTO",
        description="How the pattern is laid onto the surface")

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
    trim_axis: EnumProperty(
        name="Top Direction",
        items=(("AUTO", "Auto (from Rim)",
                "Square to the object's open rim, however the object is rotated"),
               ("OBJECT", "Object Z", "The object's own Z axis"),
               ("WORLD", "World Z", "Straight up in the scene")),
        default="AUTO",
        description="Which way is up for the straight top edge")
    trim_distance: _mm("Trim Below Top", 5.0, 0.0, 50.0, "How far below the highest point to cut")
    edge_style: EnumProperty(
        name="Edge",
        items=(("NONE", "None", "Ribs end flush at the edge"),
               ("TUBE", "Round Tube", "A round rim along the edge, like rolled wire"),
               ("BAND", "Flat Band", "A flat band along the edge, lying on the surface")),
        default="NONE")
    rib_tilt: FloatProperty(
        name="Rib Tilt", default=0.0, min=0.0, max=math.radians(45.0), subtype="ANGLE",
        description="Tilt every strand of a diamond pattern like real expanded metal, "
                    "whose strands are turned so they catch the light. 0 keeps them flat")
    strand_angle: FloatProperty(
        name="Strand Angle", default=math.radians(45.0), min=math.radians(10.0),
        max=math.radians(80.0), subtype="ANGLE",
        description="Hexagon pattern: angle of the slanted strands to the long axis. "
                    "45 degrees gives the usual 135 degree hole corners. Steeper strands give "
                    "shorter straight bonds")
    corner_round: FloatProperty(
        name="Corner Rounding", default=0.0, min=0.0, max=95.0, subtype="PERCENTAGE",
        description="Round the corners of every hole, like pressed expanded metal: the ribs "
                    "flow into each other in smooth curves instead of meeting at sharp angles. "
                    "Wide corners get a large radius, narrow ones a small one. 0 keeps them sharp")
    corner_segments: IntProperty(
        name="Rounding Segments", default=1, min=1, max=4,
        description="Segments in each rounded corner. 1 is a single chamfer cut, the lightest; "
                    "2 looks round at normal viewing distance; more is smoother but heavier")
    strand_radius: _mm("Strand Rounding", 0.0, 0.0, 0.5,
                       "Radius of the rounded edges along every strand, top and bottom, so "
                       "they look like formed metal instead of a sharp cut. Built into the "
                       "mesh (quads only). It can go up to just under half the rib width or "
                       "depth, whichever is thinner; that makes the strand fully round. "
                       "0 keeps the edges sharp")
    strand_sides: IntProperty(
        name="Rounding Sides", default=2, min=1, max=6,
        description="Segments in each rounded strand edge: more is smoother but heavier")
    strand_round: FloatProperty(
        name="Round Strands (old)", default=0.0, min=0.0, max=100.0, subtype="PERCENTAGE",
        description="Replaced by Strand Rounding in millimetres; kept so older files open")
    bevel_width: FloatProperty(
        name="Bevel", default=0.0, min=0.0, soft_max=0.5, precision=3,
        update=lambda self, context: _bevel_changed(self),
        description="Round the top edges of sheet-pattern ribs by this much (millimetres). "
                    "0 turns it off. Changes show right away, without a rebuild")
    bevel_segments: IntProperty(
        name="Bevel Segments", default=2, min=1, max=6,
        update=lambda self, context: _bevel_changed(self),
        description="Segments across each bevel: 1 is a flat chamfer, 2 or more is rounded")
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
    seam_gap: _mm("Close Gaps", 6.0, 0.0, 30.0,
                  "Stitch open edges running side by side closer than this, such as the seam "
                  "of a rolled sheet-metal bin that the CAD model leaves open. 0 turns it off")
    auto_rebuild: BoolProperty(
        name="Auto Rebuild", default=False,
        description="Rebuild the selected wire mesh by itself shortly after a setting changes. "
                    "Large meshes take a few seconds each time, so turn it off for heavy work")
    hide_source: BoolProperty(name="Hide Source", default=True,
                              description="Hide the source object in the viewport and in renders")

    face_limit: FloatProperty(name="Face Limit (millions)", default=4.0, min=0.5, max=50.0,
                              precision=1,
                              description="Stop with a message instead of building a mesh larger "
                                          "than this, which could make Blender slow or run out of memory")
    preset_name: StringProperty(name="Preset", options={"HIDDEN"},
                                description="The preset these settings came from")
    built_hash: StringProperty(options={"HIDDEN"})
    built_info: StringProperty(options={"HIDDEN"})

    # Set on generated wire objects only
    is_wire: BoolProperty(default=False, options={"HIDDEN"})
    source: PointerProperty(type=bpy.types.Object, name="Source",
                            description="The object this wire mesh was built on")
    edge_object: PointerProperty(type=bpy.types.Object, options={"HIDDEN"})


SETTING_FIELDS = (
    "pattern", "cell_width", "cell_height", "rib_width", "rib_depth", "pattern_scale",
    "weft_diameter", "strand_count", "wire_sides", "detail_mode", "segments_min",
    "segments_max", "detail_angle", "detail_group",
    "segments", "pattern_rotation", "offset_x", "offset_y", "mode", "surface_gap", "wrap_mode",
    "region_mode", "material_name", "side_mode", "trim_top", "trim_axis", "trim_distance",
    "edge_style", "frame_radius", "frame_sides", "band_width", "band_thickness",
    "units", "unwrap_iterations", "merge_distance", "seam_gap", "hide_source", "preset_name",
    "face_limit", "bevel_width", "bevel_segments", "rib_tilt", "corner_round", "corner_segments", "strand_angle",
    "strand_radius", "strand_sides",
)

# Settings that don't change the built mesh.
_NOT_BUILT = {"preset_name", "hide_source", "bevel_width", "bevel_segments"}


def _bevel_changed(s):
    ob = s.id_data
    if isinstance(ob, bpy.types.Object) and s.is_wire:
        core.apply_bevel(ob)


def settings_hash(s):
    """Fingerprint of everything that shapes the mesh, to tell when a wire
    needs a rebuild."""
    return repr(tuple(getattr(s, f) for f in SETTING_FIELDS if f not in _NOT_BUILT))


def needs_rebuild(s):
    return bool(s.is_wire) and s.built_hash != settings_hash(s)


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


def wires_on(source):
    """Wire objects built on `source`."""
    return [o for o in bpy.data.objects if o.wire_mesh.is_wire and o.wire_mesh.source == source]


def wire_for_context(ob):
    """The wire the panel and operators work on: the active wire (or its
    edge), or, while painting detail on a source object, its wire."""
    wire = wire_object_for(ob)
    if wire is None and ob is not None and ob.mode == "WEIGHT_PAINT":
        wires = wires_on(ob)
        if wires:
            wire = wires[0]
    return wire


def register():
    bpy.utils.register_class(WireMeshSettings)
    bpy.types.Scene.wire_mesh = PointerProperty(type=WireMeshSettings)
    bpy.types.Object.wire_mesh = PointerProperty(type=WireMeshSettings)


def unregister():
    del bpy.types.Object.wire_mesh
    del bpy.types.Scene.wire_mesh
    bpy.utils.unregister_class(WireMeshSettings)
