#!/usr/bin/env python3
"""Chamfer/bevel/clip recognition for MapDSL reverse converter.

Extracted from vmf_to_mapdsl.py for modularity. Contains:
- BevelRec: standalone bevel brush recognition result (45° chamfer)
- ClipRec: standalone clip brush recognition result (arbitrary angle)
- ChamferRec: unified chamfer recognition result (bevel + clip)
- BevelCutter: bevel-as-CSG-cutter result
- ClipCutter: clip-as-CSG-cutter result
- recognize_bevel: legacy standalone bevel recognizer
- recognize_clip: legacy standalone clip recognizer
- recognize_chamfer: unified chamfer recognizer (Phase C/D — replaces the
  two legacy ones)
- _try_bevel_cutter: bevel cutter classifier (Phase 7c)
- _try_clip_cutter: clip cutter classifier (Phase 7g)
- _FACE_NAMES_BY_AXIS: face-name lookup used by bevel edge recovery

Dependencies on vmf_to_mapdsl.py:
- _group_sides_into_faces: face grouping from raw VMF sides
- _axis_of_normal: axis classification
- _dominant_material: material selection
- _faces_adjacent_to_gap: gap-adjacent face filter
- AXIS_EPSILON: tolerance for axis alignment

These are imported lazily to avoid circular imports.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Optional
import math
import numpy as np

from mapdsl.backend.recog_reasons import enter

_EXTRACT_UNBOUND = object()




# ============================================================================
# Data structures
# ============================================================================

@dataclass
class BevelRec:
    """Result of successful bevel recognition."""
    min: tuple
    max: tuple
    edge: str          # e.g. "top+north"
    amount: float
    material: str


@dataclass
class ClipRec:
    """Result of successful clip recognition."""
    min: tuple
    max: tuple
    point: tuple        # point on the clip plane
    normal: tuple       # clip plane outward normal
    keep: str           # "negative" or "positive"
    material: str


@dataclass
class ChamferRec:
    """Result of successful chamfer recognition.

    Unified result for both 45° bevels and arbitrary-angle clips.
    If is_bevel is True, the chamfer is at 45° and edge/amount are valid.
    If is_bevel is False, the chamfer is at an arbitrary angle and
    point/normal/keep are valid.
    """
    min: tuple
    max: tuple
    material: str
    # Bevel form (45° chamfer)
    is_bevel: bool = True
    edge: str = ""           # e.g. "top+north"
    amount: float = 0.0
    # Clip form (arbitrary angle)
    point: tuple = (0.0, 0.0, 0.0)
    normal: tuple = (0.0, 0.0, 0.0)
    keep: str = "negative"


@dataclass
class BevelCutter:
    """Bevel_brush cutter (Phase 7c).

    The cutter is a beveled box — emitted as `bevel((min) (max), "edge", amount, "mat")`.
    """
    min: tuple
    max: tuple
    edge: str           # e.g. "top+north"
    amount: float
    material: str = "tools/toolsnodraw"


@dataclass
class ClipCutter:
    """Clip_brush cutter (Phase 7g).

    The cutter is a clipped box — emitted as `clip(ref("src"), point, normal, keep)`.
    """
    min: tuple
    max: tuple
    point: tuple        # point on the clip plane
    normal: tuple       # clip plane outward normal (cutter's outward normal)
    keep: str = "negative"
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
            '_group_sides_into_faces': v2m._group_sides_into_faces,
            '_axis_of_normal': v2m._axis_of_normal,
            '_dominant_material': v2m._dominant_material,
            '_faces_adjacent_to_gap': v2m._faces_adjacent_to_gap,
            'AXIS_EPSILON': v2m.AXIS_EPSILON,
        }
    return _deps


# ============================================================================
# Face-name lookup for bevel edge recovery
# ============================================================================

_FACE_NAMES_BY_AXIS = {
    0: {1: 'east',  -1: 'west'},
    1: {1: 'north', -1: 'south'},
    2: {1: 'top',   -1: 'bottom'},
}


# ============================================================================
# Standalone bevel recognizer (legacy — 45° chamfered box)
# ============================================================================

def _recognize_bevel_part1(faces, _axis_of_normal, AXIS_EPSILON):
    i = _EXTRACT_UNBOUND
    sign = _EXTRACT_UNBOUND
    chamfer = None
    box_faces = []
    for f in faces:
        n = f.normal
        zero_axes = [i for i in range(3) if abs(n[i]) < 0.05]
        nonzero_axes = [i for i in range(3) if abs(n[i]) > 0.95 - 0.05]
        # 45° face: exactly 1 zero axis, 2 nonzero axes (each ≈ ±0.707).
        if len(zero_axes) == 1 and len(nonzero_axes) == 0:
            # Check the 2 nonzero components are ≈ ±1/√2
            nz = [n[i] for i in range(3) if abs(n[i]) >= 0.05]
            if len(nz) == 2 and all(abs(abs(v) - 0.70710678) < 0.02 for v in nz):
                if chamfer is None:
                    chamfer = f
                    continue
                else:
                    return (1, None)  # multiple 45° faces — not a single-bevel
        box_faces.append(f)

    if chamfer is None:
        return (1, None)
    if len(box_faces) != 6:
        return (1, None)

    # All 6 box_faces must be axis-aligned.
    for f in box_faces:
        if _axis_of_normal(f.normal) is None:
            return (1, None)

    # The 6 box faces' plane_d values define the AABB.
    # For each axis, find min and max plane_d among the axis-aligned faces
    # along that axis.
    axis_face_d = {0: [], 1: [], 2: []}  # axis_idx → list of (sign, d)
    for f in box_faces:
        for i in range(3):
            if abs(f.normal[i]) > 1 - AXIS_EPSILON:
                sign = 1 if f.normal[i] > 0 else -1
                axis_face_d[i].append((sign, f.plane_d, f))
                break

    mn = [0.0, 0.0, 0.0]
    mx = [0.0, 0.0, 0.0]
    for i in range(3):
        if len(axis_face_d[i]) != 2:
            return (1, None)  # both ±axis faces must be present
        ds = sorted(axis_face_d[i], key=lambda t: t[1])
        # min face has normal -1 (plane_d = -min_coord), max face has +1 (plane_d = +max_coord)
        # Actually: for face at x=x1 with outward normal (-1,0,0): n·p = -x1, so plane_d = -x1.
        # For face at x=x2 with outward normal (+1,0,0): plane_d = x2.
        # So sorted by plane_d: lower = -x1, upper = x2.
        lower_sign, lower_d, _ = ds[0]
        upper_sign, upper_d, _ = ds[1]
        if lower_sign != -1 or upper_sign != +1:
            return (1, None)
        mn[i] = -lower_d
        mx[i] = upper_d

    # Determine the edge spec from the chamfer normal. The chamfer normal
    # has 2 nonzero components on axes (i, j); the edge_axis is the third.
    # The chamfer normal direction follows a specific sign convention
    # based on which axis is the edge_axis (right-hand rule of the cross
    # product of edge_axis_dir × diagonal_dir):
    #   - One trimmed axis ("matching" axis) has its outward sign MATCHED
    #     in the chamfer normal.
    #   - The other trimmed axis has its outward sign OPPOSITE in the chamfer
    #     normal.
    # The "matching" axis depends on edge_axis (cyclic order x→y→z→x):
    #   edge_axis = x → matching axis is y, opposite is z
    #   edge_axis = y → matching axis is z, opposite is x
    #   edge_axis = z → matching axis is x, opposite is y
    n = chamfer.normal
    edge_axis_idx = None
    face_axes = []   # list of (axis_idx, normal_sign)
    return (0, None, chamfer, n, i, sign, mn, mx, edge_axis_idx, face_axes)


def recognize_bevel(solid) -> Optional[BevelRec]:
    """Recognize a chamfered box (bevel helper output).

    Forward helper: bevel((min) (max), "edge", amount, mat) produces 7
    logical faces: 6 box faces + 1 chamfer face at 45°. The chamfer face's
    normal has exactly 2 non-zero components, each ≈ ±0.7071.

    Returns BevelRec on success, None on miss.
    """
    deps = _get_deps()
    _group_sides_into_faces = deps['_group_sides_into_faces']
    _axis_of_normal = deps['_axis_of_normal']
    _dominant_material = deps['_dominant_material']
    AXIS_EPSILON = deps['AXIS_EPSILON']

    faces = _group_sides_into_faces(solid.sides)
    if len(faces) != 7:
        return None

    # Find the chamfer face: normal with exactly 2 non-zero components
    # (each ≈ ±0.7071) and one zero component.
    _extract_result = _recognize_bevel_part1(faces, _axis_of_normal, AXIS_EPSILON)
    if _extract_result[0] == 1:
        return _extract_result[1]
    chamfer = _extract_result[2]
    n = _extract_result[3]
    i = _extract_result[4]
    sign = _extract_result[5]
    mn = _extract_result[6]
    mx = _extract_result[7]
    edge_axis_idx = _extract_result[8]
    face_axes = _extract_result[9]
    for i in range(3):
        if abs(n[i]) < 0.05:
            edge_axis_idx = i
        elif abs(n[i]) > 0.05:
            face_axes.append((i, n[i]))
    if edge_axis_idx is None or len(face_axes) != 2:
        return None

    # Determine matching/opposite axes per the cyclic-order rule.
    CYCLIC_NEXT = {0: 1, 1: 2, 2: 0}  # x→y, y→z, z→x
    matching_axis = CYCLIC_NEXT[edge_axis_idx]
    # face_axes[0] and [1] are the two nonzero axes; figure out which is matching.
    matching_face = None
    opposite_face = None
    for axis_i, sign in face_axes:
        if axis_i == matching_axis:
            matching_face = (axis_i, sign)
        else:
            opposite_face = (axis_i, sign)
    if matching_face is None or opposite_face is None:
        return None

    # For the matching face: chamfer normal sign = trimmed face's outward sign.
    # For the opposite face: chamfer normal sign = OPPOSITE of trimmed face's outward sign.
    # Face names per the bevel() FACE_MAP:
    FACE_NAMES = {(0, 1): "east", (0, -1): "west",
                  (1, 1): "north", (1, -1): "south",
                  (2, 1): "top", (2, -1): "bottom"}
    # Matching face: outward sign = chamfer normal sign.
    m_axis, m_sign = matching_face
    m_face_sign = 1 if m_sign > 0 else -1
    m_name = FACE_NAMES.get((m_axis, m_face_sign))
    # Opposite face: directly decoded too.  The forward helper builds the
    # cut plane from the two face signs verbatim, so BOTH face names take
    # their sign from the chamfer normal's components (verified against all
    # 12 edge specs with the edge-table probe).
    o_axis, o_sign = opposite_face
    o_face_sign = 1 if o_sign > 0 else -1
    o_name = FACE_NAMES.get((o_axis, o_face_sign))
    if m_name is None or o_name is None:
        return None
    # Canonical order: matching face first, opposite face second.
    edge = f"{m_name}+{o_name}"

    # Compute the chamfer amount. The chamfer face passes through the
    # point where face_axes[0] is at (mx_or_mn - sign*amount) and face_axes[1]
    # is at (mx_or_mn - sign*amount). The original box face at axis i with
    # sign s has plane at coord = mx[i] if s=+1 else mn[i]. The shifted
    # coord = that - s*amount. So the chamfer plane_d should equal:
    #   n[0]*shifted_x + n[1]*shifted_y + n[2]*shifted_z
    # Solve for `amount` from the chamfer's plane_d:
    # For face_axes = [(i, s_i), (j, s_j)], with chamfer normal n:
    #   n[i] = s_i * 0.707, n[j] = s_j * 0.707, n[k] = 0 (k=edge_axis)
    # The forward helper places the 45° face through SINGLY-shifted corners:
    #   plane_d = n[i]*coord_i + n[j]*coord_j - max(|n[i]|,|n[j]|)*amount
    # (one axis shifted by `amount` per vertex; dividing by both components
    # recovers exactly half the true amount).
    # So: amount = (n[i]*coord_i + n[j]*coord_j - plane_d) / max(|n[i]|,|n[j]|)
    # where coord_i = mx[i] if s_i=+1 else mn[i].
    n0_axis, n0_sign = face_axes[0]
    n1_axis, n1_sign = face_axes[1]
    coord_0 = mx[n0_axis] if n0_sign > 0 else mn[n0_axis]
    coord_1 = mx[n1_axis] if n1_sign > 0 else mn[n1_axis]
    expected_d_no_chamfer = (n[n0_axis] * coord_0 + n[n1_axis] * coord_1)
    chamfer_d = chamfer.plane_d
    divisor = max(abs(n[n0_axis]), abs(n[n1_axis]))
    amount = (expected_d_no_chamfer - chamfer_d) / divisor
    if amount < 0.5:
        return None
    # Cap amount to half the smallest box dim (sanity: can't chamfer more
    # than half the box without inverting the geometry).
    min_dim = min(mx[i] - mn[i] for i in range(3))
    if amount > min_dim / 2 + 1.0:
        return None

    mat = _dominant_material(solid.sides)
    return BevelRec(
        min=tuple(float(c) for c in mn),
        max=tuple(float(c) for c in mx),
        edge=edge,
        amount=float(amount),
        material=mat,
    )


# ============================================================================
# Standalone clip recognizer (legacy — sliced box)
# ============================================================================

def _recognize_clip_part2(nonzero, axis_faces, cn, AXIS_EPSILON, clip_face):
    if len(nonzero) == 2 and all(abs(abs(v) - 0.70710678) < 0.02 for v in nonzero):
        return (1, None)  # it's a bevel, not a clip

    # Reject wedge diagonals: a wedge's diagonal face has +Z component
    # > 0.1 AND a horizontal component. We require either the clip face
    # to be near-vertical (|nz| < 0.1) OR near-horizontal (|nz| > 0.9).
    # Actually that's too restrictive. Let's just check that this isn't
    # a wedge by ensuring we have 6+ axis-aligned faces (a wedge has only 5).
    # Already enforced (>= 5 axis faces), so if it's exactly 5, it could
    # be a wedge. Disambiguate by checking the clip normal isn't a "ramp"
    # (rising in Z with a horizontal component — that's a wedge diagonal).
    if len(axis_faces) == 5:
        # Check for wedge-like diagonal: nz > 0.1 AND a horizontal component.
        if 0.1 < abs(cn[2]) < 0.95:
            horiz = math.sqrt(cn[0]**2 + cn[1]**2)
            if horiz > 0.1:
                return (1, None)  # looks like a wedge diagonal

    # Extract the box AABB from the axis-aligned faces.
    # Group axis faces by axis index, find min/max plane_d per axis.
    axis_face_d = {0: [], 1: [], 2: []}
    for f in axis_faces:
        for i in range(3):
            if abs(f.normal[i]) > 1 - AXIS_EPSILON:
                sign = 1 if f.normal[i] > 0 else -1
                axis_face_d[i].append((sign, f.plane_d))
                break

    mn = [None, None, None]
    mx = [None, None, None]
    for i in range(3):
        # We need at least one face on each side of each axis (or a face
        # parallel to the clip plane). If both ±axis faces are present,
        # use them. If only one is present, the clip plane must be parallel
        # to the missing axis face — recover from the clip face points.
        pos = [d for (s, d) in axis_face_d[i] if s > 0]
        neg = [d for (s, d) in axis_face_d[i] if s < 0]
        if pos and neg:
            mx[i] = max(pos)
            mn[i] = -min(neg)  # negative face has plane_d = -coord
        elif pos:  # only +axis face present; clip cut off the -axis face
            mx[i] = max(pos)
            # Recover mn[i] from the clip face's points along axis i.
            coords_i = [float(p[i]) for p in clip_face.points]
            if not coords_i:
                return (1, None)
            mn[i] = min(coords_i)
        elif neg:  # only -axis face present
            mn[i] = -max(neg)  # max plane_d corresponds to most-positive coord
            coords_i = [float(p[i]) for p in clip_face.points]
            if not coords_i:
                return (1, None)
            mx[i] = max(coords_i)
        else:
            return (1, None)

    # Sanity check.
    for i in range(3):
        if mn[i] is None or mx[i] is None or mx[i] - mn[i] < 1.0:
            return (1, None)

    # Compute clip point: any point on the clip plane. Use the centroid
    # of the clip face's plane points (these are on the clip plane).
    # Cut plane anchor: use ONE actual plane point (the first merged side's
    # p1) rather than the mean of the merged face's points. The clip plane
    # key must reproduce a side's own fitted plane exactly — averaging
    # several 6-significant-digit side planes drifts the cut plane by up to
    # ~1 HU, and a recompile slice off by that much grazes neighbouring box
    # edges (e.g. a real but paper-thin strip on a tangent face) that the
    # original solid never had, so the recognition guard rejects the claim.
    if len(clip_face.points) < 3:
        return (1, None)
    return (0, None, mn, mx)


def recognize_clip(solid) -> Optional[ClipRec]:
    """Recognize a clipped box (clip_brush helper output).

    Forward helper: clip_brush(brush, point, normal, keep, mat) slices a
    box along an arbitrary plane, keeping one side. The result has 7+
    logical faces: 5-6 original box faces + 1 new clip-plane face. Unlike
    a bevel, the clip plane can be at any angle (NOT necessarily 45°).

    To avoid colliding with bevel, we require the clip face to NOT be at
    45° (within tolerance). To avoid colliding with wedge, we require
    more than 1 non-axis-aligned face OR exactly 1 non-axis-aligned face
    that isn't a 45° chamfer.

    Returns ClipRec on success, None on miss.
    """
    deps = _get_deps()
    _group_sides_into_faces = deps['_group_sides_into_faces']
    _axis_of_normal = deps['_axis_of_normal']
    _dominant_material = deps['_dominant_material']
    AXIS_EPSILON = deps['AXIS_EPSILON']

    faces = _group_sides_into_faces(solid.sides)
    if len(faces) < 7:
        return None

    # Split faces into axis-aligned vs non-axis-aligned.
    axis_faces = []
    non_axis_faces = []
    for f in faces:
        if _axis_of_normal(f.normal) is not None:
            axis_faces.append(f)
        else:
            non_axis_faces.append(f)

    # We need at least 5 axis-aligned faces (a box has 6; one might be
    # entirely removed by the clip plane).
    if len(axis_faces) < 5:
        return None
    # Exactly 1 non-axis-aligned face (the clip plane).
    if len(non_axis_faces) != 1:
        return None

    clip_face = non_axis_faces[0]
    cn = clip_face.normal

    # Reject 45° chamfer faces (those are bevels, not clips).
    nonzero = [abs(cn[i]) for i in range(3) if abs(cn[i]) > 0.05]
    _extract_result2 = _recognize_clip_part2(nonzero, axis_faces, cn, AXIS_EPSILON, clip_face)
    if _extract_result2[0] == 1:
        return _extract_result2[1]
    mn = _extract_result2[2]
    mx = _extract_result2[3]
    px = float(clip_face.points[0][0])
    py = float(clip_face.points[0][1])
    pz = float(clip_face.points[0][2])
    clip_point = (px, py, pz)

    # The clip normal: clip_brush's `normal` arg points "away from kept
    # side when keep='negative'". The VMF stores the outward normal of
    # the new face — which points AWAY from the brush interior (toward
    # the discarded side). So VMF outward normal == clip_brush `normal`.
    # keep="negative" is the default.
    clip_normal = tuple(float(c) for c in cn)

    # Determine keep side: if the original box center (before clip) was
    # on the negative side of the clip plane (n·p - d < 0), the kept
    # portion is the "negative" side. The clip_face's plane_d = n·p for
    # any p on the plane. Box center = midpoint of (mn, mx). If
    # n·center < plane_d, the center is on the negative side, kept.
    box_center = np.array([(mn[i] + mx[i]) / 2.0 for i in range(3)])
    n_dot_center = float(np.array(clip_normal).dot(box_center))
    keep = "negative" if n_dot_center < clip_face.plane_d else "positive"

    mat = _dominant_material(solid.sides)
    return ClipRec(
        min=tuple(float(c) for c in mn),
        max=tuple(float(c) for c in mx),
        point=clip_point,
        normal=clip_normal,
        keep=keep,
        material=mat,
    )


# ============================================================================
# Unified chamfer recognizer (Phase C/D — replaces recognize_bevel + recognize_clip)
# ============================================================================

def _recognize_chamfer_part3(
    faces,
    _axis_of_normal,
    axis_faces,
    miss,
    AXIS_EPSILON,
    _dominant_material,
    solid,
):
    i = _EXTRACT_UNBOUND
    non_axis_faces = []
    for f in faces:
        if _axis_of_normal(f.normal) is not None:
            axis_faces.append(f)
        else:
            non_axis_faces.append(f)

    # We need at least 4 axis-aligned faces (a box has 6; clip might remove 1-2
    # adjacent faces in a corner clip). Per M7 fix: corner clips are valid.
    if len(axis_faces) < 4:
        return (1, miss(f"{len(axis_faces)} axis faces < 4"))
    # Exactly 1 non-axis-aligned face (the chamfer/clip plane).
    if len(non_axis_faces) != 1:
        return (1, miss(f"{len(non_axis_faces)} non-axis faces (need exactly 1)"))

    chamfer_face = non_axis_faces[0]
    cn = chamfer_face.normal

    # Check if it's a 45° bevel or an arbitrary-angle clip.
    nonzero = [abs(cn[i]) for i in range(3) if abs(cn[i]) > 0.05]
    is_bevel = (len(nonzero) == 2 and
                all(abs(abs(v) - 0.70710678) < 0.02 for v in nonzero))

    # (No wedge-like diagonal gate here.)  The dispatch tries the wedge
    # recognizers FIRST, so the only way a wedge-shaped solid reaches this
    # recognizer is that `wedge()` did not reproduce it (5-face triangle
    # profiles with the tangent wall dropped, non-helper slope positions, …)
    # — exactly the box+1cut family.  A false clip claim still cannot survive:
    # the validation guard re-compiles the text and compares half-spaces.

    # Extract the box AABB from the axis-aligned faces.
    axis_face_d = {0: [], 1: [], 2: []}
    for f in axis_faces:
        for i in range(3):
            if abs(f.normal[i]) > 1 - AXIS_EPSILON:
                sign = 1 if f.normal[i] > 0 else -1
                axis_face_d[i].append((sign, f.plane_d))
                break

    mn = [None, None, None]
    mx = [None, None, None]
    for i in range(3):
        pos = [d for (s, d) in axis_face_d[i] if s > 0]
        neg = [d for (s, d) in axis_face_d[i] if s < 0]
        if pos and neg:
            mx[i] = max(pos)
            mn[i] = -min(neg)
        elif pos:
            mx[i] = max(pos)
            coords_i = [float(p[i]) for p in chamfer_face.points]
            if coords_i:
                mn[i] = min(coords_i)
        elif neg:
            mn[i] = -max(neg)
            coords_i = [float(p[i]) for p in chamfer_face.points]
            if coords_i:
                mx[i] = max(coords_i)
        else:
            # Both +axis and -axis faces missing (corner clip).
            coords_i = [float(p[i]) for p in chamfer_face.points]
            if coords_i:
                mn[i] = min(coords_i)
                mx[i] = max(coords_i)
            else:
                return (1, miss(f"no chamfer-face coords to recover axis {i}"))

    for i in range(3):
        if mn[i] is None or mx[i] is None or mx[i] - mn[i] < 1.0:
            span = None if (mn[i] is None or mx[i] is None) else mx[i] - mn[i]
            return (1, miss(f"axis {i} bounds unusable (span={span})"))

    mat = _dominant_material(solid.sides)
    return (0, None, chamfer_face, cn, is_bevel, axis_face_d, i, mn, mx, mat)


def _recognize_chamfer_part4(is_bevel, chamfer_face, miss, mx, mn, mat, solid):
    if is_bevel:
        # --- Bevel path (45° chamfer) ---
        # Recover edge spec from chamfer normal.  The forward helper builds
        # the cut plane directly from the two face signs
        # (normal[f1_axis] = f1_sign, normal[f2_axis] = f2_sign), so the
        # plane normal's signs ARE the two face names' signs — decode them
        # directly.  The historical matching/opposite-cyclic negation picked
        # a mismatched edge for all 12 spec combinations (edge-table probe),
        # costing a guard reject for the entire 45°-chamfer family.
        n = chamfer_face.normal
        FACE_NAMES = {(0, 1): "east", (0, -1): "west",
                      (1, 1): "north", (1, -1): "south",
                      (2, 1): "top", (2, -1): "bottom"}
        edge_parts = []
        for i in range(3):
            if abs(n[i]) > 0.05:
                name = FACE_NAMES.get((i, 1 if n[i] > 0 else -1))
                if name is None:
                    return (1, miss(f"chamfer normal has no face name on axis {i}"))
                edge_parts.append(name)
        if len(edge_parts) != 2 or any(p is None for p in edge_parts):
            return (1, miss(f"{len(edge_parts)} chamfer axes (need 2)"))
        edge = '+'.join(edge_parts)

        face_axes = [(i, n[i]) for i in range(3) if abs(n[i]) > 0.05]

        # Finding #2 fix: recover amount via plane equation.
        # d = n·corner − n_j·amount (singly-shifted corners; see below).
        n0_axis, n0_sign = face_axes[0]
        n1_axis, n1_sign = face_axes[1]
        coord_0 = mx[n0_axis] if n0_sign > 0 else mn[n0_axis]
        coord_1 = mx[n1_axis] if n1_sign > 0 else mn[n1_axis]
        d_corner = n[n0_axis] * coord_0 + n[n1_axis] * coord_1
        # The forward helper places the 45° face through SINGLY-shifted
        # corners (one axis shifted by `amount` per vertex), so the plane is:
        #   d = n·corner − n_j·amount   (the chamfered component only)
        # Dividing by BOTH components (the old doubly-shifted convention)
        # recovers exactly half the true amount.
        divisor = max(abs(n[n0_axis]), abs(n[n1_axis]))
        if divisor < 1e-9:
            return (1, miss("degenerate chamfer normal divisor"))
        amount = (d_corner - chamfer_face.plane_d) / divisor
        if amount < 0.5:
            return (1, miss(f"bevel amount {amount:.2f} < 0.5"))
        # Verify the edge form by construction instead of guessing from the
        # amount: a genuine chamfer can exceed half the smallest dimension (a
        # 32-HU chamfer on a 24-HU-thick slab), while a 45-degree clip that
        # removes a whole face cannot be reproduced by it.  Build the helper
        # output and compare oriented half-spaces.
        from mapdsl.midend.brush_helpers import chamfer as _forward_chamfer
        from mapdsl.frontend.ast_nodes import Coord
        try:
            _edge_sides = _forward_chamfer(Coord(*mn), Coord(*mx), edge,
                                          float(amount), mat)
        except Exception:
            _edge_sides = None
        if _edge_sides is not None:
            from mapdsl.reverse.converter import (_halfspace_set,
                                                  _halfspace_sets_match_within)
            _hs_solid = _halfspace_set(solid.sides)
            _hs_edge = _halfspace_set(_edge_sides)
            if (_hs_edge == _hs_solid
                    or _halfspace_sets_match_within(_hs_solid, _hs_edge)):
                return (1, ChamferRec(
                    min=tuple(float(c) for c in mn),
                    max=tuple(float(c) for c in mx),
                    material=mat,
                    is_bevel=True,
                    edge=edge,
                    amount=float(amount),
                ))
        is_bevel = False  # Fall through to the clip path
    return (0, None, is_bevel)


def recognize_chamfer(solid) -> Optional[ChamferRec]:
    """Recognize a chamfered/clipped box (unified bevel + clip recognizer).

    Handles both:
    - 45° chamfer (bevel output): 7 faces, 6 axis + 1 at 45° → emit as bevel
    - Arbitrary-angle clip (clip_brush output): 7+ faces, 5-6 axis + 1 non-45° → emit as clip

    Fixes:
    - Finding #2: bevel amount recovered via plane equation (not vertex pairing)
    - Finding #7: clip keep-side recovered from original box center (not clipped center)

    Returns ChamferRec on success, None on miss.
    """
    deps = _get_deps()
    _group_sides_into_faces = deps['_group_sides_into_faces']
    _axis_of_normal = deps['_axis_of_normal']
    _dominant_material = deps['_dominant_material']
    AXIS_EPSILON = deps['AXIS_EPSILON']
    miss = enter('chamfer')

    faces = _group_sides_into_faces(solid.sides)
    if len(faces) < 5:  # 4 axis + 1 non-axis = 5 (corner clip removed 2 axis faces)
        return miss(f"face count {len(faces)} < 5")

    # Split faces into axis-aligned vs non-axis-aligned.
    axis_faces = []
    _extract_result3 = _recognize_chamfer_part3(faces, _axis_of_normal, axis_faces, miss, AXIS_EPSILON, _dominant_material, solid)
    if _extract_result3[0] == 1:
        return _extract_result3[1]
    chamfer_face = _extract_result3[2]
    cn = _extract_result3[3]
    is_bevel = _extract_result3[4]
    axis_face_d = _extract_result3[5]
    i = _extract_result3[6]
    mn = _extract_result3[7]
    mx = _extract_result3[8]
    mat = _extract_result3[9]

    # Routing guard: a bevel slices a corner OFF two adjacent faces — after
    # a bevel, both trimmed faces still exist (trimmed).  If the box face on
    # one of the chamfer normal's axes is entirely ABSENT, the cut removed
    # the whole face: a corner/face clip.  The edge+amount form cannot
    # reproduce that topology (its recompile reacts the removed faces back
    # with extra slivers/plane sets), so emit point+normal instead, which
    # reconstructs exactly the face set present in the source.
    if is_bevel:
        for i in range(3):
            if abs(cn[i]) < 0.05:
                continue
            s = 1 if cn[i] > 0 else -1
            if not any(sign == s for (sign, d) in axis_face_d[i]):
                is_bevel = False  # whole +s face gone: clip form
                break

    _extract_result4 = _recognize_chamfer_part4(is_bevel, chamfer_face, miss, mx, mn, mat, solid)
    if _extract_result4[0] == 1:
        return _extract_result4[1]
    is_bevel = _extract_result4[2]

    if not is_bevel:
        # --- Clip path (arbitrary angle or 45° corner clip) ---
        # Finding #7 fix: compute keep from the ORIGINAL box center,
        # not the clipped center. The original box center is the midpoint
        # of (mn, mx) — this is the center BEFORE the clip was applied.
        # If the clip removed an axis face, mn[i] or mx[i] was recovered
        # from the chamfer face points, which gives the correct original bounds.
        # Cut plane anchor: see recognize_clip — one real plane point from
        # the clip face, not the mean over several side planes (averaging
        # drifts the cut by up to ~1 HU and slices strips the original
        # solid never had).
        if len(chamfer_face.points) < 3:
            return miss(f"clip face has {len(chamfer_face.points)} points < 3")
        cx = float(chamfer_face.points[0][0])
        cy = float(chamfer_face.points[0][1])
        cz = float(chamfer_face.points[0][2])
        clip_point = (cx, cy, cz)

        clip_normal = tuple(float(c) for c in cn)

        # Determine keep side using the ORIGINAL box center
        box_center = ((mn[0] + mx[0]) / 2.0,
                      (mn[1] + mx[1]) / 2.0,
                      (mn[2] + mx[2]) / 2.0)
        n_dot_center = (clip_normal[0] * box_center[0] +
                        clip_normal[1] * box_center[1] +
                        clip_normal[2] * box_center[2])
        keep = "negative" if n_dot_center < chamfer_face.plane_d else "positive"

        return ChamferRec(
            min=tuple(float(c) for c in mn),
            max=tuple(float(c) for c in mx),
            material=mat,
            is_bevel=False,
            point=clip_point,
            normal=clip_normal,
            keep=keep,
        )


# ============================================================================
# Cutter recognizers (Phase 7c / 7g — gap-based classifiers)
# ============================================================================

def _try_bevel_cutter_part5(faces, gap_min, gap_max, parent_max, parent_min):
    deps = _get_deps()
    _faces_adjacent_to_gap = deps['_faces_adjacent_to_gap']

    boundary = _faces_adjacent_to_gap(faces, gap_min, gap_max)
    # Deduplicate opposite faces
    seen = set()
    unique_boundary = []
    for f in boundary:
        key = tuple(round(c, 2) for c in f.normal)
        neg_key = tuple(round(-c, 2) for c in f.normal)
        if key in seen or neg_key in seen:
            continue
        seen.add(key)
        unique_boundary.append(f)
    if len(unique_boundary) != 1:
        return (1, None)
    face = unique_boundary[0]
    normal = face.normal
    # The face normal here is the FRAGMENT's outward normal at the cavity
    # wall, which points INTO the cavity (opposite of the cutter's outward
    # normal). Negate to get the cutter's outward normal for edge recovery.
    cutter_normal = tuple(-c for c in normal)
    abs_n = [abs(c) for c in cutter_normal]
    non_zero = [(i, c) for i, c in enumerate(abs_n) if c > 0.1]
    if len(non_zero) != 2:
        return (1, None)
    (i, v1), (j, v2) = non_zero
    if abs(v1 - v2) > 0.15:
        return (1, None)  # not 45°

    # Use the cutter's outward normal (not the fragment's) for edge detection
    normal = cutter_normal

    # Determine which side of the parent the chamfer is on.
    # The gap doesn't reach the parent boundary on the chamfered side.
    # We also use the chamfer face's vertices to recover the cutter's
    # full bounds (the gap only captures the axis-aligned part).
    cutter_min = list(gap_min)
    cutter_max = list(gap_max)

    # Axis i: chamfered — recover the cutter's actual boundary from the
    # chamfer face's vertices, NOT by extending to the parent boundary.
    # The chamfer face has 4 vertices: 2 at the cutter's full boundary
    # (un-shifted) and 2 at the shifted position (inset by `amount`).
    # The un-shifted vertices are at the EXTREME of the face on axis i.
    if face.points:
        i_vals = sorted({round(float(p[i]), 1) for p in face.points})
        if len(i_vals) >= 2:
            # The cutter's boundary on axis i is the extreme value
            # in the direction of the cutter's outward normal.
            if normal[i] > 0:
                cutter_max[i] = i_vals[-1]
                cutter_min[i] = min(i_vals[0], cutter_min[i])
                cutter_ni = 1
            else:
                cutter_min[i] = i_vals[0]
                cutter_max[i] = max(i_vals[-1], cutter_max[i])
                cutter_ni = -1
        else:
            cutter_ni = 1 if normal[i] > 0 else -1
    elif abs(gap_max[i] - parent_max[i]) > 1.0:
        cutter_max[i] = parent_max[i]
        cutter_ni = 1
    elif abs(gap_min[i] - parent_min[i]) > 1.0:
        cutter_min[i] = parent_min[i]
        cutter_ni = -1
    else:
        cutter_ni = 1 if normal[i] > 0 else -1
        if cutter_ni > 0:
            cutter_max[i] = parent_max[i]
        else:
            cutter_min[i] = parent_min[i]
    return (0, None, face, normal, i, j, cutter_min, cutter_max, cutter_ni)


def _try_bevel_cutter_part6(
    j,
    cutter_nj,
    f1,
    cutter_ni,
    cutter_max,
    i,
    cutter_min,
    face,
    normal,
):
    f2 = _FACE_NAMES_BY_AXIS[j].get(cutter_nj, 'north')
    edge = f"{f1}+{f2}"

    # Amount = distance from the cutter's chamfered corner to the shifted corner.
    # The chamfer face has 4 vertices: 2 at the cutter's boundary (un-shifted)
    # and 2 at the shifted position (inset by `amount`).
    # The cutter's boundary on axis i is cutter_max[i] (if chamfer on max side)
    # or cutter_min[i] (if chamfer on min side).
    # Amount = boundary_val - shifted_val (the difference between the
    # un-shifted and shifted vertices on the chamfered axis).
    cutter_face_i = cutter_max[i] if cutter_ni > 0 else cutter_min[i]
    cutter_face_j = cutter_max[j] if cutter_nj > 0 else cutter_min[j]
    if face.points:
        # Recover amount from the plane equation, not face vertices.
        # The fragment's non-axis face may NOT be the cutter's chamfer face
        # (it could be a face created by CSG triangulation), so vertex-based
        # amount recovery gives wrong results.
        #
        # The chamfer plane equation: n[i]*y + n[j]*z = d
        # The un-chamfered corner is at (cutter_face_i, cutter_face_j).
        # The chamfer plane passes through the shifted corner:
        #   (cutter_face_i - sign_i*amount, cutter_face_j - sign_j*amount)
        # So: n[i]*(cutter_face_i - sign_i*amount) + n[j]*(cutter_face_j - sign_j*amount) = d
        # → n[i]*cutter_face_i + n[j]*cutter_face_j - amount*(n[i]*sign_i + n[j]*sign_j) = d
        # → amount = (n[i]*cutter_face_i + n[j]*cutter_face_j - d) / (n[i]*sign_i + n[j]*sign_j)
        #
        # For 45° chamfer: n[i] = ±0.707, n[j] = ±0.707
        # n[i]*sign_i + n[j]*sign_j = 0.707 + 0.707 = 1.414 (= √2)
        # So: amount = (n[i]*cutter_face_i + n[j]*cutter_face_j - d) / √2
        #
        # But the face here is the FRAGMENT's face (inward normal), so we
        # need to use the CUTTER's outward normal (negated).
        # Also, the face's plane_d may use a different sign convention.
        # Use the approach from recognize_bevel: compute from face plane.
        # The face normal is the FRAGMENT's outward normal (points INTO cavity).
        # The cutter's outward normal is the NEGATIVE.
        # But the sign doesn't matter for the amount formula because we take abs.
        n_i = normal[i]
        n_j = normal[j]
        # Get the face plane_d
        if face.points:
            p = face.points[0]
            face_d = n_i * float(p[i]) + n_j * float(p[j])
        else:
            face_d = 0.0
        # Expected d if no chamfer (corner at cutter_face_i, cutter_face_j)
        expected_d = n_i * cutter_face_i + n_j * cutter_face_j
        # Amount = |expected_d - face_d| / |n_i|
        # The chamfer plane passes through singly-shifted corners:
        #   (face_i, face_j - amount) and (face_i - amount, face_j)
        # Both give: d = n_i*face_i + n_j*face_j - n_j*amount
        # So: expected_d - d = n_j * amount → amount = (expected_d - d) / |n_j|
        # For 45°: n_i = n_j, so dividing by either gives the same result.
        divisor = abs(n_i)
        if divisor > 1e-6:
            amount = abs(expected_d - face_d) / divisor
        else:
            amount = 16.0
        # Sanity: amount should be positive and reasonable
        if amount < 0.5:
            amount = 16.0
    else:
        amount = 16.0

    # Note: the bevel sanity check (amount > min_dim/2) is NOT applied here
    # because the gap AABB only captures the axis-aligned part of the cutter.
    # The bevel face extends beyond the gap AABB, so min_dim is too small.
    # The sanity check is only useful in the face_db path where the cutter
    # AABB is computed from ALL wall faces (including non-axis).

    return (1, BevelCutter(min=tuple(cutter_min), max=tuple(cutter_max),
                       edge=edge, amount=amount))
    return (0, None)


def _try_bevel_cutter(faces: list, gap_min: tuple, gap_max: tuple,
                      parent_min: tuple, parent_max: tuple):
    """Phase 7c: Classify a gap as a bevel cutter (1 face at 45°).

    The bevel cutter is a box with one edge chamfered at 45°. The gap AABB
    from _decompose_gaps only captures the axis-aligned part of the gap —
    the chamfer cuts into the parent wall, so the gap doesn't extend to
    the full cutter bounds on the chamfered axes.

    We recover the full cutter AABB by extending the gap AABB to the parent
    boundary on the chamfered axes. The chamfer is on the side where the
    gap DOESN'T reach the parent boundary.
    """
    _extract_result5 = _try_bevel_cutter_part5(faces, gap_min, gap_max, parent_max, parent_min)
    if _extract_result5[0] == 1:
        return _extract_result5[1]
    face = _extract_result5[2]
    normal = _extract_result5[3]
    i = _extract_result5[4]
    j = _extract_result5[5]
    cutter_min = _extract_result5[6]
    cutter_max = _extract_result5[7]
    cutter_ni = _extract_result5[8]
    # Axis j: chamfered — same approach
    if face.points:
        j_vals = sorted({round(float(p[j]), 1) for p in face.points})
        if len(j_vals) >= 2:
            if normal[j] > 0:
                cutter_max[j] = j_vals[-1]
                cutter_min[j] = min(j_vals[0], cutter_min[j])
                cutter_nj = 1
            else:
                cutter_min[j] = j_vals[0]
                cutter_max[j] = max(j_vals[-1], cutter_max[j])
                cutter_nj = -1
        else:
            cutter_nj = 1 if normal[j] > 0 else -1
    elif abs(gap_max[j] - parent_max[j]) > 1.0:
        cutter_max[j] = parent_max[j]
        cutter_nj = 1
    elif abs(gap_min[j] - parent_min[j]) > 1.0:
        cutter_min[j] = parent_min[j]
        cutter_nj = -1
    else:
        cutter_nj = 1 if normal[j] > 0 else -1
        if cutter_nj > 0:
            cutter_max[j] = parent_max[j]
        else:
            cutter_min[j] = parent_min[j]

    # Edge name from the chamfer direction (cutter's outward normal)
    f1 = _FACE_NAMES_BY_AXIS[i].get(cutter_ni, 'top')
    _extract_result6 = _try_bevel_cutter_part6(j, cutter_nj, f1, cutter_ni, cutter_max, i, cutter_min, face, normal)
    if _extract_result6[0] == 1:
        return _extract_result6[1]


def _try_clip_cutter(faces: list, gap_min: tuple, gap_max: tuple):
    """Phase 7g: Classify a gap as a clip cutter (1 face at any angle ≠ 45°)."""
    deps = _get_deps()
    _faces_adjacent_to_gap = deps['_faces_adjacent_to_gap']

    boundary = _faces_adjacent_to_gap(faces, gap_min, gap_max)
    # Deduplicate opposite faces (a clip produces 2 opposite non-axis faces)
    seen = set()
    unique_boundary = []
    for f in boundary:
        key = tuple(round(c, 2) for c in f.normal)
        neg_key = tuple(round(-c, 2) for c in f.normal)
        if key in seen or neg_key in seen:
            continue
        seen.add(key)
        unique_boundary.append(f)
    if len(unique_boundary) != 1:
        return None
    face = unique_boundary[0]
    normal = face.normal
    # Note: 45° faces ARE accepted here. The bevel recognizer (_try_bevel_cutter)
    # is tried first and has a sanity check that rejects 45° faces with too-large
    # amounts (which are actually clip planes, not real chamfers).
    if face.points:
        p = face.points[0]
        point = (float(p[0]), float(p[1]), float(p[2]))
    else:
        point = (0.0, 0.0, 0.0)
    return ClipCutter(min=gap_min, max=gap_max, point=point,
                      normal=tuple(float(c) for c in normal))
