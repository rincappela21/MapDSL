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

_EXTRACT_UNBOUND = object()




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
    scale: tuple = None  # (sx, sy, sz) for elliptical cylinders, or None for circular
    shear: tuple = None  # (sxy, sxz, syx, syz, szx, szy) for sheared cylinders, or None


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
    scale: tuple = None  # (sx, sy, sz) for elliptical cutters, or None for circular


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

def _fit_axis_aligned_ellipse(points_2d, tol_frac=0.02, tol_abs=0.5):
    """Fit an axis-aligned ellipse to a set of 2D points.

    Solves the LS problem: minimize sum_i (A*x_i² + C*y_i² + D*x_i + E*y_i - 1)².
    The ellipse equation is A·(x + D/2A)² + C·(y + E/2C)² = 1 + D²/4A + E²/4C.
    Requires A > 0 and C > 0 (after sign canonicalization).

    Returns (cx, cy, a, b, residual_max) or None if the fit fails or
    the conic is not an ellipse.

    points_2d: list of (x, y) tuples, or Nx2 numpy array.
    """
    pts = np.array(points_2d, dtype=np.float64)
    if len(pts) < 5:
        return None
    # LS: minimize ||A·x² + C·y² + D·x + E·y - 1||²
    # The sign of the solution is ambiguous (we could equally solve
    # -A·x² - C·y² - D·x - E·y + 1 = 0). After solving, canonicalize
    # the sign so that A > 0 (then C > 0 follows for a true ellipse).
    A = np.column_stack([pts[:,0]**2, pts[:,1]**2, pts[:,0], pts[:,1]])
    b = np.ones(len(pts))
    sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    AA, CC, DD, EE = sol
    # Canonicalize sign: if A < 0, flip everything.
    # IMPORTANT: after flipping, the effective RHS changes from +1 to -1.
    # We track this with the `rhs` variable to compute R_sq correctly.
    rhs = 1.0  # original LS normalization: A·x² + C·y² + D·x + E·y = 1
    if AA < 0:
        AA, CC, DD, EE = -AA, -CC, -DD, -EE
        rhs = -1.0  # after flip: A·x² + ... = -1
    if AA <= 1e-9 or CC <= 1e-9:
        return None  # not an ellipse (parabola/hyperbola, or degenerate)
    # Center: cx = -D/(2A), cy = -E/(2C).
    cx = -DD / (2 * AA)
    cy = -EE / (2 * CC)
    # Centered equation: A·x'² + C·y'² = rhs - K
    # where K = A·cx² + C·cy² + D·cx + E·cy = -(D²/(4A) + E²/(4C))
    # (K is negative because the center is inside the ellipse, not on it.)
    # So rhs - K = rhs + D²/(4A) + E²/(4C).
    R_sq = rhs + DD*DD / (4*AA) + EE*EE / (4*CC)
    if R_sq <= 0:
        return None
    a = math.sqrt(R_sq / AA)
    b = math.sqrt(R_sq / CC)
    if a < 1.0 or b < 1.0:
        return None
    # Residuals: check that A·x² + C·y² + D·x + E·y ≈ rhs for all points.
    pred = AA * pts[:,0]**2 + CC * pts[:,1]**2 + DD * pts[:,0] + EE * pts[:,1] - rhs
    residual_max = float(np.max(np.abs(pred)))
    r_avg = (a + b) / 2
    tol = max(tol_abs, tol_frac * r_avg)
    if residual_max > tol:
        return None
    return (float(cx), float(cy), float(a), float(b), residual_max)


def _fit_rotated_ellipse(points_2d, tol_frac=0.02, tol_abs=0.5, disc_rel_tol=None):
    """Fit a (possibly rotated) ellipse to a set of 2D points.

    Solves the LS problem: minimize sum_i (A·x² + B·xy + C·y² + D·x + E·y - 1)².
    Returns (cx, cy, a, b, phi, residual_max) where phi is the rotation angle
    of the major axis (a) from +X, in radians. Or None if the conic is not
    an ellipse.

    points_2d: list of (x, y) tuples, or Nx2 numpy array.
    disc_rel_tol: if set, use a relative threshold for the discriminant check
                 (useful for large ellipses where A, C are very small).
    """
    pts = np.array(points_2d, dtype=np.float64)
    if len(pts) < 6:
        return None
    # LS: minimize ||A·x² + B·xy + C·y² + D·x + E·y - 1||²
    M = np.column_stack([pts[:,0]**2, pts[:,0]*pts[:,1], pts[:,1]**2, pts[:,0], pts[:,1]])
    b = np.ones(len(pts))
    sol, _, _, _ = np.linalg.lstsq(M, b, rcond=None)
    AA, BB, CC, DD, EE = sol
    # Sign canonicalization: pick the sign such that AA + CC > 0 (this
    # corresponds to the "sum of squares > 0" form, which holds for ellipses
    # and rejects hyperbolas where one eigenvalue is negative).
    # IMPORTANT: after flipping, the effective RHS changes from +1 to -1.
    # We track this with the `rhs` variable to compute R_sq correctly.
    rhs = 1.0  # original LS normalization: A·x² + ... = 1
    if AA + CC < 0:
        AA, BB, CC, DD, EE = -AA, -BB, -CC, -DD, -EE
        rhs = -1.0  # after flip: A·x² + ... = -1
    # Discriminant: B² - 4AC must be < 0 for an ellipse.
    disc = BB*BB - 4*AA*CC
    if disc_rel_tol is not None:
        # Relative threshold for large ellipses (small A, C)
        if disc > -abs(4*AA*CC) * disc_rel_tol:
            return None
    else:
        if disc >= -1e-9:
            return None  # parabola or hyperbola
    if AA <= 1e-9 and CC <= 1e-9:
        return None
    # Solve for center: linear terms vanish at the center.
    # 2A·cx + B·cy + D = 0
    # B·cx + 2C·cy + E = 0
    M2 = np.array([[2*AA, BB], [BB, 2*CC]])
    rhs_vec = np.array([-DD, -EE])
    try:
        center = np.linalg.solve(M2, rhs_vec)
    except np.linalg.LinAlgError:
        return None
    cx, cy = float(center[0]), float(center[1])
    # Centered equation: A·x'² + B·x'·y' + C·y'² = rhs - K
    # where K = A·cx² + B·cx·cy + C·cy² + D·cx + E·cy.
    # (Derived by substituting x = x'+cx, y = y'+cy; linear terms vanish at center.)
    K = AA*cx*cx + BB*cx*cy + CC*cy*cy + DD*cx + EE*cy
    R_sq = rhs - K
    if R_sq <= 0:
        return None
    # Diagonalize [[A, B/2], [B/2, C]] — eigenvalues give 1/a², 1/b² (scaled by R²)
    quad = np.array([[AA, BB/2], [BB/2, CC]])
    eigvals, eigvecs = np.linalg.eigh(quad)
    if eigvals[0] <= 1e-9 or eigvals[1] <= 1e-9:
        return None
    a_sq = R_sq / eigvals[0]  # larger semi-axis (smaller eigenvalue)
    b_sq = R_sq / eigvals[1]
    a = math.sqrt(a_sq)
    b = math.sqrt(b_sq)
    if a < 1.0 or b < 1.0:
        return None
    # Eigenvector for the smaller eigenvalue (eigvals[0]) is the major-axis direction.
    phi = math.atan2(float(eigvecs[1, 0]), float(eigvecs[0, 0]))
    # Residuals
    pred = (AA * pts[:,0]**2 + BB * pts[:,0]*pts[:,1] + CC * pts[:,1]**2
            + DD * pts[:,0] + EE * pts[:,1] - rhs)
    residual_max = float(np.max(np.abs(pred)))
    r_avg = (a + b) / 2
    tol = max(tol_abs, tol_frac * r_avg)
    if residual_max > tol:
        return None
    return (cx, cy, float(a), float(b), float(phi), residual_max)


def _cylinder_make_scale_tuple(scale_perp_0, scale_perp_1, scale_axis, axis_idx):
    """Build a (sx, sy, sz) world-order scale tuple from per-axis scale factors.

    For axis=z (axis_idx=2): perp_axes=[0,1] → world (sx=perp_0, sy=perp_1, sz=axis).
    For axis=x (axis_idx=0): perp_axes=[1,2] → world (sx=axis, sy=perp_0, sz=perp_1).
    For axis=y (axis_idx=1): perp_axes=[0,2] → world (sx=perp_0, sy=axis, sz=perp_1).
    """
    out = [0.0, 0.0, 0.0]
    perp_axes = [i for i in range(3) if i != axis_idx]
    out[perp_axes[0]] = scale_perp_0
    out[perp_axes[1]] = scale_perp_1
    out[axis_idx] = scale_axis
    return tuple(out)


def _dedup_coplanar_sides(sides, _side_normal_robust, normal_tol=0.02, d_tol=1.0):
    """Dedup coplanar triangulated faces.

    ConvexHull-built cylinders have each chord plane split into 2 triangles
    and each cap split into ~10 triangles. This function reduces them to
    one face per unique (normal, plane_d) pair.

    IMPORTANT: In CSG-subtracted cylinders, the same chord plane appears in
    multiple fragments with OPPOSITE normals (one fragment's outward normal
    is another's inward normal). We canonicalize the sign so that (n, d) and
    (-n, -d) are treated as the same plane.

    Returns a new list of sides with duplicates removed.
    """
    seen = []
    out = []
    for s in sides:
        n = _side_normal_robust(s)
        if n is None:
            out.append(s)
            continue
        # Get p1 from either RichSide or ast_nodes.Side
        p = s.p1 if hasattr(s, 'p1') else s.plane.p1
        d = sum(n[i] * float(p[i]) for i in range(3))
        # Canonicalize sign: if first non-zero component of n is negative,
        # negate both n and d. This ensures (n, d) and (-n, -d) map to same key.
        sign = 1.0
        for c in n:
            if abs(c) > 1e-6:
                sign = 1.0 if c > 0 else -1.0
                break
        cn = tuple(c * sign for c in n)
        cd = d * sign
        is_dup = False
        for sn, sd in seen:
            if (abs(cn[0] - sn[0]) < normal_tol and
                abs(cn[1] - sn[1]) < normal_tol and
                abs(cn[2] - sn[2]) < normal_tol and
                abs(cd - sd) < d_tol):
                is_dup = True
                break
        if is_dup:
            continue
        seen.append((cn, cd))
        out.append(s)
    return out


def _recognize_cylinder_part1(deps, solid, _side_normal_robust):
    side = _EXTRACT_UNBOUND
    n = _EXTRACT_UNBOUND
    i = _EXTRACT_UNBOUND
    _np_pt = deps['_np_pt']
    _dominant_material = deps['_dominant_material']
    AXIS_EPSILON = deps['AXIS_EPSILON']

    n_sides = len(solid.sides)
    # If side count exceeds the cap, try deduplicating coplanar triangulated
    # faces (ConvexHull splits each chord into 2 triangles and each cap into
    # ~10 triangles). After dedup, a 12-segment cylinder has 14 sides (12+2).
    if n_sides > 18:
        deduped = _dedup_coplanar_sides(solid.sides, _side_normal_robust)
        if len(deduped) > 18:
            return (1, None)
        # Replace solid.sides with the deduped list
        solid.sides = deduped
        n_sides = len(solid.sides)
    if n_sides < 10:
        return (1, None)

    # Classify faces as cap (axis-aligned on the cylinder's axis) or curve.
    # For a 12-segment cylinder, some chord normals are near-cardinal
    # (e.g., (0.998, 0.060, 0) at angle 0°). These would be misclassified
    # as cap faces by _axis_of_normal (which uses AXIS_EPSILON = 0.01).
    # For cap classification, we use a MUCH tighter threshold (0.001) so
    # only EXACTLY axis-aligned faces (true caps) are counted.
    CAP_AXIS_TOL = 0.0001  # faces must be within 0.01% of axis-aligned to be caps
    cap_sides = []
    curve_sides = []
    for side in solid.sides:
        n = _side_normal_robust(side)
        if n is None:
            return (1, None)
        # Check if this face is a TRUE cap (normal within 0.001 of ±X/±Y/±Z)
        is_true_cap = False
        cap_ax = None
        for i in range(3):
            if abs(abs(n[i]) - 1.0) < CAP_AXIS_TOL:
                is_true_cap = True
                cap_ax = [0, 0, 0]
                cap_ax[i] = 1 if n[i] > 0 else -1
                cap_ax = tuple(cap_ax)
                break
        if is_true_cap:
            cap_sides.append((side, cap_ax, n))
        else:
            curve_sides.append((side, n))

    if len(cap_sides) != 2:
        return (1, None)
    if len(curve_sides) < 8 or len(curve_sides) > 16:
        return (1, None)
    if len(cap_sides) + len(curve_sides) != n_sides:
        return (1, None)

    ax1 = cap_sides[0][1]
    ax2 = cap_sides[1][1]
    sum_ax = tuple(a + b for a, b in zip(ax1, ax2))
    if any(abs(s) > AXIS_EPSILON for s in sum_ax):
        return (1, None)
    axis_idx = None
    for i in range(3):
        if abs(ax1[i]) > 1 - AXIS_EPSILON:
            axis_idx = i
            break
    if axis_idx is None:
        return (1, None)
    axis_name = "xyz"[axis_idx]

    cap_axis_vals = []
    for entry in cap_sides:
        side = entry[0]
        c = (_np_pt(side.p1) + _np_pt(side.p2) + _np_pt(side.p3)) / 3.0
        cap_axis_vals.append(float(c[axis_idx]))
    return (0, None, _np_pt, _dominant_material, curve_sides, side, n, i, axis_idx, axis_name, cap_axis_vals)


def _recognize_cylinder_part2(cap_axis_vals, curve_sides, _np_pt, axis_idx, side):
    p = _EXTRACT_UNBOUND
    z_lo, z_hi = min(cap_axis_vals), max(cap_axis_vals)
    height = z_hi - z_lo
    if height < 1.0:
        return (1, None)

    pts_sum = np.zeros(3)
    pts_count = 0
    for side, _n in curve_sides:
        for p in (side.p1, side.p2, side.p3):
            pts_sum += _np_pt(p)
            pts_count += 1
    if pts_count == 0:
        return (1, None)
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
            return (1, None)
        radii.append(radius)
        for p in (side.p1, side.p2, side.p3):
            perp_coords[0].append(float(p[perp_axes[0]]))
            perp_coords[1].append(float(p[perp_axes[1]]))
        n_perp = np.array([n[0], n[1], n[2]], dtype=np.float64)
        n_perp[axis_idx] = 0.0
        norm = float(np.linalg.norm(n_perp))
        if norm < 1e-6:
            return (1, None)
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
        return (1, None)
    avg_radius = sum(radii) / n_curve
    is_circle = abs(bbox_radius - avg_radius) <= max(2.0, 0.05 * avg_radius)
    if is_circle:
        r_tol = max(CYL_RADIUS_TOL_ABS, CYL_RADIUS_TOL_FRAC * avg_radius)
        is_circle = not any(abs(r - avg_radius) > r_tol for r in radii)

    # If the radii don't form a circle, try the ellipse (scaled cylinder) path.
    # An axis-aligned scaled cylinder has its ellipse axes aligned with the
    # world axes — the standard axis-aligned ellipse fit applies.
    # If the cylinder was ALSO rotated around its own axis (e.g., axis=z,
    # angle=(0,0,30)), the cross-section is a ROTATED ellipse — we use the
    # general conic fit which recovers the rotation angle.
    scale_tuple = None
    angle_tuple = None
    final_radius = bbox_radius
    return (0, None, height, side, p, emit_center, perp_axes, angles, n_curve, is_circle, scale_tuple, angle_tuple, final_radius)


def _recognize_cylinder_part3(
    is_circle,
    curve_sides,
    perp_axes,
    axis_idx,
    emit_center,
    scale_tuple,
    final_radius,
    angle_tuple,
):
    if not is_circle:
        # Collect all curve-side vertices, project to the 2D perpendicular plane.
        ring_pts_2d = []
        seen_2d = set()
        for side, _n in curve_sides:
            for p in (side.p1, side.p2, side.p3):
                key = (round(float(p[perp_axes[0]]), 2), round(float(p[perp_axes[1]]), 2))
                if key not in seen_2d:
                    seen_2d.add(key)
                    ring_pts_2d.append(key)
        if len(ring_pts_2d) < CYL_MIN_SEGMENTS:
            return (1, None)
        # Always try the rotated ellipse fit first — it's a superset of the
        # axis-aligned fit (includes the Bxy cross term). If phi ≈ 0, treat
        # as axis-aligned. If phi is significant, encode it as the rotation
        # angle around the cylinder's own axis.
        # The axis-aligned-only fit has a loose tolerance that can incorrectly
        # succeed for mildly-rotated ellipses (e.g., 30° rotation produces
        # residuals under 1 HU, well within the 5% tolerance).
        fit_rot = _fit_rotated_ellipse(ring_pts_2d,
                                       tol_frac=CYL_RADIUS_TOL_FRAC * 2.5,
                                       tol_abs=CYL_RADIUS_TOL_ABS * 2.0)
        if fit_rot is None:
            return (1, None)
        e_cx, e_cy, e_a, e_b, e_phi, _ = fit_rot
        # Check if this is a sheared circle (not a scaled ellipse).
        # A sheared circle has a non-zero rotation angle phi. If phi is
        # significant, reject here and let recognize_cylinder_sheared
        # handle it.
        phi_norm = e_phi
        while phi_norm > math.pi / 2: phi_norm -= math.pi
        while phi_norm < -math.pi / 2: phi_norm += math.pi
        if abs(phi_norm) > math.radians(5.0):
            return (1, None)  # likely a sheared circle — let sheared recognizer handle it
        # Canonical: radius = max(a, b), scale = (a/r, b/r) so all scale ≤ 1.
        r_canonical = max(e_a, e_b)
        s_perp_0 = e_a / r_canonical
        s_perp_1 = e_b / r_canonical
        # Reject if the scale is essentially 1 (within 2% — should have been a circle)
        if abs(s_perp_0 - 1.0) < 0.02 and abs(s_perp_1 - 1.0) < 0.02:
            return (1, None)
        # Reject if either scale is too small (degenerate ellipse)
        if min(s_perp_0, s_perp_1) < 0.1:
            return (1, None)
        # Build world-order scale tuple (sx, sy, sz).
        scale_tuple = _cylinder_make_scale_tuple(s_perp_0, s_perp_1, 1.0, axis_idx)
        final_radius = r_canonical
        # Update emit_center with the fitted ellipse center (perp coords).
        emit_center[perp_axes[0]] = e_cx
        emit_center[perp_axes[1]] = e_cy
        # If the ellipse is rotated, encode the rotation as the angle tuple
        # (rotation around the cylinder's own axis).
        if abs(e_phi) > math.radians(1.0):
            # axis=z → rotation around Z → angle=(0, 0, rz)
            # axis=x → rotation around X → angle=(rx, 0, 0)
            # axis=y → rotation around Y → angle=(0, ry, 0)
            phi_deg = math.degrees(e_phi)
            if axis_idx == 2:
                angle_tuple = (0.0, 0.0, phi_deg)
            elif axis_idx == 0:
                angle_tuple = (phi_deg, 0.0, 0.0)
            else:
                angle_tuple = (0.0, phi_deg, 0.0)
    return (0, None, scale_tuple, final_radius, angle_tuple)


def recognize_cylinder(solid) -> Optional[CylinderRec]:
    """Recognize an N-sided cylinder (N+2 sides: N curved + 2 caps).

    Heuristics:
      1. Side count in [10, 18] (8..16 curved sides + 2 caps).
      2. Exactly 2 sides are axis-aligned (the caps) and their normals are
         ±axis on the same axis.
      3. The remaining N sides have radial normals (perpendicular to axis).
      4. All radial normals are evenly spaced (360°/N apart) up to tolerance.
      5. All curved sides have the same distance from the central axis (radius),
         OR they lie on an axis-aligned ellipse (scaled cylinder).

    Returns CylinderRec on success, None on miss.
    """
    deps = _get_deps()
    _side_normal_robust = deps['_side_normal_robust']
    _axis_of_normal = deps['_axis_of_normal']
    _extract_result = _recognize_cylinder_part1(deps, solid, _side_normal_robust)
    if _extract_result[0] == 1:
        return _extract_result[1]
    _np_pt = _extract_result[2]
    _dominant_material = _extract_result[3]
    curve_sides = _extract_result[4]
    side = _extract_result[5]
    i = _extract_result[7]
    axis_idx = _extract_result[8]
    axis_name = _extract_result[9]
    cap_axis_vals = _extract_result[10]
    _extract_result2 = _recognize_cylinder_part2(cap_axis_vals, curve_sides, _np_pt, axis_idx, side)
    if _extract_result2[0] == 1:
        return _extract_result2[1]
    height = _extract_result2[2]
    side = _extract_result2[3]
    emit_center = _extract_result2[5]
    perp_axes = _extract_result2[6]
    angles = _extract_result2[7]
    n_curve = _extract_result2[8]
    is_circle = _extract_result2[9]
    scale_tuple = _extract_result2[10]
    angle_tuple = _extract_result2[11]
    final_radius = _extract_result2[12]
    _extract_result3 = _recognize_cylinder_part3(is_circle, curve_sides, perp_axes, axis_idx, emit_center, scale_tuple, final_radius, angle_tuple)
    if _extract_result3[0] == 1:
        return _extract_result3[1]
    scale_tuple = _extract_result3[2]
    final_radius = _extract_result3[3]
    angle_tuple = _extract_result3[4]

    # Check angular spacing (only for the circle case — the ellipse case skips
    # this because the projected normal angles are NOT evenly spaced for a
    # scaled cylinder).
    if is_circle:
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
        angle=angle_tuple,
        scale=scale_tuple,
    )


def _recognize_cylinder_sheared_part1(solid):
    side = _EXTRACT_UNBOUND
    import math
    import numpy as np

    deps = _get_deps()
    _side_normal_robust = deps['_side_normal_robust']
    _axis_of_normal = deps['_axis_of_normal']
    _np_pt = deps['_np_pt']
    _dominant_material = deps['_dominant_material']
    AXIS_EPSILON = deps['AXIS_EPSILON']

    n_sides = len(solid.sides)
    # Dedup if needed
    if n_sides > 18:
        deduped = _dedup_coplanar_sides(solid.sides, _side_normal_robust)
        if len(deduped) > 18:
            return (1, None)
        solid.sides = deduped
        n_sides = len(solid.sides)
    if n_sides < 10:
        return (1, None)

    # Classify faces using tight cap threshold
    CAP_AXIS_TOL = 0.0001
    cap_sides = []
    curve_sides = []
    for side in solid.sides:
        n = _side_normal_robust(side)
        if n is None:
            return (1, None)
        is_true_cap = False
        cap_ax = None
        for i in range(3):
            if abs(abs(n[i]) - 1.0) < CAP_AXIS_TOL:
                is_true_cap = True
                cap_ax = [0, 0, 0]
                cap_ax[i] = 1 if n[i] > 0 else -1
                cap_ax = tuple(cap_ax)
                break
        if is_true_cap:
            cap_sides.append((side, cap_ax, n))
        else:
            curve_sides.append((side, n))

    if len(cap_sides) != 2 or len(curve_sides) < 8 or len(curve_sides) > 16:
        return (1, None)

    # Find the cap axis
    ax1 = cap_sides[0][1]
    axis_idx = None
    for i in range(3):
        if abs(ax1[i]) > 1 - AXIS_EPSILON:
            axis_idx = i
            break
    if axis_idx is None:
        return (1, None)
    axis_name = "xyz"[axis_idx]
    perp_axes = [i for i in range(3) if i != axis_idx]

    # Get cap z-range
    cap_axis_vals = []
    for entry in cap_sides:
        side = entry[0]
        c = (_np_pt(side.p1) + _np_pt(side.p2) + _np_pt(side.p3)) / 3.0
        cap_axis_vals.append(float(c[axis_idx]))
    z_lo, z_hi = min(cap_axis_vals), max(cap_axis_vals)
    height = z_hi - z_lo
    if height < 1.0:
        return (1, None)

    # Compute center
    pts_sum = np.zeros(3)
    pts_count = 0
    return (0, None, math, np, _np_pt, _dominant_material, curve_sides, side, axis_idx, axis_name, perp_axes, z_lo, z_hi, height, pts_sum, pts_count)


def _recognize_cylinder_sheared_part2(
    curve_sides,
    pts_sum,
    _np_pt,
    pts_count,
    axis_idx,
    z_lo,
    z_hi,
    np,
    perp_axes,
):
    for side, _n in curve_sides:
        for p in (side.p1, side.p2, side.p3):
            pts_sum += _np_pt(p)
            pts_count += 1
    if pts_count == 0:
        return (1, None)
    center_pt = pts_sum / pts_count
    center_pt[axis_idx] = (z_lo + z_hi) / 2.0
    center_pt = np.where(np.abs(center_pt) < 1e-9, 0.0, center_pt)
    emit_center = np.array(center_pt, dtype=np.float64)
    emit_center[axis_idx] = z_lo

    # Collect ring points (2D projection onto perp plane)
    ring_pts_2d = []
    seen_2d = set()
    for side, _n in curve_sides:
        for p in (side.p1, side.p2, side.p3):
            key = (round(float(p[perp_axes[0]]), 2), round(float(p[perp_axes[1]]), 2))
            if key not in seen_2d:
                seen_2d.add(key)
                ring_pts_2d.append(key)
    if len(ring_pts_2d) < CYL_MIN_SEGMENTS:
        return (1, None)

    # Fit a general conic to the ring points and check if it's a sheared circle.
    # A sheared circle with shear sxy satisfies:
    #   (x-cx)² - 2*sxy*(x-cx)*(y-cy) + (1+sxy²)*(y-cy)² = r²
    # In conic form (normalized so A=1): A=1, B=-2*sxy, C=1+sxy²
    # So sxy = -B/(2A), and we verify C ≈ 1 + sxy².
    pts_arr = np.array(ring_pts_2d)
    M = np.column_stack([pts_arr[:,0]**2, pts_arr[:,0]*pts_arr[:,1], pts_arr[:,1]**2, pts_arr[:,0], pts_arr[:,1]])
    b_vec = np.ones(len(pts_arr))
    sol, _, _, _ = np.linalg.lstsq(M, b_vec, rcond=None)
    raw_A, raw_B, raw_C, raw_D, raw_E = sol
    # Sign canonicalization
    rhs = 1.0
    if raw_A + raw_C < 0:
        raw_A, raw_B, raw_C, raw_D, raw_E = -raw_A, -raw_B, -raw_C, -raw_D, -raw_E
        rhs = -1.0
    if abs(raw_A) < 1e-12:
        return (1, None)
    # Normalize: divide by A so coefficient of x² = 1
    norm_B = raw_B / raw_A
    norm_C = raw_C / raw_A
    sxy = -norm_B / 2.0
    expected_C = 1.0 + sxy * sxy
    if abs(norm_C - expected_C) > 0.15:
        return (1, None)  # not a sheared circle — C doesn't match 1+sxy²

    # Recover center using the 2x2 linear system (accounts for cross term B):
    # 2A*cx + B*cy = -D, B*cx + 2C*cy = -E
    M2 = np.array([[2*raw_A, raw_B], [raw_B, 2*raw_C]])
    rhs_vec = np.array([-raw_D, -raw_E])
    try:
        center_sol = np.linalg.solve(M2, rhs_vec)
    except np.linalg.LinAlgError:
        return (1, None)
    cx, cy = float(center_sol[0]), float(center_sol[1])

    # Recover radius. The centered conic is:
    #   A*(x-cx)² + B*(x-cx)*(y-cy) + C*(y-cy)² = rhs - K
    # where K = A*cx² + B*cx*cy + C*cy² + D*cx + E*cy.
    # For a sheared circle with shear sxy, the quadratic form has eigenvalues
    # that give 1/r². Specifically, the matrix [[A, B/2],[B/2, C]] has
    # eigenvalues λ1, λ2 where r² = (rhs - K) / max(λ1, λ2) (the smaller
    # eigenvalue corresponds to the major axis = r / cos(phi) > r).
    # Actually, for a sheared circle: A=1/(r²), C=(1+sxy²)/(r²), so
    # r² = 1/A (after normalization where A is the coefficient of x²).
    # But we have the RAW coefficients. Let's normalize by dividing by A.
    norm_B_val = raw_B / raw_A  # = B/A
    norm_C_val = raw_C / raw_A  # = C/A
    norm_D = raw_D / raw_A
    return (0, None, emit_center, raw_A, raw_E, rhs, sxy, cx, cy, norm_B_val, norm_C_val, norm_D)


def recognize_cylinder_sheared(solid) -> Optional[CylinderRec]:
    """Recognize a sheared cylinder.

    A sheared cylinder has axis-aligned caps (for in-plane shear) OR tilted
    caps (for Z-shift shear). The ring vertices trace a sheared circle.

    For in-plane shear (sxy, syx with axis=z):
      Caps stay axis-aligned. Ring points satisfy:
        (x-cx)² - 2*sxy*(x-cx)*(y-cy) + (1+sxy²)*(y-cy)² = r²
      This is a conic with A=1, B=-2*sxy, C=1+sxy².
      Recovery: sxy = -B/(2*A) = -B/2.

    For Z-shift shear (szx, szy with axis=z):
      Caps tilt. Cap normal = (-szx, -szy, 1) / norm.
      Recovery: szx = -n_x/n_z, szy = -n_y/n_z.
    """
    _extract_result4 = _recognize_cylinder_sheared_part1(solid)
    if _extract_result4[0] == 1:
        return _extract_result4[1]
    math = _extract_result4[2]
    np = _extract_result4[3]
    _np_pt = _extract_result4[4]
    _dominant_material = _extract_result4[5]
    curve_sides = _extract_result4[6]
    axis_idx = _extract_result4[8]
    axis_name = _extract_result4[9]
    perp_axes = _extract_result4[10]
    z_lo = _extract_result4[11]
    z_hi = _extract_result4[12]
    height = _extract_result4[13]
    pts_sum = _extract_result4[14]
    pts_count = _extract_result4[15]
    _extract_result5 = _recognize_cylinder_sheared_part2(curve_sides, pts_sum, _np_pt, pts_count, axis_idx, z_lo, z_hi, np, perp_axes)
    if _extract_result5[0] == 1:
        return _extract_result5[1]
    emit_center = _extract_result5[2]
    raw_A = _extract_result5[3]
    raw_E = _extract_result5[4]
    rhs = _extract_result5[5]
    sxy = _extract_result5[6]
    cx = _extract_result5[7]
    cy = _extract_result5[8]
    norm_B_val = _extract_result5[9]
    norm_C_val = _extract_result5[10]
    norm_D = _extract_result5[11]
    norm_E = raw_E / raw_A
    # Now: x² + (B/A)*xy + (C/A)*y² + (D/A)*x + (E/A)*y = rhs/A
    norm_rhs = rhs / raw_A
    # K_norm = cx² + (B/A)*cx*cy + (C/A)*cy² + (D/A)*cx + (E/A)*cy
    K_norm = cx*cx + norm_B_val*cx*cy + norm_C_val*cy*cy + norm_D*cx + norm_E*cy
    R_sq = norm_rhs - K_norm
    if R_sq <= 0:
        return None
    r = math.sqrt(R_sq)

    # Snap near-zero
    if abs(sxy) < 0.001:
        sxy = 0.0
    if abs(sxy) < 0.01:
        return None  # too small — not a real shear
    if abs(sxy) > 2.0:
        return None

    # Build shear tuple — full 6-element form (sxy, sxz, syx, syz, szx, szy)
    # For in-plane shear with axis=z: sxy = shear value, all others 0
    shear_world = [0.0] * 6
    # Map perp_0 shift by perp_1 → sxy (or syx depending on axis)
    if axis_idx == 2:  # axis=z, perp=(x,y), sxy = shift x by y
        shear_world[0] = round(sxy, 3)  # sxy
    elif axis_idx == 0:  # axis=x, perp=(y,z), syz = shift y by z
        shear_world[3] = round(sxy, 3)  # syz
    else:  # axis=y, perp=(x,z), sxz = shift x by z
        shear_world[1] = round(sxy, 3)  # sxz
    shear_tuple = tuple(shear_world)

    # Update emit_center with recovered center
    emit_center[perp_axes[0]] = cx
    emit_center[perp_axes[1]] = cy

    mat = _dominant_material(solid.sides)
    n_curve = len(curve_sides)

    return CylinderRec(
        center=tuple(float(c) for c in emit_center.tolist()),
        radius=float(r),
        height=float(height),
        segments=n_curve,
        axis=axis_name,
        material=mat,
        shear=shear_tuple,
    )


def _dedup_axis_faces(sides_list, cap_axis_idx, _side_normal_robust):
    """Dedup axis-aligned cap faces (one per (axis_index, plane_d)).
    Also dedup near-duplicate curve chord planes (same normal + plane_d
    within tolerance) — the convex hull splits each chord into 2 triangles
    that share the same plane, so we keep only one.
    """
    seen_axis = {}
    seen_curve = []
    out = []
    for s in sides_list:
        n = _side_normal_robust(s)
        if n is None:
            out.append(s)
            continue
        abs_n = [abs(c) for c in n]
        max_c = max(abs_n)
        if max_c < 0.99:
            # Curve chord plane — dedup by (rounded normal, rounded plane_d).
            p = s.p1 if hasattr(s, 'p1') else s.plane.p1
            d = sum(n[i] * float(p[i]) for i in range(3))
            key = (round(n[0], 2), round(n[1], 2), round(n[2], 2), round(d, 1))
            is_dup = False
            for existing_key in seen_curve:
                if (abs(key[0] - existing_key[0]) < 0.02 and
                    abs(key[1] - existing_key[1]) < 0.02 and
                    abs(key[2] - existing_key[2]) < 0.02 and
                    abs(key[3] - existing_key[3]) < 1.0):
                    is_dup = True
                    break
            if is_dup:
                continue
            seen_curve.append(key)
            out.append(s)
            continue
        axis_idx = abs_n.index(max_c)
        if axis_idx != cap_axis_idx:
            # Near-cardinal curve chord — treat as curve, dedup like curve.
            p = s.p1 if hasattr(s, 'p1') else s.plane.p1
            d = sum(n[i] * float(p[i]) for i in range(3))
            key = (round(n[0], 2), round(n[1], 2), round(n[2], 2), round(d, 1))
            is_dup = False
            for existing_key in seen_curve:
                if (abs(key[0] - existing_key[0]) < 0.02 and
                    abs(key[1] - existing_key[1]) < 0.02 and
                    abs(key[2] - existing_key[2]) < 0.02 and
                    abs(key[3] - existing_key[3]) < 1.0):
                    is_dup = True
                    break
            if is_dup:
                continue
            seen_curve.append(key)
            out.append(s)
            continue
        # Cap face — dedup by (axis_idx, plane_d)
        p = s.p1 if hasattr(s, 'p1') else s.plane.p1
        d = sum(n[i] * float(p[i]) for i in range(3))
        key = (axis_idx, round(d, 1))
        if key not in seen_axis:
            seen_axis[key] = s
            out.append(s)
    return out


def _try_rotated_elliptical_cylinder_part1(_TempSolid, inv_sides, R, math):
    temp = _TempSolid()
    temp.sides = inv_sides

    # Try the axis-aligned recognizer (which now handles ellipse via scale=).
    rec = recognize_cylinder(temp)
    if rec is None:
        return (1, None)
    if rec.scale is None:
        # It's a circular cylinder — but the circular path already failed above
        # in the rotated recognizer. The inverse-rotation might have produced
        # cleaner geometry that passes the circle check. Return it with the
        # angle set.
        pass

    # Recover Euler angles from R (ZYX convention: R = Rz @ Ry @ Rx).
    # Standard ZYX Euler decomposition.
    if abs(R[2][0]) < 1.0 - 1e-9:
        ry = math.asin(max(-1, min(1, -R[2][0])))
        rx = math.atan2(R[2][1], R[2][2])
        rz = math.atan2(R[1][0], R[0][0])
    else:
        # Gimbal lock
        rx = 0.0
        if R[2][0] < 0:
            ry = math.pi / 2
            rz = math.atan2(R[0][1], R[0][2])
        else:
            ry = -math.pi / 2
            rz = math.atan2(-R[0][1], -R[0][2])

    angle_tuple = (math.degrees(rx), math.degrees(ry), math.degrees(rz))
    # Snap near-zero angles to 0
    angle_tuple = tuple(0.0 if abs(a) < 0.01 else a for a in angle_tuple)
    if not any(abs(a) > 0.1 for a in angle_tuple):
        # No real rotation — shouldn't happen since the rotated path was triggered
        return (1, None)

    return (1, CylinderRec(
        center=rec.center,
        radius=rec.radius,
        height=rec.height,
        segments=rec.segments,
        axis=rec.axis,
        material=rec.material,
        angle=angle_tuple,
        scale=rec.scale,
    ))
    return (0, None)


def _try_rotated_elliptical_cylinder_part2(np, e1, e2, best_axis, solid):
    side = _EXTRACT_UNBOUND
    p = _EXTRACT_UNBOUND
    deps = _get_deps()
    _side_normal_robust = deps['_side_normal_robust']
    _np_pt = deps['_np_pt']
    _dominant_material = deps['_dominant_material']

    # Build R = [e1 | e2 | best_axis] (columns). This maps local axes to world.
    R = np.column_stack([e1, e2, np.array(best_axis)])
    # Check that it's a proper rotation (det ≈ +1).
    det = float(np.linalg.det(R))
    if abs(det - 1.0) > 0.05:
        return (1, None)
    R_inv = R.T  # inverse rotation = transpose for proper rotations

    # Collect all vertices and inverse-rotate them.
    all_pts = []
    for side in solid.sides:
        if hasattr(side, 'p1'):
            for p in [side.p1, side.p2, side.p3]:
                all_pts.append(_np_pt(p))
        elif hasattr(side, 'plane') and side.plane:
            for p in [side.plane.p1, side.plane.p2, side.plane.p3]:
                all_pts.append(_np_pt(p))
    if len(all_pts) < 5:
        return (1, None)

    # Compute the centroid (we'll inverse-rotate around the centroid so the
    # cylinder stays at its actual world location, just un-rotated).
    centroid = np.mean(all_pts, axis=0)
    inv_pts = []
    for p in all_pts:
        v = p - centroid
        rv = R_inv @ v
        inv_pts.append(centroid + rv)

    # Build a synthetic solid with the inverse-rotated sides.
    # The convex-hull-built cylinder has many triangulated cap faces (one
    # per triangle in the cap triangulation). We need to dedup these to a
    # single cap face per side, otherwise recognize_cylinder's "exactly 2
    # axis-aligned sides" check will fail.
    from mapdsl.frontend.ast_nodes import Plane, Coord
    return (0, None, _side_normal_robust, R, side, p, inv_pts, Plane, Coord)


def _try_rotated_elliptical_cylinder_part3(solid, inv_pts, _InvSide, cap_axis_idx, _side_normal_robust):
    inv_sides = []
    pt_idx = 0
    for side in solid.sides:
        if hasattr(side, 'p1'):
            pass
        elif hasattr(side, 'plane') and side.plane:
            pass
        else:
            continue
        if pt_idx + 3 > len(inv_pts):
            break
        p1 = inv_pts[pt_idx]
        p2 = inv_pts[pt_idx + 1]
        p3 = inv_pts[pt_idx + 2]
        pt_idx += 3
        mat = side.material if hasattr(side, 'material') else "tools/toolsnodraw"
        inv_sides.append(_InvSide(p1, p2, p3, mat))

    if len(inv_sides) < 10:
        return (1, None)

    # Dedup coplanar axis-aligned faces (caps from ConvexHull triangulation)
    inv_sides = _dedup_axis_faces(inv_sides, cap_axis_idx, _side_normal_robust)
    return (0, None, inv_sides)


def _try_rotated_elliptical_cylinder(solid, best_axis, e1, e2, math, np):
    """Fallback: try to recognize a rotated+scaled cylinder.

    The circular cylinder fit failed — but the cross-section might be an
    ellipse (scaled cylinder). Strategy:
    1. Build a 3x3 rotation R that maps the cylinder's local axis (say +Z)
       to best_axis. The first column of R is e1 (perp basis 1), the second
       is e2 (perp basis 2), the third is best_axis.
    2. Inverse-rotate all vertices by R^T to get them into the local frame.
       In the local frame, the cylinder is axis-aligned (along +Z).
    3. Run the axis-aligned `recognize_cylinder` logic (including ellipse fit)
       on the un-rotated geometry.
    4. Recover the rotation Euler angles from R.

    Returns CylinderRec with both `angle` and `scale` set, or None.
    """
    _extract_result21 = _try_rotated_elliptical_cylinder_part2(np, e1, e2, best_axis, solid)
    if _extract_result21[0] == 1:
        return _extract_result21[1]
    _side_normal_robust = _extract_result21[2]
    R = _extract_result21[3]
    inv_pts = _extract_result21[6]
    Plane = _extract_result21[7]
    Coord = _extract_result21[8]

    class _InvSide:
        """Lightweight side with p1/p2/p3 AND plane.p1/p2/p3 for all recognizers."""
        def __init__(self, p1, p2, p3, material):
            self.p1 = p1
            self.p2 = p2
            self.p3 = p3
            self.material = material
            self.plane = Plane(
                Coord(float(p1[0]), float(p1[1]), float(p1[2])),
                Coord(float(p2[0]), float(p2[1]), float(p2[2])),
                Coord(float(p3[0]), float(p3[1]), float(p3[2])),
            )

    # Collect (axis_index, plane_d, side) tuples for axis-aligned faces,
    # dedup by (axis_index, rounded plane_d).
    # IMPORTANT: the cap axis is best_axis (the cylinder axis). Any face whose
    # axis is NOT the cap axis is actually a chord plane (curve side) that
    # happens to have a normal very close to ±X/±Y/±Z due to the chord
    # mid-angle being near a cardinal direction. Don't classify those as caps.
    cap_axis_idx = int(np.argmax(np.abs(np.array(best_axis))))

    _extract_result22 = _try_rotated_elliptical_cylinder_part3(solid, inv_pts, _InvSide, cap_axis_idx, _side_normal_robust)
    if _extract_result22[0] == 1:
        return _extract_result22[1]
    inv_sides = _extract_result22[2]

    class _TempSolid:
        pass
    _extract_result20 = _try_rotated_elliptical_cylinder_part1(_TempSolid, inv_sides, R, math)
    if _extract_result20[0] == 1:
        return _extract_result20[1]


# ============================================================================
# Rotated cylinder recognizer (standalone, Q2)
# ============================================================================

def _recognize_cylinder_rotated_part1(solid, _side_normal_robust, math, np):
    side = _EXTRACT_UNBOUND
    n = _EXTRACT_UNBOUND
    i = _EXTRACT_UNBOUND
    j = _EXTRACT_UNBOUND
    n_sides = len(solid.sides)
    if n_sides < 14:  # rotated cylinders have many triangulated faces
        return (1, None)

    # Collect all face normals
    normals = []
    for side in solid.sides:
        n = _side_normal_robust(side)
        if n is not None:
            normals.append(n)

    if len(normals) < 12:
        return (1, None)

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
        return (1, None)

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
        return (1, None)

    ax, ay, az = best_axis
    abs_ax, abs_ay, abs_az = abs(ax), abs(ay), abs(az)
    max_comp = max(abs_ax, abs_ay, abs_az)

    # If axis is very close to x/y/z, let the standard recognizer handle it.
    # (The standard recognizer now also handles axis-aligned elliptical cylinders
    # via the ellipse fit fallback, so this is safe — it returns None if neither
    # circular nor elliptical fits, and we fall through to other recognizers.)
    if max_comp > 0.99:
        return (1, None)

    # Build 2D basis on the perpendicular plane
    if abs_ax < 0.9:
        e1 = np.cross(np.array(best_axis), np.array([1.0, 0.0, 0.0]))
    elif abs_ay < 0.9:
        e1 = np.cross(np.array(best_axis), np.array([0.0, 1.0, 0.0]))
    else:
        e1 = np.cross(np.array(best_axis), np.array([0.0, 0.0, 1.0]))
    return (0, None, side, n, i, j, best_axis, ax, ay, az, abs_ax, abs_ay, abs_az, e1)


def _recognize_cylinder_rotated_part2(face_data, np, e1, e2, math):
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
        return (1, None)

    # LS fit in 2D using the chosen subset.
    # The chosen items have 2D-projected normals (n·e1, n·e2, 0.0),
    # so we use n[0] and n[1] directly (no re-projection needed).
    N = len(chosen)
    if N < CYL_MIN_SEGMENTS:
        return (1, None)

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
        return (1, None)

    predicted = A @ sol
    residual_errs = np.abs(predicted - b)
    r_tol = max(CYL_CHORD_TOL_ABS, CYL_CHORD_TOL_FRAC * r_chord)
    residual_max = float(np.max(residual_errs))
    return (0, None, N, cx_2d, cy_2d, r_chord, r_tol, residual_max)


def _recognize_cylinder_rotated_part3(
    residual_max,
    r_tol,
    abs_ax,
    abs_ay,
    abs_az,
    solid,
    best_axis,
    e1,
    e2,
    math,
    np,
    r_chord,
    N,
    cx_2d,
    cy_2d,
    az,
    ay,
    ax,
    _dominant_material,
):
    if residual_max > r_tol:
        # Circular fit failed — try the elliptical (scaled cylinder) fallback
        # before giving up. Only call if best_axis is NOT close to a cardinal
        # axis (otherwise the standard recognizer already tried and failed).
        # This handles cylinders rotated around a non-Z axis (e.g., axis=Z,
        # angle=(30, 0, 0)) with scaling.
        if max(abs_ax, abs_ay, abs_az) < 0.99:
            return (1, _try_rotated_elliptical_cylinder(
                solid, best_axis, e1, e2, math, np))
        return (1, None)

    R = r_chord / math.cos(math.pi / N)
    if R < 1.0:
        return (1, None)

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
        return (1, None)

    axis_arr = np.array(best_axis)
    axis_vals = [float(np.dot(p if isinstance(p, np.ndarray) else _np_pt(p), axis_arr))
                 for p in all_pts]
    z_lo = min(axis_vals)
    z_hi = max(axis_vals)
    height = z_hi - z_lo
    if height < 1.0:
        return (1, None)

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
    return (0, None, R, height, axis_name, angle_tuple, emit_center, mat)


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

    _extract_result17 = _recognize_cylinder_rotated_part1(solid, _side_normal_robust, math, np)
    if _extract_result17[0] == 1:
        return _extract_result17[1]
    side = _extract_result17[2]
    n = _extract_result17[3]
    best_axis = _extract_result17[6]
    ax = _extract_result17[7]
    ay = _extract_result17[8]
    az = _extract_result17[9]
    abs_ax = _extract_result17[10]
    abs_ay = _extract_result17[11]
    abs_az = _extract_result17[12]
    e1 = _extract_result17[13]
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
    # Use perp_axes = [0, 1] since we're working in the 2D (e1, e2) basis.
    # But _cylinder_remove_outliers expects perp_axes to index into the normal
    # tuple. We need to project the normals onto e1/e2 first, then pass
    # 2D normals.
    _extract_result18 = _recognize_cylinder_rotated_part2(face_data, np, e1, e2, math)
    if _extract_result18[0] == 1:
        return _extract_result18[1]
    N = _extract_result18[2]
    cx_2d = _extract_result18[3]
    cy_2d = _extract_result18[4]
    r_chord = _extract_result18[5]
    r_tol = _extract_result18[6]
    residual_max = _extract_result18[7]
    _extract_result19 = _recognize_cylinder_rotated_part3(residual_max, r_tol, abs_ax, abs_ay, abs_az, solid, best_axis, e1, e2, math, np, r_chord, N, cx_2d, cy_2d, az, ay, ax, _dominant_material)
    if _extract_result19[0] == 1:
        return _extract_result19[1]
    R = _extract_result19[2]
    height = _extract_result19[3]
    axis_name = _extract_result19[4]
    angle_tuple = _extract_result19[5]
    emit_center = _extract_result19[6]
    mat = _extract_result19[7]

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


def _try_cylinder_multi_cluster_part1(
    subset,
    perp_axes,
    math,
    np,
    interior_axis_faces,
    _faces_adjacent_to_gap,
    cutter_min,
    cutter_max,
    _axis_of_normal,
    _axis_index_of,
    axis_idx,
    axis_name,
    best_result,
):
    if len(subset) < CYL_MIN_SEGMENTS:
        return (3, None, subset, best_result)

    normals = [it[0] for it in subset]
    ok, angles, N = _cylinder_try_spacing(normals, perp_axes)
    if not ok:
        chosen, N = _cylinder_remove_outliers(subset, perp_axes)
        if chosen is None:
            return (3, None, subset, best_result)
        subset = chosen
        normals = [it[0] for it in subset]

    fit = _cylinder_fit_subset(subset, perp_axes, N, math, np)
    if fit is None:
        return (3, None, subset, best_result)

    cx, cy, r_chord, residual_max, r_tol = fit
    R = r_chord / math.cos(math.pi / N)
    if R < 1.0:
        return (3, None, subset, best_result)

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
        return (3, None, subset, best_result)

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
    return (0, None, subset, best_result)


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

            _extract_result6 = _try_cylinder_multi_cluster_part1(subset, perp_axes, math, np, interior_axis_faces, _faces_adjacent_to_gap, cutter_min, cutter_max, _axis_of_normal, _axis_index_of, axis_idx, axis_name, best_result)
            subset = _extract_result6[2]
            best_result = _extract_result6[3]
            if _extract_result6[0] == 3:
                continue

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


def _try_cylinder_cutter_part1(
    parent_center_3d,
    cutter_center_3d,
    all_cutters,
    remaining,
    axis_idx,
    perp_axes,
    axis_name,
    parent_min,
    parent_max,
    cutter_min,
    cutter_max,
    interior_axis_faces,
):
    best_result = _EXTRACT_UNBOUND
    cx = _EXTRACT_UNBOUND
    cy = _EXTRACT_UNBOUND
    s_chord = _EXTRACT_UNBOUND
    r_tol = _EXTRACT_UNBOUND
    spatial_tol = _EXTRACT_UNBOUND
    inliers = _EXTRACT_UNBOUND
    outliers = _EXTRACT_UNBOUND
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
        return (2, None, best_result, cx, cy, s_chord, r_tol, spatial_tol, inliers, outliers)

    cx = best_result['cx']
    cy = best_result['cy']
    s_chord = best_result['r_chord']
    R = best_result['R']
    r_tol = max(CYL_CHORD_TOL_ABS, CYL_CHORD_TOL_FRAC * s_chord)
    spatial_tol = max(R * 2.0, 32.0)

    inliers = []
    outliers = []
    return (0, None, best_result, cx, cy, s_chord, r_tol, spatial_tol, inliers, outliers)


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
            _extract_result7 = _try_cylinder_cutter_part1(parent_center_3d, cutter_center_3d, all_cutters, remaining, axis_idx, perp_axes, axis_name, parent_min, parent_max, cutter_min, cutter_max, interior_axis_faces)
            best_result = _extract_result7[2]
            cx = _extract_result7[3]
            cy = _extract_result7[4]
            s_chord = _extract_result7[5]
            r_tol = _extract_result7[6]
            spatial_tol = _extract_result7[7]
            inliers = _extract_result7[8]
            outliers = _extract_result7[9]
            if _extract_result7[0] == 2:
                break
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


def _try_cylinder_rotated_part1(non_axis_faces, math):
    f = _EXTRACT_UNBOUND
    n = _EXTRACT_UNBOUND
    nl = _EXTRACT_UNBOUND
    i = _EXTRACT_UNBOUND
    j = _EXTRACT_UNBOUND
    import numpy as np

    if len(non_axis_faces) < CYL_MIN_SEGMENTS:
        return (1, None)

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
        return (1, None)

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
        return (1, None)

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
        return (1, None)
    return (0, None, np, f, n, nl, i, j, best_axis)


def _try_cylinder_rotated_part2(
    abs_ax,
    np,
    best_axis,
    abs_ay,
    non_axis_faces,
    math,
    f,
    n,
):
    p = _EXTRACT_UNBOUND
    d = _EXTRACT_UNBOUND
    axis_component = _EXTRACT_UNBOUND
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
        return (1, None)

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
    return (0, None, e1, e2, f, n, p, d, axis_component, items_2d)


def _try_cylinder_rotated_part3(items_2d, math, np, n, d, f):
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
        return (1, None)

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
    return (0, None, chosen, N, n, d, f)


def _try_cylinder_rotated_part4(
    R,
    cx_2d,
    e1,
    cy_2d,
    e2,
    np,
    best_axis,
    parent_min,
    parent_max,
    abs_ax,
    abs_ay,
    abs_az,
    ax,
    ay,
    az,
    non_axis_faces,
    math,
):
    if R < 1.0:
        return (1, None)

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
            return (1, None)
        z_lo = min(axis_vals)
        z_hi = max(axis_vals)
        height = z_hi - z_lo
    if height < 1.0:
        return (1, None)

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
    return (0, None, center_3d, axis_arr, height, axis_name, angle_tuple)


def _try_cylinder_rotated_part5(chosen, np, math):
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
        return (1, None)

    predicted = A @ sol
    residual_errs = np.abs(predicted - b)
    r_tol = max(CYL_CHORD_TOL_ABS, CYL_CHORD_TOL_FRAC * r_chord)
    residual_max = float(np.max(residual_errs))
    if residual_max > r_tol:
        return (1, None)

    R = r_chord / math.cos(math.pi / N)
    return (0, None, N, cx_2d, cy_2d, R)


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
    _extract_result8 = _try_cylinder_rotated_part1(non_axis_faces, math)
    if _extract_result8[0] == 1:
        return _extract_result8[1]
    np = _extract_result8[2]
    f = _extract_result8[3]
    n = _extract_result8[4]
    best_axis = _extract_result8[8]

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
    _extract_result9 = _try_cylinder_rotated_part2(abs_ax, np, best_axis, abs_ay, non_axis_faces, math, f, n)
    if _extract_result9[0] == 1:
        return _extract_result9[1]
    e1 = _extract_result9[2]
    e2 = _extract_result9[3]
    f = _extract_result9[4]
    n = _extract_result9[5]
    d = _extract_result9[7]
    items_2d = _extract_result9[9]

    if len(items_2d) < CYL_MIN_SEGMENTS:
        return None

    # Try outlier removal first, then greedy picker as fallback.
    # For the helper functions, strip the face reference (they only need n, d).
    # But keep the 3-tuple version in items_2d for height computation.
    _extract_result10 = _try_cylinder_rotated_part3(items_2d, math, np, n, d, f)
    if _extract_result10[0] == 1:
        return _extract_result10[1]
    chosen = _extract_result10[2]
    N = _extract_result10[3]
    n = _extract_result10[4]
    d = _extract_result10[5]
    f = _extract_result10[6]

    # LS fit in 2D — use n[0]/n[1] directly (already projected)
    _extract_result12 = _try_cylinder_rotated_part5(chosen, np, math)
    if _extract_result12[0] == 1:
        return _extract_result12[1]
    N = _extract_result12[2]
    cx_2d = _extract_result12[3]
    cy_2d = _extract_result12[4]
    R = _extract_result12[5]
    _extract_result11 = _try_cylinder_rotated_part4(R, cx_2d, e1, cy_2d, e2, np, best_axis, parent_min, parent_max, abs_ax, abs_ay, abs_az, ax, ay, az, non_axis_faces, math)
    if _extract_result11[0] == 1:
        return _extract_result11[1]
    center_3d = _extract_result11[2]
    axis_arr = _extract_result11[3]
    height = _extract_result11[4]
    axis_name = _extract_result11[5]
    angle_tuple = _extract_result11[6]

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


# ============================================================================
# Elliptical cylinder cutter fallback (Q3)
# ============================================================================

def _try_elliptical_cylinder_cutter_part1(
    sorted_planes,
    perp_axes,
    planes_for_intersection,
    cap_axis_idx,
):
    n_planes = len(sorted_planes)

    # Compute ring vertices from intersection of adjacent chord planes.
    ring_pts_2d = []
    for i in range(n_planes):
        n1, d1 = sorted_planes[i]
        n2, d2 = sorted_planes[(i + 1) % n_planes]
        # Solve: n1·p = d1, n2·p = d2 (in 2D perp plane)
        a11 = n1[perp_axes[0]]; a12 = n1[perp_axes[1]]
        a21 = n2[perp_axes[0]]; a22 = n2[perp_axes[1]]
        det = a11 * a22 - a12 * a21
        if abs(det) < 0.01:  # planes nearly parallel — skip
            continue
        x = (d1 * a22 - d2 * a12) / det
        y = (d2 * a11 - d1 * a21) / det
        # Filter out extreme outliers (from numerical instability)
        if abs(x) > 10000 or abs(y) > 10000:
            continue
        ring_pts_2d.append((x, y))

    if len(ring_pts_2d) < CYL_MIN_SEGMENTS:
            return (1, [])

    # Fit a rotated ellipse to the ring vertices.
    # For CSG cutters, the ellipse can be large (radius ~200 HU), making
    # A, C very small and the discriminant B²-4AC tiny. Use a relative
    # threshold instead of the absolute -1e-9 used by _fit_rotated_ellipse.
    fit = _fit_rotated_ellipse(ring_pts_2d,
                               tol_frac=CYL_RADIUS_TOL_FRAC * 2.5,
                               tol_abs=CYL_RADIUS_TOL_ABS * 2.0)
    if fit is None:
            # Retry with looser discriminant threshold for large ellipses
        fit = _fit_rotated_ellipse(ring_pts_2d,
                                   tol_frac=CYL_RADIUS_TOL_FRAC * 2.5,
                                   tol_abs=CYL_RADIUS_TOL_ABS * 2.0,
                                   disc_rel_tol=1e-6)
    if fit is None:
            return (1, [])
    e_cx, e_cy, e_a, e_b, e_phi, _ = fit

    # The ring vertices are on the actual ellipse, so no cos(pi/N) correction needed.
    N = len(planes_for_intersection)

    # Canonical: radius = max(a, b), scale = (a/r, b/r)
    # When phi ≈ ±90° (within 5°), the major axis (a) is along Y, not X.
    # We swap the scale components so they match the world axes, and zero the angle.
    # For other angles (e.g., 30°), we keep the angle — the scale stays (a/r, b/r).
    # Normalize phi to [-90, 90] first (ellipse has 180° symmetry)
    phi_normalized = e_phi
    while phi_normalized > math.pi / 2: phi_normalized -= math.pi
    while phi_normalized < -math.pi / 2: phi_normalized += math.pi
    r_canonical = max(e_a, e_b)
    if abs(abs(phi_normalized) - math.pi / 2) < math.radians(5):
        # Major axis is along Y (phi ≈ ±90°)
        s_perp_0 = e_b / max(e_a, e_b)  # minor / max
        s_perp_1 = e_a / max(e_a, e_b)  # major / max
        e_phi = 0.0  # absorbed into scale swap
    else:
        s_perp_0 = e_a / max(e_a, e_b)
        s_perp_1 = e_b / max(e_a, e_b)

    # Reject if the scale is essentially 1 (within 2%)
    if abs(s_perp_0 - 1.0) < 0.02 and abs(s_perp_1 - 1.0) < 0.02:
        return (1, [])
    if min(s_perp_0, s_perp_1) < 0.1:
        return (1, [])

    # Build world-order scale tuple
    scale_tuple = _cylinder_make_scale_tuple(s_perp_0, s_perp_1, 1.0, cap_axis_idx)

    # Use the ellipse fit's center (e_cx, e_cy) as the emit center
    emit_center = [0.0, 0.0, 0.0]
    return (0, None, e_cx, e_cy, e_phi, N, r_canonical, scale_tuple, emit_center)


def _try_elliptical_cylinder_cutter_part2(
    non_axis_faces,
    _is_box_wall_face,
    perp_axes,
    f,
    n,
    p,
):
    d = _EXTRACT_UNBOUND
    sign = _EXTRACT_UNBOUND
    c = _EXTRACT_UNBOUND
    cn = _EXTRACT_UNBOUND
    cd = _EXTRACT_UNBOUND
    chord_faces = [f for f in non_axis_faces if not _is_box_wall_face(f)]
    if len(chord_faces) < CYL_MIN_SEGMENTS:
        # Not enough chord faces after filtering — use all faces as fallback
        chord_faces = list(non_axis_faces)

    # Collect ALL unique (canonical_normal, d) pairs.
    # For a 12-segment cylinder, there are 12 chord planes. After sign-
    # canonicalization (flip so first non-zero component of n is positive),
    # we get 6 canonical normal directions, each with 2 d values (the two
    # opposite chord planes). CSG fragments may produce duplicate faces
    # (same n, same d) — we dedup by (canonical_n, rounded_d).
    # We do NOT collapse parallel planes to one — we keep both d values
    # because they represent opposite sides of the cylinder.
    import numpy as _np

    # Step 1: Collect all (canonical_n, d) pairs with dedup
    all_canonical = []  # list of (cn, cd) tuples
    for f in chord_faces:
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
        cn = tuple(c * sign for c in n)
        cd = d * sign
        # Dedup by (canonical_n, rounded_d) — exact duplicates only
        is_dup = any(abs(cn[0]-sp[0][0])<0.02 and abs(cn[1]-sp[0][1])<0.02 and
                     abs(cn[2]-sp[0][2])<0.02 and abs(cd-sp[1])<1.0 for sp in all_canonical)
        if not is_dup:
            all_canonical.append((cn, cd))

    if len(all_canonical) < CYL_MIN_SEGMENTS:
        return (1, [])

    # Step 2: Group by canonical normal direction, find min/max d per direction
    # For each direction, the min and max d are the two opposite chord planes.
    # Their average gives n · C (the center component for that direction),
    # regardless of the ellipse asymmetry.
    by_direction = {}  # canonical_n -> [list of d values]
    for cn, cd in all_canonical:
        # Find existing direction (within tolerance)
        found = None
        for existing_cn in by_direction:
            if (abs(cn[0]-existing_cn[0])<0.02 and
                abs(cn[1]-existing_cn[1])<0.02 and
                abs(cn[2]-existing_cn[2])<0.02):
                found = existing_cn
                break
        if found is None:
            found = cn
            by_direction[found] = []
        by_direction[found].append(cd)

    # Step 3: Estimate center using min/max d per direction
    # For direction n with d_min and d_max: n · C = (d_min + d_max) / 2
    # Solve the overdetermined system for C = (cx, cy)
    A_center_list = []
    b_center_list = []
    for cn, d_vals in by_direction.items():
        if len(d_vals) < 2:
            continue  # only one plane for this direction — skip
        d_min = min(d_vals)
        d_max = max(d_vals)
        n_dot_C = (d_min + d_max) / 2.0
        A_center_list.append([cn[perp_axes[0]], cn[perp_axes[1]]])
        b_center_list.append(n_dot_C)
    return (0, None, chord_faces, _np, all_canonical, f, n, p, d, sign, c, cn, cd, A_center_list, b_center_list)


def _try_elliptical_cylinder_cutter_part3(
    A_center_list,
    _np,
    b_center_list,
    all_canonical,
    perp_axes,
    chord_faces,
    n,
):
    if len(A_center_list) < 2:
        return (1, [])

    A_center = _np.array(A_center_list)
    b_center = _np.array(b_center_list)
    center_sol, _, _, _ = _np.linalg.lstsq(A_center, b_center, rcond=None)
    est_cx, est_cy = float(center_sol[0]), float(center_sol[1])

    # Step 4: Keep only planes that are within a reasonable chord distance
    # of the center. For a cylinder, chord_dist = |d - n·C| should be
    # approximately r * cos(π/N) for all planes. Planes with much larger
    # chord_dist are fragment wall faces, not chord faces.
    # Use the median chord distance as the expected value, and reject
    # planes with chord_dist > 2 * median (outliers).
    chord_dists = []
    for cn, cd in all_canonical:
        dist = abs(cd - (est_cx * cn[perp_axes[0]] + est_cy * cn[perp_axes[1]]))
        chord_dists.append((cn, cd, dist))

    if not chord_dists:
        return (1, [])
    median_dist = sorted(d for _, _, d in chord_dists)[len(chord_dists) // 2]

    # Keep planes with chord_dist < 2 * median (generous threshold for ellipses)
    filtered_planes = [(cn, cd) for cn, cd, d in chord_dists if d < 2.0 * median_dist + 5.0]

    if len(filtered_planes) < CYL_MIN_SEGMENTS:
        filtered_planes = [(cn, cd) for cn, cd, _ in chord_dists]

    # Step 5: Map back to original (non-canonical) normals for intersection,
    # then CANONICALIZE the normal direction so all normals point OUTWARD
    # from the center. This ensures 12 unique angles for a 12-segment cylinder
    # (without this, opposite faces have the same normal direction, producing
    # parallel-plane intersections at infinity).
    # For a plane with normal n and distance d, if n·C < d (center is on the
    # positive side), the normal points INWARD. Flip it: (-n, -d).
    planes_for_intersection = []
    for cn, cd in filtered_planes:
        # Find the original face that matches this canonical plane
        best_match = None
        for f in chord_faces:
            n = f.normal
            if not f.points: continue
            p = f.points[0]
            d = sum(n[i] * float(p[i]) for i in range(3))
            sign = 1.0
            for c in n:
                if abs(c) > 1e-6:
                    sign = 1.0 if c > 0 else -1.0
                    break
            f_cn = tuple(c * sign for c in n)
            f_cd = d * sign
            if (abs(f_cn[0]-cn[0])<0.02 and abs(f_cn[1]-cn[1])<0.02 and
                abs(f_cn[2]-cn[2])<0.02 and abs(f_cd-cd)<1.0):
                best_match = (n, d)
                break
        if best_match is not None:
            n, d = best_match
            # Canonicalize: flip so normal points OUTWARD from center
            n_dot_c = n[perp_axes[0]] * est_cx + n[perp_axes[1]] * est_cy
            if n_dot_c < d:
                # Normal points inward — flip
                n = tuple(-c for c in n)
                d = -d
            planes_for_intersection.append((n, d))

    if len(planes_for_intersection) < CYL_MIN_SEGMENTS:
        return (1, [])
    return (0, None, planes_for_intersection, n)


def _try_elliptical_cylinder_cutter_part4(non_axis_faces, parent_min, parent_max):
    f = _EXTRACT_UNBOUND
    n = _EXTRACT_UNBOUND
    p = _EXTRACT_UNBOUND
    deps = _get_deps()
    _side_normal_robust = deps['_side_normal_robust']
    _np_pt = deps['_np_pt']
    _compute_cutter_aabb_from_cavity_walls = deps['_compute_cutter_aabb_from_cavity_walls']
    _compute_cutter_aabb_from_faces = deps['_compute_cutter_aabb_from_faces']

    if len(non_axis_faces) < CYL_MIN_SEGMENTS:
        return (1, [])

    # Determine the cylinder axis: for each face, the normal should be
    # perpendicular to the cylinder axis. The axis is the common "zero"
    # component across all face normals.
    from collections import Counter
    axis_votes = Counter()
    for f in non_axis_faces:
        n = f.normal
        for i in range(3):
            if abs(n[i]) < 0.05:
                axis_votes[i] += 1
    if not axis_votes:
        return (1, [])
    # Pick the axis with the most votes (most faces have ~0 in that component)
    cap_axis_idx = axis_votes.most_common(1)[0][0]

    # For CSG cutters, the cutter AABB from face vertices includes parent box
    # wall vertices, so it returns the parent AABB. Instead, compute the cap
    # z-range from the actual face vertex z-extent along the cap axis.
    # For a cylinder that spans the full parent box height, this equals the
    # parent box z-extent.
    if parent_min is not None and parent_max is not None:
        # Use parent box extent for the cap axis (cylinder fills the box height)
        z_lo = float(parent_min[cap_axis_idx])
        z_hi = float(parent_max[cap_axis_idx])
    else:
        # Fallback: compute from face vertices
        axis_vals = []
        for f in non_axis_faces:
            if f.points:
                for p in f.points:
                    axis_vals.append(float(p[cap_axis_idx]))
        if len(axis_vals) < 2:
            return (1, [])
        z_lo = min(axis_vals)
        z_hi = max(axis_vals)
    height = z_hi - z_lo
    if height < 1.0:
        return (1, [])

    # Compute ring vertices from the intersection of adjacent chord planes.
    # CSG fragment faces don't include actual ring vertices (all fragment face
    # vertices are on the parent box walls). Instead, we compute the ring
    # vertices analytically from the chord plane equations.
    #
    # For two adjacent vertical chord planes (n_i, d_i) and (n_{i+1}, d_{i+1}),
    # the intersection is a vertical line passing through a ring vertex.
    # The (x, y) of the ring vertex satisfies:
    #   n_i[pa0]*x + n_i[pa1]*y = d_i
    #   n_{i+1}[pa0]*x + n_{i+1}[pa1]*y = d_{i+1}
    # This is a 2x2 linear system.

    perp_axes = [i for i in range(3) if i != cap_axis_idx]

    # Filter out faces that are on the parent box walls (not cylinder chord planes).
    # A box wall face has ALL its vertices on one face of the parent box (at
    # parent_min[i] or parent_max[i] for some axis i in perp_axes).
    # A cylinder chord plane has vertices at varying positions on all 4 walls.
    box_tol = 1.0  # HU tolerance for "on the box wall"
    return (0, None, f, n, cap_axis_idx, z_lo, p, height, perp_axes, box_tol)


def _try_elliptical_cylinder_cutter(non_axis_faces, gap_min, gap_max,
                                     parent_min=None, parent_max=None,
                                     interior_axis_faces=None,
                                     fragments=None):
    """Fallback: try to recognize an elliptical (scaled) cylinder cutter.

    Called when _try_cylinder_cutter (circular) fails. Strategy:
    1. Build a synthetic solid from the gap's non-axis faces.
    2. Add 2 synthetic cap faces (axis-aligned with the gap).
    3. Run recognize_cylinder on the synthetic solid.
    4. If it returns a CylinderRec with scale != None, convert to CylinderCutter.

    Returns a list with one CylinderCutter (with scale), or empty list.
    """
    _extract_result16 = _try_elliptical_cylinder_cutter_part4(non_axis_faces, parent_min, parent_max)
    if _extract_result16[0] == 1:
        return _extract_result16[1]
    f = _extract_result16[2]
    n = _extract_result16[3]
    cap_axis_idx = _extract_result16[4]
    z_lo = _extract_result16[5]
    p = _extract_result16[6]
    height = _extract_result16[7]
    perp_axes = _extract_result16[8]
    box_tol = _extract_result16[9]
    def _is_box_wall_face(f):
        """Check if ALL vertices of this face are on a single parent box wall."""
        if parent_min is None or parent_max is None:
            return False
        if not f.points:
            return False
        # Check each wall (6 walls: ±X, ±Y, ±Z)
        for axis in range(3):
            for wall_val in [parent_min[axis], parent_max[axis]]:
                if all(abs(float(p[axis]) - float(wall_val)) < box_tol for p in f.points):
                    return True
        return False

    _extract_result14 = _try_elliptical_cylinder_cutter_part2(non_axis_faces, _is_box_wall_face, perp_axes, f, n, p)
    if _extract_result14[0] == 1:
        return _extract_result14[1]
    chord_faces = _extract_result14[2]
    _np = _extract_result14[3]
    all_canonical = _extract_result14[4]
    f = _extract_result14[5]
    n = _extract_result14[6]
    p = _extract_result14[7]
    A_center_list = _extract_result14[13]
    b_center_list = _extract_result14[14]

    _extract_result15 = _try_elliptical_cylinder_cutter_part3(A_center_list, _np, b_center_list, all_canonical, perp_axes, chord_faces, n)
    if _extract_result15[0] == 1:
        return _extract_result15[1]
    planes_for_intersection = _extract_result15[2]
    n = _extract_result15[3]

    # Sort planes by their normal angle (in the perp plane) to get adjacent pairs.
    def _plane_angle(plane):
        n, d = plane
        return math.atan2(n[perp_axes[1]], n[perp_axes[0]])

    sorted_planes = sorted(planes_for_intersection, key=_plane_angle)
    _extract_result13 = _try_elliptical_cylinder_cutter_part1(sorted_planes, perp_axes, planes_for_intersection, cap_axis_idx)
    if _extract_result13[0] == 1:
        return _extract_result13[1]
    e_cx = _extract_result13[2]
    e_cy = _extract_result13[3]
    e_phi = _extract_result13[4]
    N = _extract_result13[5]
    r_canonical = _extract_result13[6]
    scale_tuple = _extract_result13[7]
    emit_center = _extract_result13[8]
    emit_center[perp_axes[0]] = e_cx
    emit_center[perp_axes[1]] = e_cy
    emit_center[cap_axis_idx] = z_lo

    # If the ellipse is rotated, encode the rotation.
    # Normalize phi to the smallest equivalent angle:
    # - For an N-segment polygon, rotation by 360/N° is a symmetry.
    #   We normalize to [0, 360/N) by subtracting multiples of 360/N.
    # - This avoids the ConvexHull path producing different triangulation
    #   for equivalent rotations (e.g., -150° vs 30° for N=12).
    angle_tuple = None
    if abs(e_phi) > math.radians(1.0):
        phi_deg = math.degrees(e_phi)
        # Normalize to [0, 360)
        phi_deg = phi_deg % 360.0
        if phi_deg > 180: phi_deg -= 360.0
        # Suppress ±180° (no-op for symmetric ellipses)
        if abs(abs(phi_deg) - 180.0) > 1.0:
            if cap_axis_idx == 2:
                angle_tuple = (0.0, 0.0, phi_deg)
            elif cap_axis_idx == 0:
                angle_tuple = (phi_deg, 0.0, 0.0)
            else:
                angle_tuple = (0.0, phi_deg, 0.0)

    return [CylinderCutter(
        center=tuple(float(c) for c in emit_center),
        radius=float(r_canonical),
        height=float(height),
        segments=N,
        axis='xyz'[cap_axis_idx],
        material="tools/toolsnodraw",
        angle=angle_tuple,
        scale=scale_tuple,
    )]