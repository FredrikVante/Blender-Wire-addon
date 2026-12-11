# Wire Mesh for Blender

A Blender extension (Blender 5.0+, macOS and Windows) that wraps expanded metal, grids and woven wire cloth onto any surface. It produces a clean, closed solid made only of quads.

Status: **prototype (0.8.1)**.

![Diamond mesh on the built-in test tub](docs/test_tub.jpg)

![Built-in patterns](docs/patterns.jpg)

## How it works

1. **Region.** Takes the whole object, the faces of one material, or the selected faces. It welds split CAD vertices and closes narrow slits (a seam the CAD model left open). For thick shells it keeps only the outer side. Every separate piece (walls, bottom plate) gets the pattern; tiny loose bits are left out.
2. **Lay out.** Each piece gets a flat sheet at real size:
   - **Basket wrap** (walls that go all the way around, like a bin open at the top): the pattern is wrapped around with a whole number of cells, so it closes on itself with no seam. This also works when the wall's ends overlap (a lap seam). The floor is split off and gets its own straight pattern.
   - **Flat parts** (a bottom plate, a floor) line up with their plane, so separate flat pieces in one plane share one continuous pattern.
   - **One-piece trays** (walls and floor joined): with Wrap set to **Basket Wrap, One-Piece Too**, the steep walls are split from the floor and wrapped around the rim, and the floor gets its own straight pattern. If the wrap would squash cells badly (tight, tapered corners), it falls back to one sheet. With plain Basket Wrap such a tray is pressed from one sheet, as below.
   - **Everything else** (a tub or bowl in one piece) is unwrapped into one sheet with Blender's minimum-stretch (SLIM) unwrap, like the flat metal sheet before it is pressed. The pattern runs continuously over fillets and corners.
3. **Lattice or weave.** Builds the pattern in that flat space. Sheet patterns are made of nodes (where ribs meet) and ribs (a strip one quad wide between two nodes), so each rib can have its own number of segments without T-junctions. Woven patterns are round wires that go over and under each other, built as closed tubes with flat quad caps where they meet the edge. Either way the result is quads only, with no booleans.
4. **Wrap and extrude.** Maps each lattice point back onto the surface, then extrudes it along the surface normal to a closed solid. It gets smooth shading, sharp rib edges and UVs.
5. **Frame.** Optionally adds a round tube along the region's open edges, so rib ends sit inside it.

## Use

1. Select a mesh and open the **Wire Mesh** tab in the 3D view sidebar (N).
2. The panel shows the object's size in mm and the units used. If the object is in millimetres but the scene isn't, it offers **Set Scene to Millimetres**.
3. Pick a preset or set the values. **Preview Pattern** draws the rib or wire centre lines on the object in orange, in a few seconds and without building anything; it also makes the next Add quicker. Click it again to hide the lines. Then click **Add Wire Mesh** (also in the Object menu).
4. The new wire object is parented to the source, so it moves with it. It keeps its own settings. Select it at any time, change values in the panel and click **Rebuild**, or tick **Auto Rebuild** to rebuild by itself a moment after you stop changing a value (off by default, since large meshes take a few seconds). **Use as Defaults** (Advanced) copies its settings to the defaults for new wire meshes.

| Section | Settings |
|---|---|
| Pattern | A live **swatch** of the pattern at true scale (40 × 40 mm), drawn as you change values. Diamond, **hexagon** (expanded metal with straight bonds between the strands; **Strand Angle** 45° gives the usual 135° hole corners), square grid, **welded grid** (straight round wires in two layers, welded where they cross), or a woven pattern (plain, twill, lock crimp, inter-crimp, plain dutch, twill dutch, stranded). Sheet patterns: cell width and height, rib width and depth, **Corner Rounding** (diamond and square: rounds every hole's corners so the ribs flow into each other like pressed expanded metal; wide corners get a large radius, narrow ones a small one; all quads; **Rounding Segments** 1 (default, about 2.7 times the faces) to 4), **Rib Tilt** (diamonds: turns every strand like real expanded metal so it catches the light; 20° in the expanded-metal presets, 0 = flat), **Strand Rounding** (radius in mm of the rounded top and bottom edges along every strand, built into the mesh itself, all quads and closed; up to 0.45 × the thinner of rib width and depth, which makes the strand nearly fully round; narrow spots such as node tips round a little less so nothing folds over; **Rounding Sides** for smoothness; needs a Rebuild, or Auto Rebuild). Woven: warp and weft spacing and diameter, wires per strand, wire sides. All: **Scale %**, rotation, **Offset X/Y** |
| Detail | **Fixed** (same segments everywhere), **Auto** (one more segment per set angle the surface bends under a rib, between min and max), or **Weight Paint** (paint a vertex group on the source: weight 0 = min segments, 1 = max). **Paint Detail** opens Weight Paint on the source with the group ready; **Rebuild Wire Mesh** goes back and rebuilds |
| Placement | **Wrap** (Basket Wrap for walls that go around; Basket Wrap, One-Piece Too for trays with walls and floor joined; or Flat Sheet), Cut Through or Relief, surface offset, region (whole object, material, selected faces), outer side only, hide source. With Selected Faces, the faces selected when you click Add are saved on the source; **Use Current Selection** updates them |
| Edge | **Straight top edge** (cuts a set distance below the rim, square to the rim however the object is rotated; or to the object or world Z), edge finish: none (the default; ribs end flush), round tube, or flat band |
| Advanced | Object units (Auto, Scene, 1 unit = 1 mm), flatten iterations, weld distance, **Close Gaps** (stitch slits narrower than this, 6 mm by default), face limit |

All sizes are in millimetres. **Auto** units detect CAD and STEP imports with 1 unit = 1 mm.

**Presets:** twenty built-in presets, with thumbnails that all show the same 40 × 40 mm patch so sizes compare at a glance, in three categories (Expanded metal, Grids, Woven wire), picked from a large thumbnail gallery. **+** saves the current settings as your own preset in any category; type a new category name (for example *Baskets*) to start a new group. **−** deletes one of your presets. User presets are JSON files in the extension's user folder, so they survive updates and can be shared.

**Status:** below the gallery, a green dot means the wire mesh matches its settings. A red dot means a setting changed since the last build, and the Rebuild button turns red until you click it. The preset name shows *(edited)* after you change one of its values, and the last build's face count and detail are listed.

**Face limit:** a build that would pass the face limit (4 million by default, Advanced) stops with a message naming a Scale that fits.

## Install

Build the extension package with Blender:

```
blender --command extension build --source-dir wire_mesh --output-dir .
```

Then drag the resulting zip into Blender, or use **Edit > Preferences > Get Extensions > Install from Disk**.

## Thumbnails

```
blender -b --factory-startup -P tools/make_thumbnails.py
```

## Tests

The tests run headless on built-in test shapes and on any mesh files you pass in. Each case checks that the output is quads only, closed, facing outward, and that no face has mirrored UVs.

```
blender -b --factory-startup -P tests/run_tests.py -- [files.fbx ...] [--render out_dir]
blender -b --factory-startup -P tests/ui_smoke.py
```

## Roadmap

- Smoother one-piece basket wrap on tight tapered corners
- More patterns: hexagon, slots, round perforation, twill dutch double
- Use the object's own frame faces (Material mode) instead of a generated edge
- Pack UVs option for baking, edge fade
