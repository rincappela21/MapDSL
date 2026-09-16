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
