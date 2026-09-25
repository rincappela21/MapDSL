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
    shear: tuple = None   # (sxy, sxz, syx, syz, szx, szy) or None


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
        # Not mutually perpendicular — could be a sheared box.
        # Try pure shear first, then combined shear+rotation.
        result = _try_sheared_box(faces, pairs, normals, solid)
        if result is not None:
            return result
        # Limit combined shear+rotation calls per map (each takes ~5s)
        global _shear_rot_call_count
        if not hasattr(_shear_rot_call_count, 'count'):
            _shear_rot_call_count.count = 0
        _shear_rot_call_count.count += 1
        if _shear_rot_call_count.count <= 5:
            return _try_sheared_rotated_box(faces, pairs, normals, solid)
        return None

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
# Sheared box recognizer
# ============================================================================

def _try_sheared_box(faces, pairs, normals, solid) -> Optional[BoxRec]:
    """Try to recognize a sheared box using edge vectors.

    A sheared box has 3 pairs of parallel faces, but the normals are NOT
    mutually perpendicular. 

    Recovery approach: extract the 8 corner vertices, compute the 3 edge
    vectors from the center, and read off the shear parameters directly.

    For a box with half-dimensions (a, b, c) and shear matrix S:
      v' = S * v + center
    The edge along X is: 2*a * S[:,0] = 2*a * (1, syx, szx)
    So: a = edge_x[0] / 2, syx = edge_x[1] / edge_x[0], szx = edge_x[2] / edge_x[0]
    Similarly for Y and Z edges.
    """
    import numpy as np
    import math

    deps = _get_deps()
    _np_pt = deps['_np_pt']
    _dominant_material = deps['_dominant_material']

    # Collect all unique vertices
    all_pts = []
    for f in faces:
        all_pts.extend(f.points)

    # Deduplicate vertices (round to 0.5 HU)
    unique_pts = []
    seen = set()
    for p in all_pts:
        key = (round(p[0] * 2) / 2, round(p[1] * 2) / 2, round(p[2] * 2) / 2)
        if key not in seen:
            seen.add(key)
            unique_pts.append(key)

    if len(unique_pts) != 8:
        return None  # a box must have exactly 8 unique vertices

    # Compute center
    pts_arr = np.array(unique_pts)
    center = pts_arr.mean(axis=0)

    # Compute vertex offsets from center
    offsets = pts_arr - center

    # For a box (possibly sheared), the 8 offsets are:
    # ±e1 ± e2 ± e3 (all 8 sign combinations)
    # where e1, e2, e3 are the 3 half-edge vectors.
    # e1 = S[:,0] * a, e2 = S[:,1] * b, e3 = S[:,2] * c
    #
    # Find the 3 edge vectors by picking 3 non-coplanar offsets.
    # The vertex with all-positive signs is the one furthest from center
    # in the "positive" direction — but we don't know which signs are which.
    # Instead, find the 3 edge vectors by grouping:
    # The 8 offsets come in 4 opposite pairs (v, -v). Pick one from each pair.

    # Find opposite pairs: vertices that are approximately antipodal (v_i ≈ -v_j)
    # Use a strict threshold: dot < -0.9 * |v|² (nearly antiparallel)
    paired = [False] * 8
    opp_pairs = []
    for i in range(8):
        if paired[i]:
            continue
        best_j = -1
        best_dot = 0
        for j in range(i + 1, 8):
            if paired[j]:
                continue
            dot = np.dot(offsets[i], offsets[j])
            norm_sq = np.dot(offsets[i], offsets[i])
            if norm_sq < 0.01:
                continue
            ratio = dot / norm_sq
            # Opposite vertices have ratio ≈ -1 (v_j ≈ -v_i)
            if ratio < best_dot:
                best_dot = ratio
                best_j = j
        if best_j >= 0 and best_dot < -0.85:
            paired[i] = True
            paired[best_j] = True
            opp_pairs.append((i, best_j))
    if len(opp_pairs) != 4:
        return None

    # Pick one vertex from each opposite pair → 4 vertices that form a tetrahedron
    pos_verts = [offsets[p[0]] for p in opp_pairs]
    # Also get the negative counterparts
    neg_verts = [offsets[p[1]] for p in opp_pairs]
    # All 8 vertices = pos_verts + neg_verts
    all_verts = list(offsets)  # already have all 8 in order

    # Find ALL candidate edges for each axis, then filter to keep only
    # the ones with the smallest non-dominant components (true box edges
    # have smaller non-dominant sums than face diagonals).
    candidates = {0: [], 1: [], 2: []}  # axis -> list of (edge_vec, non_dom_sum)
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
            # Reject body diagonals (all 3 components large)
            if max_comp < 2 * sorted(abs_diff)[1] and sorted(abs_diff)[0] > 1.0:
                continue
            # Non-dominant component sum (smaller = more likely a true edge)
            non_dom_sum = sum(abs_diff) - max_comp
            candidates[max_idx].append((diff, non_dom_sum))

    # For each axis, keep only candidates with the minimum non-dom sum
    # (within tolerance — allow ties)
    filtered_candidates = {0: [], 1: [], 2: []}
    for axis in range(3):
        if not candidates[axis]:
            continue
        min_sum = min(ns for _, ns in candidates[axis])
        # Keep candidates within 10% of the minimum
        threshold = min_sum * 1.1 + 1.0
        for diff, ns in candidates[axis]:
            if ns <= threshold:
                filtered_candidates[axis].append(diff)

    # Try all combinations of (edge_x, edge_y, edge_z)
    best_result = None
    best_error = float('inf')

    for ex in filtered_candidates.get(0, []):
        for ey in filtered_candidates.get(1, []):
            for ez in filtered_candidates.get(2, []):
                # Normalize signs: make dominant component positive
                if ex[0] < 0: ex = -ex
                if ey[1] < 0: ey = -ey
                if ez[2] < 0: ez = -ez

                # Extract params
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

                # Snap near-zero
                def _snap(v, tol=0.001):
                    return 0.0 if abs(v) < tol else v
                sxy = _snap(sxy); sxz = _snap(sxz)
                syx = _snap(syx); syz = _snap(syz)
                szx = _snap(szx); szy = _snap(szy)

                # Reject if all zero or extreme
                if all(abs(v) < 0.01 for v in [sxy, sxz, syx, syz, szx, szy]):
                    continue
                if any(abs(v) > 2.0 for v in [sxy, sxz, syx, syz, szx, szy]):
                    continue

                # Verify: reconstruct the 8 vertices from ±a*S[:,0] ± b*S[:,1] ± c*S[:,2]
                # Compare with offsets (relative to center, not world coords)
                S = np.array([[1, sxy, sxz], [syx, 1, syz], [szx, szy, 1]])
                half_edges = [a * S[:, 0], b * S[:, 1], c * S[:, 2]]
                expected_verts = []
                for sx in [-1, 1]:
                    for sy in [-1, 1]:
                        for sz in [-1, 1]:
                            v = sx * half_edges[0] + sy * half_edges[1] + sz * half_edges[2]
                            expected_verts.append(v)
                expected_verts = np.array(expected_verts)

                # Compare with actual vertices (nearest-neighbor matching)
                error = 0.0
                for av in offsets:
                    min_dist = min(np.linalg.norm(av - ev) for ev in expected_verts)
                    error += min_dist
                if error < best_error:
                    best_error = error
                    best_result = (sxy, sxz, syx, syz, szx, szy, a, b, c)

    if best_result is None or best_error > 5.0:
        return None

    sxy, sxz, syx, syz, szx, szy, a, b, c = best_result

    # Compute unrotated (unsheared) min/max from center and half-dims
    # (no snapping — snapping shifts the center and breaks reconstruction)
    mn = tuple(float(center[i] - d) for i, d in enumerate([a, b, c]))
    mx = tuple(float(center[i] + d) for i, d in enumerate([a, b, c]))

    # Snap shear params
    sxy_s = round(sxy, 3); sxz_s = round(sxz, 3)
    syx_s = round(syx, 3); syz_s = round(syz, 3)
    szx_s = round(szx, 3); szy_s = round(szy, 3)

    # FINAL VERIFICATION: reconstruct using snapped shear + exact center/half-dims
    S_final = np.array([[1, sxy_s, sxz_s], [syx_s, 1, syz_s], [szx_s, szy_s, 1]])
    half_edges_f = [a * S_final[:, 0], b * S_final[:, 1], c * S_final[:, 2]]
    expected_f = []
    for sx_ in [-1, 1]:
        for sy_ in [-1, 1]:
            for sz_ in [-1, 1]:
                v = sx_ * half_edges_f[0] + sy_ * half_edges_f[1] + sz_ * half_edges_f[2]
                expected_f.append(v)
    final_error = sum(min(np.linalg.norm(av - ev) for ev in expected_f) for av in offsets)
    if final_error > 3.0:
        return None  # snapped params don't reconstruct — likely shear+rotation

    shear_tuple = (sxy_s, sxz_s, syx_s, syz_s, szx_s, szy_s)

    return BoxRec(min=mn, max=mx, shear=shear_tuple)


# ============================================================================
# Combined shear + rotation recognizer
# ============================================================================

def _try_sheared_rotated_box(faces, pairs, normals, solid) -> Optional[BoxRec]:
    """Try to recognize a box with both shear AND rotation applied.

    Uses a brute-force approach:
    1. Extract 3 half-edges via robust pairwise-sum verification
    2. For each candidate rotation angle (multiples of 15°):
       - Inverse-rotate the edges
       - Check if the result gives a valid shear matrix (unit diagonal)
    3. Pick the decomposition with the lowest shear norm + best heuristics

    Returns BoxRec with both angle and shear set, or None.
    """
    import numpy as np
    import math
    import itertools

    deps = _get_deps()
    _dominant_material = deps['_dominant_material']

    # Collect all unique vertices
    all_pts = []
    for f in faces:
        all_pts.extend(f.points)

    unique_pts = []
    seen = set()
    for p in all_pts:
        key = (round(p[0] * 2) / 2, round(p[1] * 2) / 2, round(p[2] * 2) / 2)
        if key not in seen:
            seen.add(key)
            unique_pts.append(key)

    if len(unique_pts) != 8:
        return None

    pts_arr = np.array(unique_pts)
    center = pts_arr.mean(axis=0)
    offsets = pts_arr - center

    # Step 1: Extract 3 half-edges via robust pairwise-sum verification.
    # Try all C(7,3)=35 combos of 3 diffs, check if {d1,d2,d3,d1+d2,d1+d3,
    # d2+d3,d1+d2+d3} matches all 7 other vertices.
    diffs = []
    for i in range(8):
        for j in range(i + 1, 8):
            diffs.append((offsets[j] - offsets[i], i, j))

    best_edges = None
    for c in itertools.combinations(range(len(diffs)), 3):
        d1, d2, d3 = diffs[c[0]][0], diffs[c[1]][0], diffs[c[2]][0]
        # The 7 other offsets should be: ±d1±d2±d3 (all combos except all-negative)
        # Actually, the 8 offsets are ±e1±e2±e3. The 3 edges are 2*e1, 2*e2, 2*e3.
        # But we don't know which vertex is which. The key check: pick vertex 0,
        # the other 7 should be: v0 ± d1, v0 ± d2, v0 ± d3, v0 ± d1 ± d2, etc.
        # Simpler: just check that d1, d2, d3 are linearly independent and that
        # all 8 offsets can be written as ±d1/2 ± d2/2 ± d3/2.
        half = [d / 2.0 for d in [d1, d2, d3]]
        expected = set()
        for s1 in [-1, 1]:
            for s2 in [-1, 1]:
                for s3 in [-1, 1]:
                    v = s1 * half[0] + s2 * half[1] + s3 * half[2]
                    expected.add(tuple(round(x, 1) for x in v))
        actual = set(tuple(round(x, 1) for x in v) for v in offsets)
        if expected == actual:
            best_edges = [d1, d2, d3]
            break

    if best_edges is None:
        return None

    # Step 2: Brute-force candidate angles.
    # For each candidate (rx, ry, rz), inverse-rotate the edges and check
    # if the result gives a valid shear matrix.
    NICE_ANGLES = list(range(-90, 91, 15))  # -90, -75, ..., 90

    best_result = None
    best_score = float('inf')

    for rx_deg in NICE_ANGLES:
        for ry_deg in NICE_ANGLES:
            for rz_deg in NICE_ANGLES:
                # Build rotation matrix R
                rx = math.radians(rx_deg)
                ry = math.radians(ry_deg)
                rz = math.radians(rz_deg)
                cx, sx = math.cos(rx), math.sin(rx)
                cy, sy = math.cos(ry), math.sin(ry)
                cz, sz = math.cos(rz), math.sin(rz)
                R = np.array([
                    [cz*cy, cz*sy*sx - sz*cx, cz*sy*cx + sz*sx],
                    [sz*cy, sz*sy*sx + cz*cx, sz*sy*cx - cz*sx],
                    [-sy,   cy*sx,             cy*cx],
                ])
                R_inv = R.T

                # Try all 6 permutations × 8 sign combos
                for perm in itertools.permutations(range(3)):
                    for signs in itertools.product([1, -1], repeat=3):
                        # Build signed+permuted edge matrix
                        E_cols = []
                        for pi, (s, pair_idx) in enumerate(zip(signs, perm)):
                            e = best_edges[pair_idx]
                            E_cols.append(s * np.array(e))
                        E = np.column_stack(E_cols)  # 3x3, columns are edge vectors

                        # Inverse-rotate: M = R^T @ E
                        M = R_inv @ E

                        # Extract D (diagonal) and S (unit diagonal)
                        D_vals = np.array([M[i, i] for i in range(3)])
                        if any(D_vals <= 0.5):
                            continue  # non-positive or too small half-dim

                        S = M / D_vals[np.newaxis, :]  # divide each column by its diagonal

                        # Check S has unit diagonal (within tolerance)
                        diag_err = max(abs(S[i, i] - 1.0) for i in range(3))
                        if diag_err > 0.05:
                            continue

                        # Extract shear params
                        sxy = float(S[0, 1])
                        sxz = float(S[0, 2])
                        syx = float(S[1, 0])
                        syz = float(S[1, 2])
                        szx = float(S[2, 0])
                        szy = float(S[2, 1])

                        # Snap near-zero
                        def _snap(v, tol=0.002):
                            return 0.0 if abs(v) < tol else v
                        sxy = _snap(sxy); sxz = _snap(sxz)
                        syx = _snap(syx); syz = _snap(syz)
                        szx = _snap(szx); szy = _snap(szy)

                        # Reject if all zero (pure rotation, not shear)
                        if all(abs(v) < 0.01 for v in [sxy, sxz, syx, syz, szx, szy]):
                            continue

                        # Reject extreme shear
                        if any(abs(v) > 2.0 for v in [sxy, sxz, syx, syz, szx, szy]):
                            continue

                        # Score: prefer small shear, nice half-dims, simple angles
                        shear_norm = (abs(sxy) + abs(sxz) + abs(syx) +
                                     abs(syz) + abs(szx) + abs(szy))

                        # Reconstruction check — skip decompositions that
                        # don't match the actual geometry
                        RS_check = R @ S
                        he_check = [D_vals[0]/2 * RS_check[:, 0], D_vals[1]/2 * RS_check[:, 1], D_vals[2]/2 * RS_check[:, 2]]
                        ev_check = []
                        for sx_ in [-1, 1]:
                            for sy_ in [-1, 1]:
                                for sz_ in [-1, 1]:
                                    v = sx_ * he_check[0] + sy_ * he_check[1] + sz_ * he_check[2]
                                    ev_check.append(v)
                        recon_err = sum(min(np.linalg.norm(av - ev) for ev in ev_check) for av in offsets)
                        if recon_err > 3.0:
                            continue

                        # Half-dim niceness (prefer multiples of 4)
                        d_nice = sum(abs(d - round(d / 4.0) * 4.0) for d in D_vals)

                        # Angle complexity (prefer fewer non-zero angles)
                        angle_complexity = abs(rx_deg) + abs(ry_deg) + abs(rz_deg)
                        n_zeros = (rx_deg == 0) + (ry_deg == 0) + (rz_deg == 0)

                        # Shear niceness (prefer multiples of 0.25)
                        s_nice = sum(abs(v - round(v * 4.0) / 4.0)
                                   for v in [sxy, sxz, syx, syz, szx, szy])

                        # Permutation/sign penalties
                        perm_pen = 0.001 if perm != (0, 1, 2) else 0.0
                        sign_pen = 0.001 if signs != (1, 1, 1) else 0.0

                        score = (shear_norm * 1.0 +
                                d_nice * 0.1 +
                                s_nice * 0.5 +
                                angle_complexity * 0.001 +
                                perm_pen + sign_pen -
                                n_zeros * 0.01)

                        if score < best_score:
                            best_score = score
                            best_result = (rx_deg, ry_deg, rz_deg, sxy, sxz, syx, syz, szx, szy,
                                           float(D_vals[0]), float(D_vals[1]), float(D_vals[2]))

    if best_result is None:
        return None

    rx, ry, rz, sxy, sxz, syx, syz, szx, szy, a, b, c = best_result

    # D_vals are FULL edge lengths; half-dimensions = D_vals / 2
    a, b, c = a / 2.0, b / 2.0, c / 2.0

    # Compute min/max from center and half-dims (no snapping to avoid
    # shifting the center, which would break reconstruction)
    mn = tuple(float(center[i] - d) for i, d in enumerate([a, b, c]))
    mx = tuple(float(center[i] + d) for i, d in enumerate([a, b, c]))

    angle_tuple = (float(rx), float(ry), float(rz))
    shear_tuple = (
        round(sxy, 3), round(sxz, 3),
        round(syx, 3), round(syz, 3),
        round(szx, 3), round(szy, 3),
    )

    return BoxRec(min=mn, max=mx, angle=angle_tuple, shear=shear_tuple)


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
