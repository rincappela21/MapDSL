#!/usr/bin/env python3
"""Displacement recognition for MapDSL reverse converter.

Extracted from vmf_to_mapdsl.py for modularity. Contains:
- DispRec: recognized displacement result
- recognize_displacement: displacement brush recognizer (Phase 4)
- _face_selector_for_normal: map signed axis tuple to MapDSL face selector
- _extract_disp_rows: extract row0..rowN strings from dispinfo sub-block

Dependencies on vmf_to_mapdsl.py:
- _axis_of_normal: axis classification
- _side_normal_robust: outward normal computation
- recognize_box: AABB recognition for the displacement's base brush
- BoxRec: return type of recognize_box (used as DispRec.base_box type)
- _fmt_float: float formatting for VMF/MapDSL row strings
- AXIS_EPSILON: tolerance for axis alignment

These are imported lazily to avoid circular imports.
"""
from __future__ import annotations
import math
from dataclasses import dataclass, field
from typing import Optional


# ============================================================================
# Data structures
# ============================================================================

@dataclass
class DispRec:
    """Recognized displacement on a solid.

    `base_box` is None when the base brush is not an axis-aligned box (terrain
    brushes are usually extruded prisms).  The converter then emits the base
    brush through the normal recognizer path and references it with
    `base = ref("...")`, which keeps helper fidelity for the base and still
    carries the displacement.
    """
    base_box: object = None    # BoxRec for an inline `base = box(...)`,
                               # or None to emit the base as a named brush
    disp_side_index: int = 0   # which side of the solid carries dispinfo
    disp_face_selector: str = "top"   # alias, index, or `normal(nx ny nz)`
    power: int = 3             # 2, 3, or 4
    lightmapscale: int = 0     # displacement face texel size (0 = default 16)
    mat: str = ""              # displacement face material
    # Per-vertex grids, verbatim (kept as strings so nothing is re-rounded).
    normals_rows: list = field(default_factory=list)
    distances_rows: list = field(default_factory=list)
    alphas_rows: list = field(default_factory=list)
    triangle_tags_rows: list = field(default_factory=list)
    offsets_rows: list = field(default_factory=list)
    offset_normals_rows: list = field(default_factory=list)
    allowed_verts: list = field(default_factory=list)
    startposition: object = None   # (x, y, z) from the source, or None
    normal: object = None          # explicit flat normal override, or None
    elevation: float = 0.0
    subdiv: bool = False
    flags: int = 0


@dataclass
class DispSet:
    """All displacement faces carried by one solid.

    A VMF brush can put dispinfo on several of its sides.  Each entry in
    `drops` is a DispRec describing one face; `base_box` belongs to the shared
    base brush.
    """
    drops: list = field(default_factory=list)
    base_box: object = None


# ============================================================================
# Lazy imports from vmf_to_mapdsl (to avoid circular imports)
# ============================================================================

_deps = None

def _get_deps():
    """Lazily import dependency functions from vmf_to_mapdsl."""
    global _deps
    if _deps is None:
        import mapdsl.reverse.converter as v2m
        _deps = {
            '_axis_of_normal': v2m._axis_of_normal,
            '_side_normal_robust': v2m._side_normal_robust,
            'recognize_box': v2m.recognize_box,
            'BoxRec': v2m.BoxRec,
            '_fmt_float': v2m._fmt_float,
            'AXIS_EPSILON': v2m.AXIS_EPSILON,
        }
    return _deps


# ============================================================================
# Displacement helpers
# ============================================================================

def _face_selector_for_normal(axis: tuple) -> str:
    """Map a signed axis tuple to a MapDSL face selector."""
    return {
        (0, 0, 1): "top",
        (0, 0, -1): "bottom",
        (1, 0, 0): "+x",
        (-1, 0, 0): "-x",
        (0, 1, 0): "+y",
        (0, -1, 0): "-y",
    }.get(axis, "top")


def _extract_disp_rows(disp_info: dict, key: str) -> list:
    """Return the raw `row0..rowN` strings for one dispinfo grid.

    `_parse_dispinfo` keeps the source text for every grid, so a round-trip
    never re-formats (and therefore never perturbs) displacement data.
    """
    rows = disp_info.get(f"{key}_rows")
    return list(rows) if rows else []


# ============================================================================
# Displacement recognizer (Phase 4)
# ============================================================================

def _selector_for_normal(normal) -> Optional[str]:
    """Name the face whose outward normal is `normal`.

    Axis-aligned faces keep the readable alias (`top`, `+x`, ...); anything
    else becomes a direction selector, because no alias can express a 2:1
    terrain slope.
    """
    deps = _get_deps()
    axis = deps['_axis_of_normal'](normal)
    if axis is not None:
        return _face_selector_for_normal(axis)
    L = math.sqrt(sum(float(c) * float(c) for c in normal))
    if L < 1e-9:
        return None
    nx, ny, nz = (float(c) / L for c in normal)
    # %.6g keeps enough precision to re-identify the face after the brush has
    # been re-emitted by a helper, without emitting 17 digits.
    return "normal({:.6g} {:.6g} {:.6g})".format(nx, ny, nz)


def recognize_displacement(solid) -> Optional[DispSet]:
    """Recognize every displacement face on a brush.

    The base may be any convex brush (box, prism, wedge, sheared thing).  A
    brush can carry dispinfo on more than one side; all of them are returned
    in one DispSet so the caller emits the base once and references it from
    each `displacement` block.

    Returns DispSet on success, None when the solid has no displacement.
    """
    deps = _get_deps()
    _side_normal_robust = deps['_side_normal_robust']
    recognize_box = deps['recognize_box']

    disp_sides = [(i, s) for i, s in enumerate(solid.sides)
                  if getattr(s, 'dispinfo', None) is not None]
    if not disp_sides:
        return None

    drops = []
    for disp_idx, disp_side in disp_sides:
        disp_normal = _side_normal_robust(disp_side)
        if disp_normal is None:
            return None
        selector = _selector_for_normal(disp_normal)
        if selector is None:
            return None
        info = disp_side.dispinfo or {}
        startpos = info.get("startposition")
        if startpos is not None:
            startpos = tuple(float(c) for c in startpos)
        drops.append(DispRec(
            base_box=None,
            disp_side_index=disp_idx,
            disp_face_selector=selector,
            power=int(info.get("power", 3)),
            lightmapscale=int(getattr(disp_side, 'lightmapscale', 0) or 0),
            mat=disp_side.material,
            normals_rows=_extract_disp_rows(info, "normals"),
            distances_rows=_extract_disp_rows(info, "distances"),
            alphas_rows=_extract_disp_rows(info, "alphas"),
            triangle_tags_rows=_extract_disp_rows(info, "triangle_tags"),
            offsets_rows=_extract_disp_rows(info, "offsets"),
            offset_normals_rows=_extract_disp_rows(info, "offset_normals"),
            allowed_verts=list(info.get("allowed_verts") or []),
            startposition=startpos,
            elevation=float(info.get("elevation") or 0.0),
            subdiv=bool(info.get("subdiv")),
            flags=int(info.get("flags") or 0),
        ))

    return DispSet(drops=drops, base_box=recognize_box(solid))
