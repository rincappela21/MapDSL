"""General sheared-prism fit (fallback for the simple axis-shift route).

A prism is an extrusion of a polygon: two parallel caps plus walls containing
the extrusion vector.  After a unit-diagonal shear ``S``, the caps stay
parallel, and if ``V`` is the vector from the bottom cap centroid to the top
cap centroid then any ``S`` with::

    S e = V / H          (e = extrusion axis, H = e . V)

reproduces the solid exactly, because:

* the bottom cap polygon is unchanged (the emitted profile is ``S^-1 P``),
* the top cap is that polygon translated by ``V``,
* a wall is determined by its bottom edge plus the extrusion vector.

So the only real unknowns are the six off-diagonal entries of ``S``.  They are
solved from ``S e = V/H`` plus the cap-normal relation ``S^T N = (N . V/H) e``
in the least-squares sense (minimum-norm shear).  The origin is then measured,
not derived: the forward helper is run, sheared, and the offset needed to put
the bottom cap plane on the original plane is read off directly.

Candidates are gated on cap-polygon congruence and on the *emitted* volume
(``area x H x |det S|``) before the caller's re-compile guard sees them.
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from mapdsl.midend.brush_helpers import (_apply_shear_to_sides,
                                            _apply_translation_to_sides,
                                            prism as _forward_prism)
from mapdsl.reverse.extrusion import (cap_edges_congruent, profile_from_tilted_cap, volumes_match)
from mapdsl.reverse.roundtrip_check import _solid_volume

_EXTRACT_UNBOUND = object()




# A[i][j] is the unknown shear index for "shift axis i by axis j", or None on
# the unit diagonal.
_A_IDX = [[None, 0, 1],
          [2, None, 3],
          [4, 5, None]]


def _to_3d(poly, c, perp, axis_idx, r_perp):
    out = []
    for u, v in poly:
        arr = [0.0, 0.0, 0.0]
        arr[perp[0]] = u
        arr[perp[1]] = v
        arr[axis_idx] = c + r_perp[0] * u + r_perp[1] * v
        out.append(np.array(arr))
    return out


def _as_profile(points2d, perp):
    prof = []
    for u, v in points2d:
        vals = [0.0, 0.0, 0.0]
        vals[perp[0]] = u
        vals[perp[1]] = v
        prof.append(SimpleNamespace(x=vals[0], y=vals[1], z=vals[2]))
    return prof


def final_sides_for_check(sheared, origin, axis_idx):
    """Apply the emitted origin translation to the sheared sides."""
    from mapdsl.frontend.ast_nodes import Coord
    off = [0.0, 0.0, 0.0]
    off[axis_idx] = origin
    return _apply_translation_to_sides(sheared, Coord(*off))


def _fit_sheared_prism_part1(parallelism, cap1, cap2, faces):
    N = _EXTRACT_UNBOUND
    axis_idx = _EXTRACT_UNBOUND
    axis_name = _EXTRACT_UNBOUND
    perp = _EXTRACT_UNBOUND
    N_axis = _EXTRACT_UNBOUND
    d_lo = _EXTRACT_UNBOUND
    lo3 = _EXTRACT_UNBOUND
    e = _EXTRACT_UNBOUND
    H = _EXTRACT_UNBOUND
    w = _EXTRACT_UNBOUND
    b2 = _EXTRACT_UNBOUND
    A = _EXTRACT_UNBOUND
    if parallelism > 0.02:
        return (2, None, N, axis_idx, axis_name, perp, N_axis, d_lo, lo3, e, H, w, b2, A)
    N = np.array(cap1[1], dtype=float)
    axis_idx = max(range(3), key=lambda k: abs(N[k]))
    if N[axis_idx] < 0:
        N = -N
    axis_name = "xyz"[axis_idx]
    perp = [k for k in range(3) if k != axis_idx]
    N_axis = float(N[axis_idx])
    if abs(N_axis) < 0.2:
        return (3, None, N, axis_idx, axis_name, perp, N_axis, d_lo, lo3, e, H, w, b2, A)

    d_vals = [float(np.dot(N, p))
              for cap in (cap1, cap2) for p in cap[2].points]
    d_lo, d_hi = min(d_vals), max(d_vals)
    if d_hi - d_lo < 1.0:
        return (3, None, N, axis_idx, axis_name, perp, N_axis, d_lo, lo3, e, H, w, b2, A)

    r_perp = (-float(N[perp[0]]) / N_axis, -float(N[perp[1]]) / N_axis)
    c_lo, c_hi = d_lo / N_axis, d_hi / N_axis

    cap_ids = {cap1[0], cap2[0]}
    wall_faces = [f for fi, f in enumerate(faces) if fi not in cap_ids]
    P_lo = profile_from_tilted_cap(wall_faces, axis_idx, r_perp, c_lo)
    if P_lo is None:
        return (3, None, N, axis_idx, axis_name, perp, N_axis, d_lo, lo3, e, H, w, b2, A)
    P_hi = profile_from_tilted_cap(wall_faces, axis_idx, r_perp, c_hi)
    if P_hi is None or not cap_edges_congruent(P_lo, P_hi):
        return (3, None, N, axis_idx, axis_name, perp, N_axis, d_lo, lo3, e, H, w, b2, A)

    lo3 = _to_3d(P_lo, c_lo, perp, axis_idx, r_perp)
    hi3 = _to_3d(P_hi, c_hi, perp, axis_idx, r_perp)
    V = np.mean(hi3, axis=0) - np.mean(lo3, axis=0)
    e = np.zeros(3)
    e[axis_idx] = 1.0
    H = float(np.dot(V, e))
    if H < 1.0:
        return (3, None, N, axis_idx, axis_name, perp, N_axis, d_lo, lo3, e, H, w, b2, A)
    w = V / H

    # Solve the unit-diagonal shear: A e = w - e and
    # A^T N = (N . w) e - N.
    M = np.zeros((6, 6))
    rhs = np.zeros(6)
    row = 0
    for i in range(3):
        k = _A_IDX[i][axis_idx]
        if k is not None:
            M[row, k] = 1.0
            rhs[row] = (w - e)[i]
            row += 1
    b2 = float(np.dot(N, w)) * e - N
    for j in range(3):
        for i in range(3):
            k = _A_IDX[i][j]
            if k is not None:
                M[row, k] += N[i]
        rhs[row] = b2[j]
        row += 1
    a, _res, _rank, _sv = np.linalg.lstsq(M[:row], rhs[:row], rcond=None)

    A = np.zeros((3, 3))
    for i in range(3):
        for j in range(3):
            if _A_IDX[i][j] is not None:
                A[i, j] = a[_A_IDX[i][j]]
    return (0, None, N, axis_idx, axis_name, perp, N_axis, d_lo, lo3, e, H, w, b2, A)


def _fit_sheared_prism_part2(
    S,
    perp,
    lo3,
    _pivot,
    H,
    solid_vol,
    det,
    axis_name,
    mat,
    shear,
    N,
    d_lo,
    N_axis,
    axis_idx,
    solid,
):
    pt = _EXTRACT_UNBOUND
    base = _EXTRACT_UNBOUND
    eye_minus_s = np.eye(3) - S
    L = S[np.ix_(perp, perp)]
    L_inv = np.linalg.inv(L)
    lo2 = [np.array((float(pt[perp[0]]), float(pt[perp[1]]))) for pt in lo3]
    prof2d = [tuple(L_inv @ q) for q in lo2]
    for _ in range(3):
        C = _pivot(prof2d)
        shift = (eye_minus_s @ C)[perp]
        prof2d = [tuple(L_inv @ (q - shift)) for q in lo2]

    profile = [(round(float(u) * 16) / 16, round(float(vv) * 16) / 16)
               for u, vv in prof2d]
    dedup = []
    for pt in profile:
        if not dedup or pt != dedup[-1]:
            dedup.append(pt)
    if len(dedup) > 1 and dedup[0] == dedup[-1]:
        dedup.pop()
    if len(dedup) < 3:
        return (3, None, pt, base)
    if not volumes_match(dedup, H, solid_vol, shear_det=abs(det)):
        return (3, None, pt, base)

    # Measure the origin: shear the real sides and offset the bottom cap
    # plane onto the original one.
    base = _forward_prism(_as_profile(dedup, perp), H, axis_name, mat)
    sheared = _apply_shear_to_sides(base, shear)
    min_np = min(float(np.dot(N, [float(p.x), float(p.y), float(p.z)]))
                 for side in sheared
                 for p in (side.plane.p1, side.plane.p2, side.plane.p3))
    origin = (d_lo - min_np) / N_axis

    # Cheap volume pre-check: the constructed solid must enclose the
    # original's volume.  Opposite WALL pairs can satisfy every earlier
    # gate and recover a parallelogram with twice the volume; the exact
    # half-space comparison is too brittle at rounding boundaries to use
    # as a hard reject here, but volume is decisive and cheap.
    final_sides = final_sides_for_check(sheared, origin, axis_idx)
    try:
        from mapdsl.reverse.roundtrip_check import _solid_volume as _vol
        v_new = _vol(final_sides)
    except Exception:
        v_new = 0.0
    if solid_vol > 0.0 and v_new > 0.0:
        if abs(v_new - solid_vol) > 0.01 * max(v_new, solid_vol):
            return (3, None, pt, base)
    try:
        from mapdsl.reverse.converter import _aabb_matches
        if not _aabb_matches(solid.sides, final_sides):
            return (3, None, pt, base)
    except Exception:
        pass

    return (1, {
        "profile": dedup,
        "height": H,
        "axis": axis_name,
        "material": mat,
        "shear": shear,
        "origin": float(origin) if abs(origin) > 0.001 else None,
    })
    return (0, None, pt, base)


def fit_sheared_prism(solid, faces, cap_candidates, axis_of_normal,
                      dominant_material) -> dict | None:
    """Fit a full 3D shear to a prism, or return None.

    ``cap_candidates`` is a list of ``(face_index, unit_normal, face)`` for the
    non-axis-aligned faces.  Returns a dict with the ``PrismRec`` fields.
    """
    try:
        solid_vol = _solid_volume(solid.sides)
    except Exception:
        solid_vol = 0.0

    pairs = []
    for i in range(len(cap_candidates)):
        for j in range(i + 1, len(cap_candidates)):
            n1 = cap_candidates[i][1]
            n2 = cap_candidates[j][1]
            dot = sum(x * y for x, y in zip(n1, n2))
            pairs.append((abs(dot + 1.0), cap_candidates[i], cap_candidates[j]))
    pairs.sort(key=lambda entry: entry[0])

    for parallelism, cap1, cap2 in pairs:
        _extract_result = _fit_sheared_prism_part1(parallelism, cap1, cap2, faces)
        N = _extract_result[2]
        axis_idx = _extract_result[3]
        axis_name = _extract_result[4]
        perp = _extract_result[5]
        N_axis = _extract_result[6]
        d_lo = _extract_result[7]
        lo3 = _extract_result[8]
        e = _extract_result[9]
        H = _extract_result[10]
        w = _extract_result[11]
        b2 = _extract_result[12]
        A = _extract_result[13]
        if _extract_result[0] == 2:
            break
        if _extract_result[0] == 3:
            continue
        # Prefer the axis-shift-only form when it still fits exactly: the
        # system is underdetermined and minimum-norm spreads noise into small
        # spurious in-plane shear.
        def _residual(Mx):
            return max(float(np.linalg.norm(Mx @ e - (w - e))),
                       float(np.linalg.norm(Mx.T @ N - b2)))

        A_snapped = A.copy()
        A_snapped[np.abs(A_snapped) < 0.01] = 0.0
        if _residual(A_snapped) <= 1e-2:
            A = A_snapped
        if _residual(A) > 1e-2:
            continue

        S = np.eye(3) + A
        det = float(np.linalg.det(S))
        if det < 0.1:
            continue
        shear = (round(float(A[0, 1]), 5), round(float(A[0, 2]), 5),
                 round(float(A[1, 0]), 5), round(float(A[1, 2]), 5),
                 round(float(A[2, 0]), 5), round(float(A[2, 1]), 5))
        mat = dominant_material(solid.sides)

        # The forward shear pivots about C, the mean of the sides' plane
        # points, so the emitted bottom polygon is S(P - C) + C, not S.P.
        # Pre-compensate the profile for that pivot (C depends on the profile,
        # so iterate; it converges in a couple of passes).
        def _pivot(profile2d):
            base = _forward_prism(_as_profile(profile2d, perp), H, axis_name, mat)
            acc = np.zeros(3)
            n = 0
            for side in base:
                for pt in (side.plane.p1, side.plane.p2, side.plane.p3):
                    acc += np.array([float(pt.x), float(pt.y), float(pt.z)])
                    n += 1
            return acc / max(n, 1)

        _extract_result2 = _fit_sheared_prism_part2(S, perp, lo3, _pivot, H, solid_vol, det, axis_name, mat, shear, N, d_lo, N_axis, axis_idx, solid)
        if _extract_result2[0] == 1:
            return _extract_result2[1]
        if _extract_result2[0] == 3:
            continue

    return None
