"""Shared cross-section recovery for the reverse shape recognizers.

Prism, cylinder and wedge fits all reduce to the same question: given a solid's
grouped faces, which two are the caps, and what polygon do the walls bound on
the cap plane?  These helpers are the common answer, so a fix to the clipping
or the plane math lands once instead of in each recognizer.
"""
from __future__ import annotations

import math


def clip_halfplanes_2d(planes: list, pts: list, require_points_inside: bool = True):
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
    if require_points_inside:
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


def profile_from_wall_planes(wall_faces, cap_axis_idx, cap_plane):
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
    return clip_halfplanes_2d(planes, pts)


def profile_from_tilted_cap(wall_faces, cap_axis_idx, shear_perp,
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
    # A wall point projected onto a TILTED cap is not a cross-section point,
    # so the boundary-point check only makes sense for axis-aligned caps.
    return clip_halfplanes_2d(planes, pts, require_points_inside=False)


def profile_area(profile: list) -> float:
    """Absolute area of a 2D polygon (shoelace)."""
    area = 0.0
    for i in range(len(profile)):
        x1, y1 = profile[i]
        x2, y2 = profile[(i + 1) % len(profile)]
        area += x1 * y2 - x2 * y1
    return abs(area) / 2.0


def volumes_match(profile: list, height: float, solid_volume: float,
                  shear_det: float = 1.0, rel_tol: float = 0.02) -> bool:
    """True if the prism these parameters would emit has the solid's volume.

    The emitted volume is ``area x height x |det(shear)|`` -- not the cap area
    times the perpendicular cap distance, which is equal only when the cap
    normal already has unit scale along the extrusion.  Getting that wrong let
    a 2x-volume parallelogram claim a wedge.
    """
    if solid_volume <= 0.0:
        return True
    candidate = profile_area(profile) * abs(height) * abs(shear_det)
    return abs(candidate - solid_volume) <= rel_tol * max(candidate, solid_volume)


def cap_edges_congruent(poly_a: list, poly_b: list, tol: float = 0.1) -> bool:
    """True if two polygons have the same sorted edge lengths within *tol*.

    The two caps of a prism are translated copies, so their edge multisets must
    agree.  Cheap rejection for opposite WALL pairs, which are just as
    antiparallel as the caps.
    """
    if len(poly_a) != len(poly_b):
        return False

    def edges(poly):
        return sorted(math.dist(poly[i], poly[(i + 1) % len(poly)])
                      for i in range(len(poly)))

    return all(abs(a - b) <= tol for a, b in zip(edges(poly_a), edges(poly_b)))
