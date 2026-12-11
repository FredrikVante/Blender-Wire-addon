# SPDX-License-Identifier: GPL-3.0-or-later
"""Render the built-in preset thumbnails at true scale.

Every thumbnail shows the same 40 x 40 mm patch, so a fine and a coarse
pattern look different. Run headless from the repository root:

    blender -b --factory-startup -P tools/make_thumbnails.py
"""
import math
import os
import sys

import bpy
from mathutils import Vector

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import wire_mesh  # noqa: E402
from wire_mesh import presets  # noqa: E402

FIELD_MM = 40.0
SIZE = 256


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    try:
        wire_mesh.register()
    except ValueError:
        pass
    sc = bpy.context.scene
    sc.unit_settings.length_unit = "MILLIMETERS"


def make_patch():
    """A flat, finely divided 80 x 80 mm patch in metres."""
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=60, y_subdivisions=60, size=0.08)
    return bpy.context.active_object


def setup_render(sc):
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = FIELD_MM / 1000.0
    tilt = math.radians(25.0)
    cam.location = Vector((0.0, -math.sin(tilt), math.cos(tilt))) * 0.2
    cam.rotation_euler = (tilt, 0.0, 0.0)
    sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
    sun.data.energy = 4.0
    sun.data.angle = math.radians(8.0)
    sun.rotation_euler = (math.radians(35.0), math.radians(-25.0), math.radians(30.0))
    sc.collection.objects.link(sun)
    world = bpy.data.worlds.new("w")
    sc.world = world
    world.color = (0.55, 0.55, 0.57)
    sc.render.engine = "CYCLES"
    sc.cycles.samples = 48
    sc.cycles.use_denoising = False
    sc.render.film_transparent = True
    sc.render.resolution_x = sc.render.resolution_y = SIZE
    sc.view_settings.view_transform = "Standard"


def metal():
    mat = bpy.data.materials.new("thumb_metal")
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.82, 0.82, 0.8, 1.0)
    bsdf.inputs["Metallic"].default_value = 0.7
    bsdf.inputs["Roughness"].default_value = 0.3
    return mat


def main():
    out_dir = os.path.join(ROOT, "wire_mesh", "thumbnails")
    for name, values in presets.BUILTIN.items():
        reset()
        sc = bpy.context.scene
        patch = make_patch()
        s = sc.wire_mesh
        presets.apply(s, values)
        s.trim_top = False
        s.edge_style = "NONE"
        s.hide_source = True
        res = bpy.ops.wire_mesh.generate()
        if res != {"FINISHED"}:
            print(f"FAIL {name}: {res}")
            continue
        wire = bpy.context.active_object
        wire.data.materials.clear()
        wire.data.materials.append(metal())
        patch.hide_render = True
        setup_render(sc)
        sc.render.filepath = os.path.join(out_dir, presets.slug(name) + ".png")
        bpy.ops.render.render(write_still=True)
        print(f"ok   {name}")


if __name__ == "__main__":
    main()
