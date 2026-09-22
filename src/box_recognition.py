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

def _get_deps():
    """Lazily import dependency functions from vmf_to_mapdsl and angled_wall."""
    global _deps
    if _deps is None:
        import vmf_to_mapdsl as v2m
        import angled_wall_recognition as awr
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
    deps = _get_deps()
    _group_sides_into_faces = deps['_group_sides_into_faces']
    _dominant_material = deps['_dominant_material']
    recognize_angled_wall = deps['recognize_angled_wall']

    faces = _group_sides_into_faces(solid.sides)
    if len(faces) != 6:
        return None

    # Compute normals for all faces
    normals = []
    for f in faces:
        n = f.normal
        # Normalize to unit length
        nl = math.sqrt(n[0]**2 + n[1]**2 + n[2]**2)
        if nl < 1e-9:
            return None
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
        return None  # not 3 opposite pairs → not a box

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
        return None  # not mutually perpendicular → not a box

    # Check if axis-aligned (all normals are ±X/±Y/±Z)
    is_axis_aligned = True
    for n in [n0, n1, n2]:
        if not any(abs(abs(c) - 1.0) < 0.02 for c in n):
            is_axis_aligned = False
            break
    if is_axis_aligned:
        # Delegate to the simpler axis-aligned recognizer
        return recognize_box(solid)

    # Check for single-axis rotation (exactly 1 axis-aligned pair).
    # Use simplified recovery: the axis-aligned pair gives the rotation axis,
    # and the angle can be computed directly from the non-axis normals.
    # This avoids the Euler angle ambiguity that the brute-force search produces.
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

    if axis_aligned_pair_count == 1 and rot_axis_idx is not None:
        # Single-axis rotation — delegate to recognize_angled_wall which has
        # proven, unambiguous angle recovery (uses cap-axis detection + atan2).
        # We convert its AngledWallRec result to BoxRec with angle tuple so
        # the emitter outputs unified box() syntax.
        aw = recognize_angled_wall(solid)
        if aw is not None:
            # Convert center+dims to min+max (unrotated box bounds)
            w2 = aw.dimensions[0] / 2
            d2 = aw.dimensions[1] / 2
            h2 = aw.dimensions[2] / 2
            mn = (aw.center[0] - w2, aw.center[1] - d2, aw.center[2] - h2)
            mx = (aw.center[0] + w2, aw.center[1] + d2, aw.center[2] + h2)
            # Convert single axis+angle to angle tuple (rx, ry, rz)
            # Snap angle to 0.25° to avoid float noise
            def _snap_angle(v):
                return round(float(v) * 4.0) / 4.0
            snapped_angle = _snap_angle(aw.angle)
            if aw.axis == "x":
                angle_tuple = (snapped_angle, 0.0, 0.0)
            elif aw.axis == "y":
                angle_tuple = (0.0, snapped_angle, 0.0)
            else:  # "z"
                angle_tuple = (0.0, 0.0, snapped_angle)
            if angle_tuple == (0.0, 0.0, 0.0):
                return BoxRec(min=mn, max=mx)
            return BoxRec(min=mn, max=mx, angle=angle_tuple)
        # If angled_wall failed, fall through to multi-axis recovery

    # Build rotation matrix R from face normals.
    # The 3 face normals (one from each opposite pair) are the columns of R.
    # We don't know which pair corresponds to X, Y, or Z, and which sign
    # (+n or -n) to use for each. Try all 6 permutations × 4 sign combos
    # (each column can be +n or -n, but the relative signs must give det=+1).
    # Pick the one whose Euler decomposition best reconstructs R.
    import numpy as np
    import itertools

    pair_normals = [normals[p[0]] for p in pairs]
    pair_neg_normals = [normals[p[1]] for p in pairs]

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

    if best_result is None:
        return None

    _, rx_deg, ry_deg, rz_deg, R, best_perm, best_signs = best_result[0], best_result[1], best_result[2], best_result[3], best_result[4], best_result[5], best_result[6]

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
            return None  # neither +n nor -n found → wrong rotation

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
    center_approx = (
        sum(p[0] for p in all_pts) / len(all_pts),
        sum(p[1] for p in all_pts) / len(all_pts),
        sum(p[2] for p in all_pts) / len(all_pts),
    )

    # Transform vertices to local frame and compute AABB
    R_inv = R.T
    local_verts = []
    for p in all_pts:
        v = np.array([p[0] - center_approx[0], p[1] - center_approx[1], p[2] - center_approx[2]])
        lv = R_inv @ v
        local_verts.append(lv)
    local_verts = np.array(local_verts)
    local_mins = local_verts.min(axis=0)
    local_maxs = local_verts.max(axis=0)

    # The true center = center_approx + R @ ((local_mins + local_maxs) / 2)
    # This corrects for the bias in center_approx.
    local_center = (local_mins + local_maxs) / 2
    center_offset = R @ local_center  # transform back to world space
    center = (center_approx[0] + center_offset[0],
              center_approx[1] + center_offset[1],
              center_approx[2] + center_offset[2])

    # Dimensions = (local_maxs - local_mins) / 2 per axis
    dims_by_axis = [(local_maxs[i] - local_mins[i]) / 2 for i in range(3)]

    # Unrotated min/max (centered on the corrected center)
    # Snap to 0.25 HU to avoid float noise from convex hull
    def _snap(v):
        return round(float(v) * 4.0) / 4.0
    mn = tuple(_snap(center[i] - dims_by_axis[i]) for i in range(3))
    mx = tuple(_snap(center[i] + dims_by_axis[i]) for i in range(3))
    rx_deg = _snap(rx_deg)
    ry_deg = _snap(ry_deg)
    rz_deg = _snap(rz_deg)

    # If all angles are 0, this is actually axis-aligned
    if rx_deg == 0.0 and ry_deg == 0.0 and rz_deg == 0.0:
        return BoxRec(min=mn, max=mx)

    mat = _dominant_material(solid.sides)
    return BoxRec(min=mn, max=mx, angle=(rx_deg, ry_deg, rz_deg))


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
