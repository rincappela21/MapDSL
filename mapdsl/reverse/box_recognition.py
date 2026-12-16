#!/usr/bin/env python3
"""Box recognition for MapDSL reverse converter.

Extracted from vmf_to_mapdsl.py for modularity. Contains:
- BoxRec: axis-aligned or rotated box recognition result
- BoxCutter: axis-aligned box-as-CSG-cutter result
- recognize_box: standalone axis-aligned box brush recognizer
- recognize_rotated_box: unified box recognizer (axis-aligned + single/multi-axis)
- _boxes_face_touch: face-touching AABB test (CSG-fragment adjacency)

Dependencies on vmf_to_mapdsl.py:
- _axis_of_normal: axis classification
- _side_normal_robust: outward normal computation
- _np_pt: numpy point conversion
- _dominant_material: material selection
- _group_sides_into_faces: logical-face grouping (triangulated sides → faces)

Dependencies on angled_wall_recognition.py:
- recognize_angled_wall: single-axis rotated-box recovery (delegated to by
  recognize_rotated_box when exactly one opposite face pair is axis-aligned)

These are imported lazily to avoid circular imports.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Optional
import math
import numpy as np

_EXTRACT_UNBOUND = object()




# ============================================================================
# Data structures
# ============================================================================

@dataclass
class BoxRec:
    """Result of successful box recognition."""
    min: tuple   # (min_x, min_y, min_z) — unrotated min
    max: tuple   # (max_x, max_y, max_z) — unrotated max
    # For rotated boxes (angle != (0,0,0)):
    #   min/max are the UNROTATED box bounds (before angle rotation)
    #   The actual AABB of the rotated box is different from min/max.
    #   The forward compiler rotates the box around its center (min+max)/2.
    # For axis-aligned boxes, angle is None (or (0,0,0)).
    angle: tuple = None   # (rx, ry, rz) in degrees, or None if axis-aligned
    shear: tuple = None   # (sxy, sxz, syx, syz, szx, szy) or None


@dataclass
class FrustumRec:
    """Result of successful frustum (tapered box) recognition."""
    min: tuple       # base-widest end rect, in world axes
    max: tuple
    top_scale: float  # scale of the max-end cap about the solid's centre
    axis: str         # "x" | "y" | "z" — the axis the taper runs along
    material: str = None


@dataclass
class BoxCutter:
    """Axis-aligned box cutter (Phase 7b)."""
    min: tuple
    max: tuple
    material: str = "tools/toolsnodraw"


# ============================================================================
# Lazy imports from vmf_to_mapdsl (to avoid circular imports)
# ============================================================================

_deps = None
_shear_rot_call_count = type('', (), {'count': 0})()  # mutable call counter

def _get_deps():
    """Lazily import dependency functions from vmf_to_mapdsl and angled_wall."""
    global _deps
    if _deps is None:
        import mapdsl.reverse.converter as v2m
        import mapdsl.reverse.angled_wall_recognition as awr
        _deps = {
            '_axis_of_normal': v2m._axis_of_normal,
            '_side_normal_robust': v2m._side_normal_robust,
            '_np_pt': v2m._np_pt,
            '_dominant_material': v2m._dominant_material,
            '_group_sides_into_faces': v2m._group_sides_into_faces,
            'recognize_angled_wall': awr.recognize_angled_wall,
        }
    return _deps


# ============================================================================
# Standalone axis-aligned box recognizer
# ============================================================================

def recognize_box(solid) -> Optional[BoxRec]:
    """Recognize an axis-aligned box.

    Accepts either:
      - A non-triangulated box with exactly 6 sides (Hammer-style), OR
      - A triangulated box with 12+ sides that merge into exactly 6
        logical faces (one per axis direction ±X/±Y/±Z). This handles
        the forward emitter's ConvexHull output, which triangulates
        every brush.
    """
    deps = _get_deps()
    _group_sides_into_faces = deps['_group_sides_into_faces']
    _axis_of_normal = deps['_axis_of_normal']
    _side_normal_robust = deps['_side_normal_robust']
    _np_pt = deps['_np_pt']

    n_sides = len(solid.sides)

    # Fast path: 6 sides = non-triangulated box.
    if n_sides == 6:
        sides_to_check = solid.sides
    else:
        # Slow path: try merging coplanar triangles into logical faces.
        # If we get exactly 6 axis-aligned logical faces, accept.
        if n_sides < 12 or n_sides > 24:
            return None  # not a triangulated box
        faces = _group_sides_into_faces(solid.sides)
        if len(faces) != 6:
            return None
        # Verify all 6 are axis-aligned and cover all 6 directions exactly once.
        axes = []
        for f in faces:
            ax = _axis_of_normal(f.normal)
            if ax is None:
                return None
            axes.append(ax)
        expected = {(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)}
        if set(axes) != expected:
            return None
        sides_to_check = None  # use faces instead

    if sides_to_check is not None:
        normals = []
        for side in sides_to_check:
            n = _side_normal_robust(side)
            if n is None:
                return None
            axis = _axis_of_normal(n)
            if axis is None:
                return None
            normals.append(axis)
        expected = {(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)}
        if set(normals) != expected:
            return None

    # Collect all plane points and extract min/max per axis.
    pts = []
    for side in solid.sides:
        pts.append(_np_pt(side.p1))
        pts.append(_np_pt(side.p2))
        pts.append(_np_pt(side.p3))
    pts = np.array(pts)
    mn = tuple(pts.min(axis=0))
    mx = tuple(pts.max(axis=0))
    # Each axis should have at most 2 distinct values (a clean box).
    # EXCEPTION: when called via the slow path (triangulated box), the
    # forward emitter may have introduced extra vertices on box faces
    # (e.g., from concave-prism splitting). These show up as 3+ distinct
    # values on an axis but don't change the AABB. Allow up to 4 distinct
    # values per axis as long as the AABB itself is well-defined (the
    # slow path's 6-axis-aligned-faces check already guarantees box-shape).
    max_distinct = 4 if sides_to_check is None else 2
    for i in range(3):
        distinct = {round(v, 3) for v in pts[:, i].tolist()}
        if len(distinct) > max_distinct:
            return None
    return BoxRec(min=mn, max=mx)


# ============================================================================
# Unified rotated box recognizer (axis-aligned + single + multi-axis)
# ============================================================================

def _recognize_rotated_box_part1(solid):
    f = _EXTRACT_UNBOUND
    n = _EXTRACT_UNBOUND
    i = _EXTRACT_UNBOUND
    j = _EXTRACT_UNBOUND
    deps = _get_deps()
    _group_sides_into_faces = deps['_group_sides_into_faces']
    _dominant_material = deps['_dominant_material']
    recognize_angled_wall = deps['recognize_angled_wall']

    faces = _group_sides_into_faces(solid.sides)
    if len(faces) != 6:
        return (1, None)

    # Compute normals for all faces
    normals = []
    for f in faces:
        n = f.normal
        # Normalize to unit length
        nl = math.sqrt(n[0]**2 + n[1]**2 + n[2]**2)
        if nl < 1e-9:
            return (1, None)
        normals.append((n[0]/nl, n[1]/nl, n[2]/nl))

    # Group into 3 opposite pairs: n_i ≈ -n_j
    paired = [False] * 6
    pairs = []
    for i in range(6):
        if paired[i]:
            continue
        for j in range(i + 1, 6):
            if paired[j]:
                continue
            # Check if normals are antiparallel (n_i ≈ -n_j)
            dot = normals[i][0]*normals[j][0] + normals[i][1]*normals[j][1] + normals[i][2]*normals[j][2]
            if dot < -0.99:  # antiparallel
                paired[i] = True
                paired[j] = True
                pairs.append((i, j))
                break
    if len(pairs) != 3:
        return (1, None)  # not 3 opposite pairs → not a box

    # Pick one normal from each pair → 3 mutually perpendicular unit vectors
    # These form the columns of the rotation matrix R
    n0 = normals[pairs[0][0]]
    n1 = normals[pairs[1][0]]
    n2 = normals[pairs[2][0]]

    # Check mutual perpendicularity (box property)
    dot01 = n0[0]*n1[0] + n0[1]*n1[1] + n0[2]*n1[2]
    dot02 = n0[0]*n2[0] + n0[1]*n2[1] + n0[2]*n2[2]
    dot12 = n1[0]*n2[0] + n1[1]*n2[1] + n1[2]*n2[2]
    if abs(dot01) > 0.02 or abs(dot02) > 0.02 or abs(dot12) > 0.02:
        # Not mutually perpendicular — a sheared box, possibly rotated too.
        # One exact factorisation covers both cases (no per-map call cap is
        # needed any more: this used to cost ~5 s per candidate solid).
        _shear_rot_call_count.count += 1
        return (1, _try_parallelepiped(faces, normals, solid))

    # Check if axis-aligned (all normals are ±X/±Y/±Z)
    is_axis_aligned = True
    for n in [n0, n1, n2]:
        if not any(abs(abs(c) - 1.0) < 0.02 for c in n):
            is_axis_aligned = False
            break
    if is_axis_aligned:
        rec = recognize_box(solid)
        if rec is not None:
            return (1, rec)
        # The 0.02 tolerance above accepts planes that are merely NEAR axis
        # aligned: a box rotated by ~1 degree, or one sheared by ~0.01 along
        # an axis, passes the loop and then dies in recognize_box, which is
        # exact.  Without this fallback those solids fell through to raw
        # (real-map case: 15 dust2 "proper boxes" one-degree off, plus the
        # shallow-shear walls).  The exact factorisation reproduces them.
        return (1, _try_parallelepiped(faces, normals, solid))
    return (0, None, _dominant_material, recognize_angled_wall, faces, normals, f, n, pairs, i, j)


def _recognize_rotated_box_part2(best_result, faces, normals, solid):
    local_mins = _EXTRACT_UNBOUND
    local_maxs = _EXTRACT_UNBOUND
    if best_result is None:
        return (1, _recognize_rotated_box_fallback(faces, normals, solid))

    _, rx_deg, ry_deg, rz_deg, R = best_result[0], best_result[1], best_result[2], best_result[3], best_result[4]

    # CRITICAL: verify the reconstructed rotation produces the SAME face
    # normals as the original. The R matrix's columns are the +X/+Y/+Z face
    # normals; the -X/-Y/-Z are their negatives. All 6 must appear in the
    # original face normal set.
    all_face_normals_set = set()
    for n in normals:
        all_face_normals_set.add(tuple(round(c, 2) for c in n))

    for i in range(3):
        pos_n = tuple(round(float(R[j, i]), 2) for j in range(3))
        neg_n = tuple(round(-float(R[j, i]), 2) for j in range(3))
        if pos_n not in all_face_normals_set and neg_n not in all_face_normals_set:
            # neither +n nor -n found: the Euler guess is the wrong rotation,
            # so hand over to the exact fit instead of giving up.
            return (1, _recognize_rotated_box_fallback(faces, normals, solid))

    # Recover unrotated min/max by inverse-rotating the face plane equations.
    # Each face has normal n (world space) and passes through points p.
    # In the box's local frame, the face normal is ±X/±Y/±Z and the plane
    # equation is coord = ±dim/2 (where dim is the box's half-dimension).
    #
    # To recover the unrotated box:
    #   1. For each face, compute the plane equation n·p = d in world space
    #   2. Transform to local frame: n_local = R^T @ n_world, d stays same
    #   3. In local frame, the face is at ±dim_i/2 on axis i
    #   4. The unrotated min/max = center ∓ dim/2

    # Recover unrotated min/max from the R-inverse-rotated vertex AABB.
    # Transform all vertices to local frame (R^T @ (p - center)), then
    # the local AABB gives the unrotated box dimensions.
    #
    # We use the vertex AABB approach for ALL dimensions (not just as a
    # fallback) because the face-plane distance approach produces 0 for
    # coplanar faces (a common artifact of convex hull triangulation).
    #
    # The center is RECOMPUTED from the local AABB (not the face-point
    # average), because the face-point average is biased by triangulation
    # producing more points on some faces.
    all_pts = []
    for f in faces:
        all_pts.extend(f.points)

    # The centre comes from the mid-planes of the three slabs, not from the
    # point distribution: the fixtures are grid-snapped, so the mean of the
    # face points (and the centre of the AABB) can sit several units off the
    # true centre, which moves every face of the emitted box.  See
    # `_pair_plane_center`.
    solved_center = _pair_plane_center(faces)
    if solved_center is None:
        solved_center = np.array([
            sum(p[0] for p in all_pts) / len(all_pts),
            sum(p[1] for p in all_pts) / len(all_pts),
            sum(p[2] for p in all_pts) / len(all_pts),
        ])

    # Transform vertices to local frame and compute AABB.  One correction pass
    # from the local AABB: the plane solve is exact for the box's slabs, and
    # this removes the last of the triangulation bias from the half-extents.
    R_inv = R.T
    for _pass in range(2):
        local_verts = np.array([R_inv @ (np.asarray(p, dtype=float) - solved_center)
                                for p in all_pts])
        local_mins = local_verts.min(axis=0)
        local_maxs = local_verts.max(axis=0)
        solved_center = solved_center + R @ ((local_mins + local_maxs) / 2.0)
    local_verts = np.array([R_inv @ (np.asarray(p, dtype=float) - solved_center)
                            for p in all_pts])
    return (0, None, rx_deg, ry_deg, rz_deg, solved_center, local_verts, local_mins, local_maxs)


def _recognize_rotated_box_part3(itertools, pair_normals, pair_neg_normals):
    rx_deg = _EXTRACT_UNBOUND
    ry_deg = _EXTRACT_UNBOUND
    rz_deg = _EXTRACT_UNBOUND
    v = _EXTRACT_UNBOUND
    best_result = None
    best_error = float('inf')

    for perm in itertools.permutations(range(3)):
        for signs in itertools.product([1, -1], repeat=3):
            cols = []
            for pi, (s, pair_idx) in enumerate(zip(signs, perm)):
                n = pair_normals[pair_idx] if s > 0 else pair_neg_normals[pair_idx]
                cols.append(n)

            R = np.array(cols).T
            det = float(np.linalg.det(R))
            if abs(det - 1.0) > 0.1:
                continue

            # Decompose R into Euler angles (ZYX convention: R = Rz @ Ry @ Rx)
            sy = -R[2, 0]
            sy = max(-1.0, min(1.0, sy))
            ry = math.asin(sy)
            cy = math.cos(ry)
            if abs(cy) < 0.01:
                rz_val = 0.0
                rx_val = math.atan2(-R[1, 2], R[1, 1])
            else:
                rx_val = math.atan2(R[2, 1] / cy, R[2, 2] / cy)
                rz_val = math.atan2(R[1, 0] / cy, R[0, 0] / cy)

            rx_deg = math.degrees(rx_val)
            ry_deg = math.degrees(ry)
            rz_deg = math.degrees(rz_val)

            # Snap to 0 if very small
            if abs(rx_deg) < 0.1: rx_deg = 0.0
            if abs(ry_deg) < 0.1: ry_deg = 0.0
            if abs(rz_deg) < 0.1: rz_deg = 0.0

            # Canonicalize to (-180, 180]
            for var_name in ['rx_deg', 'ry_deg', 'rz_deg']:
                v = locals()[var_name]
                while v > 180: v -= 360
                while v <= -180: v += 360
                locals()[var_name] = v
            rx_deg = locals()['rx_deg']
            ry_deg = locals()['ry_deg']
            rz_deg = locals()['rz_deg']

            # Verify: reconstruct R from Euler angles and compare
            rx_r = math.radians(rx_deg)
            ry_r = math.radians(ry_deg)
            rz_r = math.radians(rz_deg)
            cx_r, sx_r = math.cos(rx_r), math.sin(rx_r)
            cy_r, sy_r = math.cos(ry_r), math.sin(ry_r)
            cz_r, sz_r = math.cos(rz_r), math.sin(rz_r)
            R_check = np.array([
                [cz_r*cy_r, cz_r*sy_r*sx_r - sz_r*cx_r, cz_r*sy_r*cx_r + sz_r*sx_r],
                [sz_r*cy_r, sz_r*sy_r*sx_r + cz_r*cx_r, sz_r*sy_r*cx_r - cz_r*sx_r],
                [-sy_r,      cy_r*sx_r,                   cy_r*cx_r],
            ])
            error = float(np.max(np.abs(R - R_check)))
            if error > 0.15:
                continue  # Euler decomposition doesn't match R at all
            # Among valid solutions, prefer the one with the simplest angles
            # (most zeros, smallest sum of |angle|). This picks the canonical
            # form when multiple Euler representations produce the same rotation.
            angle_complexity = abs(rx_deg) + abs(ry_deg) + abs(rz_deg)
            # Count zeros (each zero angle simplifies the representation)
            n_zeros = (rx_deg == 0.0) + (ry_deg == 0.0) + (rz_deg == 0.0)
            # Prefer more zeros, then smaller total angle
            score = (n_zeros, -angle_complexity)
            if best_result is None or score > best_result[0]:
                best_result = (score, rx_deg, ry_deg, rz_deg, R, perm, signs)
    return best_result, rx_deg, ry_deg, rz_deg, v


def _recognize_rotated_box_part4(_snap_angle, aw, faces, rot_axis_idx):
    snapped_angle = _snap_angle(aw.angle)
    if aw.axis == "x":
        angle_tuple = (snapped_angle, 0.0, 0.0)
    elif aw.axis == "y":
        angle_tuple = (0.0, snapped_angle, 0.0)
    else:  # "z"
        angle_tuple = (0.0, 0.0, snapped_angle)
    # Do NOT take the extents from `aw`: `angled_wall` reports the
    # bounding box of the ROTATED solid, and `box(min, max, angle)`
    # wants the unrotated box (the emitter rotates it back about the
    # centre).  Feeding rotated extents in double-rotates the box, so
    # the guard rejects an otherwise-correct recognition and the solid
    # falls back to `raw`.  Inverse-rotate the vertices instead.
    mn, mx = _unrotated_bounds(faces, _axis_rotation(snapped_angle,
                                                     rot_axis_idx))
    if angle_tuple == (0.0, 0.0, 0.0):
        return (1, BoxRec(min=mn, max=mx))
    return (1, BoxRec(min=mn, max=mx, angle=angle_tuple))
    return (0, None, mn, mx)


def _recognize_rotated_box_part5(pairs, normals):
    axis_aligned_pair_count = 0
    rot_axis_idx = None
    non_axis_pair_indices = []
    for pi, (i, j) in enumerate(pairs):
        ni = normals[i]
        nj = normals[j]
        ni_axis = any(abs(abs(c) - 1.0) < 0.02 for c in ni)
        nj_axis = any(abs(abs(c) - 1.0) < 0.02 for c in nj)
        if ni_axis or nj_axis:
            axis_aligned_pair_count += 1
            # Find which axis this pair is on
            for ax in range(3):
                if abs(abs(ni[ax]) - 1.0) < 0.02 or abs(abs(nj[ax]) - 1.0) < 0.02:
                    rot_axis_idx = ax
                    break
        else:
            non_axis_pair_indices.append(pi)
    return axis_aligned_pair_count, rot_axis_idx


def _recognize_rotated_box_part6(
    center,
    _snap,
    dims_by_axis,
    rx_deg,
    ry_deg,
    rz_deg,
    _dominant_material,
    solid,
):
    mn = tuple(_snap(center[i] - dims_by_axis[i]) for i in range(3))
    mx = tuple(_snap(center[i] + dims_by_axis[i]) for i in range(3))
    rx_deg = _snap(rx_deg)
    ry_deg = _snap(ry_deg)
    rz_deg = _snap(rz_deg)

    # If all angles are 0, this is actually axis-aligned
    if rx_deg == 0.0 and ry_deg == 0.0 and rz_deg == 0.0:
        return (1, BoxRec(min=mn, max=mx))

    return (1, BoxRec(min=mn, max=mx, angle=(rx_deg, ry_deg, rz_deg)))
    return (0, None)


def recognize_rotated_box(solid) -> Optional[BoxRec]:
    """Recognize a box that may be axis-aligned OR rotated (multi-axis).

    This is the unified recognizer for box() with optional angle.
    It handles:
      - Axis-aligned boxes (angle=(0,0,0)) — delegates to recognize_box
      - Single-axis rotated boxes (angled_wall output) — recovers angle+axis
      - Multi-axis rotated boxes (full Euler rotation) — recovers (rx,ry,rz)

    Algorithm:
      1. Group the solid's faces into 3 opposite pairs (n, -n)
      2. Check all 3 normals are mutually perpendicular (box property)
      3. The 3 normals form the columns of the rotation matrix R
      4. Decompose R into Euler angles (rx, ry, rz) using ZYX convention
      5. Inverse-rotate the corners to get the unrotated min/max

    Returns BoxRec with angle on success, None on miss.
    """
    _extract_result = _recognize_rotated_box_part1(solid)
    if _extract_result[0] == 1:
        return _extract_result[1]
    _dominant_material = _extract_result[2]
    recognize_angled_wall = _extract_result[3]
    faces = _extract_result[4]
    normals = _extract_result[5]
    pairs = _extract_result[8]

    # Check for single-axis rotation (exactly 1 axis-aligned pair).
    # Use simplified recovery: the axis-aligned pair gives the rotation axis,
    # and the angle can be computed directly from the non-axis normals.
    # This avoids the Euler angle ambiguity that the brute-force search produces.
    axis_aligned_pair_count, rot_axis_idx = _recognize_rotated_box_part5(pairs, normals)

    if axis_aligned_pair_count == 1 and rot_axis_idx is not None:
        # Single-axis rotation — delegate to recognize_angled_wall which has
        # proven, unambiguous angle recovery (uses cap-axis detection + atan2).
        # We convert its AngledWallRec result to BoxRec with angle tuple so
        # the emitter outputs unified box() syntax.
        aw = recognize_angled_wall(solid)
        if aw is not None:
            # Snap the recovered angle to 0.25° to avoid float noise.
            def _snap_angle(v):
                return round(float(v) * 4.0) / 4.0
            _extract_result4 = _recognize_rotated_box_part4(_snap_angle, aw, faces, rot_axis_idx)
            if _extract_result4[0] == 1:
                return _extract_result4[1]
        # If angled_wall failed, fall through to multi-axis recovery

    # Build rotation matrix R from face normals.
    # The 3 face normals (one from each opposite pair) are the columns of R.
    # We don't know which pair corresponds to X, Y, or Z, and which sign
    # (+n or -n) to use for each. Try all 6 permutations × 4 sign combos
    # (each column can be +n or -n, but the relative signs must give det=+1).
    # Pick the one whose Euler decomposition best reconstructs R.
    import itertools

    pair_normals = [normals[p[0]] for p in pairs]
    pair_neg_normals = [normals[p[1]] for p in pairs]

    _extract_result3 = _recognize_rotated_box_part3(itertools, pair_normals, pair_neg_normals)
    best_result = _extract_result3[0]
    rx_deg = _extract_result3[1]
    ry_deg = _extract_result3[2]
    rz_deg = _extract_result3[3]

    _extract_result2 = _recognize_rotated_box_part2(best_result, faces, normals, solid)
    if _extract_result2[0] == 1:
        return _extract_result2[1]
    rx_deg = _extract_result2[2]
    ry_deg = _extract_result2[3]
    rz_deg = _extract_result2[4]
    solved_center = _extract_result2[5]
    local_verts = _extract_result2[6]
    local_mins = _extract_result2[7]
    local_maxs = _extract_result2[8]
    local_mins = local_verts.min(axis=0)
    local_maxs = local_verts.max(axis=0)
    center = (float(solved_center[0]), float(solved_center[1]), float(solved_center[2]))

    # Dimensions = (local_maxs - local_mins) / 2 per axis
    dims_by_axis = [(local_maxs[i] - local_mins[i]) / 2 for i in range(3)]

    # Unrotated min/max (centered on the corrected center)
    # Snap to 0.25 HU to avoid float noise from convex hull
    def _snap(v):
        return round(float(v) * 4.0) / 4.0
    _extract_result5 = _recognize_rotated_box_part6(center, _snap, dims_by_axis, rx_deg, ry_deg, rz_deg, _dominant_material, solid)
    if _extract_result5[0] == 1:
        return _extract_result5[1]


def _axis_rotation(angle_deg: float, axis: int):
    """Rotation matrix for a single-axis rotation about X/Y/Z (ZYX convention)."""
    t = math.radians(angle_deg)
    c, s = math.cos(t), math.sin(t)
    if axis == 0:
        return np.array([[1, 0, 0], [0, c, -s], [0, s, c]], dtype=float)
    if axis == 1:
        return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]], dtype=float)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]], dtype=float)


def _pair_plane_center(faces):
    """Centre of a box-shaped solid, from the mid-planes of its three slabs.

    For a slab bounded by the planes n·x = dA and n·x = dB (same n for both),
    the centre satisfies n·C = (dA + dB) / 2.  Three non-coplanar normals give
    C exactly.

    This matters because the vertex-distribution estimators (`mean of points`,
    `centre of the AABB`) are only exact for a perfectly symmetric brush: the
    fixtures are grid-snapped, which moves the AABB by up to a unit per axis
    in different directions (`rotbox_x_30`'s AABB is 1 HU off in y and 3.5 HU
    off in z), and a centre that far out shifts every face of the emitted box.
    Plane distances are unaffected by which vertices survive triangulation.
    """

    entries = []
    for f in faces:
        n = np.asarray(f.normal, dtype=float)
        ln = float(np.linalg.norm(n))
        if ln < 1e-9:
            return None
        entries.append((n / ln, np.asarray(f.points, dtype=float)))
    if len(entries) != 6:
        return None

    rows, offsets = [], []
    used = [False] * 6
    for i in range(6):
        if used[i]:
            continue
        ni, pi = entries[i]
        for j in range(i + 1, 6):
            if used[j]:
                continue
            nj, pj = entries[j]
            if float(ni @ nj) > -0.99:
                continue
            d_a = float(np.max(pi @ ni))
            d_b = float(np.max(pj @ ni))
            rows.append(ni)
            offsets.append((d_a + d_b) / 2.0)
            used[i] = used[j] = True
            break
    if len(rows) != 3:
        return None
    N = np.array(rows)
    if abs(float(np.linalg.det(N))) < 1e-6:
        return None
    return np.linalg.solve(N, np.array(offsets))


def _unrotated_bounds(faces, R):
    """Unrotated (min, max) of a box whose local frame is the columns of `R`.

    `box(min, max, angle)` is rotated about ((min + max) / 2), so min/max must
    describe the box BEFORE rotation, expressed in world axes.  Transform the
    vertices into the box's local frame (R^T), take their local AABB, and lay
    the half-extents back out around the true centre.

    The centre is found by fixed-point iteration rather than from the mean of
    the face points: triangulation puts different numbers of points on
    different faces, which biases the mean, and a centre off by one unit moves
    every face of the emitted box by the same unit.
    """

    pts = [np.asarray(p, dtype=float) for f in faces for p in f.points]
    if not pts:
        return None
    stacked = np.array(pts)
    center = _pair_plane_center(faces)
    if center is None:
        lo, hi = stacked.min(axis=0), stacked.max(axis=0)
        center = (lo + hi) / 2.0
    R_inv = R.T
    local = None
    for _ in range(8):
        local = np.array([R_inv @ (p - center) for p in pts])
        lmin, lmax = local.min(axis=0), local.max(axis=0)
        new_center = center + R @ ((lmin + lmax) / 2.0)
        moved = float(np.max(np.abs(new_center - center)))
        center = new_center
        if moved < 1e-9:
            break
    local = np.array([R_inv @ (p - center) for p in pts])
    lmin, lmax = local.min(axis=0), local.max(axis=0)
    half = (lmax - lmin) / 2.0

    def _snap(v):
        return round(float(v) * 4.0) / 4.0

    dims = [_snap(h) for h in half]
    mn = tuple(_snap(center[i] - dims[i]) for i in range(3))
    mx = tuple(_snap(center[i] + dims[i]) for i in range(3))
    return mn, mx


def _recognize_rotated_box_fallback(faces, normals, solid) -> Optional[BoxRec]:
    """Last-resort exact fit for a rotated box, used by `recognize_rotated_box`.

    Kept as a fallback rather than tried first: for the single-axis rotations
    the heuristic above handles, its snapped axis+angle is what the original
    fixture was built from, and the exact fit can be *further* from the grid-
    snapped original than the guard's tolerance.  Trying the exact fit first
    therefore cost coverage on those cases.  It only takes over where the
    heuristics give up.
    """
    return _try_parallelepiped(faces, normals, solid)


# ============================================================================
# Sheared / sheared+rotated box recognizer
# ============================================================================
#
# Recovering a sheared (and possibly rotated) box used to be a search: 13^3
# candidate angle triples x 6 permutations x 8 sign patterns, about 105,000
# numpy iterations per solid.  It was also structurally unable to succeed —
# the candidate angles were multiples of 15 degrees, so `angle=(30 0 0)` was
# reachable but `angle=(-24.39 -42.11 -16.61)` never was, and the solid was
# discarded.  It is not a search problem: see `_try_parallelepiped`.


def _parallelepiped_edges(offsets):
    """Recover the 3 edge vectors of an 8-vertex parallelepiped.

    `offsets` are the 8 vertices relative to the centre, i.e. {+/-h0u0 +/-h1u1
    +/-h2u2} for three edge directions u_i (NOT necessarily perpendicular —
    shear is what this recognizer exists for).  Taking the vertex v0 = P[0],
    the seven other vertices are v0 + (subset sums of the three edge vectors),
    and v0's three NEIGHBOURS are v0 + 2h_i u_i, which are three of those
    seven.  So the edges are among C(7,3) = 35 triples, and the right triple is
    the one whose 8 SUBSET sums (each edge included or not, never subtracted)
    reproduce the vertex set exactly — which is checked.

    Two earlier versions of this were wrong, and both silently discarded
    shapes rather than returning a bad answer:
      * "the vertex furthest from the centre and its three nearest neighbours"
        fails whenever a box has two equal (or nearly equal) dimensions,
        because several vertices then share the maximum radius and the
        neighbours of the chosen one are not edges — every 45-degree rotated
        box was lost.
      * "the three shortest distinct difference directions" fails under
        shear, where a face diagonal can be shorter than the longest edge —
        every sheared box was lost.
    Brute-forcing the 35 triples and verifying the result has neither problem.

    Returns (edges, vertices) or (None, None).
    """
    import itertools

    P = np.asarray(offsets, dtype=float)
    if len(P) != 8:
        return None, None
    v0 = P[0]
    diffs = [P[i] - v0 for i in range(1, 8)]

    for combo in itertools.combinations(range(7), 3):
        edges = [diffs[i] for i in combo]
        if any(float(np.linalg.norm(e)) < 1e-6 for e in edges):
            continue
        ok = True
        # Subset sums, not sign flips: v0 is a corner, so the other corners are
        # v0 plus 0 or 1 of each edge.  (Using +/-1 here was a bug: it produces
        # coefficient -3 on each axis, which is not a vertex, so this returned
        # None for every shape.)
        for s0 in (0.0, 1.0):
            for s1 in (0.0, 1.0):
                for s2 in (0.0, 1.0):
                    pt = v0 + s0 * edges[0] + s1 * edges[1] + s2 * edges[2]
                    if min(float(np.linalg.norm(pt - v)) for v in P) > 1e-2:
                        ok = False
                        break
                if not ok:
                    break
            if not ok:
                break
        if ok:
            return edges, P
    return None, None


def _solid_corners(faces, tol: float = 0.05):
    """The 8 vertices of a parallelepiped-shaped solid, from its plane set.

    `_try_parallelepiped` used to read the corner set off the faces' own
    plane points, which only works for the forward emitter's triangulated
    output (where every hull vertex appears as a side point).  A decompiled
    VMF stores three arbitrary points per face, so a clean 6-face brush
    yields 18 scattered points and the `len(uniq) != 8` test rejected every
    real-map sheared box.  Intersecting the planes recovers the true
    vertices regardless of which points the file carried.

    Returns an (8, 3) array or None when the solid is not 8-cornered.
    """
    from scipy.spatial import HalfspaceIntersection
    from scipy.optimize import linprog

    normals, offsets = [], []
    for f in faces:
        n = np.asarray(f.normal, dtype=float)
        ln = float(np.linalg.norm(n))
        if ln < 1e-9:
            return None
        n = n / ln
        pts = getattr(f, 'points', None) or []
        if not pts:
            return None
        d = max(float(n @ np.asarray(p, dtype=float)) for p in pts)
        normals.append(n)
        offsets.append(d)
    if len(normals) != 6:
        return None
    A = np.asarray(normals)
    b = np.asarray(offsets)
    res = linprog(np.zeros(3), A_ub=A, b_ub=b - 1e-6,
                  bounds=[(None, None)] * 3)
    if not res.success:
        return None
    rows = np.hstack([A, -b[:, None]])
    try:
        hs = HalfspaceIntersection(rows, res.x)
    except Exception:
        return None
    uniq = []
    for v in hs.intersections:
        if all(float(np.linalg.norm(v - u)) > tol for u in uniq):
            uniq.append(v)
    if len(uniq) != 8:
        return None
    return np.array(uniq)


def _plane_parallelepiped(faces):
    """Exact (centre, edge matrix) of a parallelepiped, from its six planes.

    `_try_parallelepiped` used to take the eight corners from
    `_solid_corners` (a half-space intersection), average them for the centre
    and brute-force the three edge vectors.  That fit is only as good as the
    sharpest corner of the intersection, and on decompiled brushes the six
    planes are not exactly consistent: on byre solid 780 the recovered shear
    was off by ~0.0005, which moves a 200 HU-long face by 0.1 HU — ten offset
    buckets in the recognition guard, which then rejected an otherwise exact
    box (so the solid fell back to `raw`).

    The planes themselves are exact, so solve for the shape from them.  For
    face i of the emitted box (local coordinate u_i = +1/2, E = the matrix
    whose columns are the three full edge vectors)::

        x = centre + E @ u          E^{-1} (x - centre) = u

    the +u_i face has world normal parallel to row i of E^{-1}.  Pair the six
    planes into three antiparallel pairs, take one unit normal n_i from each
    pair, and put t_i = d_hi - d_lo for the pair's separation along n_i.  Then
    the *unique* E whose faces are exactly those planes is

        N = rows n_i,  mid_i = (d_hi + d_lo) / 2,  centre = N^{-1} mid
        E = N^{-1} diag(t)

    because E^{-1} = diag(1/t) N gives row i = n_i / t_i, whose face plane is
    n_i . x = n_i . centre + t_i / 2 = d_hi.  No search, no averaging, and the
    result reproduces the source faces exactly (residual check below rejects
    shapes that are not parallelepipeds, e.g. frustums).

    Returns (centre, E) or (None, None).
    """

    if len(faces) != 6:
        return None, None
    entries = []
    for f in faces:
        n = np.asarray(f.normal, dtype=float)
        ln = float(np.linalg.norm(n))
        if ln < 1e-9:
            return None, None
        pts = getattr(f, 'points', None) or []
        if not pts:
            return None, None
        entries.append((n / ln, np.asarray(pts, dtype=float)))

    rows, mids, thick, offsets = [], [], [], []
    used = [False] * 6
    for i in range(6):
        if used[i]:
            continue
        ni, pi = entries[i]
        for j in range(i + 1, 6):
            if used[j]:
                continue
            nj, pj = entries[j]
            if float(ni @ nj) > -0.999:
                continue
            d_hi = float(np.max(pi @ ni))
            d_lo = float(np.min(pj @ ni))
            if d_hi - d_lo <= 1e-4:
                return None, None          # degenerate slab
            rows.append(ni)
            mids.append(0.5 * (d_hi + d_lo))
            thick.append(d_hi - d_lo)
            offsets.append((d_hi, d_lo))
            used[i] = used[j] = True
            break
    if len(rows) != 3 or not all(used):
        return None, None

    N = np.asarray(rows)
    if abs(float(np.linalg.det(N))) < 1e-6:
        return None, None
    Ninv = np.linalg.inv(N)
    centre = Ninv @ np.asarray(mids)
    E = Ninv @ np.diag(np.asarray(thick))

    # Residual: the eight corners this E implies must lie on all six source
    # planes.  A frustum (or any 8-vertex non-parallelepiped) fails here.  The
    # tolerance is generous compared with the 1e-3 plane fit error but far below
    # the several-HU error a wrong shape would produce on a real brush.
    corners = np.array([
        centre + E @ np.array([sx, sy, sz], dtype=float) / 2.0
        for sx in (-1.0, 1.0) for sy in (-1.0, 1.0) for sz in (-1.0, 1.0)
    ])
    for n, (d_hi, d_lo) in zip(rows, offsets):
        proj = corners @ n
        if (float(np.min(np.abs(proj - d_hi))) > 0.25 or
                float(np.min(np.abs(proj - d_lo))) > 0.25):
            return None, None
    return centre, E


def _plane_point_aabb(sides):
    """AABB of the brush's plane points, the way the round-trip harness reads it.

    Deliberately the *plane points* and not the true solid corners: the harness
    (`vmf_roundtrip_check.collect_solids`) measures the same thing, and this
    helper exists only to predict that measurement.
    """
    def _xyz(p):
        # Side points are Coord objects on the MapDSL side and ndarray rows on
        # the converter's side; accept both.
        if hasattr(p, 'x'):
            return float(p.x), float(p.y), float(p.z)
        return float(p[0]), float(p[1]), float(p[2])

    xs, ys, zs = [], [], []
    for side in sides or ():
        for p in (getattr(side, 'p1', None), getattr(side, 'p2', None),
                  getattr(side, 'p3', None)):
            if p is None:
                continue
            x, y, z = _xyz(p)
            xs.append(x); ys.append(y); zs.append(z)
    if not xs:
        return None
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


def _aabb_quantises_like(a, b, eps: float = 1.0) -> bool:
    """True if both AABBs round to the same 1 HU grid (the harness's rule)."""
    if a is None or b is None:
        return False
    return all(round(x / eps) * eps == round(y / eps) * eps
               for x, y in zip(a, b))


def _near_half_boundary(aabb, tol: float = 0.01) -> bool:
    """True if any coordinate sits within `tol` of a .5 rounding boundary."""
    return any(abs(abs(v - round(v)) - 0.5) <= tol for v in aabb or ())


def _try_parallelepiped_part7(S, M, R, d, center):
    if S is None:
        # --- fallback 1: rotation + upper-triangular shear (QR) ------------
        qr_ok = True
        Q, T = np.linalg.qr(M)
        # Positive diagonal: flip row i of T and column i of Q together.
        diag = np.diag(T).copy()
        if bool(np.any(np.abs(diag) <= 1e-9)):
            qr_ok = False
        if qr_ok:
            d_qr = np.abs(diag)
            flip = np.where(diag < 0, -1.0, 1.0)
            Q = Q * flip[np.newaxis, :]
            T = T * flip[:, np.newaxis]
            S_qr = T / d_qr[np.newaxis, :]   # unit diagonal by construction
            R_qr = Q                        # det(M) > 0, det(T) > 0
            if float(np.abs(np.diag(S_qr) - 1.0).max()) > 1e-6:
                qr_ok = False
            elif float(np.abs(R_qr @ S_qr @ np.diag(d_qr) - M).max()) > 1e-3:
                qr_ok = False
            elif float(np.abs(np.tril(S_qr, -1)).max()) > 1e-6:
                # QR must leave no sub-diagonal residue; if it does, this is
                # not an R*S*diag image and the caller should fall back to raw.
                qr_ok = False
            if qr_ok:
                d, S, R = d_qr, S_qr, R_qr

    if S is None:
        # --- fallback 2: rotation + symmetric shear (polar) ----------------
        # Kept for shapes the canonical split cannot measure cleanly.  Polar's
        # P is symmetric, so a pure shear comes back as a rotation near -180
        # degrees -- which is why it is no longer the first choice -- but it
        # still reproduces the solid exactly.
        U, sv, Vt = np.linalg.svd(M)
        R_p = U @ Vt                      # det = +1, since det(M) > 0
        Pm = Vt.T @ np.diag(sv) @ Vt      # = sqrt(M^T M)
        d_p = np.diag(Pm)                 # > 0 automatically
        S_p = Pm / d_p[np.newaxis, :]     # unit diagonal automatically
        if (float(np.abs(np.diag(S_p) - 1.0).max()) <= 1e-6
                and not bool(np.any(d_p <= 1e-6))
                and float(np.abs(R_p @ S_p @ np.diag(d_p) - M).max()) <= 1e-3):
            d, S, R = d_p, S_p, R_p

    if S is None:
        return (1, None)

    # R = Rz @ Ry @ Rx -> Euler angles (ZYX extraction).  The canonical
    # no-rotation split leaves R as None, which is the common case.
    rx = ry = rz = 0.0
    if R is not None:
        sy = max(-1.0, min(1.0, -float(R[2, 0])))
        ry = math.asin(sy)
        cy = math.cos(ry)
        if abs(cy) > 1e-6:
            rx = math.atan2(float(R[2, 1]), float(R[2, 2]))
            rz = math.atan2(float(R[1, 0]), float(R[0, 0]))
        else:                                # gimbal lock: pitch = +/-90
            rx = math.atan2(-float(R[1, 2]), float(R[1, 1]))
            rz = 0.0
        rx, ry, rz = (math.degrees(v) for v in (rx, ry, rz))
        rx, ry, rz = (0.0 if abs(v) < 0.01 else v for v in (rx, ry, rz))

    shear = [float(S[0, 1]), float(S[0, 2]), float(S[1, 0]),
             float(S[1, 2]), float(S[2, 0]), float(S[2, 1])]
    shear = [0.0 if abs(s) < 1e-4 else s for s in shear]
    if any(abs(s) > 2.0 for s in shear) or not all(map(math.isfinite, shear)):
        return (1, None)
    if not all(math.isfinite(v) for v in (rx, ry, rz)):
        return (1, None)

    half = [float(v) / 2.0 for v in d]
    mn = tuple(round(float(center[i] - half[i]), 4) for i in range(3))
    mx = tuple(round(float(center[i] + half[i]), 4) for i in range(3))
    return (0, None, rx, ry, rz, shear, mn, mx)


def _try_parallelepiped_part8(M, center):
    if float(np.linalg.det(M)) < 0.0:
        M[:, 0] = -M[:, 0]

    # --- canonical split: no rotation at all -------------------------------
    # The emitter's shear matrix has a unit diagonal and the shape is the
    # vertex set {center +- e0/2 +- e1/2 +- e2/2}, which is invariant under
    # negating any single edge vector.  So when every diagonal entry of M is
    # non-zero we can read the answer straight off:
    #
    #     d_i = |M[i][i]|,  S = M diag(1/d)  (unit diagonal by construction)
    #
    # That is the form the user wrote (`angle` absent entirely), so a pure
    # shear re-emits as the same pure shear — no spurious -179.8 degree
    # rotation.  Only a box rotated by something close to a multiple of 90
    # degrees lands on a zero diagonal, and that is what QR below is for.
    # The identity assignment is tried first (that is the form the user
    # wrote).  The other five column orders are then tried as well: a column
    # permutation only relabels which edge plays the role of each box axis,
    # the emitted box is the same set of vertices, and the guard re-verifies
    # it.  Without the permutations a box that happens to sit near a multiple
    # of 90 degrees has a zero diagonal and can only be expressed as a
    # rotation-plus-shear -- on a real map that came out as
    # angle=(180, -89, -180), which the guard rejected (byre solid 780).
    import itertools as _it
    _perm_orders = [(0, 1, 2)] + [p for p in _it.permutations(range(3))
                                 if p != (0, 1, 2)]
    d = S = None
    R = None
    for _perm in _perm_orders:
        M_nr = M[:, list(_perm)].copy()
        d_nr = np.empty(3)
        ok_nr = True
        for i in range(3):
            if abs(float(M_nr[i, i])) <= 1e-6:
                ok_nr = False
                break
            if M_nr[i, i] < 0.0:
                M_nr[:, i] = -M_nr[:, i]
            d_nr[i] = M_nr[i, i]
        if not ok_nr:
            continue
        S_nr = M_nr / d_nr[np.newaxis, :]
        # Compare against the sign-flipped edge matrix: negating an edge only
        # relabels vertices, and the emitted box is the same set of vertices.
        if not (float(np.abs(np.diag(S_nr) - 1.0).max()) <= 1e-6
                and float(np.abs(S_nr @ np.diag(d_nr) - M_nr).max()) <= 1e-3
                and all(abs(float(s)) <= 2.0 for s in S_nr.flatten())):
            continue
        # A bound sitting on a .5 boundary is a coin flip for the caller's
        # guard: it rounds AABBs to 1 HU, and the two ways of measuring the
        # same solid (true corners vs the source's plane points) disagree
        # there by ~0.001 HU (box_shear_scale_2: -129.50004 vs -129.499).
        # When that happens, prefer the QR/polar form: its plane points are
        # not the extreme ones, so it measures the same as the source.
        corners = np.array([
            center + M @ np.array([sx, sy, sz], dtype=float) / 2.0
            for sx in (-1.0, 1.0)
            for sy in (-1.0, 1.0)
            for sz in (-1.0, 1.0)
        ])
        aabb_true = (list(corners.min(axis=0)) + list(corners.max(axis=0)))
        if _near_half_boundary(aabb_true):
            continue
        d, S = d_nr, S_nr
        break
    return d, S, R


def _try_parallelepiped(faces, normals, solid) -> Optional[BoxRec]:
    """Recover a box with shear and/or rotation by exact factorisation.

    The forward path builds `box(min, max)` and then applies, all about the box
    centre,::

        v' = centre + R @ S @ (v - centre)

    with S the unit-diagonal shear matrix

        S = [[1, sxy, sxz], [syx, 1, syz], [szx, szy, 1]]

    and R = Rz(rz) @ Ry(ry) @ Rx(rx) (see `_apply_shear_to_sides` and
    `_apply_rotation_to_sides` in brush_helpers.py).  So for M = the matrix
    whose COLUMNS are the three full edge vectors and d = (width, depth,
    height)::

        M = R @ S @ diag(d)

    which is a factorisation, not a search.  `np.linalg.qr` gives the canonical
    one: M = Q @ T with T upper-triangular, so T = S @ diag(d) for
    d_i = T[i][i] and S[i][j] = T[i][j] / T[j][j].  That S is unit-diagonal and
    upper-triangular automatically, and its sign is fixed by flipping rows so
    d > 0 (flipping a row and the matching column of Q leaves the product
    unchanged).

    A polar decomposition also satisfies M = R @ P, but P is symmetric and
    therefore *not* the canonical upper-triangular S: a pure upper-triangular
    shear came back as a rotation near -180 degrees plus a small shear, which is
    a valid factorisation of the shape but not one that re-emits as the same
    solid — that cost 5 sheared-box fixtures.  QR has no such ambiguity.

    Verification is the last step, and the caller's Phase 1 guard re-verifies
    the emitted text against the original solid, so a wrong answer here can
    only lose fidelity, never geometry.
    """

    # Exact fit first (the source planes are exact; the corners are not).  The
    # corner route stays as the fallback for anything the plane solve rejects.
    center, M = _plane_parallelepiped(faces)
    if M is None:
        P8 = _solid_corners(faces)
        if P8 is None:
            return None
        center = P8.mean(axis=0)
        edges, _verts = _parallelepiped_edges(P8 - center)
        if edges is None:
            return None
        M = np.column_stack(edges)

    # Make M right-handed first, so the orthogonal factor of the polar
    # decomposition is a proper rotation.  The vertex set is {+/-e0 +/-e1
    # +/-e2}, so negating one edge vector only relabels vertices: the shape is
    # unchanged.  (Getting this wrong was a real bug: for a box whose two
    # larger dimensions are equal, `argsort` may hand back the three edges in a
    # left-handed order, the polar factor then has det = -1, every reflection
    # correction forces a negative half-dimension, and the solid is discarded.)
    d, S, R = _try_parallelepiped_part8(M, center)

    _extract_result6 = _try_parallelepiped_part7(S, M, R, d, center)
    if _extract_result6[0] == 1:
        return _extract_result6[1]
    rx = _extract_result6[2]
    ry = _extract_result6[3]
    rz = _extract_result6[4]
    shear = _extract_result6[5]
    mn = _extract_result6[6]
    mx = _extract_result6[7]

    angle_tuple = None if max(abs(rx), abs(ry), abs(rz)) == 0.0 else (
        round(rx, 4), round(ry, 4), round(rz, 4))
    shear_tuple = None if not any(shear) else tuple(round(s, 5) for s in shear)

    if angle_tuple is None and shear_tuple is None:
        # Degenerate: this is a plain axis-aligned box after all.
        return BoxRec(min=mn, max=mx)
    return BoxRec(min=mn, max=mx, angle=angle_tuple, shear=shear_tuple)


# ============================================================================
# Frustum (tapered box) recognizer
# ============================================================================

def recognize_frustum(solid) -> Optional[FrustumRec]:
    """Recognize a box whose max-end cap is scaled about the solid's centre.

    Shape test: exactly six faces, of which exactly one antiparallel pair is
    axis-aligned (the two caps) and the other two pairs slope — four
    trapezoid walls.  A box fails it (three axis-aligned pairs), a prism fails
    it (its caps are congruent, so its walls are axis-aligned), and a wedge
    fails it (five faces, one slope).

    The eight corners come from the plane intersection, not from the side
    points, for the same reason `_try_parallelepiped` does: a decompiled VMF
    carries three arbitrary plane points per face, and only the planes
    themselves define the shape.

    Real map case: byre 222, a 24x24 -> 16x16 playerclip volume.
    """

    deps = _get_deps()
    _group_sides_into_faces = deps['_group_sides_into_faces']
    _dominant_material = deps['_dominant_material']

    faces = _group_sides_into_faces(solid.sides)
    if len(faces) != 6:
        return None
    normals = []
    for f in faces:
        n = np.asarray(f.normal, dtype=float)
        ln = float(np.linalg.norm(n))
        if ln < 1e-9:
            return None
        normals.append(n / ln)

    # A frustum's opposite walls slope the SAME way (both normals tilt toward
    # the narrow end), so they are not antiparallel — the `-0.999` pairing a
    # box uses does not apply here.  What identifies the shape is the cap
    # pair: exactly two axis-aligned faces, opposite each other, with the
    # other four sloped.
    caps = []
    for i in range(6):
        n = normals[i]
        ax = int(np.argmax(np.abs(n)))
        # Flat means the OTHER two components vanish.  Testing |n[ax]| ~ 1
        # instead would count a shallowly sloped wall (byre 222's are 0.9995)
        # as flat, leaving no cap pair at all.
        others = [abs(float(n[k])) for k in range(3) if k != ax]
        if max(others) <= 1e-3:
            caps.append(i)
    if len(caps) != 2:
        return None                  # a box or a prism has more
    if float(normals[caps[0]] @ normals[caps[1]]) > -0.999:
        return None                  # the two flat faces are not opposite
    cap_axis = int(np.argmax(np.abs(normals[caps[0]])))

    corners = _solid_corners(faces)
    if corners is None:
        return None
    coord = corners[:, cap_axis]
    lo_c = float(coord.min())
    hi_c = float(coord.max())
    if hi_c - lo_c < 1.0:
        return None
    tol = 0.05
    lo_pts = corners[np.abs(coord - lo_c) <= tol]
    hi_pts = corners[np.abs(coord - hi_c) <= tol]
    if len(lo_pts) != 4 or len(hi_pts) != 4:
        return None

    side_axes = [i for i in range(3) if i != cap_axis]
    lo_bounds = [(float(lo_pts[:, i].min()), float(lo_pts[:, i].max()))
                 for i in side_axes]
    hi_bounds = [(float(hi_pts[:, i].min()), float(hi_pts[:, i].max()))
                 for i in side_axes]

    scales = []
    for (lmin, lmax), (hmin, hmax) in zip(lo_bounds, hi_bounds):
        lsize = lmax - lmin
        if lsize < 0.5:
            return None
        centre_lo = (lmin + lmax) / 2.0
        centre_hi = (hmin + hmax) / 2.0
        if abs(centre_lo - centre_hi) > 1.0:
            return None
        scales.append((hmax - hmin) / lsize)
    s_u, s_v = scales
    if abs(s_u - s_v) > 0.01 or not (0.02 < s_u <= 1.001):
        return None

    mn = [0.0, 0.0, 0.0]
    mx = [0.0, 0.0, 0.0]
    mn[cap_axis] = lo_c
    mx[cap_axis] = hi_c
    for idx, (lmin, lmax) in zip(side_axes, lo_bounds):
        mn[idx] = lmin
        mx[idx] = lmax

    def _snap(v):
        return round(float(v), 4)

    return FrustumRec(
        min=tuple(_snap(v) for v in mn),
        max=tuple(_snap(v) for v in mx),
        top_scale=round(float((s_u + s_v) / 2.0), 5),
        axis="xyz"[cap_axis],
        material=_dominant_material(solid.sides),
    )


# ============================================================================
# Box-fragment adjacency helper (used by CSG-fragment grouping)
# ============================================================================

def _boxes_face_touch(b1, b2, tol: float = 1.0) -> bool:
    """True if two AABBs share a FACE (touch on exactly one axis, overlap on the other two).

    This is stricter than _boxes_are_adjacent (which also accepts overlaps).
    CSG subtract fragments share faces, not overlaps.
    """
    # Check each axis for face-touching (one box's max ≈ other's min)
    # while the other two axes must overlap
    for axis in range(3):
        a_max = b1.max[axis]
        a_min = b1.min[axis]
        b_max = b2.max[axis]
        b_min = b2.min[axis]
        # Check if they touch on this axis
        touches_pos = abs(a_max - b_min) < tol
        touches_neg = abs(b_max - a_min) < tol
        if touches_pos or touches_neg:
            # Check overlap on the other two axes
            other1 = (axis + 1) % 3
            other2 = (axis + 2) % 3
            ov1 = min(b1.max[other1], b2.max[other1]) - max(b1.min[other1], b2.min[other1])
            ov2 = min(b1.max[other2], b2.max[other2]) - max(b1.min[other2], b2.min[other2])
            if ov1 >= -tol and ov2 >= -tol:
                return True
    return False
