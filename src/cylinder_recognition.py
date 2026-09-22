#!/usr/bin/env python3
"""Cylinder recognition for MapDSL reverse converter.

Extracted from vmf_to_mapdsl.py for modularity. Contains:
- CylinderRec: standalone cylinder recognition result
- CylinderCutter: cylinder-as-CSG-cutter result
- recognize_cylinder: standalone cylinder brush recognizer
- _try_cylinder_cutter: cylinder cutter recognizer (multi-cylinder RANSAC)
- All cylinder helper functions (_cylinder_*, _try_cylinder_with_center, etc.)

Dependencies on vmf_to_mapdsl.py:
- _axis_of_normal, _axis_index_of: axis classification
- _side_normal_robust: outward normal computation
- _np_pt: numpy point conversion
- _dominant_material: material selection
- _compute_cutter_aabb_from_faces, _compute_cutter_aabb_from_cavity_walls
- _faces_adjacent_to_gap: gap-adjacent face filter
- _collect_non_axis_faces, _collect_interior_axis_faces
- AXIS_EPSILON: tolerance for axis alignment

These are imported lazily to avoid circular imports.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Optional
import math
import numpy as np


# ============================================================================
# Constants
# ============================================================================

CYL_RADIUS_TOL_FRAC = 0.02     # 2% of radius (Hammer round-trips clean)
CYL_RADIUS_TOL_ABS = 0.5        # HU
CYL_ANGLE_TOL_DEG = 12.0        # spacing can drift due to cos/sin roundoff
CYL_MIN_SEGMENTS = 8
CYL_MAX_SEGMENTS = 32
CYL_CHORD_TOL_FRAC = 0.04
CYL_CHORD_TOL_ABS = 1.0


# ============================================================================
# Data structures
# ============================================================================

@dataclass
class CylinderRec:
    """Result of successful cylinder recognition (standalone brush)."""
    center: tuple   # (cx, cy, cz)
    radius: float
    height: float
    segments: int
    axis: str        # "x", "y", "z"
    material: str
    angle: tuple = None  # (rx, ry, rz) in degrees, or None if axis-aligned


@dataclass
class CylinderCutter:
    """Cylinder cutter — emitted as `cylinder((cx cy cz), r, h, n, "axis", "mat", angle=(rx ry rz))`."""
    center: tuple
    radius: float
    height: float
    segments: int
    axis: str
    material: str = "tools/toolsnodraw"
    angle: tuple = None  # (rx, ry, rz) in degrees, or None if axis-aligned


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
            '_axis_index_of': v2m._axis_index_of,
            '_side_normal_robust': v2m._side_normal_robust,
            '_np_pt': v2m._np_pt,
            '_dominant_material': v2m._dominant_material,
            '_compute_cutter_aabb_from_faces': v2m._compute_cutter_aabb_from_faces,
            '_compute_cutter_aabb_from_cavity_walls': v2m._compute_cutter_aabb_from_cavity_walls,
            '_faces_adjacent_to_gap': v2m._faces_adjacent_to_gap,
            '_collect_non_axis_faces': v2m._collect_non_axis_faces,
            '_collect_interior_axis_faces': v2m._collect_interior_axis_faces,
            'AXIS_EPSILON': v2m.AXIS_EPSILON,
        }
    return _deps


# ============================================================================
# Standalone cylinder recognizer
# ============================================================================

def recognize_cylinder(solid) -> Optional[CylinderRec]:
    """Recognize an N-sided cylinder (N+2 sides: N curved + 2 caps).

    Heuristics:
      1. Side count in [10, 18] (8..16 curved sides + 2 caps).
      2. Exactly 2 sides are axis-aligned (the caps) and their normals are
         ±axis on the same axis.
      3. The remaining N sides have radial normals (perpendicular to axis).
      4. All radial normals are evenly spaced (360°/N apart) up to tolerance.
      5. All curved sides have the same distance from the central axis (radius).

    Returns CylinderRec on success, None on miss.
    """
    deps = _get_deps()
    _side_normal_robust = deps['_side_normal_robust']
    _axis_of_normal = deps['_axis_of_normal']
    _np_pt = deps['_np_pt']
    _dominant_material = deps['_dominant_material']
    AXIS_EPSILON = deps['AXIS_EPSILON']

    n_sides = len(solid.sides)
    if n_sides < 10 or n_sides > 18:
        return None

    cap_sides = []
    curve_sides = []
    for side in solid.sides:
        n = _side_normal_robust(side)
        if n is None:
            return None
        ax = _axis_of_normal(n)
        if ax is not None:
            cap_sides.append((side, ax, n))
        else:
            curve_sides.append((side, n))

    if len(cap_sides) != 2:
        return None
    if len(curve_sides) < 8 or len(curve_sides) > 16:
        return None
    if len(cap_sides) + len(curve_sides) != n_sides:
        return None

    ax1 = cap_sides[0][1]
    ax2 = cap_sides[1][1]
    sum_ax = tuple(a + b for a, b in zip(ax1, ax2))
    if any(abs(s) > AXIS_EPSILON for s in sum_ax):
        return None
    axis_idx = None
    for i in range(3):
        if abs(ax1[i]) > 1 - AXIS_EPSILON:
            axis_idx = i
            break
    if axis_idx is None:
        return None
    axis_name = "xyz"[axis_idx]

    cap_axis_vals = []
    for entry in cap_sides:
        side = entry[0]
        c = (_np_pt(side.p1) + _np_pt(side.p2) + _np_pt(side.p3)) / 3.0
        cap_axis_vals.append(float(c[axis_idx]))
    z_lo, z_hi = min(cap_axis_vals), max(cap_axis_vals)
    height = z_hi - z_lo
    if height < 1.0:
        return None

    pts_sum = np.zeros(3)
    pts_count = 0
    for side, _n in curve_sides:
        for p in (side.p1, side.p2, side.p3):
            pts_sum += _np_pt(p)
            pts_count += 1
    if pts_count == 0:
        return None
    center_pt = pts_sum / pts_count
    center_pt[axis_idx] = (z_lo + z_hi) / 2.0
    center_pt = np.where(np.abs(center_pt) < 1e-9, 0.0, center_pt)

    emit_center = np.array(center_pt, dtype=np.float64)
    emit_center[axis_idx] = z_lo

    perp_axes = [i for i in range(3) if i != axis_idx]
    perp_coords = [[], []]
    radii = []
    angles = []
    for side, n in curve_sides:
        p1 = _np_pt(side.p1)
        radial_vec = p1 - center_pt
        radial_vec[axis_idx] = 0.0
        radius = float(np.linalg.norm(radial_vec))
        if radius < 1.0:
            return None
        radii.append(radius)
        for p in (side.p1, side.p2, side.p3):
            perp_coords[0].append(float(p[perp_axes[0]]))
            perp_coords[1].append(float(p[perp_axes[1]]))
        n_perp = np.array([n[0], n[1], n[2]], dtype=np.float64)
        n_perp[axis_idx] = 0.0
        norm = float(np.linalg.norm(n_perp))
        if norm < 1e-6:
            return None
        n_perp = n_perp / norm
        if axis_idx == 2:
            angle = math.atan2(n_perp[1], n_perp[0])
        elif axis_idx == 0:
            angle = math.atan2(n_perp[2], n_perp[1])
        else:
            angle = math.atan2(n_perp[2], n_perp[0])
        angles.append(angle)

    n_curve = len(curve_sides)
    span_0 = max(perp_coords[0]) - min(perp_coords[0])
    span_1 = max(perp_coords[1]) - min(perp_coords[1])
    bbox_radius = (span_0 + span_1) / 4.0
    if bbox_radius < 1.0:
        return None
    avg_radius = sum(radii) / n_curve
    if abs(bbox_radius - avg_radius) > max(2.0, 0.05 * avg_radius):
        return None
    final_radius = bbox_radius
    r_tol = max(CYL_RADIUS_TOL_ABS, CYL_RADIUS_TOL_FRAC * avg_radius)
    if any(abs(r - avg_radius) > r_tol for r in radii):
        return None

    expected_spacing = 2 * math.pi / n_curve
    angle_tol = math.radians(CYL_ANGLE_TOL_DEG)
    angles_norm = sorted(a % (2 * math.pi) for a in angles)
    for i in range(n_curve):
        a1 = angles_norm[i]
        a2 = angles_norm[(i + 1) % n_curve]
        diff = (a2 - a1) % (2 * math.pi)
        if abs(diff - expected_spacing) > angle_tol:
            return None

    mat = _dominant_material(solid.sides)

    return CylinderRec(
        center=tuple(float(c) for c in emit_center.tolist()),
        radius=final_radius,
        height=height,
        segments=n_curve,
        axis=axis_name,
        material=mat,
    )


# ============================================================================
# Rotated cylinder recognizer (standalone, Q2)
# ============================================================================

def recognize_cylinder_rotated(solid) -> Optional[CylinderRec]:
    """Recognize a rotated (non-axis-aligned) cylinder brush.

    A rotated cylinder built via ConvexHull has many triangulated faces
    (typically 44+ for a 12-segment cylinder). We detect it by:
    1. Computing all face normals
    2. Finding the dominant axis direction via cross products
    3. Projecting normals onto the perpendicular plane
    4. Checking angular spacing + LS fit

    Returns CylinderRec with axis set to closest standard axis, or None.
    """
    import math
    import numpy as np

    deps = _get_deps()
    _side_normal_robust = deps['_side_normal_robust']
    _dominant_material = deps['_dominant_material']

    n_sides = len(solid.sides)
    if n_sides < 14:  # rotated cylinders have many triangulated faces
        return None

    # Collect all face normals
    normals = []
    for side in solid.sides:
        n = _side_normal_robust(side)
        if n is not None:
            normals.append(n)

    if len(normals) < 12:
        return None

    # Estimate the extrusion axis from cross products
    axis_candidates = []
    for i in range(min(len(normals), 20)):
        for j in range(i + 1, min(len(normals), 20)):
            n1 = normals[i]
            n2 = normals[j]
            cx = n1[1] * n2[2] - n1[2] * n2[1]
            cy = n1[2] * n2[0] - n1[0] * n2[2]
            cz = n1[0] * n2[1] - n1[1] * n2[0]
            cl = math.sqrt(cx*cx + cy*cy + cz*cz)
            if cl > 0.1:
                axis_candidates.append((cx/cl, cy/cl, cz/cl))

    if not axis_candidates:
        return None

    # Find the dominant axis direction by clustering
    best_axis = None
    best_count = 0
    for ref in axis_candidates[:15]:
        count = 0
        for ac in axis_candidates:
            dot = ref[0]*ac[0] + ref[1]*ac[1] + ref[2]*ac[2]
            if abs(dot) > 0.92:
                count += 1
        if count > best_count:
            best_count = count
            # Normalize sign
            max_c = max(abs(ref[0]), abs(ref[1]), abs(ref[2]))
            if abs(ref[0]) == max_c:
                sign = 1 if ref[0] > 0 else -1
            elif abs(ref[1]) == max_c:
                sign = 1 if ref[1] > 0 else -1
            else:
                sign = 1 if ref[2] > 0 else -1
            best_axis = (ref[0]*sign, ref[1]*sign, ref[2]*sign)

    if best_axis is None or best_count < 6:
        return None

    ax, ay, az = best_axis
    abs_ax, abs_ay, abs_az = abs(ax), abs(ay), abs(az)
    max_comp = max(abs_ax, abs_ay, abs_az)

    # If axis is very close to x/y/z, let the standard recognizer handle it
    if max_comp > 0.99:
        return None

    # Build 2D basis on the perpendicular plane
    if abs_ax < 0.9:
        e1 = np.cross(np.array(best_axis), np.array([1.0, 0.0, 0.0]))
    elif abs_ay < 0.9:
        e1 = np.cross(np.array(best_axis), np.array([0.0, 1.0, 0.0]))
    else:
        e1 = np.cross(np.array(best_axis), np.array([0.0, 0.0, 1.0]))
    e1_norm = np.linalg.norm(e1)
    if e1_norm < 1e-9:
        return None
    e1 = e1 / e1_norm
    e2 = np.cross(np.array(best_axis), e1)

    # Project all face normals onto the perpendicular plane and compute 2D angles
    face_data = []
    for side in solid.sides:
        n = _side_normal_robust(side)
        if n is None:
            continue
        n_arr = np.array([n[0], n[1], n[2]])
        proj_e1 = float(np.dot(n_arr, e1))
        proj_e2 = float(np.dot(n_arr, e2))
        # Skip faces whose normal is mostly along the axis (caps)
        axis_component = abs(float(np.dot(n_arr, np.array(best_axis))))
        if axis_component > 0.9:
            continue
        angle = math.atan2(proj_e2, proj_e1) % (2 * math.pi)
        # Compute plane_d — handle both RichSide (p1/p2/p3) and Side (plane.p1)
        if hasattr(side, 'p1'):
            p1 = side.p1
        elif hasattr(side, 'plane') and side.plane:
            p1 = side.plane.p1
        else:
            continue
        d = n[0]*float(p1[0]) + n[1]*float(p1[1]) + n[2]*float(p1[2])
        face_data.append((angle, d, n))

    if len(face_data) < CYL_MIN_SEGMENTS:
        return None

    # Try to find a regular N-gon subset using outlier removal.
    # The face_data may include non-cylinder faces (parent box walls), so
    # we need to try different subsets and validate with LS fit.
    # Convert face_data to (normal, plane_d) items for _cylinder_remove_outliers
    boundary_items = [(fd[2], fd[1]) for fd in face_data]  # (normal, d)

    # Use perp_axes = [0, 1] since we're working in the 2D (e1, e2) basis.
    # But _cylinder_remove_outliers expects perp_axes to index into the normal
    # tuple. We need to project the normals onto e1/e2 first, then pass
    # 2D normals.
    items_2d = []
    for fd in face_data:
        n_arr = np.array(fd[2])
        n_2d = (float(np.dot(n_arr, e1)), float(np.dot(n_arr, e2)), 0.0)
        items_2d.append((n_2d, fd[1]))

    chosen, N = _cylinder_remove_outliers(items_2d, [0, 1])
    if chosen is None:
        # Fallback: greedy picker with LS validation (handles clean ConvexHull output)
        items_2d.sort(key=lambda x: math.atan2(x[0][1], x[0][0]))
        n_count = len(items_2d)
        for N_try in range(min(n_count, CYL_MAX_SEGMENTS), CYL_MIN_SEGMENTS - 1, -1):
            expected_spacing = 2 * math.pi / N_try
            angle_tol = math.radians(CYL_ANGLE_TOL_DEG)
            for start_idx in range(n_count):
                picked = [items_2d[start_idx]]
                picked_angles = [math.atan2(items_2d[start_idx][0][1], items_2d[start_idx][0][0])]
                for k in range(1, N_try):
                    expected_ang = (picked_angles[0] + k * expected_spacing) % (2 * math.pi)
                    best_j = None
                    best_diff = float('inf')
                    for j in range(n_count):
                        if j == start_idx:
                            continue
                        ang_j = math.atan2(items_2d[j][0][1], items_2d[j][0][0])
                        diff = abs((ang_j - expected_ang + math.pi) % (2 * math.pi) - math.pi)
                        if diff < angle_tol and diff < best_diff:
                            if any(abs(ang_j - pa) < 1e-6 for pa in picked_angles):
                                continue
                            best_j = j
                            best_diff = diff
                    if best_j is None:
                        break
                    picked.append(items_2d[best_j])
                    picked_angles.append(math.atan2(items_2d[best_j][0][1], items_2d[best_j][0][0]))
                if len(picked) == N_try:
                    fit = _cylinder_fit_subset(picked, [0, 1], N_try, math, np)
                    if fit is not None:
                        chosen = picked
                        N = N_try
                        break
            if chosen is not None:
                break

    if chosen is None:
        return None

    # LS fit in 2D using the chosen subset.
    # The chosen items have 2D-projected normals (n·e1, n·e2, 0.0),
    # so we use n[0] and n[1] directly (no re-projection needed).
    N = len(chosen)
    if N < CYL_MIN_SEGMENTS:
        return None

    A = np.zeros((N, 3))
    b = np.zeros(N)
    for i, (n, d) in enumerate(chosen):
        A[i, 0] = n[0]  # = n·e1
        A[i, 1] = n[1]  # = n·e2
        A[i, 2] = 1.0
        b[i] = d

    sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    cx_2d, cy_2d, s_chord = sol
    r_chord = abs(s_chord)
    if r_chord < 1.0:
        return None

    predicted = A @ sol
    residual_errs = np.abs(predicted - b)
    r_tol = max(CYL_CHORD_TOL_ABS, CYL_CHORD_TOL_FRAC * r_chord)
    residual_max = float(np.max(residual_errs))
    if residual_max > r_tol:
        return None

    R = r_chord / math.cos(math.pi / N)
    if R < 1.0:
        return None

    # Recover center and height
    center_3d = cx_2d * e1 + cy_2d * e2

    # Compute height from actual vertex projections onto the axis.
    deps2 = _get_deps()
    _np_pt = deps2['_np_pt']
    all_pts = []
    for side in solid.sides:
        if hasattr(side, 'p1'):
            for p in [side.p1, side.p2, side.p3]:
                all_pts.append(_np_pt(p))
        elif hasattr(side, 'plane') and side.plane:
            for p in [side.plane.p1, side.plane.p2, side.plane.p3]:
                all_pts.append(_np_pt(p))
    if not all_pts:
        return None

    axis_arr = np.array(best_axis)
    axis_vals = [float(np.dot(p if isinstance(p, np.ndarray) else _np_pt(p), axis_arr))
                 for p in all_pts]
    z_lo = min(axis_vals)
    z_hi = max(axis_vals)
    height = z_hi - z_lo
    if height < 1.0:
        return None

    # Determine closest axis and compute Euler angles
    if abs_ax >= abs_ay and abs_ax >= abs_az:
        axis_name = "x"
        ry = math.degrees(math.asin(max(-1, min(1, -az))))
        cos_ry = math.cos(math.radians(ry))
        if abs(cos_ry) > 1e-6:
            rz = math.degrees(math.atan2(ay, ax / cos_ry if abs(ax) > 1e-9 else cos_ry))
        else:
            rz = 0.0
        angle_tuple = (0.0, ry, rz)
    elif abs_ay >= abs_az:
        axis_name = "y"
        rx = math.degrees(math.asin(max(-1, min(1, az))))
        rz = math.degrees(math.asin(max(-1, min(1, ax))))
        angle_tuple = (rx, 0.0, rz)
    else:
        axis_name = "z"
        ry = math.degrees(math.asin(max(-1, min(1, ax))))
        cos_ry = math.cos(math.radians(ry))
        if abs(cos_ry) > 1e-6:
            rx = math.degrees(math.atan2(-ay, az / cos_ry if abs(az) > 1e-9 else cos_ry))
        else:
            rx = 0.0
        angle_tuple = (rx, ry, 0.0)

    # Compute emit center: the start cap center.
    center_param = float(np.dot(center_3d, axis_arr))
    emit_center = center_3d + axis_arr * (z_lo - center_param)
    emit_center = [0.0 if abs(c) < 1e-9 else float(c) for c in emit_center]

    mat = _dominant_material(solid.sides)

    return CylinderRec(
        center=tuple(emit_center),
        radius=float(R),
        height=float(height),
        segments=N,
        axis=axis_name,
        material=mat,
        angle=angle_tuple,
    )


# ============================================================================
# Cylinder cutter helpers (for subtract recognition)
# ============================================================================

def _cylinder_axis_candidates(non_axis_faces):
    """Group non-axis faces by their common zero-axis (cylinder axis candidate)."""
    by_axis = {0: [], 1: [], 2: []}
    for f in non_axis_faces:
        n = f.normal
        for axis_idx in range(3):
            if abs(n[axis_idx]) < 0.05:
                by_axis[axis_idx].append(f)
    return by_axis


def _cylinder_cluster_dedup(boundary, parent_min, parent_max, est_center=None):
    """Deduplicate boundary faces by sign-canonical plane.

    Returns list of (outward_normal, plane_d) tuples. For each canonical
    direction, picks the LARGEST d as "direct" and the SMALLEST d as "flipped".
    """
    canonical = {}
    for f in boundary:
        n = f.normal
        if not f.points:
            continue
        p = f.points[0]
        d = sum(n[i] * float(p[i]) for i in range(3))
        sign = 1.0
        for c in n:
            if abs(c) > 1e-6:
                sign = 1.0 if c > 0 else -1.0
                break
        cn = tuple(round(c * sign, 1) for c in n)
        cd_val = round(d * sign, 1)
        key = (cn, cd_val)
        if key not in canonical:
            canonical[key] = (tuple(c * sign for c in n), d * sign)

    by_direction = {}
    for (cn, cd_val), (canon_n, canon_d) in canonical.items():
        if cn not in by_direction:
            by_direction[cn] = []
        by_direction[cn].append((canon_d, canon_n))

    result = []
    for cn, entries in by_direction.items():
        entries.sort(key=lambda x: -x[0])
        if len(entries) >= 1:
            canon_d, canon_n = entries[0]
            result.append((canon_n, canon_d))
        if len(entries) >= 2:
            canon_d, canon_n = entries[-1]
            result.append((tuple(-c for c in canon_n), -canon_d))
    return result


def _cylinder_fit_subset(items, perp_axes, N, math, np):
    """Try to fit a cylinder model to a subset of (normal, plane_d) items."""
    if len(items) < N:
        return None
    A = np.zeros((N, 3))
    b = np.zeros(N)
    for i, (n, d) in enumerate(items[:N]):
        A[i, 0] = n[perp_axes[0]]
        A[i, 1] = n[perp_axes[1]]
        A[i, 2] = 1.0
        b[i] = d
    sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    cx, cy, s_chord = sol
    r_chord = abs(s_chord)
    if r_chord < 1.0:
        return None
    predicted = A @ sol
    residual_errs = np.abs(predicted - b)
    r_tol = max(CYL_CHORD_TOL_ABS, CYL_CHORD_TOL_FRAC * r_chord)
    residual_max = float(np.max(residual_errs))
    if residual_max > r_tol:
        return None
    return (float(cx), float(cy), float(r_chord), residual_max, r_tol)


def _cylinder_try_spacing(normals, perp_axes, N=None):
    """Check if normals are evenly spaced around their perpendicular plane."""
    n_count = len(normals)
    if N is None:
        candidate_Ns = range(min(n_count, CYL_MAX_SEGMENTS), CYL_MIN_SEGMENTS - 1, -1)
    else:
        candidate_Ns = [N]

    angles = [math.atan2(n[perp_axes[1]], n[perp_axes[0]]) for n in normals]
    angles_norm = sorted(a % (2 * math.pi) for a in angles)
    angle_tol = math.radians(CYL_ANGLE_TOL_DEG)

    for try_N in candidate_Ns:
        if try_N < CYL_MIN_SEGMENTS or try_N > CYL_MAX_SEGMENTS:
            continue
        if try_N > n_count:
            continue
        expected_spacing = 2 * math.pi / try_N
        if try_N == n_count:
            ok = True
            for i in range(try_N):
                a1 = angles_norm[i]
                a2 = angles_norm[(i + 1) % try_N]
                diff = (a2 - a1) % (2 * math.pi)
                if abs(diff - expected_spacing) > angle_tol:
                    ok = False
                    break
            if ok:
                return (True, angles_norm, try_N)
    return (False, angles_norm, N if N else n_count)


def _cylinder_remove_outliers(boundary_items, perp_axes, target_N=None,
                               est_center_3d=None, parent_min=None, parent_max=None):
    """Greedy outlier removal with LS validation. Tries largest N first."""
    if len(boundary_items) < CYL_MIN_SEGMENTS:
        return None, 0

    items_with_angle = []
    for n, d in boundary_items:
        ang = math.atan2(n[perp_axes[1]], n[perp_axes[0]]) % (2 * math.pi)
        items_with_angle.append((ang, n, d))
    items_with_angle.sort()

    max_N = min(len(boundary_items), CYL_MAX_SEGMENTS)
    if target_N is None:
        candidate_Ns = range(max_N, CYL_MIN_SEGMENTS - 1, -1)
    else:
        candidate_Ns = [target_N]

    best_subset = None
    best_N = 0
    best_residual = float('inf')

    for N in candidate_Ns:
        if N < CYL_MIN_SEGMENTS or N > CYL_MAX_SEGMENTS:
            continue
        if N > len(boundary_items):
            continue
        expected_spacing = 2 * math.pi / N
        angle_tol = math.radians(CYL_ANGLE_TOL_DEG)

        for start_idx in range(len(items_with_angle)):
            picked = [(items_with_angle[start_idx][1], items_with_angle[start_idx][2])]
            picked_angles = [items_with_angle[start_idx][0]]
            for k in range(1, N):
                expected_ang = (picked_angles[0] + k * expected_spacing) % (2 * math.pi)
                best = None
                best_diff = float('inf')
                for j in range(len(items_with_angle)):
                    if j == start_idx:
                        continue
                    ang = items_with_angle[j][0]
                    diff = abs((ang - expected_ang + math.pi) % (2 * math.pi) - math.pi)
                    if diff < angle_tol and diff < best_diff:
                        if any(abs(ang - pa) < 1e-6 for pa in picked_angles):
                            continue
                        best = j
                        best_diff = diff
                if best is None:
                    break
                picked.append((items_with_angle[best][1], items_with_angle[best][2]))
                picked_angles.append(items_with_angle[best][0])
            if len(picked) == N:
                A = np.zeros((N, 3))
                b = np.zeros(N)
                for i, (n, d) in enumerate(picked):
                    A[i, 0] = n[perp_axes[0]]
                    A[i, 1] = n[perp_axes[1]]
                    A[i, 2] = 1.0
                    b[i] = d
                sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
                r_chord = abs(sol[2])
                if r_chord < 1.0:
                    continue
                predicted = A @ sol
                residual_errs = np.abs(predicted - b)
                r_tol = max(CYL_CHORD_TOL_ABS, CYL_CHORD_TOL_FRAC * r_chord)
                residual_max = float(np.max(residual_errs))
                if residual_max > r_tol:
                    continue
                if best_subset is None or N > best_N or (N == best_N and residual_max < best_residual):
                    best_subset = picked
                    best_N = N
                    best_residual = residual_max

    if best_subset is not None:
        return best_subset, best_N
    return None, 0


def _try_cylinder_multi_cluster(axis_faces, axis_idx, perp_axes, axis_name,
                                  parent_min, parent_max,
                                  cutter_min, cutter_max, interior_axis_faces,
                                  math, np):
    """Try to fit a cylinder by clustering d values per angle."""
    deps = _get_deps()
    _faces_adjacent_to_gap = deps['_faces_adjacent_to_gap']
    _axis_of_normal = deps['_axis_of_normal']
    _axis_index_of = deps['_axis_index_of']

    canonical = {}
    for f in axis_faces:
        n = f.normal
        if not f.points:
            continue
        p = f.points[0]
        d = sum(n[i] * float(p[i]) for i in range(3))
        sign = 1.0
        for c in n:
            if abs(c) > 1e-6:
                sign = 1.0 if c > 0 else -1.0
                break
        cn = tuple(round(c * sign, 1) for c in n)
        cd_val = round(d * sign, 1)
        key = (cn, cd_val)
        if key not in canonical:
            canonical[key] = (tuple(c * sign for c in n), d * sign)

    by_direction = {}
    for (cn, cd_val), (canon_n, canon_d) in canonical.items():
        if cn not in by_direction:
            by_direction[cn] = []
        by_direction[cn].append((canon_d, canon_n))

    if len(by_direction) < CYL_MIN_SEGMENTS // 2:
        return None

    for cn in by_direction:
        by_direction[cn].sort(key=lambda x: -x[0])

    max_entries = max(len(entries) for entries in by_direction.values())

    first_cn = sorted(by_direction.keys())[0]
    first_entries = by_direction[first_cn]
    possible_pairings = []
    for i in range(len(first_entries)):
        for j in range(i + 1, len(first_entries)):
            d_diff = first_entries[i][0] - first_entries[j][0]
            if d_diff > 1.0:
                possible_pairings.append((d_diff, i, j))

    best_result = None

    for d_diff, _, _ in sorted(possible_pairings, key=lambda x: abs(x[0])):
        s_estimate = d_diff / 2
        if s_estimate < 1.0:
            continue

        direction_list = sorted(by_direction.keys())
        valid_pairs_per_dir = []
        for cn in direction_list:
            entries = by_direction[cn]
            valid = []
            for i in range(len(entries)):
                for j in range(i + 1, len(entries)):
                    dd = entries[i][0] - entries[j][0]
                    if abs(dd - d_diff) < max(d_diff * 0.2, 5.0):
                        d_sum = abs(entries[i][0]) + abs(entries[j][0])
                        valid.append((i, j, d_sum))
            valid_pairs_per_dir.append(valid)

        for prefer_large in [True, False]:
            subset = []
            for cn, valid in zip(direction_list, valid_pairs_per_dir):
                if not valid:
                    continue
                if prefer_large:
                    best = max(valid, key=lambda x: x[2])
                else:
                    best = min(valid, key=lambda x: x[2])
                i, j, _ = best
                entries = by_direction[cn]
                d_direct, n_direct = entries[i]
                d_flipped, n_flipped = entries[j]
                subset.append((n_direct, d_direct))
                subset.append((tuple(-c for c in n_flipped), -d_flipped))

            if len(subset) < CYL_MIN_SEGMENTS:
                continue

            normals = [it[0] for it in subset]
            ok, angles, N = _cylinder_try_spacing(normals, perp_axes)
            if not ok:
                chosen, N = _cylinder_remove_outliers(subset, perp_axes)
                if chosen is None:
                    continue
                subset = chosen
                normals = [it[0] for it in subset]

            fit = _cylinder_fit_subset(subset, perp_axes, N, math, np)
            if fit is None:
                continue

            cx, cy, r_chord, residual_max, r_tol = fit
            R = r_chord / math.cos(math.pi / N)
            if R < 1.0:
                continue

            cap_axis_vals = []
            if interior_axis_faces is not None:
                gap_axis = _faces_adjacent_to_gap(interior_axis_faces, cutter_min, cutter_max)
                for f in gap_axis:
                    ax = _axis_of_normal(f.normal)
                    if ax is None:
                        continue
                    if _axis_index_of(ax) != axis_idx:
                        continue
                    if not f.points:
                        continue
                    cap_axis_vals.append(float(f.points[0][axis_idx]))
            if len(cap_axis_vals) >= 2:
                z_lo, z_hi = min(cap_axis_vals), max(cap_axis_vals)
                height = z_hi - z_lo
            else:
                height = cutter_max[axis_idx] - cutter_min[axis_idx]
                z_lo = cutter_min[axis_idx]
            if height < 1.0:
                continue

            emit_center = [0.0, 0.0, 0.0]
            emit_center[perp_axes[0]] = cx
            emit_center[perp_axes[1]] = cy
            emit_center[axis_idx] = z_lo
            emit_center = [0.0 if abs(c) < 1e-9 else c for c in emit_center]

            result = {
                'cx': float(cx),
                'cy': float(cy),
                'r_chord': float(r_chord),
                'R': float(R),
                'N': N,
                'residual_max': residual_max,
                'cutter': CylinderCutter(
                    center=tuple(emit_center),
                    radius=float(R),
                    height=float(height),
                    segments=N,
                    axis=axis_name,
                ),
            }
            if best_result is None or result['residual_max'] < best_result['residual_max']:
                best_result = result

    return best_result


def _try_cylinder_with_center(axis_faces, axis_idx, perp_axes, axis_name,
                                est_center_3d, parent_min, parent_max,
                                cutter_min, cutter_max, interior_axis_faces,
                                math, np):
    """Try to fit a cylinder using the given est_center for dedup."""
    deps = _get_deps()
    _faces_adjacent_to_gap = deps['_faces_adjacent_to_gap']
    _axis_of_normal = deps['_axis_of_normal']
    _axis_index_of = deps['_axis_index_of']

    deduped = _cylinder_cluster_dedup(axis_faces, parent_min, parent_max,
                                        est_center=est_center_3d)
    if len(deduped) < CYL_MIN_SEGMENTS:
        return None

    normals = [it[0] for it in deduped]
    plane_ds = [it[1] for it in deduped]

    ok, angles, N = _cylinder_try_spacing(normals, perp_axes)
    if ok:
        chosen_items = list(zip(normals, plane_ds))
    else:
        chosen_items, N = _cylinder_remove_outliers(deduped, perp_axes)
        if chosen_items is None:
            return None
        normals = [it[0] for it in chosen_items]
        plane_ds = [it[1] for it in chosen_items]

    A = np.zeros((N, 3))
    b = np.zeros(N)
    for i, (n, d) in enumerate(zip(normals, plane_ds)):
        A[i, 0] = n[perp_axes[0]]
        A[i, 1] = n[perp_axes[1]]
        A[i, 2] = 1.0
        b[i] = d
    sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    cx, cy, s_chord = sol
    r_chord = abs(s_chord)
    if r_chord < 1.0:
        return None

    predicted = A @ sol
    residual_errs = np.abs(predicted - b)
    r_tol = max(CYL_CHORD_TOL_ABS, CYL_CHORD_TOL_FRAC * r_chord)
    residual_max = float(np.max(residual_errs))
    if residual_max > r_tol:
        return None

    R = r_chord / math.cos(math.pi / N)
    if R < 1.0:
        return None

    cap_axis_vals = []
    if interior_axis_faces is not None:
        gap_axis = _faces_adjacent_to_gap(interior_axis_faces, cutter_min, cutter_max)
        for f in gap_axis:
            ax = _axis_of_normal(f.normal)
            if ax is None:
                continue
            if _axis_index_of(ax) != axis_idx:
                continue
            if not f.points:
                continue
            cap_axis_vals.append(float(f.points[0][axis_idx]))
    if len(cap_axis_vals) >= 2:
        z_lo, z_hi = min(cap_axis_vals), max(cap_axis_vals)
        height = z_hi - z_lo
    else:
        height = cutter_max[axis_idx] - cutter_min[axis_idx]
        z_lo = cutter_min[axis_idx]
    if height < 1.0:
        return None

    emit_center = [0.0, 0.0, 0.0]
    emit_center[perp_axes[0]] = cx
    emit_center[perp_axes[1]] = cy
    emit_center[axis_idx] = z_lo
    emit_center = [0.0 if abs(c) < 1e-9 else c for c in emit_center]

    return {
        'cx': float(cx),
        'cy': float(cy),
        'r_chord': float(r_chord),
        'R': float(R),
        'N': N,
        'residual_max': residual_max,
        'cutter': CylinderCutter(
            center=tuple(emit_center),
            radius=float(R),
            height=float(height),
            segments=N,
            axis=axis_name,
        ),
    }


def _try_cylinder_cutter(non_axis_faces, gap_min, gap_max,
                          fragments=None, parent_min=None, parent_max=None,
                          interior_axis_faces=None):
    """Try to classify the gap as one or more cylinder cutters.

    Multi-cylinder support: uses RANSAC-style iterative extraction.
    Returns a list of CylinderCutter instances (possibly empty).
    """
    deps = _get_deps()
    _compute_cutter_aabb_from_cavity_walls = deps['_compute_cutter_aabb_from_cavity_walls']
    _compute_cutter_aabb_from_faces = deps['_compute_cutter_aabb_from_faces']

    if len(non_axis_faces) < CYL_MIN_SEGMENTS:
        return []

    if fragments is not None and parent_min is not None and parent_max is not None:
        cutter_aabb = _compute_cutter_aabb_from_cavity_walls(
            fragments, parent_min, parent_max, non_axis_faces)
    else:
        cutter_aabb = _compute_cutter_aabb_from_faces(non_axis_faces)
    if cutter_aabb is None:
        return []
    cutter_min, cutter_max = cutter_aabb

    boundary = list(non_axis_faces)
    by_axis = _cylinder_axis_candidates(boundary)

    parent_center_3d = ((parent_min[0] + parent_max[0]) / 2,
                        (parent_min[1] + parent_max[1]) / 2,
                        (parent_min[2] + parent_max[2]) / 2) if parent_min else (0, 0, 0)
    cutter_center_3d = ((cutter_min[0] + cutter_max[0]) / 2,
                        (cutter_min[1] + cutter_max[1]) / 2,
                        (cutter_min[2] + cutter_max[2]) / 2) if cutter_aabb else None

    all_cutters = []

    tried_axes = sorted(by_axis.keys(), key=lambda a: -len(by_axis[a]))
    for axis_idx in tried_axes:
        axis_faces = by_axis[axis_idx]
        if len(axis_faces) < CYL_MIN_SEGMENTS:
            continue
        axis_name = 'xyz'[axis_idx]
        perp_axes = [i for i in range(3) if i != axis_idx]

        remaining = list(axis_faces)
        while len(remaining) >= CYL_MIN_SEGMENTS:
            best_result = None
            candidate_centers = [parent_center_3d]
            if cutter_center_3d is not None and any(
                abs(cutter_center_3d[i] - parent_center_3d[i]) > 1.0 for i in range(3)
            ):
                candidate_centers.append(cutter_center_3d)

            if all_cutters:
                last_cutter = all_cutters[-1]
                reflected_center = tuple(
                    2 * parent_center_3d[i] - last_cutter.center[i]
                    for i in range(3)
                )
                candidate_centers.append(reflected_center)

            for est_center_3d in candidate_centers:
                result = _try_cylinder_with_center(
                    remaining, axis_idx, perp_axes, axis_name,
                    est_center_3d, parent_min, parent_max,
                    cutter_min, cutter_max, interior_axis_faces,
                    math, np)

                if result is None:
                    result = _try_cylinder_multi_cluster(
                        remaining, axis_idx, perp_axes, axis_name,
                        parent_min, parent_max,
                        cutter_min, cutter_max, interior_axis_faces,
                        math, np)

                if result is not None:
                    fit_cx = result['cx']
                    fit_cy = result['cy']
                    refined_center = [0.0, 0.0, 0.0]
                    refined_center[perp_axes[0]] = fit_cx
                    refined_center[perp_axes[1]] = fit_cy
                    refined_center[axis_idx] = est_center_3d[axis_idx]
                    refined_center = tuple(refined_center)
                    if (abs(refined_center[0] - est_center_3d[0]) > 1.0 or
                        abs(refined_center[1] - est_center_3d[1]) > 1.0 or
                        abs(refined_center[2] - est_center_3d[2]) > 1.0):
                        refined_result = _try_cylinder_with_center(
                            remaining, axis_idx, perp_axes, axis_name,
                            refined_center, parent_min, parent_max,
                            cutter_min, cutter_max, interior_axis_faces,
                            math, np)
                        if refined_result is not None and (
                            best_result is None or
                            refined_result['residual_max'] < best_result['residual_max']
                        ):
                            best_result = refined_result
                    if best_result is None:
                        best_result = result
                    elif result['residual_max'] < best_result['residual_max']:
                        best_result = result

            if best_result is None:
                break

            cx = best_result['cx']
            cy = best_result['cy']
            s_chord = best_result['r_chord']
            N = best_result['N']
            R = best_result['R']
            r_tol = max(CYL_CHORD_TOL_ABS, CYL_CHORD_TOL_FRAC * s_chord)
            spatial_tol = max(R * 2.0, 32.0)

            inliers = []
            outliers = []
            for f in remaining:
                n = f.normal
                if not f.points:
                    outliers.append(f)
                    continue
                p = f.points[0]
                d = sum(n[i] * float(p[i]) for i in range(3))

                sign = 1.0
                for c in n:
                    if abs(c) > 1e-6:
                        sign = 1.0 if c > 0 else -1.0
                        break
                n_canon = tuple(c * sign for c in n)
                d_canon = d * sign

                predicted_pos = n_canon[perp_axes[0]] * cx + n_canon[perp_axes[1]] * cy + s_chord
                predicted_neg = n_canon[perp_axes[0]] * cx + n_canon[perp_axes[1]] * cy - s_chord
                resid_pos = abs(predicted_pos - d_canon)
                resid_neg = abs(predicted_neg - d_canon)
                resid = min(resid_pos, resid_neg)

                if resid <= r_tol:
                    if f.points:
                        pts = f.points
                        cent_x = sum(float(p[perp_axes[0]]) for p in pts) / len(pts)
                        cent_y = sum(float(p[perp_axes[1]]) for p in pts) / len(pts)
                        dist = math.sqrt((cent_x - cx)**2 + (cent_y - cy)**2)
                        if dist > spatial_tol:
                            outliers.append(f)
                            continue
                    inliers.append(f)
                else:
                    outliers.append(f)

            if len(inliers) < CYL_MIN_SEGMENTS:
                break

            all_cutters.append(best_result['cutter'])
            remaining = outliers

    # If no axis-aligned cylinder was found, try the general (rotated) case.
    # The extrusion axis is estimated from cross products of chord plane normals.
    if not all_cutters and len(non_axis_faces) >= CYL_MIN_SEGMENTS:
        rotated_cutter = _try_cylinder_rotated(non_axis_faces, gap_min, gap_max,
                                                fragments, parent_min, parent_max,
                                                interior_axis_faces)
        if rotated_cutter is not None:
            all_cutters.append(rotated_cutter)

    return all_cutters


def _try_cylinder_rotated(non_axis_faces, gap_min, gap_max,
                           fragments=None, parent_min=None, parent_max=None,
                           interior_axis_faces=None):
    """Try to detect a rotated (non-axis-aligned) cylinder cutter.

    Estimates the extrusion axis from cross products of chord plane normals,
    then projects all normals onto the perpendicular plane and runs the
    standard angular spacing + LS fit.

    Returns a CylinderCutter with the axis set to the closest axis
    and the angle stored in... well, CylinderCutter doesn't currently
    have an angle field. For now, we return None if the axis is not
    close to x/y/z, and only handle the case where the rotation is
    a single-axis tilt (which can be represented as angle= on a
    standard axis).

    TODO: Add angle field to CylinderCutter for full Q2 support.
    """
    import math
    import numpy as np

    if len(non_axis_faces) < CYL_MIN_SEGMENTS:
        return None

    # Step 1: Collect all outward normals from non-axis faces.
    # CRITICAL: Filter to only include faces that are likely cylinder side faces.
    # Fragment faces include parent box walls (axis-aligned) and cylinder side faces
    # (non-axis-aligned). The cross-product axis estimation only works on cylinder
    # side faces — mixing in box wall faces produces wrong axis directions.
    normals = []
    for f in non_axis_faces:
        if f.normal and f.points:
            n = f.normal
            nl = math.sqrt(n[0]**2 + n[1]**2 + n[2]**2)
            if nl > 1e-9:
                n_unit = (n[0]/nl, n[1]/nl, n[2]/nl)
                # Skip axis-aligned faces (box walls) — they're not cylinder side faces.
                # Use 0.99 threshold to keep cylinder side faces that are nearly axis-aligned
                # due to small tilt angles.
                if abs(n_unit[0]) > 0.99 or abs(n_unit[1]) > 0.99 or abs(n_unit[2]) > 0.99:
                    continue
                normals.append(n_unit)

    if len(normals) < CYL_MIN_SEGMENTS:
        return None

    # Step 2: Estimate the extrusion axis from cross products.
    # The extrusion axis is perpendicular to ALL chord plane normals.
    # Take pairs of normals and compute their cross product — the result
    # should be parallel to the extrusion axis.
    axis_candidates = []
    for i in range(min(len(normals), 12)):  # limit pairs to avoid O(n^2)
        for j in range(i + 1, min(len(normals), 12)):
            n1 = normals[i]
            n2 = normals[j]
            # Cross product n1 × n2
            cx = n1[1] * n2[2] - n1[2] * n2[1]
            cy = n1[2] * n2[0] - n1[0] * n2[2]
            cz = n1[0] * n2[1] - n1[1] * n2[0]
            cl = math.sqrt(cx*cx + cy*cy + cz*cz)
            if cl > 0.1:  # not parallel
                axis_candidates.append((cx/cl, cy/cl, cz/cl))

    if not axis_candidates:
        return None

    # Step 3: Find the dominant axis direction by clustering.
    # Group axis candidates by sign (two vectors that are negatives of each other
    # represent the same axis direction).
    # Use the first candidate as reference and find all that are parallel.
    best_axis = None
    best_count = 0
    for ref in axis_candidates[:10]:
        count = 0
        for ac in axis_candidates:
            dot = ref[0]*ac[0] + ref[1]*ac[1] + ref[2]*ac[2]
            if abs(dot) > 0.95:  # nearly parallel
                count += 1
        if count > best_count:
            best_count = count
            # Normalize sign so the dominant component is positive
            if max(abs(ref[0]), abs(ref[1]), abs(ref[2])) == abs(ref[0]):
                sign = 1 if ref[0] > 0 else -1
            elif max(abs(ref[0]), abs(ref[1]), abs(ref[2])) == abs(ref[1]):
                sign = 1 if ref[1] > 0 else -1
            else:
                sign = 1 if ref[2] > 0 else -1
            best_axis = (ref[0]*sign, ref[1]*sign, ref[2]*sign)

    if best_axis is None or best_count < CYL_MIN_SEGMENTS:
        return None

    # Step 4: Check if the axis is close to x, y, or z.
    # If so, we can use the existing axis-aligned path with the right axis.
    ax, ay, az = best_axis
    abs_ax, abs_ay, abs_az = abs(ax), abs(ay), abs(az)
    max_comp = max(abs_ax, abs_ay, abs_az)

    # If the axis is very close to x/y/z, the axis-aligned path should have found it.
    # Use a tighter threshold (0.999) so that small tilts (7°+) are still detected
    # as "rotated" rather than being rejected as "axis-aligned".
    if max_comp > 0.999:
        return None  # axis-aligned — let the main path handle it

    # Step 5: Build a 2D basis on the perpendicular plane.
    # Find two perpendicular vectors e1, e2 that are both perpendicular to best_axis.
    if abs_ax < 0.9:
        e1 = np.cross(np.array(best_axis), np.array([1.0, 0.0, 0.0]))
    elif abs_ay < 0.9:
        e1 = np.cross(np.array(best_axis), np.array([0.0, 1.0, 0.0]))
    else:
        e1 = np.cross(np.array(best_axis), np.array([0.0, 0.0, 1.0]))
    e1 = e1 / np.linalg.norm(e1)
    e2 = np.cross(np.array(best_axis), e1)

    # Step 6: Project all face normals onto the (e1, e2) plane and
    # compute 2D angles.
    angles_2d = []
    face_data = []  # (face, angle_2d, d)
    for f in non_axis_faces:
        n = f.normal
        if not n or not f.points:
            continue
        n_arr = np.array([n[0], n[1], n[2]])
        # Project onto perpendicular plane
        proj_e1 = float(np.dot(n_arr, e1))
        proj_e2 = float(np.dot(n_arr, e2))
        angle = math.atan2(proj_e2, proj_e1) % (2 * math.pi)
        angles_2d.append(angle)

        # Compute plane_d
        p = f.points[0]
        d = sum(n[i] * float(p[i]) for i in range(3))
        face_data.append((f, angle, d))

    if len(face_data) < CYL_MIN_SEGMENTS:
        return None

    # Step 7: Project normals onto 2D and find regular N-gon subset.
    # Build 2D-projected items for the greedy picker.
    # Only include non-axis-aligned faces (cylinder side faces, not box walls).
    # Also store the original face reference so we can access its vertices
    # later for height computation.
    items_by_angle = {}  # rounded_angle -> list of (n_2d, d, face)
    for f in non_axis_faces:
        n = f.normal
        if not n or not f.points:
            continue
        n_arr = np.array([n[0], n[1], n[2]])
        nl = np.linalg.norm(n_arr)
        if nl < 1e-9:
            continue
        n_arr = n_arr / nl
        # Skip axis-aligned faces (box walls)
        if abs(n_arr[0]) > 0.99 or abs(n_arr[1]) > 0.99 or abs(n_arr[2]) > 0.99:
            continue
        # Skip faces whose normal is mostly along the axis (caps)
        axis_component = abs(float(np.dot(n_arr, np.array(best_axis))))
        if axis_component > 0.9:
            continue
        proj_e1 = float(np.dot(n_arr, e1))
        proj_e2 = float(np.dot(n_arr, e2))
        n_2d = (proj_e1, proj_e2, 0.0)
        p = f.points[0]
        d = sum(n[i] * float(p[i]) for i in range(3))
        # Round angle to nearest 5° for grouping
        angle_deg = round(math.degrees(math.atan2(proj_e2, proj_e1)) / 5) * 5
        if angle_deg not in items_by_angle:
            items_by_angle[angle_deg] = []
        items_by_angle[angle_deg].append((n_2d, d, f))

    # For each angle, try ALL entries — the greedy picker will try each combination.
    # The cylinder side face has d = n·c + s_chord. Fragment interior faces at the
    # same angle have different d values. We need to try each one.
    items_2d = []
    for angle_deg in sorted(items_by_angle.keys()):
        for item in items_by_angle[angle_deg]:
            items_2d.append(item)

    if len(items_2d) < CYL_MIN_SEGMENTS:
        return None

    # Try outlier removal first, then greedy picker as fallback.
    # For the helper functions, strip the face reference (they only need n, d).
    # But keep the 3-tuple version in items_2d for height computation.
    items_2d_2 = [(n, d) for n, d, f in items_2d]
    chosen, N = _cylinder_remove_outliers(items_2d_2, [0, 1])
    if chosen is None:
        # Greedy picker with LS validation — handles duplicate angles by
        # trying all entries at each expected angle position.
        n_count = len(items_2d_2)
        for N_try in range(min(n_count, CYL_MAX_SEGMENTS), CYL_MIN_SEGMENTS - 1, -1):
            expected_spacing = 2 * math.pi / N_try
            angle_tol = math.radians(CYL_ANGLE_TOL_DEG)
            for start_idx in range(n_count):
                picked = [items_2d_2[start_idx]]
                picked_angles = [math.atan2(items_2d_2[start_idx][0][1], items_2d_2[start_idx][0][0])]
                for k in range(1, N_try):
                    expected_ang = (picked_angles[0] + k * expected_spacing) % (2 * math.pi)
                    candidates = []
                    for j in range(n_count):
                        if j == start_idx:
                            continue
                        ang_j = math.atan2(items_2d_2[j][0][1], items_2d_2[j][0][0])
                        diff = abs((ang_j - expected_ang + math.pi) % (2 * math.pi) - math.pi)
                        if diff < angle_tol:
                            if any(abs(ang_j - pa) < 1e-6 for pa in picked_angles):
                                continue
                            candidates.append((j, diff))
                    if not candidates:
                        break
                    best_j = None
                    best_fit_resid = float('inf')
                    for j, _ in candidates:
                        trial = picked + [items_2d_2[j]]
                        if len(trial) >= 3:
                            A_t = np.zeros((len(trial), 3))
                            b_t = np.zeros(len(trial))
                            for ii, (nn, dd) in enumerate(trial):
                                A_t[ii, 0] = nn[0]
                                A_t[ii, 1] = nn[1]
                                A_t[ii, 2] = 1.0
                                b_t[ii] = dd
                            sol_t, _, _, _ = np.linalg.lstsq(A_t, b_t, rcond=None)
                            predicted_t = A_t @ sol_t
                            resid_t = float(np.max(np.abs(predicted_t - b_t)))
                            if resid_t < best_fit_resid:
                                best_fit_resid = resid_t
                                best_j = j
                        elif best_j is None:
                            best_j = j
                    if best_j is None:
                        break
                    picked.append(items_2d_2[best_j])
                    picked_angles.append(math.atan2(items_2d_2[best_j][0][1], items_2d_2[best_j][0][0]))
                if len(picked) == N_try:
                    fit = _cylinder_fit_subset(picked, [0, 1], N_try, math, np)
                    if fit is not None:
                        chosen = picked
                        N = N_try
                        break
            if chosen is not None:
                break

    if chosen is None:
        return None

    # Map chosen 2-tuples back to 3-tuples to get face references for height.
    # Match by (n, d) pair using rounding.
    chosen_set = set()
    for n, d in chosen:
        chosen_set.add((round(n[0], 4), round(n[1], 4), round(d, 2)))
    chosen_3 = []
    for n, d, f in items_2d:
        key = (round(n[0], 4), round(n[1], 4), round(d, 2))
        if key in chosen_set:
            chosen_3.append((n, d, f))

    # LS fit in 2D — use n[0]/n[1] directly (already projected)
    N = len(chosen)
    A = np.zeros((N, 3))
    b = np.zeros(N)
    for i, (n, d) in enumerate(chosen):
        A[i, 0] = n[0]  # = n·e1
        A[i, 1] = n[1]  # = n·e2
        A[i, 2] = 1.0
        b[i] = d

    sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    cx_2d, cy_2d, s_chord = sol
    r_chord = abs(s_chord)
    if r_chord < 1.0:
        return None

    predicted = A @ sol
    residual_errs = np.abs(predicted - b)
    r_tol = max(CYL_CHORD_TOL_ABS, CYL_CHORD_TOL_FRAC * r_chord)
    residual_max = float(np.max(residual_errs))
    if residual_max > r_tol:
        return None

    R = r_chord / math.cos(math.pi / N)
    if R < 1.0:
        return None

    # Recover 3D center
    center_3d = cx_2d * e1 + cy_2d * e2

    # Height from parent box extent along the closest axis, adjusted for tilt.
    # The cylinder was created with a specific height along the axis. If it
    # spans the full parent box on that axis, the height is:
    #   height = parent_extent / |axis_component|
    # This works because the axis component is cos(tilt_angle), so dividing
    # by it recovers the original extrusion distance.
    axis_arr = np.array(best_axis)
    if parent_min is not None and parent_max is not None:
        # Use the extent along the closest standard axis
        if abs_ax >= abs_ay and abs_ax >= abs_az:
            parent_extent = parent_max[0] - parent_min[0]
            axis_component = abs(ax)
        elif abs_ay >= abs_az:
            parent_extent = parent_max[1] - parent_min[1]
            axis_component = abs(ay)
        else:
            parent_extent = parent_max[2] - parent_min[2]
            axis_component = abs(az)
        if axis_component > 0.01:
            # The height is the pre-rotation extrusion distance, which equals
            # the parent box extent on the closest axis (when the cylinder
            # spans the full parent box, which is the common case for subtract).
            height = parent_extent
            # Snap to nearest grid multiple (8 HU) — Hammer maps use grid snapping
            height = round(height / 8.0) * 8.0
        else:
            height = parent_extent  # fallback for near-90° tilt
    else:
        # Fallback: project all face vertices onto axis
        axis_vals = []
        for f in non_axis_faces:
            if f.points:
                for p in f.points:
                    axis_vals.append(float(np.dot(np.array([float(p[0]), float(p[1]), float(p[2])]), axis_arr)))
        if not axis_vals:
            return None
        z_lo = min(axis_vals)
        z_hi = max(axis_vals)
        height = z_hi - z_lo
    if height < 1.0:
        return None

    # Determine closest axis and compute Euler angles (same as standalone)
    if abs_ax >= abs_ay and abs_ax >= abs_az:
        axis_name = "x"
        ry = math.degrees(math.asin(max(-1, min(1, -az))))
        cos_ry = math.cos(math.radians(ry))
        if abs(cos_ry) > 1e-6:
            rz = math.degrees(math.atan2(ay, ax / cos_ry if abs(ax) > 1e-9 else cos_ry))
        else:
            rz = 0.0
        angle_tuple = (0.0, ry, rz)
    elif abs_ay >= abs_az:
        axis_name = "y"
        rx = math.degrees(math.asin(max(-1, min(1, az))))
        rz = math.degrees(math.asin(max(-1, min(1, ax))))
        angle_tuple = (rx, 0.0, rz)
    else:
        axis_name = "z"
        ry = math.degrees(math.asin(max(-1, min(1, ax))))
        cos_ry = math.cos(math.radians(ry))
        if abs(cos_ry) > 1e-6:
            rx = math.degrees(math.atan2(-ay, az / cos_ry if abs(az) > 1e-9 else cos_ry))
        else:
            rx = 0.0
        angle_tuple = (rx, ry, 0.0)

    # Compute emit center: the start cap is at the axis position where the
    # cylinder center sits. center_3d is at axis_param=0 (on the perp plane).
    # The actual start cap is at axis_param = parent_param (the parent center's
    # projection onto the axis), assuming the cylinder is centered in the parent.
    if parent_min is not None and parent_max is not None:
        parent_center = np.array([
            (parent_min[0] + parent_max[0]) / 2,
            (parent_min[1] + parent_max[1]) / 2,
            (parent_min[2] + parent_max[2]) / 2,
        ])
    else:
        parent_center = np.array([0.0, 0.0, 0.0])

    parent_param = float(np.dot(parent_center, axis_arr))
    # center_3d is at axis_param=0, so the start cap is at center_3d + axis * parent_param
    emit_center = center_3d + axis_arr * parent_param
    emit_center = [0.0 if abs(c) < 1e-9 else float(c) for c in emit_center]

    return CylinderCutter(
        center=tuple(emit_center),
        radius=float(R),
        height=float(height),
        segments=N,
        axis=axis_name,
        angle=angle_tuple,
    )
