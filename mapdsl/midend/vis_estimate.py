"""Vis/detail analysis: which world brushes are safe to turn into func_detail.

``func_detail`` brushes do not split visleaves (VBSP merges them into detail
leaves), so marking decorative geometry as detail is the biggest cheap vis win
in Source mapping.  A true visleaf *count* needs a BSP build; this module gives
the actionable part instead:

* a brush is **enclosed** when a ray from its centre escapes in no axis
  direction (every ray hits another world brush first);
* an enclosed brush cannot be sealing the map, so marking it ``func = detail``
  is safe and strictly reduces vis work.

Rays are tested exactly against the convex brushes (half-space slabs), not a
voxel grid, so thin walls and odd shapes are handled.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

_EPS = 1e-6


@dataclass
class VisReport:
    """Summary of the structural/detail split."""

    world_brushes: int = 0
    detail_brushes: int = 0
    structural_sides: int = 0
    candidates: list = field(default_factory=list)   # [(brush name, n_sides)]

    @property
    def candidate_count(self) -> int:
        return len(self.candidates)


def _brush_planes(brush):
    """Outward unit planes [(nx, ny, nz, d)] and AABB, or None."""
    sides = [s for s in getattr(brush, "sides", ()) if getattr(s, "plane", None)]
    if len(sides) < 4:
        return None
    pts = []
    for s in sides:
        for p in (s.plane.p1, s.plane.p2, s.plane.p3):
            pts.append((float(p.x), float(p.y), float(p.z)))
    arr = np.array(pts)
    centroid = arr.mean(axis=0)
    planes = []
    for s in sides:
        p1 = np.array((float(s.plane.p1.x), float(s.plane.p1.y), float(s.plane.p1.z)))
        p2 = np.array((float(s.plane.p2.x), float(s.plane.p2.y), float(s.plane.p2.z)))
        p3 = np.array((float(s.plane.p3.x), float(s.plane.p3.y), float(s.plane.p3.z)))
        n = np.cross(p2 - p1, p3 - p1)
        length = float(np.linalg.norm(n))
        if length < 1e-9:
            continue
        n = n / length
        if float(np.dot(n, centroid - p1)) > 0:   # inward -> flip
            n = -n
        planes.append((float(n[0]), float(n[1]), float(n[2]), float(np.dot(n, p1))))
    if len(planes) < 4:
        return None
    return planes, arr.min(axis=0), arr.max(axis=0)


def _point_inside(point, planes) -> bool:
    """True if *point* is inside the convex brush (within tolerance)."""
    return all(nx * point[0] + ny * point[1] + nz * point[2] <= d + 1e-3
               for nx, ny, nz, d in planes)


def _ray_hits_brush(origin, direction, planes, lo, hi) -> bool:
    """Ray/convex-brush intersection via the half-space slab method."""
    # Cheap AABB reject for the ray's supporting line is not exact, but a
    # conservative pre-test on the brush AABB against the ray's infinite line
    # is not worth the complexity: brushes are few and the slab test is cheap.
    t_min, t_max = 0.0, float("inf")
    for nx, ny, nz, d in planes:
        denom = nx * direction[0] + ny * direction[1] + nz * direction[2]
        num = d - (nx * origin[0] + ny * origin[1] + nz * origin[2])
        if abs(denom) < 1e-12:
            if num < -_EPS:
                return False
            continue
        t = num / denom
        if denom > 0:
            t_max = min(t_max, t)
        else:
            t_min = max(t_min, t)
        if t_min > t_max:
            return False
    return t_max >= max(t_min, 0.0) and t_max > _EPS


_DIRECTIONS = ((1, 0, 0), (-1, 0, 0), (0, 1, 0),
               (0, -1, 0), (0, 0, 1), (0, 0, -1))


def analyze_vis(brushes, entities=()) -> VisReport:
    """Classify brushes and list enclosed world brushes as detail candidates."""
    report = VisReport()
    shapes = []
    for brush in brushes:
        shape = _brush_planes(brush)
        if shape is None:
            continue
        planes, lo, hi = shape
        is_detail = getattr(brush, "func", None) == "detail"
        if is_detail:
            report.detail_brushes += 1
        else:
            report.world_brushes += 1
            report.structural_sides += len(planes)
        shapes.append((brush, planes, lo, hi, is_detail))

    for brush, planes, lo, hi, is_detail in shapes:
        if is_detail:
            continue
        centre = (lo + hi) / 2.0
        enclosed = True
        for direction in _DIRECTIONS:
            hit = False
            for other, oplanes, olo, ohi, _ in shapes:
                if other is brush:
                    continue
                if _point_inside(centre, oplanes):
                    # The ray starts embedded in this brush; it says nothing
                    # about whether the brush is enclosed.
                    continue
                if _ray_hits_brush(centre, direction, oplanes, olo, ohi):
                    hit = True
                    break
            if not hit:
                enclosed = False
                break
        if enclosed:
            report.candidates.append(
                (getattr(brush, "name", None) or "<unnamed>", len(planes)))
    return report


def format_vis_report(report: VisReport) -> str:
    """Human-readable report for `check --vis`."""
    lines = [
        "Vis/detail analysis:",
        f"  world brushes: {report.world_brushes}, "
        f"func_detail: {report.detail_brushes}",
        f"  structural brush sides: {report.structural_sides}",
    ]
    if report.candidates:
        lines.append(f"  detail candidates (fully enclosed, safe to mark "
                     f"func = detail): {report.candidate_count}")
        for name, sides in report.candidates[:20]:
            lines.append(f"    - {name} ({sides} sides)")
        if report.candidate_count > 20:
            lines.append(f"    ... and {report.candidate_count - 20} more")
        lines.append("  hint: func_detail brushes do not split visleaves.")
    else:
        lines.append("  no fully enclosed world brushes: nothing to demote.")
    return "\n".join(lines)
