"""Shared utilities for MapDSL compiler modules.

Contains constants and helper functions that are used across multiple
modules (face_ref.py, scatter.py, displacement.py, etc.) to avoid
triplication and ensure consistency.
"""

# ─── Axis alias mapping ─────────────────────────────────────────────────────
# Maps face selector names (top, bottom, north, south, east, west, +x, -x,
# +y, -y, +z, -z) to their canonical outward normal vectors.
# Source convention: normal points OUTWARD from the brush.
AXIS_ALIASES = {
    # Z axis (vertical)
    "top":    (0, 0,  1),
    "bottom": (0, 0, -1),
    "+z":     (0, 0,  1),
    "-z":     (0, 0, -1),
    # X axis (east/west)
    "east":   ( 1, 0, 0),
    "west":   (-1, 0, 0),
    "+x":     ( 1, 0, 0),
    "-x":     (-1, 0, 0),
    # Y axis (north/south)
    "north":  (0,  1, 0),
    "south":  (0, -1, 0),
    "+y":     (0,  1, 0),
    "-y":     (0, -1, 0),
}


def _xyz(point) -> tuple[float, float, float]:
    """Accept a Coord-like object or a plain (x, y, z) sequence."""
    if hasattr(point, "x"):
        return (float(point.x), float(point.y), float(point.z))
    return (float(point[0]), float(point[1]), float(point[2]))


def dominant_axis(normal) -> int:
    """Index (0/1/2) of the normal's largest-magnitude component."""
    abs_n = (abs(normal[0]), abs(normal[1]), abs(normal[2]))
    if abs_n[0] >= abs_n[1] and abs_n[0] >= abs_n[2]:
        return 0
    if abs_n[1] >= abs_n[2]:
        return 1
    return 2


def projection_axes(normal) -> tuple[int, int, int]:
    """(axis_a, axis_b, fixed_axis) for projecting a face with this normal.

    The fixed axis is the dominant one; the other two, in ascending order,
    form the in-plane 2D basis.
    """
    fixed = dominant_axis(normal)
    a, b = [i for i in range(3) if i != fixed]
    return a, b, fixed


def project_points(points, normal) -> tuple[tuple, tuple, tuple, float]:
    """Project 3D points onto the plane basis given by *normal*.

    Returns ``((min_a, min_b), (max_a, max_b), (axis_a, axis_b, fixed_axis),
    fixed_value)`` where *fixed_value* is the mean coordinate on the fixed
    axis (the face's plane offset for a flat face).
    """
    axis_a, axis_b, fixed_axis = projection_axes(normal)
    a_vals = [p[axis_a] for p in points]
    b_vals = [p[axis_b] for p in points]
    fixed_vals = [p[fixed_axis] for p in points]
    return ((min(a_vals), min(b_vals)),
            (max(a_vals), max(b_vals)),
            (axis_a, axis_b, fixed_axis),
            sum(fixed_vals) / len(fixed_vals))


def plane_key_from_points(p1, p2, p3, *,
                          normal_digits: int = 4, distance_digits: int = 3,
                          epsilon: float = 5e-5):
    """Stable key for the *unsigned plane* through three points.

    Source stores a brush face as a plane, so two triangles of one quad are
    the same face to VBSP.  The normal is unit-length and sign-canonicalised
    (the first significant component is positive) and the distance is
    ``d = -(n . p1)``; both are rounded below real geometry tolerance.
    Returns ``None`` for a degenerate (collinear) triangle.
    """
    import math

    x1, y1, z1 = _xyz(p1)
    x2, y2, z2 = _xyz(p2)
    x3, y3, z3 = _xyz(p3)
    ux, uy, uz = x2 - x1, y2 - y1, z2 - z1
    vx, vy, vz = x3 - x1, y3 - y1, z3 - z1
    nx = uy * vz - uz * vy
    ny = uz * vx - ux * vz
    nz = ux * vy - uy * vx
    length = math.sqrt(nx * nx + ny * ny + nz * nz)
    if length < 1e-9:
        return None
    nx, ny, nz = nx / length, ny / length, nz / length
    d = -(nx * x1 + ny * y1 + nz * z1)
    for component in (nx, ny, nz):
        if abs(component) > epsilon:
            if component < 0:
                nx, ny, nz, d = -nx, -ny, -nz, -d
            break
    normal = tuple(0.0 if abs(v) < epsilon else round(v, normal_digits)
                   for v in (nx, ny, nz))
    return normal, round(d, distance_digits)


def compute_plane_normal(p1, p2, p3) -> tuple[float, float, float]:
    """Compute the geometric normal of a triangle (p1, p2, p3).

    The normal is the cross product (p2-p1) × (p3-p1), which points
    OUTWARD from the brush when the winding is clockwise viewed from
    outside (the Source/MapDSL convention is INWARD, so callers that
    need the inward normal should negate this result).

    Args:
        p1, p2, p3: objects with .x, .y, .z attributes (Coord or similar).

    Returns:
        (nx, ny, nz) tuple of floats (un-normalized).
    """
    v1x = p2.x - p1.x
    v1y = p2.y - p1.y
    v1z = p2.z - p1.z
    v2x = p3.x - p1.x
    v2y = p3.y - p1.y
    v2z = p3.z - p1.z
    nx = v1y * v2z - v1z * v2y
    ny = v1z * v2x - v1x * v2z
    nz = v1x * v2y - v1y * v2x
    return (nx, ny, nz)
