# Wire Mesh for Blender

A Blender extension (Blender 5.0+, macOS and Windows) that wraps expanded metal and wire mesh patterns onto any surface. It produces a clean, closed solid made only of quads.

Status: **prototype (0.1.1)**.

![Diamond mesh on the built-in test tub](docs/test_tub.jpg)

## How it works

1. **Region.** Takes the whole object, the faces of one material, or the selected faces. It welds split CAD vertices. For thick shells it keeps only the outer side, then keeps the largest connected piece.
2. **Flatten.** Unwraps the region into one sheet with Blender's minimum-stretch (SLIM) unwrap, scaled to real size, like the flat metal sheet before it is pressed. The pattern runs continuously over fillets and corners.
3. **Lattice.** Builds the pattern in that flat space from grid lines at every rib edge and leaves out the hole cells. The result is quads only, with no booleans.
4. **Wrap and extrude.** Maps each lattice point back onto the surface, then extrudes it along the surface normal to a closed solid. It gets smooth shading, sharp rib edges and UVs.
5. **Frame.** Optionally adds a round tube along the region's open edges, so rib ends sit inside it.

## Use

Select a mesh, then use **Object > Add Wire Mesh** or the **Wire Mesh** tab in the 3D view sidebar. Adjust the result in the **Adjust Last Operation** panel (F9).

| Setting | Default | Notes |
|---|---|---|
| Pattern | Diamond | Diamond (expanded metal) or square grid |
| Cell width / height | 6 mm / 4 mm | The diamond's diagonals |
| Rib width / depth | 0.6 mm / 0.5 mm | |
| Rib segments | 3 | Loops along each rib, so ribs bend smoothly |
| Mode | Cut Through | Cut Through centres the ribs on the surface; Relief puts them on top |
| Region | Whole Object | Or Material, or Selected Faces |
| Side | Outer Side | Keeps the outside of thick shells |
| Frame | On, 3 mm radius | Tube along open edges |

Sizes are in millimetres. Objects modelled or imported with 1 unit = 1 mm (common for CAD and STEP files) are detected automatically; override with Advanced > Object Units.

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
```

## Roadmap

- More patterns: hexagon, slots, round perforation, plain and twill wicker weave with over/under
- Rib tilt for the expanded-metal look
- Use the object's own frame faces (Material mode) instead of a generated tube
- A live, non-destructive version (Geometry Nodes) with a viewport preview at lower density
- Presets and an exact per-region layout mode (walls as a strip, floor planar)
