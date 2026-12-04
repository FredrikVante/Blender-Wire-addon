# Wire Mesh for Blender

A Blender extension (Blender 5.0+, macOS and Windows) that wraps expanded metal, grids and woven wire cloth onto any surface. It produces a clean, closed solid made only of quads.

Status: **prototype (0.3.1)**.

![Diamond mesh on the built-in test tub](docs/test_tub.jpg)

![Built-in patterns](docs/patterns.jpg)

## How it works

1. **Region.** Takes the whole object, the faces of one material, or the selected faces. It welds split CAD vertices. For thick shells it keeps only the outer side, then keeps the largest connected piece.
2. **Flatten.** Unwraps the region into one sheet with Blender's minimum-stretch (SLIM) unwrap, scaled to real size, like the flat metal sheet before it is pressed. The pattern runs continuously over fillets and corners.
3. **Lattice or weave.** Builds the pattern in that flat space. Sheet patterns are made of nodes (where ribs meet) and ribs (a strip one quad wide between two nodes), so each rib can have its own number of segments without T-junctions. Woven patterns are round wires that go over and under each other, built as closed tubes with flat quad caps where they meet the edge. Either way the result is quads only, with no booleans.
4. **Wrap and extrude.** Maps each lattice point back onto the surface, then extrudes it along the surface normal to a closed solid. It gets smooth shading, sharp rib edges and UVs.
5. **Frame.** Optionally adds a round tube along the region's open edges, so rib ends sit inside it.

## Use

1. Select a mesh and open the **Wire Mesh** tab in the 3D view sidebar (N).
2. The panel shows the object's size in mm and the units used. If the object is in millimetres but the scene isn't, it offers **Set Scene to Millimetres**.
3. Pick a preset or set the values, then click **Add Wire Mesh** (also in the Object menu).
4. The new wire object keeps its own settings. Select it at any time, change values in the panel and click **Rebuild**. **Use as Defaults** (Advanced) copies its settings to the defaults for new wire meshes.

| Section | Settings |
|---|---|
| Pattern | Diamond, square grid, or a woven pattern (plain, twill, lock crimp, inter-crimp, plain dutch, twill dutch, stranded). Sheet patterns: cell width and height, rib width and depth. Woven: warp and weft spacing and diameter, wires per strand, wire sides. All: **Scale %**, rotation, **Offset X/Y** |
| Detail | **Fixed** (same segments everywhere), **Auto** (one more segment per set angle the surface bends under a rib, between min and max), or **Weight Paint** (paint a vertex group on the source: weight 0 = min segments, 1 = max). **Paint Detail** opens Weight Paint on the source with the group ready; **Rebuild Wire Mesh** goes back and rebuilds |
| Placement | Cut Through or Relief, surface offset, region (whole object, material, selected faces), outer side only, hide source |
| Edge | **Straight top edge** (cuts with a horizontal plane a set distance below the top), edge finish: none (ribs end flush), round tube, or flat band |
| Advanced | Object units (Auto, Scene, 1 unit = 1 mm), flatten iterations, weld distance |

All sizes are in millimetres. **Auto** units detect CAD and STEP imports with 1 unit = 1 mm.

**Presets:** twelve built-in presets (five sheet patterns, seven weaves), picked from a thumbnail gallery or the List menu. The panel shows which preset the settings came from, and marks it *(edited)* once you change a value. **+** saves the current pattern and edge settings as your own preset, and **−** deletes one. User presets are JSON files in the extension's user folder, so they survive updates and can be shared.

## Install

Build the extension package with Blender:

```
blender --command extension build --source-dir wire_mesh --output-dir .
```

Then drag the resulting zip into Blender, or use **Edit > Preferences > Get Extensions > Install from Disk**.

## Tests

The tests run headless on built-in test shapes and on any mesh files you pass in. Each case checks that the output is quads only, closed, facing outward, and that no face has mirrored UVs.

```
blender -b --factory-startup -P tests/run_tests.py -- [files.fbx ...] [--render out_dir]
blender -b --factory-startup -P tests/ui_smoke.py
```

## Roadmap

- Basket wrap: wires that follow the rim all the way around, instead of one flat sheet (woven and square patterns turn diagonal at the corners of a tub today)
- More patterns: hexagon, slots, round perforation, twill dutch double
- Rib tilt and rounded rib profiles for the expanded-metal look
- Use the object's own frame faces (Material mode) instead of a generated edge
- Live preview while dragging values, edge fade
- An exact per-region layout mode (walls as a strip, floor planar)
