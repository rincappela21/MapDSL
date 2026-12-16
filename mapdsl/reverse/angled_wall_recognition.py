#!/usr/bin/env python3
"""Angled-wall recognition for MapDSL reverse converter.

Extracted from vmf_to_mapdsl.py for modularity. Contains:
- AngledWallRec: standalone angled-wall recognition result (rotated box)
- AngledWallCutter: angled-wall-as-CSG-cutter result (rotated box cutter)
- recognize_angled_wall: standalone angled-wall brush recognizer
- _try_angled_wall_cutter: angled-wall cutter recognizer
- Angled-wall helper functions (_pair_opposite_faces, _cluster_plane_d_values)

Dependencies on vmf_to_mapdsl.py:
- _axis_of_normal, _axis_index_of: axis classification
- _group_sides_into_faces: face grouping (triangulated sides → logical faces)
- _opposite_pair_separation: distance between opposite face planes
- _brush_bounds: solid AABB computation
- _dominant_material: material selection
- _faces_adjacent_to_gap: gap-adjacent face filter (cutter path)
- AXIS_EPSILON: tolerance for axis alignment
- FACE_NORMAL_TOL: tolerance for face-normal merging (used by _pair_opposite_faces)

These are imported lazily to avoid circular imports.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Optional
import math

_EXTRACT_UNBOUND = object()




# ============================================================================
# Data structures
# ============================================================================

@dataclass
class AngledWallRec:
    """Result of successful angled_wall recognition."""
    center: tuple           # (cx, cy, cz)
    dimensions: tuple       # (w, d, h) full sizes (x, y, z) in local frame
    angle: float            # degrees, in (-90, 90]
    axis: str               # "x" | "y" | "z"
    material: str


@dataclass
class AngledWallCutter:
    """Angled_wall cutter (Phase 7d).

    The cutter is a rotated box — emitted as `angled_wall((c), (w d h), angle, "axis", "mat")`.
    """
    center: tuple
    dimensions: tuple
    angle: float
    axis: str
    material: str = "tools/toolsnodraw"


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
            '_axis_index_of': v2m._axis_index_of,
            '_group_sides_into_faces': v2m._group_sides_into_faces,
            '_opposite_pair_separation': v2m._opposite_pair_separation,
            '_brush_bounds': v2m._brush_bounds,
            '_dominant_material': v2m._dominant_material,
            '_faces_adjacent_to_gap': v2m._faces_adjacent_to_gap,
            'AXIS_EPSILON': v2m.AXIS_EPSILON,
            'FACE_NORMAL_TOL': v2m.FACE_NORMAL_TOL,
        }
    return _deps


# ============================================================================
# Face-pairing helper
# ============================================================================

def _pair_opposite_faces(faces: list) -> Optional[list]:
    """Group logical faces into opposite pairs (n1 ≈ -n2).

    Returns a list of (face_a, face_b) tuples, or None if the faces can't
    be paired up cleanly (e.g., a face has no opposite).
    """
    deps = _get_deps()
    FACE_NORMAL_TOL = deps['FACE_NORMAL_TOL']

    remaining = list(faces)
    pairs = []
    while remaining:
        f = remaining.pop(0)
        opp = None
        for j, g in enumerate(remaining):
            if (abs(f.normal[0] + g.normal[0]) < FACE_NORMAL_TOL and
                abs(f.normal[1] + g.normal[1]) < FACE_NORMAL_TOL and
                abs(f.normal[2] + g.normal[2]) < FACE_NORMAL_TOL):
                opp = j
                break
        if opp is None:
            return None
        pairs.append((f, remaining.pop(opp)))
    return pairs


# ============================================================================
# Standalone angled-wall recognizer
# ============================================================================

def _recognize_angled_wall_part1(deps, _group_sides_into_faces, solid):
    pair = _EXTRACT_UNBOUND
    f = _EXTRACT_UNBOUND
    _axis_of_normal = deps['_axis_of_normal']
    _axis_index_of = deps['_axis_index_of']
    _opposite_pair_separation = deps['_opposite_pair_separation']
    _brush_bounds = deps['_brush_bounds']
    _dominant_material = deps['_dominant_material']
    AXIS_EPSILON = deps['AXIS_EPSILON']

    faces = _group_sides_into_faces(solid.sides)
    if len(faces) != 6:
        return (1, None)

    # 6 faces must form 3 opposite pairs (n1 + n2 ≈ 0).
    pairs = _pair_opposite_faces(faces)
    if pairs is None or len(pairs) != 3:
        return (1, None)

    # Determine which pair (if any) is the axis-aligned cap pair.
    # For an angled_wall, exactly ONE pair is axis-aligned (the caps);
    # the other 2 pairs are rotated walls. A "cap pair" means both faces
    # are axis-aligned on the SAME axis (e.g., (0,0,+1) and (0,0,-1) —
    # opposite signs, same axis index).
    cap_pair = None
    wall_pairs = []
    for p in pairs:
        ax_a = _axis_of_normal(p[0].normal)
        ax_b = _axis_of_normal(p[1].normal)
        if (ax_a is not None and ax_b is not None and
                _axis_index_of(ax_a) == _axis_index_of(ax_b)):
            # cap candidate: both faces axis-aligned on the same axis
            if cap_pair is not None:
                return (1, None)  # two axis-aligned pairs → it's just a box
            cap_pair = p
        else:
            wall_pairs.append(p)
    if cap_pair is None:
        return (1, None)  # no axis-aligned cap pair → not an angled_wall
    if len(wall_pairs) != 2:
        return (1, None)

    # Cap axis = the axis index of the cap normal.
    cap_axis_idx = None
    for i in range(3):
        if abs(cap_pair[0].normal[i]) > 1 - AXIS_EPSILON:
            cap_axis_idx = i
            break
    if cap_axis_idx is None:
        return (1, None)
    cap_axis_name = "xyz"[cap_axis_idx]

    # Verify all 4 wall normals have ~0 component on the cap axis
    # (i.e., walls are perpendicular to the cap axis).
    for pair in wall_pairs:
        for f in pair:
            if abs(f.normal[cap_axis_idx]) > 0.05:
                return (1, None)

    # The 2 wall pairs must be perpendicular to each other (90° apart)
    # — a rotated box has orthogonal wall pairs.
    n_a = wall_pairs[0][0].normal
    n_b = wall_pairs[1][0].normal
    dot = sum(a * b for a, b in zip(n_a, n_b))
    if abs(abs(dot) - 0.0) > 0.15:  # |dot| should be ≈ 0 (perpendicular)
        return (1, None)

    # Pick the "reference wall" — the wall with the largest +X component
    # for axis z/y, or largest +Y for axis x. This convention recovers a
    # canonical angle in (-90, 90] regardless of which physical wall the
    # original angled_wall() applied the rotation to.
    if cap_axis_idx == 0:   # axis="x", walls in YZ plane
        ref_axis_idx = 1   # +Y
    else:                   # axis="z" or "y", walls include X
        ref_axis_idx = 0   # +X
    return (0, None, _opposite_pair_separation, _brush_bounds, _dominant_material, cap_pair, wall_pairs, cap_axis_idx, cap_axis_name, pair, f, ref_axis_idx)


def _recognize_angled_wall_part2(
    angle_deg,
    _opposite_pair_separation,
    cap_pair,
    wall_pairs,
    ref_wall,
    cap_axis_idx,
    _brush_bounds,
    solid,
):
    while angle_deg <= -90.0:
        angle_deg += 180.0
    while angle_deg > 90.0:
        angle_deg -= 180.0

    # Reject angle ≈ 0 — that's just a regular box (recognize_box handles it).
    if abs(angle_deg) < 0.5:
        return (1, None)

    # Reject angle ≈ ±45° with high aspect ratio — these are almost certainly
    # false positives from diagonal walls (common in decompiled maps) that
    # overlap with the bevel-chamfer signature (±0.707, ±0.707, 0).
    # Real angled_wall brushes typically have aspect ratio ≤ 2 (roughly square
    # cross-section), while false positives are thin diagonal slabs.
    # We check this after dimensions are computed below.

    # Compute dimensions. The cap-axis dim = distance between cap planes.
    cap_distance = _opposite_pair_separation(cap_pair)

    # For wall pairs: separation = distance between the two opposite planes.
    wall_pair_seps = [_opposite_pair_separation(pair) for pair in wall_pairs]

    # Map wall pairs to dimensions based on the cap axis:
    #   axis="z": walls in XY plane. The wall whose normal is parallel to
    #     ref_wall's normal direction (within the pair) has separation = w
    #     (x-dim). The other pair has separation = d (y-dim). Cap = h.
    #   axis="x": walls in YZ plane. Wall parallel to +Y direction →
    #     separation = d (y-dim). Other pair → h (z-dim). Cap = w.
    #   axis="y": walls in XZ plane. Wall parallel to +X → separation = w.
    #     Other pair → h. Cap = d.
    # ref_wall is the wall with the largest +X (axis z/y) or +Y (axis x)
    # component, so its pair corresponds to:
    #   axis="z": w (x-dim)
    #   axis="x": d (y-dim)
    #   axis="y": w (x-dim)
    ref_pair_sep = None
    other_pair_sep = None
    for pair, sep in zip(wall_pairs, wall_pair_seps):
        if ref_wall in pair:
            ref_pair_sep = sep
        else:
            other_pair_sep = sep
    if ref_pair_sep is None or other_pair_sep is None:
        return (1, None)

    if cap_axis_idx == 2:   # axis="z": ref pair = w, other = d, cap = h
        w, d, h = ref_pair_sep, other_pair_sep, cap_distance
    elif cap_axis_idx == 0:  # axis="x": ref pair = d, other = h, cap = w
        w, d, h = cap_distance, ref_pair_sep, other_pair_sep
    else:                    # axis="y": ref pair = w, other = h, cap = d
        w, d, h = ref_pair_sep, cap_distance, other_pair_sep

    # Sanity: all dimensions must be positive.
    if min(w, d, h) < 1.0:
        return (1, None)

    # (P3 D heuristic removed: 45° + high aspect ratio rejection)
    # This was a false-positive heuristic for decompiled maps. With the
    # face_db A1 simulation validating subtracts, and recognize_rotated_box
    # providing unified box+angle output, this check is no longer needed.
    # 45° rotated walls with high aspect ratio are legitimate angled_wall
    # outputs (e.g., a 128×16 wall rotated 45° is a valid shape).

    # Center = midpoint of AABB (for a box rotated about its own center,
    # the AABB center = rotation center = original `center`).
    bounds = _brush_bounds(solid)
    if bounds is None:
        return (1, None)
    mn, mx = bounds
    center = ((mn[0] + mx[0]) / 2.0,
              (mn[1] + mx[1]) / 2.0,
              (mn[2] + mx[2]) / 2.0)
    return (0, None, angle_deg, w, d, h, center)


def recognize_angled_wall(solid) -> Optional[AngledWallRec]:
    """Recognize a rotated box (angled_wall helper output).

    Forward helper: angled_wall(center, (w d h), angle, axis, mat) rotates
    a box of full dimensions (w, d, h) by `angle` degrees around `axis`.
    After rotation:
      - 2 cap faces stay perpendicular to `axis` (axis-aligned, opposite)
      - 4 wall faces rotate together (non-axis-aligned unless angle==0)
    The forward emitter triangulates all 6 faces → 12 sides. We merge
    them into 6 logical faces, then verify the angled-wall pattern.

    Returns AngledWallRec on success, None on miss.
    """
    deps = _get_deps()
    _group_sides_into_faces = deps['_group_sides_into_faces']
    _extract_result = _recognize_angled_wall_part1(deps, _group_sides_into_faces, solid)
    if _extract_result[0] == 1:
        return _extract_result[1]
    _opposite_pair_separation = _extract_result[2]
    _brush_bounds = _extract_result[3]
    _dominant_material = _extract_result[4]
    cap_pair = _extract_result[5]
    wall_pairs = _extract_result[6]
    cap_axis_idx = _extract_result[7]
    cap_axis_name = _extract_result[8]
    pair = _extract_result[9]
    f = _extract_result[10]
    ref_axis_idx = _extract_result[11]
    ref_wall = None
    best_dot = -2.0
    for pair in wall_pairs:
        # Pick the side of the pair with positive component along ref_axis_idx.
        for f in pair:
            d = f.normal[ref_axis_idx]
            if d > best_dot:
                best_dot = d
                ref_wall = f
    if ref_wall is None or best_dot < 0.0:
        return None  # no wall with positive +X/+Y component — degenerate

    # Compute the rotation angle from the reference wall normal.
    rn = ref_wall.normal
    if cap_axis_idx == 2:    # axis="z", walls in XY plane → angle = atan2(ny, nx)
        angle_rad = math.atan2(rn[1], rn[0])
    elif cap_axis_idx == 0:  # axis="x", walls in YZ plane → angle = atan2(nz, ny)
        angle_rad = math.atan2(rn[2], rn[1])
    else:                    # axis="y", walls in XZ plane → angle = -atan2(nz, nx)
        # +X face originally had normal (1,0,0); after rotation around Y by θ:
        # (cos θ, 0, -sin θ). So θ = atan2(-nz, nx).
        angle_rad = math.atan2(-rn[2], rn[0])
    angle_deg = math.degrees(angle_rad)
    # Snap to (-90, 90]
    _extract_result2 = _recognize_angled_wall_part2(angle_deg, _opposite_pair_separation, cap_pair, wall_pairs, ref_wall, cap_axis_idx, _brush_bounds, solid)
    if _extract_result2[0] == 1:
        return _extract_result2[1]
    angle_deg = _extract_result2[2]
    w = _extract_result2[3]
    d = _extract_result2[4]
    h = _extract_result2[5]
    center = _extract_result2[6]

    mat = _dominant_material(solid.sides)
    # (P3 D heuristic removed: _NON_HELPER_MATERIALS check for angled_wall)
    return AngledWallRec(
        center=tuple(float(c) for c in center),
        dimensions=(float(w), float(d), float(h)),
        angle=float(angle_deg),
        axis=cap_axis_name,
        material=mat,
    )


# ============================================================================
# Angled-wall cutter helpers (for subtract recognition)
# ============================================================================

def _cluster_plane_d_values(d_values: list, tol: float = 5.0,
                            expected_count: int = 2) -> list:
    """Cluster plane_d values to find the cutter wall planes.

    The cutter walls appear on multiple fragments at the same plane_d value
    (within numerical precision). Diagonal or corrupted faces appear at
    different plane_d values.

    Returns up to `expected_count` cluster averages. Prefers clusters with
    2+ members, but if there aren't enough multi-member clusters, includes
    singletons (sorted by distance to the nearest multi-member cluster, then
    by size).

    This handles the case where one wall of the cutter appears on only 1
    fragment (e.g., when the cutter is at the edge of the parent, one wall
    only touches 1 fragment). Without this, the wall would be dropped.
    """
    if not d_values:
        return []
    sorted_d = sorted(d_values)
    clusters = []
    current_cluster = [sorted_d[0]]
    for d in sorted_d[1:]:
        if abs(d - current_cluster[-1]) <= tol:
            current_cluster.append(d)
        else:
            clusters.append(current_cluster)
            current_cluster = [d]
    clusters.append(current_cluster)
    cluster_averages = [sum(c) / len(c) for c in clusters]

    # If we have enough multi-member clusters, return those
    multi_member = [avg for c, avg in zip(clusters, cluster_averages) if len(c) >= 2]
    if len(multi_member) >= expected_count:
        return multi_member[:expected_count]

    # Not enough multi-member clusters — include singletons
    # Sort all clusters by size (descending), then take the top `expected_count`
    all_clusters = list(zip(clusters, cluster_averages))
    all_clusters.sort(key=lambda x: len(x[0]), reverse=True)
    return [avg for _, avg in all_clusters[:expected_count]]


def _try_angled_wall_cutter_part3(_faces_adjacent_to_gap, faces, gap_min, gap_max):
    f = _EXTRACT_UNBOUND
    p = _EXTRACT_UNBOUND
    d_val = _EXTRACT_UNBOUND
    boundary = _faces_adjacent_to_gap(faces, gap_min, gap_max)
    if len(boundary) < 2:
        return (1, None)

    # Group faces by normal direction (collapse opposite pairs).
    # Tight tolerance (0.04) to distinguish cutter walls from "diagonal"
    # faces created by the fragmenter.
    direction_groups = {}
    for f in boundary:
        n = f.normal
        key = tuple(round(c, 2) for c in n)
        neg_key = tuple(round(-c, 2) for c in n)
        if f.points:
            p = f.points[0]
            d_val = sum(n[i] * float(p[i]) for i in range(3))
        else:
            continue

        matched_key = None
        matched_is_opposite = False
        for existing_key in direction_groups:
            if (abs(existing_key[0] - key[0]) < 0.04 and
                abs(existing_key[1] - key[1]) < 0.04 and
                abs(existing_key[2] - key[2]) < 0.04):
                matched_key = existing_key
                matched_is_opposite = False
                break
            if (abs(existing_key[0] - neg_key[0]) < 0.04 and
                abs(existing_key[1] - neg_key[1]) < 0.04 and
                abs(existing_key[2] - neg_key[2]) < 0.04):
                matched_key = existing_key
                matched_is_opposite = True
                break

        if matched_key is None:
            direction_groups[key] = {
                'normal': n, 'd_values': [d_val], 'faces': [f]
            }
        else:
            entry = direction_groups[matched_key]
            effective_d = -d_val if matched_is_opposite else d_val
            entry['d_values'].append(effective_d)
            entry['faces'].append(f)

    if len(direction_groups) < 2:
        return (1, None)

    # Cluster d_values to find the 2 cutter walls per direction
    for entry in direction_groups.values():
        entry['wall_d_values'] = _cluster_plane_d_values(entry['d_values'])

    # Find a pair of perpendicular directions sharing a common zero-axis
    directions = list(direction_groups.values())
    chosen_pair = None
    for i in range(len(directions)):
        for j in range(i + 1, len(directions)):
            ni = directions[i]['normal']
            nj = directions[j]['normal']
            dot = sum(a * b for a, b in zip(ni, nj))
            if abs(dot) > 0.05:
                continue
            zero_axes_i = set(k for k, c in enumerate(ni) if abs(c) < 0.05)
            zero_axes_j = set(k for k, c in enumerate(nj) if abs(c) < 0.05)
            common_zero = zero_axes_i & zero_axes_j
            if len(common_zero) != 1:
                continue
            if len(directions[i]['wall_d_values']) < 2 or len(directions[j]['wall_d_values']) < 2:
                continue
            chosen_pair = (directions[i], directions[j], common_zero.pop())
            break
        if chosen_pair:
            break
    return (0, None, f, p, d_val, chosen_pair)


def _try_angled_wall_cutter_part4(
    dir1,
    dir2,
    ref_axis,
    rot_axis_idx,
    fragments,
    _group_sides_into_faces,
    _axis_of_normal,
    _axis_index_of,
    parent_min,
    parent_max,
):
    n1 = dir1['normal']
    n2 = dir2['normal']
    d1_values = sorted(dir1['wall_d_values'])
    d2_values = sorted(dir2['wall_d_values'])
    d1_min, d1_max = d1_values[0], d1_values[-1]
    d2_min, d2_max = d2_values[0], d2_values[-1]

    # Ensure n1 has positive component along ref_axis
    if n1[ref_axis] < 0:
        n1 = tuple(-c for c in n1)
        d1_min, d1_max = -d1_max, -d1_min

    # Compute n2 canonically from n1 (perpendicular, rotated +90°)
    if rot_axis_idx == 2:
        n2_canonical = (-n1[1], n1[0], 0)
    elif rot_axis_idx == 0:
        n2_canonical = (0, -n1[2], n1[1])
    else:
        n2_canonical = (n1[2], 0, -n1[0])

    dot_n2 = sum(a * b for a, b in zip(n2, n2_canonical))
    if dot_n2 < 0:
        d2_min, d2_max = -d2_max, -d2_min
    n2 = n2_canonical

    # Recover angle from n1
    if rot_axis_idx == 2:
        angle = math.degrees(math.atan2(n1[1], n1[0]))
    elif rot_axis_idx == 0:
        angle = math.degrees(math.atan2(n1[2], n1[1]))
    else:
        angle = math.degrees(math.atan2(-n1[2], n1[0]))

    while angle <= -90.0:
        angle += 180.0
    while angle > 90.0:
        angle -= 180.0

    if abs(angle) < 0.5:
        return (1, None)  # axis-aligned → just a box

    w_along_n1 = d1_max - d1_min
    d_along_n2 = d2_max - d2_min

    # Recover cap planes (interior axis-aligned faces along rot_axis)
    cap_planes = []
    if fragments is not None:
        for frag in fragments:
            if not hasattr(frag, 'sides') or not frag.sides:
                continue
            frag_faces = _group_sides_into_faces(frag.sides)
            for f in frag_faces:
                ax = _axis_of_normal(f.normal)
                if ax is None:
                    continue
                axis_idx = _axis_index_of(ax)
                if axis_idx != rot_axis_idx:
                    continue
                if not f.points:
                    continue
                p = f.points[0]
                d_val = float(p[axis_idx])
                if parent_min is not None and parent_max is not None:
                    if (abs(d_val - parent_min[axis_idx]) < 1.0 or
                        abs(d_val - parent_max[axis_idx]) < 1.0):
                        continue
                cap_planes.append(d_val)

    if not cap_planes:
        return (1, None)

    cap_min_d = min(cap_planes)
    return (0, None, n1, n2, d1_min, d1_max, d2_min, d2_max, angle, w_along_n1, d_along_n2, cap_planes, cap_min_d)


def _try_angled_wall_cutter(faces: list, gap_min: tuple, gap_max: tuple,
                             fragments: list = None,
                             parent_min: tuple = None,
                             parent_max: tuple = None):
    """Phase 7d: Classify a gap as an angled_wall cutter (rotated box).

    An angled_wall cutter is a box rotated around one axis. The fragments
    have 4 non-axis wall faces forming 2 opposite perpendicular pairs.
    Dimensions recovered from clustered plane_d values; center from 2D
    linear system; cap extent from interior axis-aligned faces.
    """
    deps = _get_deps()
    _faces_adjacent_to_gap = deps['_faces_adjacent_to_gap']
    _group_sides_into_faces = deps['_group_sides_into_faces']
    _axis_of_normal = deps['_axis_of_normal']
    _axis_index_of = deps['_axis_index_of']

    _extract_result3 = _try_angled_wall_cutter_part3(_faces_adjacent_to_gap, faces, gap_min, gap_max)
    if _extract_result3[0] == 1:
        return _extract_result3[1]
    chosen_pair = _extract_result3[5]

    if chosen_pair is None:
        return None

    dir1, dir2, rot_axis_idx = chosen_pair
    rot_axis = 'xyz'[rot_axis_idx]

    # Pick +X wall direction (larger |x| component, positive sign)
    if rot_axis_idx == 0:
        ref_axis = 1
    else:
        ref_axis = 0

    if abs(dir1['normal'][ref_axis]) < abs(dir2['normal'][ref_axis]):
        dir1, dir2 = dir2, dir1

    _extract_result4 = _try_angled_wall_cutter_part4(dir1, dir2, ref_axis, rot_axis_idx, fragments, _group_sides_into_faces, _axis_of_normal, _axis_index_of, parent_min, parent_max)
    if _extract_result4[0] == 1:
        return _extract_result4[1]
    n1 = _extract_result4[2]
    n2 = _extract_result4[3]
    d1_min = _extract_result4[4]
    d1_max = _extract_result4[5]
    d2_min = _extract_result4[6]
    d2_max = _extract_result4[7]
    angle = _extract_result4[8]
    w_along_n1 = _extract_result4[9]
    d_along_n2 = _extract_result4[10]
    cap_planes = _extract_result4[11]
    cap_min_d = _extract_result4[12]
    cap_max_d = max(cap_planes)
    cap_extent = cap_max_d - cap_min_d

    # Recover center by solving 2D linear system
    c1 = (d1_min + d1_max) / 2
    c2 = (d2_min + d2_max) / 2
    c_axis = (cap_min_d + cap_max_d) / 2

    other_axes = [i for i in range(3) if i != rot_axis_idx]
    a_idx, b_idx = other_axes[0], other_axes[1]
    det = n1[a_idx] * n2[b_idx] - n1[b_idx] * n2[a_idx]
    if abs(det) < 1e-6:
        return None
    center_a = (c1 * n2[b_idx] - n1[b_idx] * c2) / det
    center_b = (n1[a_idx] * c2 - c1 * n2[a_idx]) / det

    center = [0.0, 0.0, 0.0]
    center[a_idx] = center_a
    center[b_idx] = center_b
    center[rot_axis_idx] = c_axis

    if rot_axis_idx == 2:
        w, d, h = w_along_n1, d_along_n2, cap_extent
    elif rot_axis_idx == 0:
        w, d, h = cap_extent, w_along_n1, d_along_n2
    else:
        w, d, h = w_along_n1, cap_extent, d_along_n2

    dimensions = (w, d, h)
    if min(dimensions) < 1.0:
        return None

    return AngledWallCutter(
        center=tuple(center),
        dimensions=dimensions,
        angle=angle,
        axis=rot_axis,
    )
