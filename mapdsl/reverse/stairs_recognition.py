#!/usr/bin/env python3
"""Stairs and hollow recognition for MapDSL reverse converter.

Extracted from vmf_to_mapdsl.py for modularity. Contains:
- StairsRec: staircase recognition result
- HollowRec: hollow shell recognition result
- recognize_stairs: staircase recognizer (group of ascending boxes)
- recognize_hollow: hollow shell recognizer (6-box room)
- recognize_multi_brush_groups: scanner that finds stairs/hollow groups
- _box_dim, _boxes_are_adjacent, _connected_component: helpers
- GROUP_TOUCH_TOL: tolerance for adjacency checks

Dependencies on vmf_to_mapdsl.py:
- recognize_box: AABB box recognition
- _dominant_material: material selection

These are imported lazily to avoid circular imports.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Optional

_EXTRACT_UNBOUND = object()




# ============================================================================
# Constants
# ============================================================================

# Tolerance for "are these two boxes touching / part of the same group?"
GROUP_TOUCH_TOL = 1.0   # HU


# ============================================================================
# Data structures
# ============================================================================

@dataclass
class StairsRec:
    """Result of successful stairs recognition."""
    width: float
    height: float
    count: int
    direction: str   # "n", "s", "e", "w"
    material: str
    step_depth: float = None   # If set and != width/count, emit step_depth= kwarg


@dataclass
class HollowRec:
    """Result of successful hollow recognition."""
    min: tuple
    max: tuple
    thickness: float
    material: str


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
            'recognize_box': v2m.recognize_box,
            '_dominant_material': v2m._dominant_material,
        }
    return _deps


# ============================================================================
# Helpers
# ============================================================================

def _box_dim(box, axis_idx: int) -> float:
    """Return the size of a box along the given axis index (0,1,2)."""
    return float(box.max[axis_idx] - box.min[axis_idx])


def _boxes_are_adjacent(b1, b2, tol: float = 1.0) -> bool:
    """True if two AABBs touch OR overlap (intersect).

    For hollow detection we need a generous notion of "in the same group":
    hollow wall+floor pairs OVERLAP (the walls span the full Z range which
    includes the floor's Z range), so we accept both intersection and
    face-touching.

    Inlined for performance: avoids 6 min/max builtin calls per check
    (was 84.6M calls at 14.4s on ctf_turbine_d).
    """
    # Direct comparison instead of min/max calls
    # ox = min(b1.max[0], b2.max[0]) - max(b1.min[0], b2.min[0])
    b1x1, b1y1, b1z1 = b1.min[0], b1.min[1], b1.min[2]
    b1x2, b1y2, b1z2 = b1.max[0], b1.max[1], b1.max[2]
    b2x1, b2y1, b2z1 = b2.min[0], b2.min[1], b2.min[2]
    b2x2, b2y2, b2z2 = b2.max[0], b2.max[1], b2.max[2]
    # X overlap
    ox_hi = b1x2 if b1x2 < b2x2 else b2x2
    ox_lo = b1x1 if b1x1 > b2x1 else b2x1
    if ox_hi - ox_lo < -tol:
        return False
    # Y overlap
    oy_hi = b1y2 if b1y2 < b2y2 else b2y2
    oy_lo = b1y1 if b1y1 > b2y1 else b2y1
    if oy_hi - oy_lo < -tol:
        return False
    # Z overlap
    oz_hi = b1z2 if b1z2 < b2z2 else b2z2
    oz_lo = b1z1 if b1z1 > b2z1 else b2z1
    return oz_hi - oz_lo >= -tol


def _connected_component(start_idx: int, solids: list, boxes: list,
                          consumed: list, material: str,
                          materials_cache: list = None,
                          grid: dict = None,
                          grid_cell_size: float = 512.0,
                          max_size: int = 0) -> list:
    """BFS to find the connected component of `start_idx` among unconsumed
    same-material boxes.

    Adjacency = `_boxes_are_adjacent` (touch OR overlap).
    If materials_cache is provided, uses it instead of calling _dominant_material.
    If grid is provided, uses spatial grid for O(k) candidate lookup instead
    of scanning all n solids.
    If max_size > 0, stops the BFS early when the component exceeds max_size
    (returns the partial component — caller can check len and skip).
    """
    from collections import deque
    n = len(solids)
    visited = [False] * n
    queue = deque([start_idx])
    visited[start_idx] = True
    component = [start_idx]
    while queue:
        i = queue.popleft()
        # Determine candidate set
        if grid is not None and boxes[i] is not None:
            # Use spatial grid
            b = boxes[i]
            cx_min = int(b.min[0] // grid_cell_size) - 1
            cx_max = int(b.max[0] // grid_cell_size) + 1
            cy_min = int(b.min[1] // grid_cell_size) - 1
            cy_max = int(b.max[1] // grid_cell_size) + 1
            cz_min = int(b.min[2] // grid_cell_size) - 1
            cz_max = int(b.max[2] // grid_cell_size) + 1
            candidates = set()
            for cx in range(cx_min, cx_max + 1):
                for cy in range(cy_min, cy_max + 1):
                    for cz in range(cz_min, cz_max + 1):
                        candidates.update(grid.get((cx, cy, cz), []))
        else:
            # Fallback: scan all solids
            candidates = range(n)

        for j in candidates:
            if visited[j] or consumed[j]:
                continue
            # Use cached material if available
            if materials_cache is not None:
                mat_j = materials_cache[j]
            else:
                mat_j = _get_deps()['_dominant_material'](solids[j].sides)
            if mat_j != material:
                continue
            if boxes[j] is None:
                continue
            if _boxes_are_adjacent(boxes[i], boxes[j]):
                visited[j] = True
                component.append(j)
                queue.append(j)
                # Early exit: if component exceeds max_size, stop BFS
                if max_size > 0 and len(component) > max_size:
                    return component
    return component


# ============================================================================
# Stairs recognizer
# ============================================================================

def _recognize_stairs_part1(boxes, n, step_axis_idx, width_axis_idx):
    avg_step_height = _EXTRACT_UNBOUND
    avg_width = _EXTRACT_UNBOUND
    recovered_step_depth = _EXTRACT_UNBOUND
    width_matches_default = _EXTRACT_UNBOUND
    direction = _EXTRACT_UNBOUND
    rise_axis_idx = 2

    # Sort by Z (rise axis) ascending so step 0 (lowest Z) is first.
    # For "n"/"e" direction, the step axis also increases monotonically;
    # for "s"/"w", the step axis DEcreases monotonically — both are valid
    # (a staircase ascends in +Z while moving in either + or -horizontal).
    sorted_boxes = sorted(boxes, key=lambda b: b.min[rise_axis_idx])

    # Check Z rises by a constant amount (step_height) — must be POSITIVE
    # since we sorted ascending.
    step_heights = []
    for i in range(1, n):
        d = sorted_boxes[i].min[rise_axis_idx] - sorted_boxes[i - 1].min[rise_axis_idx]
        step_heights.append(d)
    if not step_heights:
        return (3, None, avg_step_height, avg_width, recovered_step_depth, width_matches_default, direction)
    avg_step_height = sum(step_heights) / len(step_heights)
    if avg_step_height < 0.5:
        return (3, None, avg_step_height, avg_width, recovered_step_depth, width_matches_default, direction)  # not ascending
    if any(abs(d - avg_step_height) > max(0.5, 0.01 * avg_step_height)
           for d in step_heights):
        return (3, None, avg_step_height, avg_width, recovered_step_depth, width_matches_default, direction)

    # Strict check: each box's Z dimension == step_height.
    box_heights = [_box_dim(b, rise_axis_idx) for b in sorted_boxes]
    if any(abs(h - avg_step_height) > max(0.5, 0.01 * avg_step_height)
           for h in box_heights):
        return (3, None, avg_step_height, avg_width, recovered_step_depth, width_matches_default, direction)

    # Check that step positions advance by a constant amount on the
    # step axis. The advance can be positive ("n"/"e") or negative
    # ("s"/"w") — the sign tells us the direction.
    step_depths = []
    for i in range(1, n):
        d = sorted_boxes[i].min[step_axis_idx] - sorted_boxes[i - 1].min[step_axis_idx]
        step_depths.append(d)
    if not step_depths:
        return (3, None, avg_step_height, avg_width, recovered_step_depth, width_matches_default, direction)
    avg_step_depth = sum(step_depths) / len(step_depths)
    if abs(avg_step_depth) < 0.5:
        return (3, None, avg_step_height, avg_width, recovered_step_depth, width_matches_default, direction)  # no real advance on this axis
    direction_sign = 1 if avg_step_depth > 0 else -1
    abs_avg_depth = abs(avg_step_depth)
    if any(abs(abs(d) - abs_avg_depth) > max(0.5, 0.01 * abs_avg_depth)
           for d in step_depths):
        return (3, None, avg_step_height, avg_width, recovered_step_depth, width_matches_default, direction)

    # Strict check: each box's step-axis dimension == step_depth (no overlap).
    box_depths = [_box_dim(b, step_axis_idx) for b in sorted_boxes]
    if any(abs(d - abs_avg_depth) > max(0.5, 0.01 * abs_avg_depth)
           for d in box_depths):
        return (3, None, avg_step_height, avg_width, recovered_step_depth, width_matches_default, direction)   # not a clean helper-generated staircase

    # All boxes must have the same width (perpendicular dim).
    widths = [_box_dim(b, width_axis_idx) for b in sorted_boxes]
    avg_width = sum(widths) / len(widths)
    if avg_width < 0.5:
        return (3, None, avg_step_height, avg_width, recovered_step_depth, width_matches_default, direction)
    if any(abs(w - avg_width) > max(0.5, 0.01 * avg_width) for w in widths):
        return (3, None, avg_step_height, avg_width, recovered_step_depth, width_matches_default, direction)

    # Check if width equals step_depth * count (backwards-compatible form)
    # or if step_depth is independent (new form with step_depth= kwarg).
    # Either way, we accept — the difference is only in how we emit.
    recovered_step_depth = abs_avg_depth
    width_matches_default = abs(avg_width - abs_avg_depth * n) <= max(1.0, 0.01 * avg_width)

    # Determine direction string.
    if step_axis_idx == 1:   # Y axis
        direction = "n" if direction_sign > 0 else "s"
    else:                    # X axis
        direction = "e" if direction_sign > 0 else "w"
    return (0, None, avg_step_height, avg_width, recovered_step_depth, width_matches_default, direction)


def recognize_stairs(solids: list) -> Optional[StairsRec]:
    """Recognize a staircase — a group of N boxes ascending in one direction.

    The MapDSL `stairs(width, height, count, dir, mat)` helper produces `count`
    boxes, each rising by `height/count`. For direction "n" (slopes up toward
    +Y), each step has:
      - x ∈ [-width/2, width/2]   (width axis, constant)
      - y ∈ [i*step_depth, (i+1)*step_depth]   (step axis, advances)
      - z ∈ [i*step_height, (i+1)*step_height]   (rise axis, ascends)
    where step_depth = width/count and step_height = height/count.

    Strict matching: each step's step-axis dimension MUST equal step_depth
    (i.e., steps are end-to-end, not overlapping). This guarantees the
    round-trip reproduces the original geometry exactly.

    Returns StairsRec on success, None on miss.
    """
    deps = _get_deps()
    recognize_box = deps['recognize_box']
    _dominant_material = deps['_dominant_material']

    n = len(solids)
    if n < 3 or n > 64:
        return None

    # All solids must be boxes.
    boxes = []
    for s in solids:
        b = recognize_box(s)
        if b is None:
            return None
        boxes.append(b)

    # Try step axes: 1 (Y) for n/s, 0 (X) for e/w. Rise axis is always 2 (Z).
    for step_axis_idx, width_axis_idx in [(1, 0), (0, 1)]:
        _extract_result = _recognize_stairs_part1(boxes, n, step_axis_idx, width_axis_idx)
        avg_step_height = _extract_result[2]
        avg_width = _extract_result[3]
        recovered_step_depth = _extract_result[4]
        width_matches_default = _extract_result[5]
        direction = _extract_result[6]
        if _extract_result[0] == 3:
            continue

        # Total height = step_height * count.
        total_height = avg_step_height * n

        # Material: dominant across all sides of all solids.
        all_sides = []
        for s in solids:
            all_sides.extend(s.sides)
        mat = _dominant_material(all_sides)

        return StairsRec(
            width=avg_width,
            height=total_height,
            count=n,
            direction=direction,
            material=mat,
            step_depth=None if width_matches_default else recovered_step_depth,
        )

    return None


# ============================================================================
# Hollow recognizer
# ============================================================================

def _recognize_hollow_part2(solids, recognize_box):
    s = _EXTRACT_UNBOUND
    boxes = []
    for s in solids:
        b = recognize_box(s)
        if b is None:
            return (1, None)
        boxes.append(b)

    # Compute the outer AABB (union of all boxes).
    all_mins_x = [b.min[0] for b in boxes]
    all_mins_y = [b.min[1] for b in boxes]
    all_mins_z = [b.min[2] for b in boxes]
    all_maxs_x = [b.max[0] for b in boxes]
    all_maxs_y = [b.max[1] for b in boxes]
    all_maxs_z = [b.max[2] for b in boxes]
    outer_min = (min(all_mins_x), min(all_mins_y), min(all_mins_z))
    outer_max = (max(all_maxs_x), max(all_maxs_y), max(all_maxs_z))

    # Total span on each axis (must be > 0 — non-degenerate).
    span_x = outer_max[0] - outer_min[0]
    span_y = outer_max[1] - outer_min[1]
    span_z = outer_max[2] - outer_min[2]
    if min(span_x, span_y, span_z) < 1.0:
        return (1, None)

    # For each box, determine which outer face it touches (the face where
    # the box's min or max == the outer min/max on that axis). The box's
    # thickness is its dimension on THAT axis.
    # We expect: each box touches exactly one outer face (the floor touches
    # outer_min_z, ceiling touches outer_max_z, wall_n touches outer_max_y, etc.).
    # Each box should span the FULL outer range on the other two axes.
    thicknesses = []
    faces_present = set()   # set of (axis_idx, sign) tuples: (0,-1) = -X face, etc.
    for b in boxes:
        # Find which axes the box touches the outer AABB.
        touches = []
        for axis_idx in range(3):
            tol = max(0.5, 0.001 * (outer_max[axis_idx] - outer_min[axis_idx]))
            if abs(b.min[axis_idx] - outer_min[axis_idx]) < tol:
                touches.append((axis_idx, -1))
            if abs(b.max[axis_idx] - outer_max[axis_idx]) < tol:
                touches.append((axis_idx, +1))

        # The box should be "thin" on exactly one axis (the thickness axis).
        # Determine which axis is the thin one.
        dims = [_box_dim(b, i) for i in range(3)]
        # Sort axes by dimension; the thinnest is the thickness axis.
        sorted_axes = sorted(range(3), key=lambda i: dims[i])
        thin_axis = sorted_axes[0]
        thickness = dims[thin_axis]

        # Verify the box spans the FULL outer range on the other 2 axes.
        for other_axis in [sorted_axes[1], sorted_axes[2]]:
            if abs(dims[other_axis] - (outer_max[other_axis] - outer_min[other_axis])) > \
                    max(1.0, 0.01 * dims[other_axis]):
                return (1, None)   # doesn't span full outer range — not a hollow wall

        # The thin axis tells us which face this is.
        tol = max(0.5, 0.001 * (outer_max[thin_axis] - outer_min[thin_axis]))
        if abs(b.min[thin_axis] - outer_min[thin_axis]) < tol:
            face = (thin_axis, -1)
        elif abs(b.max[thin_axis] - outer_max[thin_axis]) < tol:
            face = (thin_axis, +1)
        else:
            return (1, None)   # box doesn't touch either outer face on its thin axis

        thicknesses.append(thickness)
        faces_present.add(face)

    # All thicknesses must be equal (constant thickness).
    avg_thickness = sum(thicknesses) / len(thicknesses)
    if avg_thickness < 0.5:
        return (1, None)
    return (0, None, s, outer_min, outer_max, span_x, span_y, span_z, thicknesses, faces_present, avg_thickness)


def recognize_hollow(solids: list) -> Optional[HollowRec]:
    """Recognize a hollow shell — 6 boxes (floor, ceiling, 4 walls) forming a room.

    The MapDSL `hollow(min, max, thickness, mat)` helper produces 6 boxes:
      - floor: (x1,y1,z1)-(x2,y2,z1+t)         thickness on +Z
      - ceiling: (x1,y1,z2-t)-(x2,y2,z2)       thickness on -Z
      - wall_n (+Y): (x1,y2-t,z1)-(x2,y2,z2)
      - wall_s (-Y): (x1,y1,z1)-(x2,y1+t,z2)
      - wall_e (+X): (x2-t,y1,z1)-(x2,y2,z2)
      - wall_w (-X): (x1,y1,z1)-(x1+t,y2,z2)

    The outer AABB of all 6 boxes = hollow's (min, max). Each box's "thickness"
    is the dimension perpendicular to its outer face — all should equal `t`,
    and all six faces must be present (see the n != 6 guard below).

    Returns HollowRec on success, None on miss.
    """
    deps = _get_deps()
    recognize_box = deps['recognize_box']
    _dominant_material = deps['_dominant_material']

    n = len(solids)
    # Strict: hollow() always emits exactly 6 boxes, so only a closed 6-box
    # shell can be reproduced exactly.  A 5-box "shell with one face open"
    # used to be accepted too, but hollow() still emits the missing box: on
    # de_inferno_d that fabricated a floor slab under a skybox room (5632 x
    # 6272 x 16 HU of new solid, +10% world volume).  Losing the helper call
    # costs coverage; fabricating geometry costs the map.
    if n != 6:
        return None

    # All solids must be boxes.
    _extract_result2 = _recognize_hollow_part2(solids, recognize_box)
    if _extract_result2[0] == 1:
        return _extract_result2[1]
    s = _extract_result2[2]
    outer_min = _extract_result2[3]
    outer_max = _extract_result2[4]
    span_x = _extract_result2[5]
    span_y = _extract_result2[6]
    span_z = _extract_result2[7]
    thicknesses = _extract_result2[8]
    faces_present = _extract_result2[9]
    avg_thickness = _extract_result2[10]
    if any(abs(t - avg_thickness) > max(0.5, 0.01 * avg_thickness) for t in thicknesses):
        return None

    # Thickness must be less than half of every axis span (otherwise the
    # walls overlap and it's not really a hollow shell).
    if avg_thickness > span_x / 2 or avg_thickness > span_y / 2 or avg_thickness > span_z / 2:
        return None

    # A complete shell needs all six faces, one box each.  Two boxes cannot
    # share a face here: every box must span the full outer range on its two
    # non-thin axes, so a face is covered by exactly one full slab.
    if len(faces_present) != 6:
        return None
    x_faces = {f for f in faces_present if f[0] == 0}
    y_faces = {f for f in faces_present if f[0] == 1}
    z_faces = {f for f in faces_present if f[0] == 2}
    if len(x_faces) != 2 or len(y_faces) != 2 or len(z_faces) != 2:
        return None

    # Material: dominant across all sides of all solids.
    all_sides = []
    for s in solids:
        all_sides.extend(s.sides)
    mat = _dominant_material(all_sides)

    return HollowRec(
        min=tuple(float(c) for c in outer_min),
        max=tuple(float(c) for c in outer_max),
        thickness=avg_thickness,
        material=mat,
    )


# ============================================================================
# Multi-brush group scanner (stairs + hollow)
# ============================================================================

def _recognize_multi_brush_groups_part3(
    materials_cache,
    i,
    deque,
    boxes_cache,
    use_grid,
    GRID_CELL_SIZE,
    grid,
    n,
    consumed,
    solids,
    groups,
):
    rec = _EXTRACT_UNBOUND
    k = _EXTRACT_UNBOUND
    seed_mat = materials_cache[i]

    # For each candidate step axis (X=0, Y=1), BFS to collect the run.
    best_group = None   # (indices, rec)
    for step_axis_idx in (0, 1):
        run = [i]
        run_set = {i}
        queue = deque([i])
        while queue:
            cur_idx = queue.popleft()
            cur_box = boxes_cache[cur_idx]
            # Use spatial grid for large maps, scan all for small
            if use_grid:
                cx_min = int(cur_box.min[0] // GRID_CELL_SIZE) - 1
                cx_max = int(cur_box.max[0] // GRID_CELL_SIZE) + 1
                cy_min = int(cur_box.min[1] // GRID_CELL_SIZE) - 1
                cy_max = int(cur_box.max[1] // GRID_CELL_SIZE) + 1
                cz_min = int(cur_box.min[2] // GRID_CELL_SIZE) - 1
                cz_max = int(cur_box.max[2] // GRID_CELL_SIZE) + 1
                nearby = set()
                for cx in range(cx_min, cx_max + 1):
                    for cy in range(cy_min, cy_max + 1):
                        for cz in range(cz_min, cz_max + 1):
                            nearby.update(grid.get((cx, cy, cz), []))
                candidates = nearby
            else:
                candidates = range(n)
            for j in candidates:
                if j in run_set or consumed[j]:
                    continue
                b = boxes_cache[j]
                if b is None:
                    continue
                if materials_cache[j] != seed_mat:
                    continue
                # Check if b touches cur on the step-axis face (+ or -).
                tol = GROUP_TOUCH_TOL
                touches_plus = abs(cur_box.max[step_axis_idx] - b.min[step_axis_idx]) < tol
                touches_minus = abs(cur_box.min[step_axis_idx] - b.max[step_axis_idx]) < tol
                if not (touches_plus or touches_minus):
                    continue
                # Z must differ by approximately one step_height (the box's Z dim).
                # Each step is a single box, so |b.z_min - cur.z_min| should be ≈ cur's z_dim.
                cur_z_dim = cur_box.max[2] - cur_box.min[2]
                z_diff = b.min[2] - cur_box.min[2]
                if abs(abs(z_diff) - cur_z_dim) > tol:
                    continue
                # Width axis (perpendicular to step and rise) must match.
                width_axis_idx = 1 - step_axis_idx
                if abs((cur_box.max[width_axis_idx] - cur_box.min[width_axis_idx]) -
                       (b.max[width_axis_idx] - b.min[width_axis_idx])) > tol:
                    continue
                # Looks like an adjacent step — add to the run.
                run.append(j)
                run_set.add(j)
                queue.append(j)

        if len(run) < 3:
            continue
        # Try to recognize the run as a staircase. The recognizer will
        # sort the boxes by their step-axis position to determine direction.
        run_solids = [solids[k] for k in run]
        rec = recognize_stairs(run_solids)
        if rec is not None:
            # Prefer the largest group.
            if best_group is None or len(run) > len(best_group[0]):
                best_group = (run, rec)

    if best_group is not None:
        for k in best_group[0]:
            consumed[k] = True
        groups.append((tuple(sorted(best_group[0])), 'stairs', best_group[1]))
    return seed_mat, rec, k


def _recognize_multi_brush_groups_part4(
    n,
    consumed,
    boxes_cache,
    materials_cache,
    solids,
    use_grid,
    grid,
    GRID_CELL_SIZE,
    groups,
):
    from itertools import combinations
    for i in range(n):
        if consumed[i]:
            continue
        if boxes_cache[i] is None:
            continue
        seed_mat = materials_cache[i]

        # BFS to find the connected component of unconsumed same-material
        # boxes that includes i. Hollow walls overlap (walls span the full
        # Z range, intersecting the floor), so we use transitive closure
        # to include e.g. ceiling via wall_n.
        component = _connected_component(i, solids, boxes_cache, consumed, seed_mat,
                                           materials_cache,
                                           grid if use_grid else None,
                                           GRID_CELL_SIZE if use_grid else 512.0,
                                           max_size=8)  # a shell is 6 boxes
        if len(component) < 6:
            continue

        # Try the full component first if it's exactly 6.
        if len(component) == 6:
            comp_solids = [solids[k] for k in component]
            rec = recognize_hollow(comp_solids)
            if rec is not None:
                for k in component:
                    consumed[k] = True
                groups.append((tuple(sorted(component)), 'hollow', rec))
                continue

        # Otherwise, try all 6-subsets of the component.  Cap at 8 to avoid
        # combinatorial explosion on large maps (C(8,6)=28 is fine, C(10,6)=210
        # is not).
        if len(component) > 8:
            continue
        for combo in combinations(component, 6):
            combo_solids = [solids[k] for k in combo]
            rec = recognize_hollow(combo_solids)
            if rec is not None:
                for k in combo:
                    consumed[k] = True
                groups.append((tuple(sorted(combo)), 'hollow', rec))
                break

    return (1, groups)
    return (0, None)


def recognize_multi_brush_groups(solids: list) -> list:
    """Scan a list of solids for stairs/hollow groups.

    Returns a list of (sorted_indices_tuple, rec_kind, rec_object) where:
      - sorted_indices_tuple: the indices (into the input list) of the solids
        in this group, in ascending order.
      - rec_kind: 'stairs' or 'hollow'
      - rec_object: StairsRec or HollowRec

    Each solid appears in at most one group. Groups are detected greedily —
    we try stairs first (look for adjacent boxes ascending in Z), then hollow
    (look for shells of 5-6 adjacent boxes with the same material).
    """
    deps = _get_deps()
    recognize_box = deps['recognize_box']
    _dominant_material = deps['_dominant_material']

    n = len(solids)
    consumed = [False] * n
    groups = []   # list of (indices_tuple, kind, rec)

    # Pre-compute recognize_box results AND materials for all solids.
    # Caching materials is critical for performance: _dominant_material
    # iterates over all sides of a solid, and without caching it gets
    # called O(n²) times in the BFS (605K calls for 185 solids = 86%
    # of runtime). With caching, it's called exactly n times.
    boxes_cache = [recognize_box(s) for s in solids]
    materials_cache = [_dominant_material(s.sides) for s in solids]

    # Build a spatial grid for fast adjacency queries.
    # Only build the grid for large maps where O(n²) BFS is too slow.
    # For small maps (< 500 solids), the grid overhead isn't worth it.
    from collections import deque
    use_grid = n >= 500
    GRID_CELL_SIZE = 512.0  # HU
    grid = {}  # (cell_x, cell_y, cell_z) → list of solid indices
    if use_grid:
        for idx, b in enumerate(boxes_cache):
            if b is None:
                continue
            # Insert solid into all cells its AABB overlaps
            cx_min = int(b.min[0] // GRID_CELL_SIZE)
            cx_max = int(b.max[0] // GRID_CELL_SIZE)
            cy_min = int(b.min[1] // GRID_CELL_SIZE)
            cy_max = int(b.max[1] // GRID_CELL_SIZE)
            cz_min = int(b.min[2] // GRID_CELL_SIZE)
            cz_max = int(b.max[2] // GRID_CELL_SIZE)
            for cx in range(cx_min, cx_max + 1):
                for cy in range(cy_min, cy_max + 1):
                    for cz in range(cz_min, cz_max + 1):
                        key = (cx, cy, cz)
                        if key not in grid:
                            grid[key] = []
                        grid[key].append(idx)

    # First pass: stairs detection. We scan for runs of adjacent boxes that
    # share the same material and ascend in Z while advancing in X or Y.
    #
    # Strategy: for each unconsumed solid that's a box, BFS to find all
    # connected same-material boxes that touch on either +face or -face of
    # a candidate step axis (X or Y), with Z always rising/falling by
    # one step_height between adjacent boxes.
    for i in range(n):
        if consumed[i]:
            continue
        # Material of seed box.
        seed_box = boxes_cache[i]
        if seed_box is None:
            continue
        _recognize_multi_brush_groups_part3(materials_cache, i, deque, boxes_cache, use_grid, GRID_CELL_SIZE, grid, n, consumed, solids, groups)

    # Second pass: hollow detection. For each unconsumed box, find its
    # connected component (transitive closure of "adjacent or overlapping")
    # of same-material boxes, then try recognize_hollow() on 6-element
    # subsets of that component (a closed shell is the only exact match).
    _extract_result4 = _recognize_multi_brush_groups_part4(n, consumed, boxes_cache, materials_cache, solids, use_grid, grid, GRID_CELL_SIZE, groups)
    if _extract_result4[0] == 1:
        return _extract_result4[1]
