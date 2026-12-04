# Wire Mesh for Blender

A Blender extension (Blender 5.0+, macOS and Windows) that wraps expanded metal and wire mesh patterns onto any surface. It produces a clean, closed solid made only of quads.

Status: **prototype (0.2.1)**.

![Diamond mesh on the built-in test tub](docs/test_tub.jpg)

## How it works

1. **Region.** Takes the whole object, the faces of one material, or the selected faces. It welds split CAD vertices. For thick shells it keeps only the outer side, then keeps the largest connected piece.
2. **Flatten.** Unwraps the region into one sheet with Blender's minimum-stretch (SLIM) unwrap, scaled to real size, like the flat metal sheet before it is pressed. The pattern runs continuously over fillets and corners.
3. **Lattice.** Builds the pattern in that flat space from grid lines at every rib edge and leaves out the hole cells. The result is quads only, with no booleans.
4. **Wrap and extrude.** Maps each lattice point back onto the surface, then extrudes it along the surface normal to a closed solid. It gets smooth shading, sharp rib edges and UVs.
5. **Frame.** Optionally adds a round tube along the region's open edges, so rib ends sit inside it.

## Use

1. Select a mesh and open the **Wire Mesh** tab in the 3D view sidebar (N).
2. The panel shows the object's size in mm and the units used. If the object is in millimetres but the scene isn't, it offers **Set Scene to Millimetres**.
3. Pick a preset or set the values, then click **Add Wire Mesh** (also in the Object menu).
4. The new wire object keeps its own settings. Select it at any time, change values in the panel and click **Rebuild**. **Use as Defaults** (Advanced) copies its settings to the defaults for new wire meshes.

| Section | Settings |
|---|---|
| Pattern | Diamond or square grid, cell width and height, rib width and depth, **Scale %** (scales cells and ribs together), rib segments, rotation, **Offset X/Y** |
| Placement | Cut Through or Relief, surface offset, region (whole object, material, selected faces), outer side only, hide source |
| Edge | **Straight top edge** (cuts with a horizontal plane a set distance below the top), edge finish: none (ribs end flush), round tube, or flat band |
| Advanced | Object units (Auto, Scene, 1 unit = 1 mm), flatten iterations, weld distance |

All sizes are in millimetres. **Auto** units detect CAD and STEP imports with 1 unit = 1 mm.

**Presets:** five built-in presets. **+** saves the current pattern and edge settings as your own preset, and **−** deletes one. User presets are JSON files in the extension's user folder, so they survive updates and can be shared.

## Install

Build the extension package with Blender:

```
blender --command extension build --source-dir wire_mesh --output-dir .
```

Then drag the resulting zip into Blender, or use **Edit > Preferences > Get Extensions > Install from Disk**.

## Tests

The tests run headless on built-in test shapes and on any mesh files you pass in. Each case checks that the output is quads only and closed.

```
blender -b --factory-startup -P tests/run_tests.py -- [files.fbx ...] [--render out_dir]
blender -b --factory-startup -P tests/ui_smoke.py
```

## Roadmap

- More patterns: hexagon, slots, round perforation, plain and twill wicker weave with over/under
- Rib tilt and rounded rib profiles for the expanded-metal look
- Use the object's own frame faces (Material mode) instead of a generated edge
- Live preview while dragging values, edge fade, painted density
- An exact per-region layout mode (walls as a strip, floor planar)
