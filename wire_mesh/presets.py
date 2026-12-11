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
    "frame_radius", "frame_sides", "band_width", "band_thickness", "rib_tilt", "corner_round", "corner_segments", "strand_angle",
    "strand_radius", "strand_sides",
    "weft_diameter", "strand_count", "wire_sides", "detail_mode", "segments_min",
    "segments_max", "detail_angle",
)

TILT = math.radians(20.0)  # strand tilt of the expanded-metal presets

CATEGORIES = ("Expanded metal", "Grids", "Woven wire")
GRID_PATTERNS = {"SQUARE", "WELDED"}

BUILTIN = {
    "Expanded metal 6x4 mm": dict(pattern="DIAMOND", cell_width=6.0, cell_height=4.0,
                                  rib_width=0.6, rib_depth=0.5, segments=3,
                                  rib_tilt=TILT),
    "Rounded expanded metal 6x4 mm": dict(pattern="DIAMOND", cell_width=6.0, cell_height=4.0,
                                          rib_width=0.6, rib_depth=0.5, segments=3,
                                          rib_tilt=TILT, corner_round=45.0, corner_segments=1,
                                          strand_radius=0.2, strand_sides=2),
    "Rounded diamond 6x8.5 mm": dict(pattern="DIAMOND", cell_width=6.0, cell_height=8.5,
                                     rib_width=0.7, rib_depth=0.6, segments=3,
                                     rib_tilt=TILT, corner_round=45.0, corner_segments=1,
                                     strand_radius=0.25, strand_sides=2),
    "Diamond 10x20 mm": dict(pattern="DIAMOND", cell_width=10.0, cell_height=20.0,
                             rib_width=2.0, rib_depth=1.0, segments=3, rib_tilt=TILT),
    "Long hexagon 5 mm": dict(pattern="HEXAGON", cell_width=21.5, cell_height=5.0,
                            rib_width=1.2, rib_depth=0.6, segments=3,
                            strand_angle=math.radians(45.0), rib_tilt=TILT),
    "Hexagon 7.6x4.5 mm": dict(pattern="HEXAGON", cell_width=7.6, cell_height=4.5,
                               rib_width=1.2, rib_depth=0.6, segments=3,
                               strand_angle=math.radians(45.0), rib_tilt=TILT),
    "Fine expanded metal 4x3 mm": dict(pattern="DIAMOND", cell_width=4.0, cell_height=3.0,
                                       rib_width=0.45, rib_depth=0.4, segments=3,
                                       rib_tilt=TILT),
    "Diamond 7x7 mm": dict(pattern="DIAMOND", cell_width=7.0, cell_height=7.0,
                           rib_width=0.6, rib_depth=0.6, segments=3,
                           rib_tilt=TILT),
    "Coarse grille 12x8 mm": dict(pattern="DIAMOND", cell_width=12.0, cell_height=8.0,
                                  rib_width=1.2, rib_depth=1.0, segments=4,
                                  rib_tilt=TILT),
    "Square grid 5 mm": dict(pattern="SQUARE", cell_width=5.0, cell_height=5.0,
                             rib_width=0.6, rib_depth=0.6, segments=3, pattern_rotation=0.0),
    "Welded grid 12.7 mm": dict(pattern="WELDED", cell_width=12.7, cell_height=12.7,
                                rib_width=1.6, weft_diameter=0.0, wire_sides=8,
                                pattern_rotation=0.0),
    "Welded grid 6 mm": dict(pattern="WELDED", cell_width=6.0, cell_height=6.0,
                             rib_width=0.8, weft_diameter=0.0, wire_sides=8,
                             pattern_rotation=0.0),
    "Wire mesh 4.6 mm": dict(pattern="PLAIN_WEAVE", cell_width=4.6, cell_height=4.6,
                             rib_width=0.7, weft_diameter=0.0, wire_sides=8,
                             pattern_rotation=0.0),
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


for _values in BUILTIN.values():
    _values["category"] = ("Expanded metal" if _values["pattern"] in ("DIAMOND", "HEXAGON")
                           else "Grids" if _values["pattern"] in GRID_PATTERNS else "Woven wire")


def category_of(values):
    cat = values.get("category")
    if cat:
        return cat
    pattern = values.get("pattern")
    return ("Expanded metal" if pattern in ("DIAMOND", "HEXAGON")
            else "Grids" if pattern in GRID_PATTERNS else "Woven wire")


def categories():
    """Built-in categories first, then any made up when saving presets."""
    out = list(CATEGORIES)
    for values in user_presets().values():
        cat = category_of(values)
        if cat not in out:
            out.append(cat)
    return out


# Thumbnail shown for a user preset: the built-in preset with the same pattern.
PATTERN_THUMB = {}
for _name, _values in BUILTIN.items():
    PATTERN_THUMB.setdefault(_values["pattern"], _name)


def slug(name):
    """File-safe form of a preset name (also the thumbnail file name)."""
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "preset"


def thumbnail_key(name, values):
    if name in BUILTIN:
        return slug(name)
    base = PATTERN_THUMB.get(values.get("pattern"))
    return slug(base) if base else None


def all_presets():
    """Built-in then user presets, as an ordered {name: values}."""
    out = dict(BUILTIN)
    for name, values in user_presets().items():
        out.setdefault(name, values)
    return out


def matches(settings, values):
    """True when `settings` still holds every value of the preset."""
    for key, value in values.items():
        if key not in PRESET_FIELDS or not hasattr(settings, key):
            continue
        cur = getattr(settings, key)
        if isinstance(value, float) or isinstance(cur, float):
            if not math.isclose(float(cur), float(value), rel_tol=1e-4, abs_tol=1e-6):
                return False
        elif cur != value:
            return False
    return True


def preset_dir():
    try:
        return bpy.utils.extension_path_user(__package__, path="presets", create=True)
    except Exception:  # not installed as an extension (e.g. tests)
        return bpy.utils.user_resource("CONFIG", path="wire_mesh_presets", create=True)


def _file_for(name):
    safe = re.sub(r"[^A-Za-z0-9 _.-]+", "_", name).strip() or "preset"
    return os.path.join(preset_dir(), safe + ".json")


_user_cache = (None, {})


def user_presets():
    """User presets from the preset folder. The panel asks for these many
    times per redraw, so the files are only read again when they change."""
    global _user_cache
    folder = preset_dir()
    try:
        stamp = tuple(sorted((e.name, e.stat().st_mtime_ns, e.stat().st_size)
                             for e in os.scandir(folder) if e.name.endswith(".json")))
    except OSError:
        return {}
    if stamp == _user_cache[0]:
        return dict(_user_cache[1])
    out = {}
    for fn, _mtime, _size in stamp:
        try:
            with open(os.path.join(folder, fn), encoding="utf-8") as fh:
                data = json.load(fh)
            out[data.get("name", fn[:-5])] = data.get("values", {})
        except (OSError, ValueError):
            continue
    _user_cache = (stamp, out)
    return dict(out)


def apply(settings, values, name=None):
    if name is not None and hasattr(settings, "preset_name"):
        settings.preset_name = name
    values = dict(values)
    if "strand_round" in values and "strand_radius" not in values:
        # Presets saved before 0.8.1 gave strand rounding as a percentage of
        # half the thinner side of the rib.
        rib, depth = values.get("rib_width", 0.6), values.get("rib_depth", 0.5)
        values["strand_radius"] = (values.pop("strand_round") / 100.0
                                   * 0.5 * min(rib, depth) * 0.95)
    for key, value in values.items():
        if key in PRESET_FIELDS and hasattr(settings, key):
            try:
                setattr(settings, key, value)
            except (TypeError, ValueError):
                pass


def save(name, settings, category=""):
    values = {k: getattr(settings, k) for k in PRESET_FIELDS}
    values["category"] = category.strip() or category_of(values)
    if hasattr(settings, "preset_name"):
        settings.preset_name = name
    with open(_file_for(name), "w", encoding="utf-8") as fh:
        json.dump({"name": name, "values": values}, fh, indent=2)


def delete(name):
    path = _file_for(name)
    if os.path.exists(path):
        os.remove(path)
        return True
    return False
