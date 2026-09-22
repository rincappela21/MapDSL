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
from dataclasses import dataclass
from typing import Optional


# ============================================================================
# Data structures
# ============================================================================

@dataclass
class DispRec:
    """Recognized displacement on a solid."""
    base_box: object           # BoxRec — the AABB of the base brush
                               # (typed as object to avoid hard import; runtime
                               #  instance is vmf_to_mapdsl.BoxRec)
    disp_side_index: int       # which side of the solid carries dispinfo
    disp_face_selector: str    # "top" / "bottom" / "+x" / "-x" / "+y" / "-y"
    power: int                 # 2, 3, or 4
    mat: str                   # displacement face material
    normals_rows: list         # raw dispinfo normals rows (verbatim strings)
    distances_rows: list       # raw dispinfo distances rows
    alphas_rows: list


# ============================================================================
# Lazy imports from vmf_to_mapdsl (to avoid circular imports)
# ============================================================================

_deps = None

def _get_deps():
    """Lazily import dependency functions from vmf_to_mapdsl."""
    global _deps
    if _deps is None:
        import vmf_to_mapdsl as v2m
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
    """Extract row0..rowN strings from a dispinfo sub-block."""
    deps = _get_deps()
    _fmt_float = deps['_fmt_float']

    if key not in disp_info:
        return []
    sub = disp_info[key]
    # vmf_mesh._parse_dispinfo stores these as list-of-lists for normals/distances
    # and we need to re-serialize them back to VMF-style "x y z ..." strings.
    if key == "normals":
        out = []
        for row in sub:
            # row is list of [nx, ny, nz] triples.
            parts = []
            for v in row:
                parts.extend([float(v[0]), float(v[1]), float(v[2])])
            out.append(" ".join(_fmt_float(p) for p in parts))
        return out
    if key == "distances":
        out = []
        for row in sub:
            out.append(" ".join(_fmt_float(float(v)) for v in row))
        return out
    if key == "alphas":
        # Stored as raw rows in dispinfo — but vmf_mesh doesn't parse alphas.
        # Try to get them from the raw block if available.
        if isinstance(sub, list):
            return sub
        return []
    return []


# ============================================================================
# Displacement recognizer (Phase 4)
# ============================================================================

def recognize_displacement(solid) -> Optional[DispRec]:
    """Recognize an axis-aligned box brush with a displacement on one face.

    Returns DispRec on success, None on miss.
    """
    deps = _get_deps()
    _side_normal_robust = deps['_side_normal_robust']
    _axis_of_normal = deps['_axis_of_normal']
    recognize_box = deps['recognize_box']

    disp_idx = None
    for i, side in enumerate(solid.sides):
        if getattr(side, 'dispinfo', None) is not None:
            if disp_idx is not None:
                return None
            disp_idx = i
    if disp_idx is None:
        return None

    disp_side = solid.sides[disp_idx]
    disp_normal = _side_normal_robust(disp_side)
    if disp_normal is None:
        return None
    disp_axis = _axis_of_normal(disp_normal)
    if disp_axis is None:
        return None

    box = recognize_box(solid)
    if box is None:
        return None

    info = disp_side.dispinfo
    return DispRec(
        base_box=box,
        disp_side_index=disp_idx,
        disp_face_selector=_face_selector_for_normal(disp_axis),
        power=int(info.get("power", 3)),
        mat=disp_side.material,
        normals_rows=_extract_disp_rows(info, "normals"),
        distances_rows=_extract_disp_rows(info, "distances"),
        alphas_rows=_extract_disp_rows(info, "alphas"),
    )
