#!/usr/bin/env python3
"""Face-local coordinate frame for a planar brush face.

Why this exists
---------------
A displacement grid is addressed in the face's own 2D space: `startposition`
is the grid's origin and `normals` / `distances` rows run along two in-plane
directions.  The compiler used to approximate that space by projecting onto
whichever world axis the face pointed along most, which is only correct for
axis-aligned faces:

* a slanted terrain face (a 2:1 or 3:1 slope, extremely common in TF2) has no
  constant-axis coordinate at all, so its grid was laid out in the wrong plane;
* a face that is a genuine quad but not a parallelogram had its 4th corner
  invented as `p1 + p3 - p2`, which is a different point.

`FaceFrame` derives the real thing from the brush's half-spaces: the face's
actual corners (plane-triple intersections, the same construction
`displacement.face_vertex_count` uses to count them) and an orthonormal in-plane
basis.  The basis rule matches the forward emitter's `align = face` texture
projection, so displacement space and texture space agree.

Works with both side models in the project: `ast_nodes.Side` (`.plane`) and
`vmf_mesh.Side` / `RichSide` (`.p1/.p2/.p3`).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional


# ---------------------------------------------------------------------------
# Small vector helpers (tuples of floats; numpy would be heavier than the work)
# ---------------------------------------------------------------------------

def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _mul(a, k):
    return (a[0] * k, a[1] * k, a[2] * k)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def _norm(a):
    L = math.sqrt(_dot(a, a))
    return None if L < 1e-12 else (a[0] / L, a[1] / L, a[2] / L)


def side_trio(side) -> Optional[tuple]:
    """The side's three plane points as float tuples, or None."""
    plane = getattr(side, "plane", None)
    if plane is not None and hasattr(plane, "p1"):
        return ((float(plane.p1.x), float(plane.p1.y), float(plane.p1.z)),
                (float(plane.p2.x), float(plane.p2.y), float(plane.p2.z)),
                (float(plane.p3.x), float(plane.p3.y), float(plane.p3.z)))
    if getattr(side, "p1", None) is not None:
        try:
            return (tuple(float(c) for c in side.p1),
                    tuple(float(c) for c in side.p2),
                    tuple(float(c) for c in side.p3))
        except (TypeError, ValueError):
            return None
    return None


def side_plane(side):
    """Return (inward_normal, point) for a side, or None.

    Source stores plane normals pointing *inward*; callers that need the
    outward direction negate the result.
    """
    trio = side_trio(side)
    if trio is None:
        return None
    a, b, c = trio
    n = _norm(_cross(_sub(b, a), _sub(c, a)))
    return None if n is None else (n, a)


def _distinct_planes(sides):
    """Distinct half-spaces of a convex brush as (inward_normal, point).

    Each plane's inward sense is decided by the brush centroid, so duplicated
    triangles (helper-emitted brushes) and inconsistent winding do not matter.
    """
    raw = []
    for side in sides:
        sp = side_plane(side)
        if sp is not None:
            raw.append(sp)
    if not raw:
        return []
    cx = sum(p[0] for _n, p in raw) / len(raw)
    cy = sum(p[1] for _n, p in raw) / len(raw)
    cz = sum(p[2] for _n, p in raw) / len(raw)

    distinct = []
    for (n, p) in raw:
        d = _dot(n, p)
        if _dot(n, (cx, cy, cz)) - d < 0:
            n = (-n[0], -n[1], -n[2])
            d = -d
        for (n2, _p2, d2) in distinct:
            if (abs(n[0] - n2[0]) < 1e-3 and abs(n[1] - n2[1]) < 1e-3
                    and abs(n[2] - n2[2]) < 1e-3 and abs(d - d2) < 1e-3):
                break
        else:
            distinct.append((n, p, d))
    return [(n, p) for (n, p, _d) in distinct]


def _intersect_three(p0, n0, p1, n1, p2, n2):
    """Intersection point of three planes, or None if near-degenerate."""
    bc = _cross(n1, n2)
    d = _dot(n0, bc)
    if abs(d) < 1e-9:
        return None
    ca = _cross(n2, n0)
    ab = _cross(n0, n1)
    r0, r1, r2 = _dot(n0, p0), _dot(n1, p1), _dot(n2, p2)
    return ((r0 * bc[0] + r1 * ca[0] + r2 * ab[0]) / d,
            (r0 * bc[1] + r1 * ca[1] + r2 * ab[1]) / d,
            (r0 * bc[2] + r1 * ca[2] + r2 * ab[2]) / d)


def face_polygon(sides, target) -> Optional[list]:
    """The real corners of `target`'s face on the brush described by `sides`.

    Returns 4 corner tuples ordered counter-clockwise around the face normal,
    or None when the face is not a quad.
    """
    planes = _distinct_planes(sides)
    target_plane = side_plane(target)
    if target_plane is None or len(planes) < 4:
        return None

    def inside(x):
        for (n, p) in planes:
            if _dot(n, _sub(x, p)) < -1e-3:
                return False
        return True

    pts = []
    for i in range(len(planes)):
        for j in range(i + 1, len(planes)):
            x = _intersect_three(target_plane[1], target_plane[0],
                                 planes[i][1], planes[i][0],
                                 planes[j][1], planes[j][0])
            if x is None or not inside(x):
                continue
            for q in pts:
                if (abs(q[0] - x[0]) < 1e-3 and abs(q[1] - x[1]) < 1e-3
                        and abs(q[2] - x[2]) < 1e-3):
                    break
            else:
                pts.append(x)
    if len(pts) != 4:
        return None
    return _order_ccw(pts, target_plane[0])


def _order_ccw(pts, inward_normal):
    """Order 4 coplanar points counter-clockwise seen from outside."""
    n = (-inward_normal[0], -inward_normal[1], -inward_normal[2])  # outward
    centre = (sum(p[0] for p in pts) / 4.0,
              sum(p[1] for p in pts) / 4.0,
              sum(p[2] for p in pts) / 4.0)
    # Any in-plane reference works for the angle sort.
    ref = (1.0, 0.0, 0.0)
    if abs(_dot(ref, n)) > 0.9:
        ref = (0.0, 1.0, 0.0)
    u = _norm(_cross(n, ref)) or (1.0, 0.0, 0.0)
    v = _cross(n, u)
    pts_sorted = sorted(
        pts,
        key=lambda p: math.atan2(_dot(_sub(p, centre), v),
                                 _dot(_sub(p, centre), u)))
    # atan2 increasing in (u, v) is CCW seen from +n for a right-handed (u,v,n)
    # basis: u x v = n, which holds by construction above.
    return pts_sorted


@dataclass
class FaceFrame:
    """A planar quad's local coordinate system.

    `point(s, t)` maps s, t in [0, 1] to world space, with (0, 0) at `origin`.
    """

    origin: tuple
    u: tuple
    v: tuple
    normal: tuple       # outward unit normal
    width: float
    height: float
    corners: list       # CCW, starting at `origin`

    def point(self, s: float, t: float) -> tuple:
        return (self.origin[0] + self.u[0] * s * self.width
                + self.v[0] * t * self.height,
                self.origin[1] + self.u[1] * s * self.width
                + self.v[1] * t * self.height,
                self.origin[2] + self.u[2] * s * self.width
                + self.v[2] * t * self.height)


def _axis_basis(n):
    """The historic axis-aligned grid basis for a face normal.

    This is what the compiler has always used for axis-aligned faces and what
    Hammer writes (a +Z face runs +X then +Y, a +X face runs +Y then +Z), so
    keeping it means existing grids stay exactly as they were.
    """
    if abs(n[2]) > 0.9:
        return (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)
    if abs(n[0]) > 0.9:
        return (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)
    return (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)


def build_face_frame(sides, target, origin=None) -> Optional[FaceFrame]:
    """Build the frame for `target`'s face on the brush described by `sides`.

    `origin` (a displacement's startposition) pins the grid's (0, 0) corner;
    the two grid directions are chosen from that corner.
    """
    poly = face_polygon(sides, target)
    target_plane = side_plane(target)
    if poly is None or target_plane is None:
        return None
    n = _norm(tuple(-c for c in target_plane[0]))
    if n is None:
        return None

    def _closest_to(pt):
        if pt is None:
            return None
        return min(poly, key=lambda p: (p[0] - pt[0]) ** 2
                   + (p[1] - pt[1]) ** 2 + (p[2] - pt[2]) ** 2)

    start = _closest_to(origin)
    if start is not None:
        d2 = sum((start[i] - origin[i]) ** 2 for i in range(3))
        if d2 > 4.0:          # more than 2 HU from any corner: not a corner
            start = None

    # Axis-aligned means *exactly* axis-aligned.  A 2:1 terrain slope has a
    # normal of (0.24, 0.97, 0), so a `|component| > 0.9` test would call it a
    # +Y face and lay the grid out in the wrong plane — the very bug this
    # module exists to avoid.
    def _axis_aligned(vec, eps: float = 1e-3) -> bool:
        return any(abs(abs(c) - 1.0) < eps for c in vec)

    if _axis_aligned(n):
        u, v = _axis_basis(n)
        if start is None:
            start = min(poly, key=lambda p: _dot(p, u) + _dot(p, v))
    else:
        # Slanted face: follow the quad's own edges.  u runs along the edge
        # that is more horizontal (the contour direction of a terrain slope),
        # v along the other one.
        if start is None:
            start = min(poly, key=lambda p: (p[2], p[0], p[1]))
        ring = _order_ccw(poly, target_plane[0])
        i = ring.index(start)
        e_prev = _sub(ring[i - 1], start)
        e_next = _sub(ring[(i + 1) % 4], start)
        def horiz(e):
            return abs(e[0]) + abs(e[1])
        u_raw = e_next if horiz(e_next) >= horiz(e_prev) else e_prev
        u = _norm(u_raw)
        if u is None:
            return None
        v = _cross(n, u)
        # Make v point along the *other* edge, not its negation.
        other = e_prev if u_raw is e_next else e_next
        if _dot(v, other) < 0:
            v = _mul(v, -1.0)
        if _dot(u, e_next if u_raw is e_next else e_prev) < 0:
            u = _mul(u, -1.0)

    # Ring order starting at `start` (direction preserved from the polygon).
    ring = _order_ccw(poly, target_plane[0])
    if start in ring:
        i = ring.index(start)
        order = ring[i:] + ring[:i]
    else:
        order = [start] + [p for p in ring if p != start]

    s_vals = [_dot(p, u) for p in order]
    t_vals = [_dot(p, v) for p in order]
    # Normalise the directions so `start` is the (min s, min t) corner — that
    # is what makes point(0, 0) == start.
    s0, t0 = _dot(start, u), _dot(start, v)
    if min(s_vals) < s0 - 1e-6:
        u = _mul(u, -1.0)
        s_vals = [-x for x in s_vals]
    if min(t_vals) < t0 - 1e-6:
        v = _mul(v, -1.0)
        t_vals = [-x for x in t_vals]
    width = max(s_vals) - min(s_vals)
    height = max(t_vals) - min(t_vals)
    if width < 1e-6 or height < 1e-6:
        return None

    frame = FaceFrame(origin=start, u=u, v=v, normal=n,
                      width=width, height=height, corners=order)

    # A displacement grid is a rectangle in (s, t).  If the face is a quad but
    # not a rectangle (a trapezoid from a clipped brush), the grid cannot land
    # on its corners; fall back rather than tilt the surface.
    def _near_corner(p):
        return any(abs(p[0] - q[0]) < 1e-3 and abs(p[1] - q[1]) < 1e-3
                   and abs(p[2] - q[2]) < 1e-3 for q in order)

    if not (_near_corner(frame.point(1.0, 0.0))
            and _near_corner(frame.point(0.0, 1.0))
            and _near_corner(frame.point(1.0, 1.0))):
        return None
    return frame
