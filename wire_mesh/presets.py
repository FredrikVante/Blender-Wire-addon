# SPDX-License-Identifier: GPL-3.0-or-later
"""Built-in and user presets. User presets are JSON files in the extension's
user folder, so they survive updates and can be shared by copying the files."""

import json
import math
import os
import re

import bpy

PRESET_FIELDS = (
    "pattern", "cell_width", "cell_height", "rib_width", "rib_depth", "pattern_scale",
    "segments", "pattern_rotation", "mode", "trim_top", "trim_distance", "edge_style",
    "frame_radius", "frame_sides", "band_width", "band_thickness",
    "weft_diameter", "strand_count", "wire_sides", "detail_mode", "segments_min",
    "segments_max", "detail_angle",
)

BUILTIN = {
    "Expanded metal 6x4 mm": dict(pattern="DIAMOND", cell_width=6.0, cell_height=4.0,
                                  rib_width=0.6, rib_depth=0.5, segments=3),
    "Fine expanded metal 4x3 mm": dict(pattern="DIAMOND", cell_width=4.0, cell_height=3.0,
                                       rib_width=0.45, rib_depth=0.4, segments=3),
    "Coarse grille 12x8 mm": dict(pattern="DIAMOND", cell_width=12.0, cell_height=8.0,
                                  rib_width=1.2, rib_depth=1.0, segments=4),
    "Square grid 5 mm": dict(pattern="SQUARE", cell_width=5.0, cell_height=5.0,
                             rib_width=0.6, rib_depth=0.6, segments=3, pattern_rotation=0.0),
    "Square grid 45 deg 5 mm": dict(pattern="SQUARE", cell_width=5.0, cell_height=5.0,
                                    rib_width=0.6, rib_depth=0.6, segments=3,
                                    pattern_rotation=math.radians(45.0)),
    "Plain weave 5 mm": dict(pattern="PLAIN_WEAVE", cell_width=5.0, cell_height=5.0,
                             rib_width=1.0, weft_diameter=0.0, wire_sides=8,
                             pattern_rotation=0.0),
    "Twill weave 4 mm": dict(pattern="TWILL_WEAVE", cell_width=4.0, cell_height=4.0,
                             rib_width=1.0, weft_diameter=0.0, wire_sides=8,
                             pattern_rotation=0.0),
    "Lock crimp 8 mm": dict(pattern="LOCK_CRIMP", cell_width=8.0, cell_height=8.0,
                            rib_width=1.2, weft_diameter=0.0, wire_sides=8,
                            pattern_rotation=0.0),
    "Inter-crimp 10 mm": dict(pattern="INTER_CRIMP", cell_width=10.0, cell_height=10.0,
                              rib_width=1.2, weft_diameter=0.0, wire_sides=8,
                              pattern_rotation=0.0),
    "Plain dutch": dict(pattern="PLAIN_DUTCH", cell_width=4.0, cell_height=1.2,
                        rib_width=1.6, weft_diameter=1.0, wire_sides=6,
                        pattern_rotation=0.0),
    "Twill dutch": dict(pattern="TWILL_DUTCH", cell_width=4.0, cell_height=1.2,
                        rib_width=1.6, weft_diameter=1.0, wire_sides=6,
                        pattern_rotation=0.0),
    "Stranded 4 wires 6 mm": dict(pattern="STRANDED", cell_width=6.0, cell_height=6.0,
                             rib_width=1.0, weft_diameter=0.0, strand_count=4,
                             wire_sides=6, pattern_rotation=0.0),
}


def preset_dir():
    try:
        return bpy.utils.extension_path_user(__package__, path="presets", create=True)
    except Exception:  # not installed as an extension (e.g. tests)
        return bpy.utils.user_resource("CONFIG", path="wire_mesh_presets", create=True)


def _file_for(name):
    safe = re.sub(r"[^A-Za-z0-9 _.-]+", "_", name).strip() or "preset"
    return os.path.join(preset_dir(), safe + ".json")


def user_presets():
    out = {}
    folder = preset_dir()
    for fn in sorted(os.listdir(folder)):
        if not fn.endswith(".json"):
            continue
        try:
            with open(os.path.join(folder, fn), encoding="utf-8") as fh:
                data = json.load(fh)
            out[data.get("name", fn[:-5])] = data.get("values", {})
        except (OSError, ValueError):
            continue
    return out


def apply(settings, values):
    for key, value in values.items():
        if key in PRESET_FIELDS and hasattr(settings, key):
            try:
                setattr(settings, key, value)
            except (TypeError, ValueError):
                pass


def save(name, settings):
    values = {k: getattr(settings, k) for k in PRESET_FIELDS}
    with open(_file_for(name), "w", encoding="utf-8") as fh:
        json.dump({"name": name, "values": values}, fh, indent=2)


def delete(name):
    path = _file_for(name)
    if os.path.exists(path):
        os.remove(path)
        return True
    return False
