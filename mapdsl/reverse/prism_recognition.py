#!/usr/bin/env python3
"""Prism recognition for MapDSL reverse converter.

Extracted from vmf_to_mapdsl.py for modularity. Contains:
- PrismRec: standalone prism recognition result
- PrismCutter: prism-as-CSG-cutter result
- recognize_prism: standalone prism brush recognizer (extruded convex polygon)
- _try_prism_cutter: prism cutter recognizer (half-plane intersection)
- Prism helper functions (_convex_hull_2d, _order_polygon_ccw)

Dependencies on vmf_to_mapdsl.py:
- _axis_of_normal, _axis_index_of: axis classification
- _group_sides_into_faces: logical-face grouping
- _opposite_pair_separation: distance between opposite cap planes
- _dominant_material: material selection
- _faces_adjacent_to_gap: gap-adjacent face filter

Phase 5.2b: tool-textured solids (playerclip, nodraw, skip, trigger, ...)
dropped it in this module now emitted as prisms() instead of rejected. The
re-compile recognition guard (only run when a candidate is round-tripped
and every emit_solid fallback path is exact) is the safety net, so a replay
that does not reproduce the raw volume still loses its claim. This unlocks
the big invisible clip/nodraw beams and chamfered columns that decompiled
maps build as tool-textured world brushes (ROADMAP "Phase 5.2").

These are imported lazily to avoid circular imports.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Optional
import math

from mapdsl.backend.recog_reasons import enter


# ============================================================================
# Data structures
# ============================================================================

@dataclass
class PrismRec:
    """Result of successful prism recognition."""
    profile: list            # list of (x, y) tuples in 2D (perpendicular plane)
    height: float
    axis: str                # "x" | "y" | "z"
    material: str
    shear: tuple = None      # (sxy, sxz, syx, syz, szx, szy) or None
    origin: object = None    # cap-plane anchor offset (Phase 5.2b) as Coord/s tuple


@dataclass
class PrismCutter:
    """Prism cutter (Phase 7e).

    The cutter is an extruded polygon — emitted as `prism([(x y), ...], height, "axis", "mat")`.
    """
    profile: list       # list of (x, y) tuples in 2D (perpendicular plane)
    height: float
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
            '_dominant_material': v2m._dominant_material,
            '_NON_HELPER_MATERIALS': v2m._NON_HELPER_MATERIALS,
            '_faces_adjacent_to_gap': v2m._faces_adjacent_to_gap,
            '_side_normal_robust': v2m._side_normal_robust,
            '_np_pt': v2m._np_pt,
        }
    return _deps


# ============================================================================
# Geometry helpers (prism-specific)
# ============================================================================

def _convex_hull_2d(points: list) -> Optional[list]:
    """Andrew's monotone-chain 2D convex hull. Returns hull vertices in
    CCW order, or None if degenerate."""
    pts = sorted(set((round(x, 6), round(y, 6)) for x, y in points))
    if len(pts) < 3:
        return None

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    # Concatenate, dropping the last point of each (it's the first of the other).
    hull = lower[:-1] + upper[:-1]
    if len(hull) < 3:
        return None
    return hull


def _clip_halfplanes_2d(planes: list, pts: list):
    """Intersect 2D half-spaces (a x + b y <= d) and return the polygon.

    `pts` are points known to lie on the boundary; every one must remain
    inside the intersection, otherwise the solid is not a convex extrusion of
    these walls and a prism() emission would invent a shape.

    Returns CCW vertices starting at the lexicographically smallest corner,
    snapped to the 1/16 HU write grid, or None.
    """
    if len(planes) < 3 or not pts:
        return None

    cx = sum(p[0] for p in pts) / len(pts)
    cy = sum(p[1] for p in pts) / len(pts)
    span = max(max(abs(p[0] - cx) for p in pts),
               max(abs(p[1] - cy) for p in pts))
    r = 4.0 * span + 1024.0
    poly = [(cx - r, cy - r), (cx + r, cy - r),
            (cx + r, cy + r), (cx - r, cy + r)]
    for a, b, d in planes:
        clipped = []
        m = len(poly)
        for i in range(m):
            p1 = poly[i]
            p2 = poly[(i + 1) % m]
            d1 = a * p1[0] + b * p1[1] - d
            d2 = a * p2[0] + b * p2[1] - d
            if d1 <= 1e-6:
                clipped.append(p1)
            if (d1 > 1e-6) != (d2 > 1e-6):
                t = d1 / (d1 - d2)
                clipped.append((p1[0] + t * (p2[0] - p1[0]),
                                p1[1] + t * (p2[1] - p1[1])))
        poly = clipped
        if len(poly) < 3:
            return None

    # Every wall point must lie inside the intersection.  A point outside means
    # another wall clipped this one away -- the solid is not a convex extrusion
    # of these walls (non-convex profile) and prism() would invent a shape.
    for x, y in pts:
        for a, b, d in planes:
            if a * x + b * y - d > 0.5:
                return None

    # Snap to the 1/16 HU grid: decompiled points carry ~1e-2 noise, and this is
    # well inside the guard's 0.25 HU plane-offset quantum.
    snapped = [(round(x * 16) / 16, round(y * 16) / 16) for x, y in poly]
    profile = []
    for pt in snapped:
        if not profile or pt != profile[-1]:
            profile.append(pt)
    while len(profile) > 1 and profile[0] == profile[-1]:
        profile.pop()
    if len(profile) < 3:
        return None

    area = 0.0
    for i in range(len(profile)):
        x1, y1 = profile[i]
        x2, y2 = profile[(i + 1) % len(profile)]
        area += (x2 - x1) * (y2 + y1)
    if area > 0:                      # clockwise -> reverse to CCW
        profile.reverse()
    start = profile.index(min(profile))
    return profile[start:] + profile[:start]


def _profile_from_wall_planes(wall_faces, cap_axis_idx, cap_plane):
    """Recover the cross-section polygon from the wall half-spaces.

    The profile's vertices are where adjacent wall planes meet, so intersecting
    the walls is exact while the walls' stored points are not: a decompiled
    brush carries three arbitrary points per face, and on an axis-aligned
    profile those happen to be corners but on a *rotated* profile they sit
    mid-edge.  The old point-hull route therefore produced a smaller polygon
    and its "every projected point is a hull corner" test refused a solid that
    `prism()` reproduces exactly (ROADMAP 5.5 item 3).

    Returns CCW vertices starting at the lexicographically smallest corner (the
    order `_convex_hull_2d` produced, so an axis-aligned profile comes out
    exactly as before), or None when the half-spaces do not bound a convex
    polygon containing every wall point.
    """
    perp = [i for i in range(3) if i != cap_axis_idx]
    planes = []
    pts = []
    for w in wall_faces:
        n = w.normal
        nl = math.sqrt(sum(float(c) ** 2 for c in n))
        if nl < 1e-9 or not w.points:
            return None
        a = float(n[perp[0]]) / nl
        b = float(n[perp[1]]) / nl
        na = float(n[cap_axis_idx]) / nl
        if abs(a) < 1e-6 and abs(b) < 1e-6:
            return None
        # The wall's plane is n.p = d.  Slice it at the cross-section plane
        # (axis = cap_plane) so a small residual axis component is projected
        # exactly instead of being folded into the offset.
        d = sum(a * float(p[perp[0]]) + b * float(p[perp[1]])
                + na * float(p[cap_axis_idx]) for p in w.points) / len(w.points)
        planes.append((a, b, d - na * cap_plane))
        for p in w.points:
            pts.append((float(p[perp[0]]), float(p[perp[1]])))
    return _clip_halfplanes_2d(planes, pts)


def _profile_from_tilted_cap(wall_faces, cap_axis_idx, shear_perp,
                             cap_plane_const):
    """Recover the cross-section on a TILTED cap plane.

    The cap plane is ``axis = r . (u, v) + c`` (``r`` is the recovered
    axis-shift shear).  A wall plane ``n . p = d`` intersects it in the 2D line

        (n_u + n_axis * r_u) u + (n_v + n_axis * r_v) v = d - n_axis * c

    which is the exact wall/cap intersection.  Returns the same polygon
    format as `_profile_from_wall_planes`, or None.
    """
    perp = [i for i in range(3) if i != cap_axis_idx]
    planes = []
    pts = []
    for w in wall_faces:
        n = w.normal
        nl = math.sqrt(sum(float(c) ** 2 for c in n))
        if nl < 1e-9 or not w.points:
            return None
        na = float(n[cap_axis_idx]) / nl
        a0 = float(n[perp[0]]) / nl
        b0 = float(n[perp[1]]) / nl
        a = a0 + na * shear_perp[0]
        b = b0 + na * shear_perp[1]
        if abs(a) < 1e-6 and abs(b) < 1e-6:
            return None
        d0 = sum(a0 * float(p[perp[0]]) + b0 * float(p[perp[1]])
                 + na * float(p[cap_axis_idx]) for p in w.points) / len(w.points)
        planes.append((a, b, d0 - na * cap_plane_const))
        for p in w.points:
            pts.append((float(p[perp[0]]), float(p[perp[1]])))
    return _clip_halfplanes_2d(planes, pts)


def _order_polygon_ccw(points: list) -> list:
    """Order 2D polygon points CCW starting from the lowest-x point.

    Historical helper — no longer used by recognize_prism (the convex hull
    already returns CCW points in deterministic order). Kept for reference
    and any future caller that needs atan2-based ordering.
    """
    pts = list(points)
    cx = sum(p[0] for p in pts) / len(pts)
    cy = sum(p[1] for p in pts) / len(pts)
    return sorted(pts, key=lambda p: math.atan2(p[1] - cy, p[0] - cx))


# Profile false-positive gates.  These were literals inside recognize_prism;
# they are named here because the re-compile validation guard, not the gate,
# is what actually decides whether a claim survives (see ROADMAP 5.2b), so the
# thresholds are a coverage/triage knob rather than a safety property.
MIN_PROFILE_AREA = 32.0      # HU^2 — a 4x8 profile
MIN_PROFILE_SIDE = 2.0       # HU — shortest profile edge
MAX_PROFILE_ASPECT = 128.0   # longest/shortest profile edge
#
# These were 256/16, then 64/4 with an aspect cap of 8 (Phase 5.5).  The old
# floors were tuned before the re-compile guard existed and rejected real
# geometry; the aspect cap outlived them and rejected every long thin prism
# (a 1000x30 wall profile is aspect 33).
#
# Chosen by measurement on the then-raw residue with
# `tests/out/probe_prism_gate2.py`, which disables the gates, takes the guard's
# verdict once per solid and then reports which thresholds let guard-accepted
# claims through:
#
# | floors (area / side / aspect) | byre guard-ok | dust2 guard-ok |
# |---|---|---|
# | 64 / 4 / 8 (5.5) | 0 | 0 |
# | 64 / 4 / 16 | 49 | 85 |
# | 64 / 2 / 128 | **155** | 95 |
# | 32 / 2 / 128 (chosen) | **155** | **129** |
# | 32 / 2 / unlimited | 155 | 129 |
#
# 32/2/128 is where both maps plateau, and every solid it admits is one the
# guard re-compiles to the same half-spaces — the gate was never the safety
# property (see ROADMAP 5.2b/5.5).  A 2-HU edge is still 32x the 1/16 HU write
# grid, so the emitted profile is not a quantisation artefact.


# ============================================================================
# Standalone prism recognizer
# ============================================================================

def recognize_prism(solid) -> Optional[PrismRec]:
    """Recognize a convex prism (extruded polygon).

    Forward helper: prism([(x y), ...], height, axis, mat) extrudes a 2D
    polygon along `axis` by `height`. The brush has N+2 logical faces:
    2 caps (axis-aligned along `axis`) + N side walls (perpendicular to
    cap axis). Caps may be triangulated (multiple triangles per cap if
    N>3 — fan triangulation gives N-2 triangles per cap).

    This recognizer handles convex profiles only. Concave profiles are
    split into multiple sub-brushes by the forward helper, so they appear
    as separate solids in the VMF — each sub-brush is convex.

    Returns PrismRec on success, None on miss.
    """
    deps = _get_deps()
    _group_sides_into_faces = deps['_group_sides_into_faces']
    _axis_of_normal = deps['_axis_of_normal']
    miss = enter('prism')
    _axis_index_of = deps['_axis_index_of']
    _opposite_pair_separation = deps['_opposite_pair_separation']
    _dominant_material = deps['_dominant_material']

    faces = _group_sides_into_faces(solid.sides)
    # Need at least 5 logical faces (triangular prism = 3 walls + 2 caps).
    # Reject >32 (avoid pathological inputs).
    if len(faces) < 5 or len(faces) > 32:
        return miss(f"face count {len(faces)} (need 5..32)")

    # Find the cap axis by trying each candidate (x, y, z). For a prism,
    # exactly 2 faces have normals along ±cap_axis. Other faces are walls.
    cap_pair = None
    wall_faces = None
    cap_axis_idx = None
    for trial_axis in range(3):
        caps = []
        walls = []
        for f in faces:
            ax = _axis_of_normal(f.normal)
            if ax is not None and _axis_index_of(ax) == trial_axis:
                caps.append(f)
            else:
                walls.append(f)
        if len(caps) == 2:
            # Check they're opposite (one +axis, one -axis).
            ax_a = _axis_of_normal(caps[0].normal)
            ax_b = _axis_of_normal(caps[1].normal)
            if ax_a is None or ax_b is None:
                continue
            if ax_a == ax_b:
                continue  # both same sign — not opposite; not a prism
            # Verify walls are perpendicular to cap axis.
            ok = True
            for w in walls:
                if abs(w.normal[trial_axis]) > 0.05:
                    ok = False
                    break
            if not ok:
                continue
            if len(walls) < 3:
                continue
            # Phase C / 5.2: the 1-cut bevel (6 axis faces + one chamfer)
            # belongs to recognize_chamfer, so it must not be claimed here.
            # A box with 2+ chamfered corners, on the other hand, is exactly
            # a polygon-profile prism (e.g. cross-section hexagon extruded
            # along an axis — real maps have thousands of these playersclip
            # beams and wall chamfers; see ROADMAP "Phase 5.2"), and prism()
            # reproduces it. So the gate is: at least 2 non-axis-aligned walls.
            # The remaining false-positive gates below (profile area, min
            # side, height, aspect ratio, non-helper materials) plus the
            # re-compile validation guard still protect real boxes.
            non_axis_walls = [w for w in walls if _axis_of_normal(w.normal) is None]
            if len(non_axis_walls) < 2:
                continue
            cap_pair = caps
            wall_faces = walls
            cap_axis_idx = trial_axis
            break
    if cap_pair is None or cap_axis_idx is None:
        return miss("no axis-aligned cap pair with >=2 sloped walls")
    cap_axis_name = "xyz"[cap_axis_idx]

    # A 4-wall prism is only "just a box" when its profile is a rectangle.
    # Real maps also carry rhombic beams: a unit box sheared along the cap
    # axis has four walls, but two of them sit at 45 degrees and no
    # box/parallelepiped form reproduces it (a shear keeps face pairs
    # parallel, and the rhombus's opposite walls are not).  Those are the
    # "parallelogram slabs" of the Phase 5.2 diagnosis (~150/map).  The
    # rectangle test runs after the profile is built, see below.
    four_wall = len(wall_faces) == 4

    # The 2 cap planes' separation = height (using opposite-pair formula
    # d1 + d2 to handle boxes offset from the origin correctly).
    height = _opposite_pair_separation(cap_pair)
    if height < 1.0:
        return miss(f"cap separation {height:.2f} < 1.0")
    # Phase 5.2b: where the cap planes sit along the extrusion axis. The
    # plain prism grammar anchors the profile at ax=0 and extrudes
    # 0..height, so a solid whose caps live at, e.g., x=-1440 round-trips
    # only if the anchor is carried along (the reverse emitter puts it in
    # the prism()'s origin= kwarg). Pairs keyed at zero omit it.
    try:
        cap_min = min(float(p[cap_axis_idx]) for f in cap_pair for p in f.points)
        if abs(cap_min) < 0.001:
            cap_min = 0.0
    except Exception:
        cap_min = 0.0

    # Build the 2D profile. Each wall face has a plane that intersects the
    # cap plane in a line. The profile vertices are the intersections of
    # adjacent wall planes (with each other AND with the cap plane).
    #
    # Preferred route: intersect the wall half-spaces (exact for rotated
    # profiles, see _profile_from_wall_planes).  Fallback: collect ALL plane
    # points from the wall faces, drop the cap-axis component and take the
    # convex hull of those 2D points -- which is only the profile when the
    # stored points are already the corners.
    perp_axes = [i for i in range(3) if i != cap_axis_idx]
    profile = _profile_from_wall_planes(wall_faces, cap_axis_idx, cap_min)
    if profile is None:
        # Fallback: project the wall points and hull them.  This is only exact
        # when the stored points are already profile corners, i.e. on an
        # axis-aligned profile; `_profile_from_wall_planes` handles the rest.
        pts_2d = []
        for w in wall_faces:
            for p in w.points:
                pts_2d.append((float(p[perp_axes[0]]), float(p[perp_axes[1]])))
        if len(pts_2d) < 3:
            return miss(f"only {len(pts_2d)} projected wall points")
        # Round/snap the projected points.  Two purposes:
        # 1) dedupe exact duplicates, and
        # 2) Phase 5.2: decompiled VMFs carry ~1e-2 HU float noise in the wall
        #    plane points (e.g. z=-319.996 sitting next to z=-320 from a shared
        #    vertex).  The previous round-to-0.001 dedupe kept that noise as an
        #    extra profile vertex, so the convex hull emitted 5 corners while the
        #    unique-point check demanded 6 — and every textbook prism on real maps
        #    (playerclip beams, wall chamfers) was rejected.  Snap to a 1/16 HU
        #    grid instead, which is well inside the validation guard's 0.25 HU
        #    plane-offset quantum, so noise collapses onto the real vertex.
        pts_2d_unique = list({(round(x * 16) / 16, round(y * 16) / 16)
                              for x, y in pts_2d})
        if len(pts_2d_unique) < 3:
            return miss(f"only {len(pts_2d_unique)} distinct projected points")

        # Compute convex hull of the 2D points. For a clean prism the points
        # all lie on the boundary, so the hull = the profile polygon.
        try:
            profile = _convex_hull_2d(pts_2d_unique)
        except Exception:
            return miss("convex hull raised")
        if profile is None or len(profile) < 3:
            return miss("degenerate convex hull")
        # Convexity: _convex_hull_2d returns only the hull, so by construction
        # it's convex. But verify all original points are on/inside the hull
        # (a sanity check that this is actually a convex prism, not a
        # non-convex shape that happened to merge into too few faces).
        if len(profile) != len(pts_2d_unique):
            # Some points are interior — the profile is non-convex or the
            # walls don't all live on the hull boundary. Skip.
            return miss(f"{len(pts_2d_unique)} projected points vs {len(profile)} "
                        "hull corners: profile not convex / loose points")

    # Both routes return CCW points starting from the lexicographically
    # smallest (x, y) point. This is deterministic and matches the forward
    # compiler's processing order. The old _order_polygon_ccw (atan2 sort from
    # centroid) produced a different starting point, causing the fragmenter to
    # split differently on round-trip (pentagon vertex ordering bug).

    # 4 walls + a rectangular profile IS a box: leave it to recognize_box.
    # A non-rectangular (e.g. rhombic) 4-gon is a real prism, not a box.
    if four_wall:
        rect = True
        for i in range(4):
            x1, y1 = profile[i]
            x2, y2 = profile[(i + 1) % 4]
            if min(abs(x2 - x1), abs(y2 - y1)) > 1e-3:
                rect = False
                break
        if rect:
            return miss("rectangle profile: box's job")

    # False-positive rejection: minimum size check.  The thresholds are the
    # module constants above (32 HU² / 2 HU / aspect 128, measured in Phase
    # 5.6); they exist to keep obviously degenerate profiles out of the
    # recompile path, not to decide what a prism is — the guard does that.
    if len(profile) >= 3:
        # Compute profile area, minimum and maximum side lengths
        area = 0.0
        min_side = float('inf')
        max_side = 0.0
        n_pts = len(profile)
        for i in range(n_pts):
            x1, y1 = profile[i]
            x2, y2 = profile[(i + 1) % n_pts]
            area += (x2 - x1) * (y2 + y1)
            side_len = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
            if side_len < min_side:
                min_side = side_len
            if side_len > max_side:
                max_side = side_len
        area = abs(area) / 2
        # The height floor used to be 16 HU, which rejected the real-map
        # parallelogram slabs (8 HU thick, e.g. byre solids 6/78/903/906).
        # Thickness adds no false-positive risk that the profile gates do not
        # already cover: a slab must still be a real polygon extrusion and the
        # re-compile guard proves the emission before it is accepted.
        if (area < MIN_PROFILE_AREA or min_side < MIN_PROFILE_SIDE
                or height < 1.0):
            return miss(f"profile too small (area={area:.0f}, "
                        f"min_side={min_side:.1f}, height={height:.1f})")
        # Aspect ratio check: reject elongated slivers
        if min_side > 0 and max_side / min_side > MAX_PROFILE_ASPECT:
            return miss(f"sliver profile (aspect {max_side / min_side:.1f} > "
                        f"{MAX_PROFILE_ASPECT:.0f})")

    mat = _dominant_material(solid.sides)
    # Phase 5.2b: tool-textured invisible volumes (player clip, skip,
    # trigger, ...) are NO LONGER rejected on material alone. They are
    # exactly the shapes the user is reviewing in Hammer — those
    # collision volumes implement as prisms, and the re-compile
    # validation guard proves each candidate round-trips within
    # tolerance before it is accepted. (Note: nodraw was never in the
    # rejected set, blocklods are valid cutter materials.)
    # Deps cleanup: _NON_HELPER_MATERIALS no longer needed here.
    return PrismRec(
        profile=[(float(x), float(y)) for x, y in profile],
        height=float(height),
        axis=cap_axis_name,
        material=mat,
        origin=cap_min if cap_min else None,
    )


# ============================================================================
# Sheared prism recognizer (Z-shift shear via cap normal)
# ============================================================================

def recognize_prism_sheared(solid) -> Optional[PrismRec]:
    """Recognize a sheared prism.

    For Z-shift shear (szx, szy with axis=z): the caps tilt, and the
    cap normal becomes (-szx, -szy, 1) / norm.
    Recovery: szx = -n_x/n_z, szy = -n_y/n_z.

    The bottom profile is the same as the original (shear only shifts Z
    by X/Y), so we can recover the profile from the bottom cap vertices.
    """
    import math
    import numpy as np

    deps = _get_deps()
    _side_normal_robust = deps['_side_normal_robust']
    miss = enter('prism_sheared')
    _axis_of_normal = deps['_axis_of_normal']
    _np_pt = deps['_np_pt']
    _dominant_material = deps['_dominant_material']
    _group_sides_into_faces = deps.get('_group_sides_into_faces', None)

    # Group sides into faces
    if _group_sides_into_faces is not None:
        faces = _group_sides_into_faces(solid.sides)
    else:
        # Fallback: each side is its own face
        faces = []
        for side in solid.sides:
            n = _side_normal_robust(side)
            if n is None:
                continue
            from collections import namedtuple
            Face = namedtuple('Face', ['normal', 'points'])
            faces.append(Face(normal=n, points=(side.p1, side.p2, side.p3)))

    if len(faces) < 5:
        return miss(f"face count {len(faces)} < 5")

    # Find the cap faces — they should be nearly parallel but NOT axis-aligned
    # (tilted by the shear). In a sheared prism, the caps have normals that
    # are NOT axis-aligned.
    cap_candidates = []
    for i, f in enumerate(faces):
        n = f.normal
        nl = math.sqrt(n[0]**2 + n[1]**2 + n[2]**2)
        if nl < 1e-9:
            continue
        n_unit = (n[0]/nl, n[1]/nl, n[2]/nl)
        ax = _axis_of_normal(n_unit)
        if ax is not None:
            continue  # axis-aligned — not a sheared cap
        # Check if this face has a significant Z component (could be a tilted cap)
        if abs(n_unit[2]) > 0.5:
            cap_candidates.append((i, n_unit, f))

    if len(cap_candidates) < 2:
        return miss(f"{len(cap_candidates)} tilted cap candidates (need 2)")

    # Find two cap faces that are nearly antiparallel (opposite normals)
    best_pair = None
    best_dot = 1.0
    for i in range(len(cap_candidates)):
        for j in range(i + 1, len(cap_candidates)):
            n1 = cap_candidates[i][1]
            n2 = cap_candidates[j][1]
            dot = n1[0]*n2[0] + n1[1]*n2[1] + n1[2]*n2[2]
            if abs(dot + 1.0) < best_dot:  # closest to -1 (antiparallel)
                best_dot = abs(dot + 1.0)
                best_pair = (cap_candidates[i], cap_candidates[j])

    # Caps are exactly parallel planes.  The old 0.1 threshold also accepted
    # faces that only happen to be ~0.93 opposed (a wedge's bottom and slope),
    # which then cost a full recompile proving them wrong.  One degree is
    # still far looser than decompiler noise.
    if best_pair is None or best_dot > 0.02:
        return miss(f"no parallel cap pair (best |dot+1| = {best_dot:.3f})")

    cap1 = best_pair[0]
    cap2 = best_pair[1]
    n1 = cap1[1]  # unit normal

    # Determine which axis this prism is along (the axis with the largest
    # |normal component| among the cap normals)
    abs_n = [abs(n1[i]) for i in range(3)]
    axis_idx = abs_n.index(max(abs_n))
    axis_name = "xyz"[axis_idx]
    perp_axes = [i for i in range(3) if i != axis_idx]

    # The pair above is only a CAP pair if everything else is a wall, i.e.
    # parallel to the extrusion axis.  Near-antiparallel faces are common in
    # arbitrary solids (dust2 589: two side walls of an ordinary y-extruded
    # prism that happen to be 0.985 opposed), and without this test the
    # recognizer invents tilted caps out of walls: it then recovers a
    # nonsense profile (3 points, height 29 for a 64-HU solid) that the
    # re-compile guard throws away.  Claiming those costs a full recompile
    # per solid and hides the real reason the solid is raw — on the 5.4
    # residue that was 201 of byre's 433 and 78 of dust2's 311.
    cap_ids = {cap1[0], cap2[0]}
    for fi, f in enumerate(faces):
        if fi in cap_ids:
            continue
        fn = f.normal
        fl = math.sqrt(fn[0] ** 2 + fn[1] ** 2 + fn[2] ** 2)
        if fl < 1e-9:
            continue
        if abs(fn[axis_idx] / fl) > 0.05:
            return miss("candidate caps are walls: another face is not "
                        "parallel to the extrusion axis")

    # The cap planes are n . p = d.  Orient the normal to positive axis so a
    # cap plane can be written  axis = r . (u, v) + c.  That r is exactly the
    # axis-shift shear the forward path applies (z' = z + szx*x + szy*y).
    n_axis = n1[axis_idx]
    if abs(n_axis) < 0.01:
        return miss(f"cap normal has only {abs(n_axis):.3f} on its own axis")
    if n_axis < 0:
        n1 = tuple(-c for c in n1)
        n_axis = -n_axis
    sz_axis_0 = -n1[perp_axes[0]] / n_axis
    sz_axis_1 = -n1[perp_axes[1]] / n_axis

    # Snap near-zero
    if abs(sz_axis_0) < 0.001:
        sz_axis_0 = 0.0
    if abs(sz_axis_1) < 0.001:
        sz_axis_1 = 0.0

    if abs(sz_axis_0) < 0.01 and abs(sz_axis_1) < 0.01:
        return miss("cap tilt below 0.01: not sheared")

    if abs(sz_axis_0) > 2.0 or abs(sz_axis_1) > 2.0:
        return miss(f"implausible shear ({sz_axis_0:.2f}, {sz_axis_1:.2f})")
    r_perp = (sz_axis_0, sz_axis_1)

    # Cap plane constants along the oriented normal.  Every stored cap point
    # lies on its plane, so min/max are the two planes exactly.
    cap_vals = [sum(n1[i] * float(p[i]) for i in range(3))
                for cap in (cap1, cap2) for p in cap[2].points]
    c_lo = min(cap_vals) / n_axis
    c_hi = max(cap_vals) / n_axis
    height = c_hi - c_lo
    if height < 1.0:
        return miss(f"height {height:.2f} < 1.0")

    # Recover the profile from the WALL planes on the tilted bottom cap.  The
    # cap's stored points are just three arbitrary points on its plane (a cap
    # is one side, even for a 12-gon cylinder), so they cannot describe the
    # cross-section; the walls can.
    wall_faces = [f for i, f in enumerate(faces) if i not in cap_ids]
    profile = _profile_from_tilted_cap(wall_faces, axis_idx, r_perp, c_lo)
    if profile is None:
        return miss("tilted-cap profile did not bound a convex polygon")

    # Build shear tuple (6-element form)
    shear_world = [0.0] * 6
    if axis_idx == 2:  # axis=z: szx=index 4, szy=index 5
        shear_world[4] = round(sz_axis_0, 3)  # szx
        shear_world[5] = round(sz_axis_1, 3)  # szy
    elif axis_idx == 0:  # axis=x: sxz=index 1, syz=index 3
        shear_world[1] = round(sz_axis_0, 3)  # sxz
        shear_world[3] = round(sz_axis_1, 3)  # syz
    else:  # axis=y: sxz=index 1, szx=index 4
        shear_world[1] = round(sz_axis_0, 3)  # sxz (shift x by z)
        shear_world[4] = round(sz_axis_1, 3)  # szx (shift z by x)

    mat = _dominant_material(solid.sides)

    # The forward prism applies shear about the geometric center of the sides
    # it built (mean of all plane points), not about the world origin.  That
    # center is triangulation-weighted, so derive it from the same helper
    # instead of assuming the profile centroid: origin must cancel the pivot
    # term  r . center  for the cap plane to land on c_lo.
    from types import SimpleNamespace
    from mapdsl.midend.brush_helpers import prism as _forward_prism
    _prof3d = []
    for _u, _v in profile:
        _vals = [0.0, 0.0, 0.0]
        _vals[perp_axes[0]] = _u
        _vals[perp_axes[1]] = _v
        _prof3d.append(SimpleNamespace(x=_vals[0], y=_vals[1], z=_vals[2]))
    _base = _forward_prism(_prof3d, height, axis_name, mat)
    _n = 0
    _sum = [0.0, 0.0]
    for _side in _base:
        for _pt in (_side.plane.p1, _side.plane.p2, _side.plane.p3):
            _vals = (float(_pt.x), float(_pt.y), float(_pt.z))
            _sum[0] += _vals[perp_axes[0]]
            _sum[1] += _vals[perp_axes[1]]
            _n += 1
    if _n == 0:
        return miss("forward prism produced no sides to locate the shear pivot")
    pivot_u, pivot_v = _sum[0] / _n, _sum[1] / _n
    origin = c_lo + sz_axis_0 * pivot_u + sz_axis_1 * pivot_v

    return PrismRec(
        profile=profile,
        height=height,
        axis=axis_name,
        material=mat,
        shear=tuple(shear_world),
        origin=float(origin) if abs(origin) > 0.001 else None,
    )

def _try_prism_cutter(faces: list, gap_min: tuple, gap_max: tuple,
                      fragments: list = None,
                      parent_min: tuple = None,
                      parent_max: tuple = None,
                      interior_axis_faces: list = None):
    """Phase 7e: Classify a gap as a prism cutter (extruded polygon).

    Part A fix: also uses interior_axis_faces to recover axis-aligned walls
    that _collect_non_axis_faces would have dropped. This allows recognition
    of prisms with axis-aligned sides (e.g., triangular prisms with one side
    aligned to X or Y).

    The polygon profile is recovered by half-plane intersection of all
    wall faces (both non-axis and interior axis-aligned).
    """
    deps = _get_deps()
    _faces_adjacent_to_gap = deps['_faces_adjacent_to_gap']
    _group_sides_into_faces = deps['_group_sides_into_faces']
    _axis_of_normal = deps['_axis_of_normal']
    _axis_index_of = deps['_axis_index_of']

    # Step 1: Determine the extrusion axis from the NON-AXIS faces only.
    # All non-axis wall faces share a common zero-axis (the extrusion axis).
    non_axis_boundary = _faces_adjacent_to_gap(faces, gap_min, gap_max)
    if len(non_axis_boundary) < 2:
        return None  # need at least 2 non-axis faces to determine extrusion axis

    zero_axes_per_face = []
    for f in non_axis_boundary:
        za = set(i for i, c in enumerate(f.normal) if abs(c) < 0.05)
        zero_axes_per_face.append(za)
    common_zero = set.intersection(*zero_axes_per_face) if zero_axes_per_face else set()
    if len(common_zero) != 1:
        return None

    extrude_axis_idx = common_zero.pop()
    extrude_axis = 'xyz'[extrude_axis_idx]

    # Step 2: Filter interior axis faces to only include WALL faces (not caps).
    # A wall face's normal is perpendicular to the extrusion axis, meaning
    # the normal's component on the extrusion axis is ~0.
    # Cap faces (normal parallel to extrusion axis) are NOT walls — they're
    # the top/bottom of the prism.
    wall_axis_faces = []
    if interior_axis_faces is not None:
        gap_boundary_axis = _faces_adjacent_to_gap(interior_axis_faces, gap_min, gap_max)
        for f in gap_boundary_axis:
            # Only include faces whose normal has ~0 component on the extrusion axis
            if abs(f.normal[extrude_axis_idx]) < 0.05:
                wall_axis_faces.append(f)

    # Step 3: Combine non-axis and filtered axis wall faces.
    boundary = list(non_axis_boundary) + wall_axis_faces
    if len(boundary) < 3:
        return None

    # Do NOT deduplicate by normal direction here. Each wall face is a
    # separate half-plane constraint, even if two faces are opposite pairs
    # (they constrain opposite sides of the polygon). Deduplicating would
    # lose half the constraints and produce a degenerate polygon.
    # However, we DO need to deduplicate faces that are on the EXACT SAME
    # plane (same normal + same plane_d), since the forward emitter
    # triangulates faces and the grouping may produce duplicate logical
    # faces from multiple fragments sharing the same wall.
    # We deduplicate AFTER computing the half-plane lines (with sign
    # normalization), since the same wall may appear with slightly different
    # normals due to floating-point but the same line equation.
    # This is done in the lines loop below.
    unique_faces = boundary

    # 2D plane (a, b) perpendicular to extrude_axis
    if extrude_axis_idx == 2:
        a_idx, b_idx = 0, 1
    elif extrude_axis_idx == 0:
        a_idx, b_idx = 1, 2
    else:
        a_idx, b_idx = 0, 2

    # Recover cap planes from interior axis-aligned faces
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
                if axis_idx != extrude_axis_idx:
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
        height = gap_max[extrude_axis_idx] - gap_min[extrude_axis_idx]
    else:
        cap_min_d = min(cap_planes)
        cap_max_d = max(cap_planes)
        height = cap_max_d - cap_min_d
        # If height is 0 (only 1 cap plane found, the other is on the parent
        # boundary and was excluded), fall back to the gap AABB extent.
        if height < 1.0:
            height = gap_max[extrude_axis_idx] - gap_min[extrude_axis_idx]

    if height < 1.0:
        return None

    # Each face defines a 2D half-plane. The normals point outward from the
    # FRAGMENT (toward the cutter), so the cutter's interior is on the SAME
    # side as the gap center. The Sutherland-Hodgman algorithm below keeps
    # points on the NEGATIVE side (d1 = n·p - d ≤ 0). So we need to flip
    # the sign when the gap center is on the POSITIVE side.
    gap_center_a = (gap_min[a_idx] + gap_max[a_idx]) / 2
    gap_center_b = (gap_min[b_idx] + gap_max[b_idx]) / 2

    lines = []
    seen_lines = set()  # deduplicate by normalized line equation
    for f in unique_faces:
        n_a = f.normal[a_idx]
        n_b = f.normal[b_idx]
        if abs(n_a) < 0.05 and abs(n_b) < 0.05:
            continue
        if f.points:
            p = f.points[0]
            d = n_a * float(p[a_idx]) + n_b * float(p[b_idx])
            # Check which side the gap center is on
            center_side = n_a * gap_center_a + n_b * gap_center_b - d
            # Sutherland-Hodgman keeps the negative side (d1 ≤ 0).
            # If center is on the positive side, flip so center goes to negative.
            if center_side > 0:
                n_a, n_b, d = -n_a, -n_b, -d
            # Deduplicate by the normalized line equation.
            # Round to avoid floating-point noise in the key.
            line_key = (round(n_a, 2), round(n_b, 2), round(d, 1))
            if line_key in seen_lines:
                continue
            seen_lines.add(line_key)
            lines.append((n_a, n_b, d))

    if len(lines) < 3:
        return None

    # Half-plane intersection (Sutherland-Hodgman)
    # Start with a LARGE initial polygon (the parent AABB projected onto
    # the 2D plane), NOT the gap AABB. The gap AABB is the intersection
    # RESULT (the cutter's bounding box), not the starting region.
    # If we start with the gap AABB, the diagonal clip lines have nothing
    # to clip (the gap is already inside all half-planes).
    if parent_min is not None and parent_max is not None:
        a_min, a_max = parent_min[a_idx], parent_max[a_idx]
        b_min, b_max = parent_min[b_idx], parent_max[b_idx]
    else:
        a_min, a_max = gap_min[a_idx], gap_max[a_idx]
        b_min, b_max = gap_min[b_idx], gap_max[b_idx]
    polygon = [(a_min, b_min), (a_max, b_min),
               (a_max, b_max), (a_min, b_max)]

    for n_a, n_b, d in lines:
        new_polygon = []
        n = len(polygon)
        for i in range(n):
            p1 = polygon[i]
            p2 = polygon[(i + 1) % n]
            d1 = n_a * p1[0] + n_b * p1[1] - d
            d2 = n_a * p2[0] + n_b * p2[1] - d
            tol = 0.5
            if d1 <= tol:
                new_polygon.append(p1)
            if (d1 > tol) != (d2 > tol):
                if abs(d1 - d2) < 1e-9:
                    continue
                t = d1 / (d1 - d2)
                ip = (p1[0] + t * (p2[0] - p1[0]),
                      p1[1] + t * (p2[1] - p1[1]))
                new_polygon.append(ip)
        polygon = new_polygon
        if len(polygon) < 3:
            return None

    if len(polygon) < 3:
        return None

    # Ensure CCW winding
    area = 0.0
    n = len(polygon)
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        area += (x2 - x1) * (y2 + y1)
    if area > 0:
        polygon.reverse()

    # Remove duplicate consecutive vertices (Sutherland-Hodgman can produce
    # duplicates when a clip line passes exactly through a vertex)
    deduped = []
    for p in polygon:
        if not deduped or (abs(p[0] - deduped[-1][0]) > 0.01 or
                           abs(p[1] - deduped[-1][1]) > 0.01):
            deduped.append(p)
    # Also check if first and last are duplicates
    if len(deduped) > 1 and (abs(deduped[0][0] - deduped[-1][0]) < 0.01 and
                              abs(deduped[0][1] - deduped[-1][1]) < 0.01):
        deduped.pop()
    polygon = deduped if len(deduped) >= 3 else polygon

    return PrismCutter(
        profile=[(float(p[0]), float(p[1])) for p in polygon],
        height=float(height),
        axis=extrude_axis,
    )
