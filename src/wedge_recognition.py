#!/usr/bin/env python3
"""Wedge recognition for MapDSL reverse converter.

Extracted from vmf_to_mapdsl.py for modularity. Contains:
- WedgeRec: standalone wedge recognition result
- recognize_wedge: standalone wedge (ramp) brush recognizer

Dependencies on vmf_to_mapdsl.py:
- _axis_of_normal: axis classification
- _side_normal_robust: outward normal computation
- _brush_bounds: solid AABB computation
- _dominant_material: material selection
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
class WedgeRec:
    """Result of successful wedge recognition."""
    min: tuple
    max: tuple
    direction: str   # "n", "s", "e", "w"
    material: str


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
            '_brush_bounds': v2m._brush_bounds,
            '_dominant_material': v2m._dominant_material,
            'AXIS_EPSILON': v2m.AXIS_EPSILON,
        }
    return _deps


# ============================================================================
# Standalone wedge recognizer
# ============================================================================

def recognize_wedge(solid) -> Optional[WedgeRec]:
    """Recognize a 6-sided wedge (ramp) — 5 axis-aligned sides + 1 diagonal slope.

    The MapDSL `wedge(min, max, dir)` helper produces 6 sides: 5 axis-aligned
    (bottom, back-tall-wall, front-short-wall, left, right) + 1 diagonal slope
    face. The slope rises from a low edge to a high edge; its outward normal
    has +Z component and a horizontal component indicating direction:
      +Y horizontal → direction "n"
      -Y horizontal → direction "s"
      +X horizontal → direction "e"
      -X horizontal → direction "w"

    Returns WedgeRec on success, None on miss.
    """
    deps = _get_deps()
    _side_normal_robust = deps['_side_normal_robust']
    _axis_of_normal = deps['_axis_of_normal']
    _brush_bounds = deps['_brush_bounds']
    _dominant_material = deps['_dominant_material']
    AXIS_EPSILON = deps['AXIS_EPSILON']

    if len(solid.sides) != 6:
        return None

    axis_sides = []
    diag_side = None
    diag_normal = None
    for side in solid.sides:
        n = _side_normal_robust(side)
        if n is None:
            return None
        ax = _axis_of_normal(n)
        if ax is not None:
            axis_sides.append((side, ax))
        else:
            if diag_side is not None:
                return None  # multiple diagonal sides — not a wedge
            diag_side = side
            diag_normal = n

    if len(axis_sides) != 5 or diag_side is None:
        return None

    # Diagonal normal must have +Z component (slope faces up).
    if diag_normal[2] < AXIS_EPSILON:
        return None
    # The slope normal must have a non-trivial Z component (so it's actually
    # a slope, not a vertical wall that happened to be slightly off-axis).
    if diag_normal[2] < 0.1:
        return None

    # Determine direction from the horizontal component of the diagonal normal.
    h_x = diag_normal[0]
    h_y = diag_normal[1]
    if abs(h_y) > abs(h_x):
        direction = "n" if h_y > 0 else "s"
    else:
        direction = "e" if h_x > 0 else "w"

    # Bounding box.
    bounds = _brush_bounds(solid)
    if bounds is None:
        return None
    mn, mx = bounds
    # Sanity: the bounding box must have a non-degenerate height (z span > 0).
    if mx[2] - mn[2] < 1.0:
        return None

    mat = _dominant_material(solid.sides)
    return WedgeRec(
        min=tuple(float(c) for c in mn),
        max=tuple(float(c) for c in mx),
        direction=direction,
        material=mat,
    )
