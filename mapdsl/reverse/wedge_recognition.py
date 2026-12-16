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

from mapdsl.backend.recog_reasons import enter

_EXTRACT_UNBOUND = object()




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
    angle: tuple = None  # (rx, ry, rz) in degrees, or None if axis-aligned
    shear: tuple = None  # (sxy, sxz, syx, syz, szx, szy) or None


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
            '_brush_bounds': v2m._brush_bounds,
            '_dominant_material': v2m._dominant_material,
            'AXIS_EPSILON': v2m.AXIS_EPSILON,
            '_group_sides_into_faces': v2m._group_sides_into_faces,
        }
    return _deps


# ============================================================================
# Standalone wedge recognizer
# ============================================================================

def _recognize_wedge_part1(solid):
    deps = _get_deps()
    _axis_of_normal = deps['_axis_of_normal']
    _brush_bounds = deps['_brush_bounds']
    _dominant_material = deps['_dominant_material']
    AXIS_EPSILON = deps['AXIS_EPSILON']
    _group_sides_into_faces = deps['_group_sides_into_faces']
    miss = enter('wedge')

    faces = _group_sides_into_faces(solid.sides)
    if not (5 <= len(faces) <= 7):
        return (1, miss(f"face count {len(faces)} not in 5..7"))

    axis_faces = []
    diag_face = None
    diag_normal = None
    for f in faces:
        ax = _axis_of_normal(f.normal)
        if ax is not None:
            axis_faces.append((f, ax))
        else:
            if diag_face is not None:
                # Multiple diagonal faces — not a wedge.
                return (1, miss("more than one diagonal face"))
            diag_face = f
            diag_normal = f.normal

    # A wedge is a triangle profile: at most 5 axis faces, at least 4 (« the
    # tangent wall may be missing where the slope meets the bottom).
    if not (4 <= len(axis_faces) <= 5) or diag_face is None:
        return (1, miss(f"{len(axis_faces)} axis faces, "
                    f"{'no' if diag_face is None else 'one'} slope"))

    # Diagonal normal must have +Z component (slope faces up).
    if diag_normal[2] < AXIS_EPSILON:
        return (1, miss(f"slope normal z={diag_normal[2]:.3f} faces down"))
    # The slope normal must have a non-trivial Z component (so it's actually
    # a slope, not a vertical wall that happened to be slightly off-axis).
    if diag_normal[2] < 0.1:
        return (1, miss(f"slope too vertical (nz={diag_normal[2]:.3f} < 0.1)"))

    # Determine direction from the horizontal component of the diagonal normal.
    h_x = diag_normal[0]
    h_y = diag_normal[1]
    if abs(h_y) > abs(h_x):
        direction = "n" if h_y > 0 else "s"
    else:
        direction = "e" if h_x > 0 else "w"

    # Reconstruct the wedge bounds from the PLANES, not from vertex extremes:
    # decompiled solids carry ±1e-2 HU (and worse) vertex noise between the
    # slope face and the axis faces, and a wedge() emission built on vertex
    # extremes re-emits a slope plane up to whole HUs away from the original.
    # A ramp is a box sliced by the slope plane, so every bound is either
    #    an axis-face plane (exact, from plane_d)          or
    #    the slope plane's intersection with another plane (exact, linear).
    import numpy as _np

    n_sl = _np.asarray(diag_face.normal, float)
    ln = _np.linalg.norm(n_sl)
    if ln < 1e-9:
        return (1, miss("degenerate slope normal"))
    n_sl = n_sl / ln                       # outward, unit
    z_slope = float(diag_face.plane_d)     # n_sl · x = z_slope on the plane
    # a face with outward sign s on axis a sits at coord = s * plane_d
    axis_faces_d = {}
    for f, signed in axis_faces:
        ax = signed.index(1) if 1 in signed else signed.index(-1)
        axis_faces_d.setdefault(ax, []).append((1.0 * signed[ax], float(f.plane_d)))

    # the bottom face must exist
    if len(axis_faces_d.get(2, ())) != 1 or axis_faces_d[2][0][0] != -1.0:
        return (1, miss(f"{len(axis_faces_d.get(2, ()))} bottom faces (need 1)"))
    return (0, None, _dominant_material, miss, direction, n_sl, z_slope, axis_faces_d)


def recognize_wedge(solid) -> Optional[WedgeRec]:
    """Recognize a wedge (ramp) — 4–5 axis-aligned faces + 1 diagonal slope.

    The MapDSL `wedge(min, max, dir)` helper produces 6 sides: 5 axis-aligned
    (bottom, back-tall-wall, front-short-wall, left, right) + 1 diagonal slope
    face. The slope rises from a low edge to a high edge; its outward normal
    has +Z component and a horizontal component indicating direction:
      +Y horizontal → direction "n"
      -Y horizontal → direction "s"
      +X horizontal → direction "e"
      -X horizontal → direction "w"

    Grouped faces, not raw sides: a decompiled VMF can drop the tangent wall
    where the slope meets the bottom (5 faces), or split coplanar sides
    (7+ raw sides for the same 6 faces).  Both are the same wedge shape; the
    validation guard re-compiles the candidate and compares half-spaces.

    Returns WedgeRec on success, None on miss.
    """
    _extract_result = _recognize_wedge_part1(solid)
    if _extract_result[0] == 1:
        return _extract_result[1]
    _dominant_material = _extract_result[2]
    miss = _extract_result[3]
    direction = _extract_result[4]
    n_sl = _extract_result[5]
    z_slope = _extract_result[6]
    axis_faces_d = _extract_result[7]
    z1 = -axis_faces_d[2][0][1]            # outward (0,0,-1): coord = -plane_d

    # the ramp's direction axis is the horizontal axis with the missing wall
    h_axis = 0 if abs(n_sl[0]) > abs(n_sl[1]) else 1
    if len(axis_faces_d.get(h_axis, ())) != 1:
        # both walls present: trapezoid profile (the slope cannot reach the
        # bottom edge) — not a wedge() shape, leave it to the clip path.
        return miss("trapezoid profile: both walls present")
    if len(axis_faces_d.get(1 - h_axis, ())) != 2:
        # caps must bound the profile fully
        return miss(f"{len(axis_faces_d.get(1 - h_axis, ())) } cap faces "
                    "across the profile (need 2)")

    sgn, d_val = axis_faces_d[h_axis][0]
    coord_present = d_val if sgn > 0 else -d_val
    if abs(n_sl[h_axis]) < 1e-9:
        return miss("slope normal parallel to its own axis")
    # missing wall = slope plane ∩ bottom plane
    coord_missing = (z_slope - n_sl[2] * z1) / n_sl[h_axis]
    # ramp top = slope plane ∩ the present wall
    z2 = (z_slope - n_sl[h_axis] * coord_present) / n_sl[2]

    mn = [0.0, 0.0, z1]
    mx = [0.0, 0.0, z2]
    lo, hi = sorted((coord_present, coord_missing))
    mn[h_axis], mx[h_axis] = lo, hi
    cap_first = axis_faces_d[1 - h_axis][0]
    cap_second = axis_faces_d[1 - h_axis][1]
    cap_hi = cap_first[1] if cap_first[0] > 0 else -cap_first[1]
    cap_lo = cap_second[1] if cap_second[0] > 0 else -cap_second[1]
    mn[1 - h_axis], mx[1 - h_axis] = sorted((cap_lo, cap_hi))

    if mx[2] - mn[2] < 1.0:
        return miss(f"ramp height {mx[2] - mn[2]:.2f} < 1.0")
    if mx[h_axis] - mn[h_axis] < 1.0:
        return miss(f"ramp run {mx[h_axis] - mn[h_axis]:.2f} < 1.0")

    mat = _dominant_material(solid.sides)
    return WedgeRec(
        min=tuple(float(c) for c in mn),
        max=tuple(float(c) for c in mx),
        direction=direction,
        material=mat,
    )


# ============================================================================
# Sheared wedge recognizer (uses edge-vector approach, same as sheared box)
# ============================================================================

def _recognize_wedge_sheared_part2(solid, math, np):
    diff = _EXTRACT_UNBOUND
    deps = _get_deps()
    _side_normal_robust = deps['_side_normal_robust']
    _dominant_material = deps['_dominant_material']
    _brush_bounds = deps['_brush_bounds']
    miss = enter('wedge_sheared')

    if len(solid.sides) != 6:
        return (1, miss(f"{len(solid.sides)} sides (needs 6)"))

    # Collect all face normals
    normals = []
    for side in solid.sides:
        n = _side_normal_robust(side)
        if n is None:
            return (1, miss("degenerate side normal"))
        nl = math.sqrt(n[0]**2 + n[1]**2 + n[2]**2)
        normals.append((n[0]/nl, n[1]/nl, n[2]/nl))

    # Find the diagonal (slope) face — it's the one whose normal has a
    # significant Z component AND a significant horizontal component.
    # In a sheared wedge, the slope face normal is still the one with
    # the largest |Z| component (among non-vertical faces).
    slope_idx = None
    max_z = 0
    for i, n in enumerate(normals):
        if abs(n[2]) > max_z and abs(n[2]) < 0.99:  # not a cap (vertical)
            max_z = abs(n[2])
            slope_idx = i
    if slope_idx is None:
        return (1, miss("no slope face: every normal is within 0.99 of vertical"))

    # Collect all unique vertices
    all_pts = []
    for side in solid.sides:
        for p in (side.p1, side.p2, side.p3):
            all_pts.append((float(p[0]), float(p[1]), float(p[2])))

    unique_pts = []
    seen = set()
    for p in all_pts:
        key = (round(p[0] * 2) / 2, round(p[1] * 2) / 2, round(p[2] * 2) / 2)
        if key not in seen:
            seen.add(key)
            unique_pts.append(key)

    if len(unique_pts) != 8:
        # a wedge must have exactly 8 unique vertices
        return (1, miss(f"{len(unique_pts)} unique vertices (needs 8)"))

    # Compute center and offsets
    pts_arr = np.array(unique_pts)
    center = pts_arr.mean(axis=0)
    offsets = pts_arr - center

    # Find candidate edges (same approach as _try_sheared_box)
    candidates = {0: [], 1: [], 2: []}
    for i in range(8):
        for j in range(i + 1, 8):
            diff = offsets[j] - offsets[i]
            length = np.linalg.norm(diff)
            if length < 1.0:
                continue
            abs_diff = [abs(diff[k]) for k in range(3)]
            max_comp = max(abs_diff)
            max_idx = abs_diff.index(max_comp)
            dominance = max_comp / length
            if dominance < 0.5:
                continue
            if max_comp < 2 * sorted(abs_diff)[1] and sorted(abs_diff)[0] > 1.0:
                continue
            non_dom_sum = sum(abs_diff) - max_comp
            candidates[max_idx].append((diff, non_dom_sum))
    return (0, None, _dominant_material, miss, normals, slope_idx, center, offsets, candidates, diff)


def _recognize_wedge_sheared_part3(
    _snap,
    sxy,
    sxz,
    syx,
    syz,
    szx,
    szy,
    np,
    a,
    b,
    c,
    offsets,
    best_error,
    best_result,
):
    S = _EXTRACT_UNBOUND
    v = _EXTRACT_UNBOUND
    sxy = _snap(sxy); sxz = _snap(sxz)
    syx = _snap(syx); syz = _snap(syz)
    szx = _snap(szx); szy = _snap(szy)

    if all(abs(v) < 0.01 for v in [sxy, sxz, syx, syz, szx, szy]):
        return (3, None, sxy, sxz, syx, syz, szx, szy, S, v, best_error, best_result)
    if any(abs(v) > 2.0 for v in [sxy, sxz, syx, syz, szx, szy]):
        return (3, None, sxy, sxz, syx, syz, szx, szy, S, v, best_error, best_result)

    # Verify by reconstruction
    S = np.array([[1, sxy, sxz], [syx, 1, syz], [szx, szy, 1]])
    half_edges = [a * S[:, 0], b * S[:, 1], c * S[:, 2]]
    expected_verts = []
    for sx in [-1, 1]:
        for sy in [-1, 1]:
            for sz in [-1, 1]:
                v = sx * half_edges[0] + sy * half_edges[1] + sz * half_edges[2]
                expected_verts.append(v)

    error = 0.0
    for av in offsets:
        min_dist = min(np.linalg.norm(av - ev) for ev in expected_verts)
        error += min_dist
    if error < best_error:
        best_error = error
        best_result = (sxy, sxz, syx, syz, szx, szy, a, b, c)
    return (0, None, sxy, sxz, syx, syz, szx, szy, S, v, best_error, best_result)


def _recognize_wedge_sheared_part4(
    best_result,
    best_error,
    miss,
    np,
    normals,
    slope_idx,
):
    if best_result is None or best_error > 5.0:
        return (1, miss(f"edge fit error {best_error:.2f} > 5.0"))

    sxy, sxz, syx, syz, szx, szy, a, b, c = best_result

    # Determine direction from the slope face normal.
    # Inverse-shear the slope normal to get the local-frame direction.
    S = np.array([[1, sxy, sxz], [syx, 1, syz], [szx, szy, 1]])
    S_inv = np.linalg.inv(S)
    slope_n = np.array(normals[slope_idx])
    # Make sure the normal points "up" (positive Z in local frame)
    if slope_n[2] < 0:
        slope_n = -slope_n
    local_n = S_inv.T @ slope_n  # transform normal to local frame
    # In local frame, the slope direction is the horizontal component
    h_x = local_n[0]
    h_y = local_n[1]
    if abs(h_y) > abs(h_x):
        direction = "n" if h_y > 0 else "s"
    else:
        direction = "e" if h_x > 0 else "w"
    return (0, None, sxy, sxz, syx, syz, szx, szy, a, b, c, direction)


def _recognize_wedge_sheared_part5(candidates, miss):
    filtered = {0: [], 1: [], 2: []}
    for axis in range(3):
        if not candidates[axis]:
            continue
        min_sum = min(ns for _, ns in candidates[axis])
        threshold = min_sum * 1.1 + 1.0
        for diff, ns in candidates[axis]:
            if ns <= threshold:
                filtered[axis].append(diff)

    if not filtered[0] or not filtered[1] or not filtered[2]:
        return (1, miss("no candidate edge on at least one axis"))

    # Try all combinations and verify
    best_result = None
    best_error = float('inf')
    return (0, None, filtered, best_result, best_error)


def recognize_wedge_sheared(solid) -> Optional[WedgeRec]:
    """Recognize a sheared wedge.

    A sheared wedge has 6 sides (same as a regular wedge), but the face
    normals are NOT axis-aligned (except possibly the diagonal slope face).
    The wedge has 8 vertices (like a box), so we can use the same edge-vector
    approach as _try_sheared_box to recover the shear parameters.

    Strategy:
    1. Check if recognize_wedge fails (non-axis-aligned normals)
    2. Collect 8 unique vertices
    3. Find the 3 edge vectors (dominant component approach)
    4. Extract shear parameters from edge ratios
    5. Determine direction from the diagonal face normal (inverse-sheared)
    """
    import numpy as np
    import math

    _extract_result2 = _recognize_wedge_sheared_part2(solid, math, np)
    if _extract_result2[0] == 1:
        return _extract_result2[1]
    _dominant_material = _extract_result2[2]
    miss = _extract_result2[3]
    normals = _extract_result2[4]
    slope_idx = _extract_result2[5]
    center = _extract_result2[6]
    offsets = _extract_result2[7]
    candidates = _extract_result2[8]

    # Filter to keep candidates with minimum non-dom sum
    _extract_result5 = _recognize_wedge_sheared_part5(candidates, miss)
    if _extract_result5[0] == 1:
        return _extract_result5[1]
    filtered = _extract_result5[2]
    best_result = _extract_result5[3]
    best_error = _extract_result5[4]

    for ex in filtered[0]:
        for ey in filtered[1]:
            for ez in filtered[2]:
                if ex[0] < 0: ex = -ex
                if ey[1] < 0: ey = -ey
                if ez[2] < 0: ez = -ez

                if abs(ex[0]) < 1.0 or abs(ey[1]) < 1.0 or abs(ez[2]) < 1.0:
                    continue
                a = ex[0] / 2.0
                b = ey[1] / 2.0
                c = ez[2] / 2.0
                syx = float(ex[1] / ex[0])
                szx = float(ex[2] / ex[0])
                sxy = float(ey[0] / ey[1])
                szy = float(ey[2] / ey[1])
                sxz = float(ez[0] / ez[2])
                syz = float(ez[1] / ez[2])

                def _snap(v, tol=0.001):
                    return 0.0 if abs(v) < tol else v
                _extract_result3 = _recognize_wedge_sheared_part3(_snap, sxy, sxz, syx, syz, szx, szy, np, a, b, c, offsets, best_error, best_result)
                sxy = _extract_result3[2]
                sxz = _extract_result3[3]
                syx = _extract_result3[4]
                syz = _extract_result3[5]
                szx = _extract_result3[6]
                szy = _extract_result3[7]
                best_error = _extract_result3[10]
                best_result = _extract_result3[11]
                if _extract_result3[0] == 3:
                    continue

    _extract_result4 = _recognize_wedge_sheared_part4(best_result, best_error, miss, np, normals, slope_idx)
    if _extract_result4[0] == 1:
        return _extract_result4[1]
    sxy = _extract_result4[2]
    sxz = _extract_result4[3]
    syx = _extract_result4[4]
    syz = _extract_result4[5]
    szx = _extract_result4[6]
    szy = _extract_result4[7]
    a = _extract_result4[8]
    b = _extract_result4[9]
    c = _extract_result4[10]
    direction = _extract_result4[11]

    # Compute unrotated (unsheared) min/max
    def _snap_v(v):
        return round(float(v) * 4.0) / 4.0
    mn = tuple(_snap_v(center[i] - d) for i, d in enumerate([a, b, c]))
    mx = tuple(_snap_v(center[i] + d) for i, d in enumerate([a, b, c]))

    mat = _dominant_material(solid.sides)
    shear_tuple = (
        round(sxy, 3), round(sxz, 3),
        round(syx, 3), round(syz, 3),
        round(szx, 3), round(szy, 3),
    )

    return WedgeRec(
        min=mn, max=mx, direction=direction, material=mat,
        shear=shear_tuple,
    )

def _recognize_wedge_rotated_part6(solid, _side_normal_robust):
    side = _EXTRACT_UNBOUND
    miss = enter('wedge_rot')

    n_sides = len(solid.sides)
    if n_sides < 6 or n_sides > 20:
        return (1, miss(f"{n_sides} sides not in 6..20"))

    # Collect all face normals
    normals = []
    for side in solid.sides:
        n = _side_normal_robust(side)
        if n is not None:
            normals.append(n)

    if len(normals) < 5:
        return (1, miss(f"{len(normals)} face normals < 5"))

    # Check if any normal is X/Y axis-aligned — if so, let the standard path handle it.
    # Z-axis-aligned faces (top/bottom) are expected after Z-rotation (they don't change).
    for n in normals:
        if abs(n[0]) > 0.99 or abs(n[1]) > 0.99:
            # X/Y axis-aligned face — not fully rotated in XY plane
            return (1, miss("X/Y axis-aligned face: not rotated in XY"))

    # A wedge has a slope face (normal with +Z component) and 5 "box-like" faces.
    # After rotation, ALL faces are non-axis-aligned.
    # The slope face has a normal with a significant Z component.
    # The box-like faces have normals that are pairwise opposite (3 pairs + slope).

    # Find the slope face: the one whose normal has the largest |Z| component
    slope_idx = None
    max_z = 0
    for i, n in enumerate(normals):
        if abs(n[2]) > max_z:
            max_z = abs(n[2])
            slope_idx = i

    if slope_idx is None or max_z < 0.1:
        # no face with significant Z component
        return (1, miss("no slope face with a Z component"))

    # The other faces should form 3 opposite pairs (like a box minus one face + slope)
    # Estimate the rotation from the face normals:
    # For a wedge rotated by angle=(rx,ry,rz), the 5 "box" faces have normals
    # that are rotations of ±X, ±Y, ±Z (minus one). The slope face is a
    # rotation of the original slope normal.

    # Strategy: find pairs of nearly-antiparallel normals (dot < -0.85)
    # These represent opposite faces of the wedge. We should find 2-3 pairs.
    # The slope face will NOT pair perfectly — it has a Z component that
    # doesn't match any other face. Use a tighter threshold for "antiparallel"
    # so the slope face (dot ~ -0.89) doesn't pair with the bottom face.
    paired = [False] * len(normals)
    pairs = []
    for i in range(len(normals)):
        if paired[i]:
            continue
        for j in range(i + 1, len(normals)):
            if paired[j]:
                continue
            # Only pair faces that are in the XY plane (z≈0). The slope face
            # has a Z component and should NOT pair with the bottom face.
            # This prevents small-angle rotations from incorrectly pairing
            # the slope with the bottom.
            if abs(normals[i][2]) < 0.1 and abs(normals[j][2]) < 0.1:
                dot = normals[i][0]*normals[j][0] + normals[i][1]*normals[j][1]
            else:
                dot = normals[i][0]*normals[j][0] + normals[i][1]*normals[j][1] + normals[i][2]*normals[j][2]
            if dot < -0.85 and abs(normals[i][2]) < 0.1 and abs(normals[j][2]) < 0.1:
                pairs.append((i, j))
                paired[i] = True
                paired[j] = True
                break
    return (0, None, miss, normals, side, pairs)


def _recognize_wedge_rotated_part7(pairs, miss, np, normals, math, solid, side):
    p1 = _EXTRACT_UNBOUND
    p2 = _EXTRACT_UNBOUND
    if len(pairs) < 2:
        # not enough opposite pairs for a wedge
        return (1, miss(f"{len(pairs)} antiparallel XY pairs (need 2)"))

    # Identify which pair is +X and which is +Y, and which member of each pair.
    # Try all 4 combinations (2 members × 2 assignments) and pick the one
    # with det(R)=+1 (proper rotation) and smallest |rz| (angle closest to 0).
    pair_a = list(pairs[0])
    pair_b = list(pairs[1])
    z_col = np.array([0, 0, 1])

    best_R = None
    best_score = float('inf')

    for swap in [False, True]:
        p1, p2 = (pair_a, pair_b) if not swap else (pair_b, pair_a)
        for i1 in p1:  # +X candidate
            for i2 in p2:  # +Y candidate
                n_x = np.array(normals[i1])
                n_y = np.array(normals[i2])
                R = np.column_stack([n_x, n_y, z_col])
                det = np.linalg.det(R)
                if abs(det - 1.0) > 0.1:
                    continue  # not a proper rotation
                ry = math.asin(max(-1, min(1, -R[2][0])))
                rx = math.atan2(R[2][1], R[2][2])
                rz = math.atan2(R[1][0], R[0][0])
                rz_deg = math.degrees(rz)
                # Score: prefer smaller |rz| (closer to 0° rotation)
                score = abs(rz_deg) if abs(rz_deg) < 90 else 180
                if score < best_score:
                    best_score = score
                    best_R = R

    if best_R is None:
        # no valid rotation found
        return (1, miss("no proper rotation from the face pairs"))
    R = best_R

    # Decompose into Euler angles (ZYX: R = Rz @ Ry @ Rx)
    ry = math.asin(max(-1, min(1, -R[2][0])))
    rx = math.atan2(R[2][1], R[2][2])
    rz = math.atan2(R[1][0], R[0][0])

    angle_tuple = (math.degrees(rx), math.degrees(ry), math.degrees(rz))

    # Now inverse-rotate all vertices and try the standard recognizer
    R_inv = R.T

    # Collect all vertices
    all_pts = []
    for side in solid.sides:
        if hasattr(side, 'p1'):
            for p in [side.p1, side.p2, side.p3]:
                all_pts.append(np.array([float(p[0]), float(p[1]), float(p[2])]))
        elif hasattr(side, 'plane') and side.plane:
            for p in [side.plane.p1, side.plane.p2, side.plane.p3]:
                all_pts.append(np.array([float(p.x), float(p.y), float(p.z)]))

    if not all_pts:
        return (1, miss("no vertices"))

    # Compute center
    center = np.mean(all_pts, axis=0)

    # Inverse-rotate around center
    inv_pts = []
    for p in all_pts:
        v = p - center
        rv = R_inv @ v
        inv_pts.append(center + rv)
    return (0, None, p1, p2, angle_tuple, side, inv_pts)


def recognize_wedge_rotated(solid) -> Optional[WedgeRec]:
    """Recognize a rotated wedge built via ConvexHull (angle= parameter).

    A rotated wedge has many triangulated faces (typically 6-10 from ConvexHull).
    We detect it by:
    1. Checking if the standard recognizer fails (not exactly 6 sides)
    2. Estimating the rotation from face normal cross products
    3. Inverse-rotating all vertices
    4. Running the standard recognizer on the un-rotated geometry
    5. Recovering the Euler angles from the estimated rotation

    Returns WedgeRec with angle set, or None.
    """
    import math
    import numpy as np

    deps = _get_deps()
    _side_normal_robust = deps['_side_normal_robust']
    _dominant_material = deps['_dominant_material']
    _extract_result6 = _recognize_wedge_rotated_part6(solid, _side_normal_robust)
    if _extract_result6[0] == 1:
        return _extract_result6[1]
    miss = _extract_result6[2]
    normals = _extract_result6[3]
    side = _extract_result6[4]
    pairs = _extract_result6[5]

    _extract_result7 = _recognize_wedge_rotated_part7(pairs, miss, np, normals, math, solid, side)
    if _extract_result7[0] == 1:
        return _extract_result7[1]
    p1 = _extract_result7[2]
    p2 = _extract_result7[3]
    angle_tuple = _extract_result7[4]
    side = _extract_result7[5]
    inv_pts = _extract_result7[6]

    # Build a fake solid with un-rotated sides for the standard recognizer
    from mapdsl.frontend.ast_nodes import Plane, Coord

    class _RotSide:
        """Lightweight side with p1/p2/p3 AND plane.p1/p2/p3 for all recognizers."""
        def __init__(self, p1, p2, p3, material="concrete/concretefloor023a"):
            self.p1 = p1
            self.p2 = p2
            self.p3 = p3
            self.material = material
            # Also provide .plane for _brush_bounds and other functions
            self.plane = Plane(
                Coord(float(p1[0]), float(p1[1]), float(p1[2])),
                Coord(float(p2[0]), float(p2[1]), float(p2[2])),
                Coord(float(p3[0]), float(p3[1]), float(p3[2])),
            )

    inv_sides = []
    pt_idx = 0
    for side in solid.sides:
        if hasattr(side, 'p1'):
            pass  # RichSide
        elif hasattr(side, 'plane') and side.plane:
            pass  # Side
        else:
            continue
        p1 = inv_pts[pt_idx]
        p2 = inv_pts[pt_idx + 1]
        p3 = inv_pts[pt_idx + 2]
        pt_idx += 3
        mat = side.material if hasattr(side, 'material') else "concrete/concretefloor023a"
        inv_sides.append(_RotSide(p1, p2, p3, mat))

    if len(inv_sides) < 6:
        return miss(f"{len(inv_sides)} un-rotated sides < 6")

    class _TempSolid:
        pass
    temp = _TempSolid()
    temp.sides = inv_sides

    result = recognize_wedge(temp)
    if result is not None:
        angle_tuple = tuple(0.0 if abs(a) < 0.01 else a for a in angle_tuple)
        if any(abs(a) > 0.5 for a in angle_tuple):
            return WedgeRec(
                min=result.min,
                max=result.max,
                direction=result.direction,
                material=result.material,
                angle=angle_tuple,
            )

    return miss("inverse-rotation did not yield a wedge")
