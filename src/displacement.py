#!/usr/bin/env python3
"""MapDSL Displacement generator — Phase 5 §4.11.

Converts a `displacement "name" { ... }` AST node into a `dispinfo` VMF
sub-block that gets attached to a Side of the base brush.

A displacement is a height-mapped quad surface. Source stores it as a
`dispinfo` sub-block on a `side` (the base face), containing 7 sub-blocks:
  - normals        — per-vertex normal vectors (3 floats each)
  - distances      — per-vertex height offsets along the normal (1 float each)
  - offsets        — per-vertex world-space offsets (3 floats each, rarely used)
  - offset_normals — per-vertex normal for the offset (3 floats each)
  - alphas         — per-vertex blend alpha (0-255, 1 int each)
  - triangle_tags  — per-triangle walkability flags (1 int each)
  - allowed_verts  — which vertices are active (for performance)

The grid size is `2^power + 1` per side, so:
  - power 2: 5x5 = 25 verts, 32 triangles
  - power 3: 9x9 = 81 verts, 128 triangles
  - power 4: 17x17 = 289 verts, 512 triangles

This module generates all 7 sub-blocks. The `paint at (...) radius R height H`
sculpting helper modifies the `distances` grid based on world-space brush ops.
"""
from __future__ import annotations

import math
from typing import Optional

from ast_nodes import (
    Brush, Displacement, Side,
)


# ---------------------------------------------------------------------------
# Grid generation
# ---------------------------------------------------------------------------

def grid_size(power: int) -> int:
    """Return the number of vertices per row for a given displacement power."""
    return (1 << power) + 1   # 2^power + 1


def compute_face_corners(side: Side) -> tuple[tuple, tuple, tuple, tuple]:
    """Compute the 4 corners of a quad face from its 3 plane points.

    A displacement face must be a quadrilateral. The 3 plane points define
    a triangle; we compute the 4th corner as the missing vertex of the
    parallelogram.

    Returns (corner0, corner1, corner2, corner3) as (x, y, z) tuples,
    in order: bottom-left, bottom-right, top-right, top-left.
    """
    p1 = (side.plane.p1.x, side.plane.p1.y, side.plane.p1.z)
    p2 = (side.plane.p2.x, side.plane.p2.y, side.plane.p2.z)
    p3 = (side.plane.p3.x, side.plane.p3.y, side.plane.p3.z)
    # For a parallelogram, p4 = p1 + (p3 - p2).
    p4 = (p1[0] + p3[0] - p2[0],
          p1[1] + p3[1] - p2[1],
          p1[2] + p3[2] - p2[2])
    return (p1, p2, p3, p4)


def compute_face_aabb_2d(corners: tuple) -> tuple[tuple, tuple, tuple]:
    """Project the 4 corners onto their dominant plane and return
    (min_uv, max_uv, axis_order) where axis_order is (a, b, fixed).

    For a +Z face: a=X, b=Y, fixed=Z.
    For a +X face: a=Y, b=Z, fixed=X.
    For a +Y face: a=X, b=Z, fixed=Y.
    """
    (min_a, min_b), (max_a, max_b), (_na, _nb, fixed_axis) = _project_and_aabb(corners)
    return (min_a, min_b), (max_a, max_b), (_na, _nb, fixed_axis)


def compute_face_normal(corners: tuple) -> tuple[float, float, float]:
    """Compute the geometric outward normal of a face from its 4 corners.

    The corners are in the order returned by `compute_face_corners`:
    (p1, p2, p3, p4) where (p1, p2, p3) define the plane (in CCW order
    when viewed from outside). Returns the un-normalized cross product
    (the SIGN is significant: positive component means +axis outward).

    Used by `generate_dispinfo` to determine the displacement normal sign.
    """
    c0, c1, c2, _c3 = corners
    v1 = (c1[0] - c0[0], c1[1] - c0[1], c1[2] - c0[2])
    v2 = (c2[0] - c1[0], c2[1] - c1[1], c2[2] - c1[2])
    nx = v1[1] * v2[2] - v1[2] * v2[1]
    ny = v1[2] * v2[0] - v1[0] * v2[2]
    nz = v1[0] * v2[1] - v1[1] * v2[0]
    return (nx, ny, nz)


def _project_and_aabb(corners: tuple) -> tuple[tuple, tuple, tuple]:
    """Internal: project corners, return (min_uv, max_uv, axis_order)."""
    c0, c1, c2, c3 = corners
    v1 = (c1[0] - c0[0], c1[1] - c0[1], c1[2] - c0[2])
    v2 = (c2[0] - c1[0], c2[1] - c1[1], c2[2] - c1[2])
    nx = v1[1] * v2[2] - v1[2] * v2[1]
    ny = v1[2] * v2[0] - v1[0] * v2[2]
    nz = v1[0] * v2[1] - v1[1] * v2[0]
    abs_n = (abs(nx), abs(ny), abs(nz))
    if abs_n[0] >= abs_n[1] and abs_n[0] >= abs_n[2]:
        # X face — project onto YZ
        a_axis, b_axis, fixed_axis = 1, 2, 0
    elif abs_n[1] >= abs_n[2]:
        # Y face — project onto XZ
        a_axis, b_axis, fixed_axis = 0, 2, 1
    else:
        # Z face — project onto XY
        a_axis, b_axis, fixed_axis = 0, 1, 2

    a_vals = [c[a_axis] for c in corners]
    b_vals = [c[b_axis] for c in corners]
    fixed_vals = [c[fixed_axis] for c in corners]
    min_a, max_a = min(a_vals), max(a_vals)
    min_b, max_b = min(b_vals), max(b_vals)
    _fixed_value = sum(fixed_vals) / len(fixed_vals)

    return (min_a, min_b), (max_a, max_b), (a_axis, b_axis, fixed_axis)


# ---------------------------------------------------------------------------
# Distance grid computation (paint operations)
# ---------------------------------------------------------------------------

def compute_distance_grid(disp: Displacement, corners: tuple,
                           aabb: tuple, grid_n: int) -> list[list[float]]:
    """Compute the per-vertex distance grid.

    For each vertex in the grid, compute its world position (in the
    face's UV plane), then apply each paint operation: vertices within
    `radius` of the paint origin get their distance adjusted by `height`
    (with falloff).

    Returns a grid_n x grid_n list of floats.
    """
    (min_a, min_b), (max_a, max_b), (a_axis, b_axis, fixed_axis) = aabb
    # Initialize all distances to 0.
    grid = [[0.0] * grid_n for _ in range(grid_n)]

    if not disp.paints:
        return grid

    # Compute the world-space position of each grid vertex.
    for i in range(grid_n):
        for j in range(grid_n):
            # u, v in [0, 1]
            u = j / (grid_n - 1) if grid_n > 1 else 0
            v = i / (grid_n - 1) if grid_n > 1 else 0
            a = min_a + u * (max_a - min_a)
            b = min_b + v * (max_b - min_b)
            # World position (fixed axis value is the face's plane position).
            world = [0.0, 0.0, 0.0]
            world[a_axis] = a
            world[b_axis] = b
            # For the fixed axis, use the average of the corners.
            world[fixed_axis] = sum(c[fixed_axis] for c in corners) / 4

            # Apply each paint operation.
            for paint in disp.paints:
                if paint.is_alpha:
                    continue   # alpha handled separately
                dx = world[0] - paint.origin.x
                dy = world[1] - paint.origin.y
                dz = world[2] - paint.origin.z
                dist = math.sqrt(dx * dx + dy * dy + dz * dz)
                if dist > paint.radius:
                    continue
                # Falloff
                t = dist / paint.radius   # 0 at center, 1 at edge
                if paint.falloff == "constant":
                    factor = 1.0
                elif paint.falloff == "linear":
                    factor = 1.0 - t
                elif paint.falloff == "quadratic":
                    factor = (1.0 - t) ** 2
                else:   # "smooth"
                    factor = 0.5 * (1.0 + math.cos(math.pi * t))
                grid[i][j] += paint.height * factor

    return grid


def compute_alpha_grid(disp: Displacement, corners: tuple,
                        aabb: tuple, grid_n: int) -> list[list[int]]:
    """Compute the per-vertex alpha grid from paint_alpha operations."""
    (min_a, min_b), (max_a, max_b), (a_axis, b_axis, fixed_axis) = aabb
    grid = [[0] * grid_n for _ in range(grid_n)]

    if not any(p.is_alpha for p in disp.paints):
        return grid

    for i in range(grid_n):
        for j in range(grid_n):
            u = j / (grid_n - 1) if grid_n > 1 else 0
            v = i / (grid_n - 1) if grid_n > 1 else 0
            a = min_a + u * (max_a - min_a)
            b = min_b + v * (max_b - min_b)
            world = [0.0, 0.0, 0.0]
            world[a_axis] = a
            world[b_axis] = b
            world[fixed_axis] = sum(c[fixed_axis] for c in corners) / 4

            for paint in disp.paints:
                if not paint.is_alpha:
                    continue
                dx = world[0] - paint.origin.x
                dy = world[1] - paint.origin.y
                dz = world[2] - paint.origin.z
                dist = math.sqrt(dx * dx + dy * dy + dz * dz)
                if dist > paint.radius:
                    continue
                t = dist / paint.radius
                if paint.falloff == "constant":
                    factor = 1.0
                elif paint.falloff == "linear":
                    factor = 1.0 - t
                elif paint.falloff == "quadratic":
                    factor = (1.0 - t) ** 2
                else:
                    factor = 0.5 * (1.0 + math.cos(math.pi * t))
                # BUG-ME-012: use round() instead of int() — int() truncates
                # toward zero, biasing alphas slightly darker. round() gives
                # the nearest integer, matching what users expect.
                grid[i][j] = max(grid[i][j], int(round(paint.alpha_value * factor)))

    return grid


# ---------------------------------------------------------------------------
# dispinfo block generation
# ---------------------------------------------------------------------------

def generate_dispinfo(disp: Displacement, side: Side) -> str:
    """Generate the `dispinfo { ... }` VMF block for a displacement.

    Args:
        disp: the Displacement AST node.
        side: the Side of the base brush that this displacement lives on.

    Returns:
        VMF text for the `dispinfo` block (to be appended inside the `side`
        block in the emitter).
    """
    grid_n = grid_size(disp.power)
    corners = compute_face_corners(side)
    aabb = compute_face_aabb_2d(corners)

    # Compute or use provided grids.
    if disp.distances_rows:
        # User-provided distances — use them.
        # Each row is a space-separated string of floats.
        distances_grid = [[float(x) for x in row.split()] for row in disp.distances_rows]
    else:
        distances_grid = compute_distance_grid(disp, corners, aabb, grid_n)

    if disp.alphas_rows:
        alphas_grid = [[int(float(x)) for x in row.split()] for row in disp.alphas_rows]
    else:
        alphas_grid = compute_alpha_grid(disp, corners, aabb, grid_n)

    # Auto-generate normals (all pointing along the face's outward normal — flat).
    # We compute the actual outward normal (including sign) from the face corners,
    # so that a `bottom` / `west` / `south` / `-x` / `-y` / `-z` face gets normals
    # pointing in the correct direction (negative axis), not the hardcoded `+1`.
    (min_a, min_b), (max_a, max_b), (a_axis, b_axis, fixed_axis) = aabb
    raw_normal = compute_face_normal(corners)
    # Normalize to a unit vector along the dominant axis.
    abs_n = (abs(raw_normal[0]), abs(raw_normal[1]), abs(raw_normal[2]))
    if abs_n[0] >= abs_n[1] and abs_n[0] >= abs_n[2]:
        sign = 1.0 if raw_normal[0] > 0 else -1.0
        normal_vec = [sign, 0.0, 0.0]
    elif abs_n[1] >= abs_n[2]:
        sign = 1.0 if raw_normal[1] > 0 else -1.0
        normal_vec = [0.0, sign, 0.0]
    else:
        sign = 1.0 if raw_normal[2] > 0 else -1.0
        normal_vec = [0.0, 0.0, sign]
    # NOTE: disp.normals_rows (if provided) is emitted directly below.
    # If not provided, we emit normal_vec for every vertex in the grid.

    # Build the dispinfo block.
    lines = ["\t\t\tdispinfo"]
    lines.append("\t\t\t{")
    lines.append(f'\t\t\t\t"power" "{disp.power}"')
    # startposition must be in world (x, y, z) order — NOT (a, b, fixed).
    # The previous code emitted (min_a, min_b, fixed_value) which is wrong
    # for any face not on the +Z axis.
    sp = [0.0, 0.0, 0.0]
    sp[a_axis] = min_a
    sp[b_axis] = min_b
    sp[fixed_axis] = sum(c[fixed_axis] for c in corners) / 4
    lines.append(f'\t\t\t\t"startposition" "[{sp[0]:.6g} {sp[1]:.6g} {sp[2]:.6g} 1]"')
    lines.append(f'\t\t\t\t"elevation" "{disp.elevation:.6g}"')
    lines.append(f'\t\t\t\t"subdiv" "{"1" if disp.subdiv else "0"}"')
    lines.append(f'\t\t\t\t"numnormals" "{grid_n * grid_n}"')

    # normals block
    lines.append("\t\t\t\tnormals")
    lines.append("\t\t\t\t{")
    if disp.normals_rows:
        for i, row_str in enumerate(disp.normals_rows):
            lines.append(f'\t\t\t\t\t"row{i}" "{row_str}"')
    else:
        for i in range(grid_n):
            row_parts = []
            for j in range(grid_n):
                row_parts.extend([f"{normal_vec[0]:.6g}", f"{normal_vec[1]:.6g}", f"{normal_vec[2]:.6g}"])
            lines.append(f'\t\t\t\t\t"row{i}" "{" ".join(row_parts)}"')
    lines.append("\t\t\t\t}")

    # distances block
    lines.append("\t\t\t\tdistances")
    lines.append("\t\t\t\t{")
    if disp.distances_rows:
        for i, row_str in enumerate(disp.distances_rows):
            lines.append(f'\t\t\t\t\t"row{i}" "{row_str}"')
    else:
        for i in range(grid_n):
            row_str = " ".join(f"{distances_grid[i][j]:.6g}" for j in range(grid_n))
            lines.append(f'\t\t\t\t\t"row{i}" "{row_str}"')
    lines.append("\t\t\t\t}")

    # offsets block (all zeros — rarely used)
    lines.append("\t\t\t\toffsets")
    lines.append("\t\t\t\t{")
    for i in range(grid_n):
        row_str = " ".join("0" for _ in range(grid_n * 3))
        lines.append(f'\t\t\t\t\t"row{i}" "{row_str}"')
    lines.append("\t\t\t\t}")

    # offset_normals block (same as normals)
    lines.append("\t\t\t\toffset_normals")
    lines.append("\t\t\t\t{")
    if disp.normals_rows:
        for i, row_str in enumerate(disp.normals_rows):
            lines.append(f'\t\t\t\t\t"row{i}" "{row_str}"')
    else:
        for i in range(grid_n):
            row_parts = []
            for j in range(grid_n):
                row_parts.extend([f"{normal_vec[0]:.6g}", f"{normal_vec[1]:.6g}", f"{normal_vec[2]:.6g}"])
            lines.append(f'\t\t\t\t\t"row{i}" "{" ".join(row_parts)}"')
    lines.append("\t\t\t\t}")

    # alphas block
    lines.append("\t\t\t\talphas")
    lines.append("\t\t\t\t{")
    if disp.alphas_rows:
        for i, row_str in enumerate(disp.alphas_rows):
            lines.append(f'\t\t\t\t\t"row{i}" "{row_str}"')
    else:
        for i in range(grid_n):
            row_str = " ".join(f"{alphas_grid[i][j]}" for j in range(grid_n))
            lines.append(f'\t\t\t\t\t"row{i}" "{row_str}"')
    lines.append("\t\t\t\t}")

    # triangle_tags block (all 9s = flat & walkable)
    lines.append("\t\t\t\ttriangle_tags")
    lines.append("\t\t\t\t{")
    if disp.triangle_tags_rows:
        for i, row_str in enumerate(disp.triangle_tags_rows):
            lines.append(f'\t\t\t\t\t"row{i}" "{row_str}"')
    else:
        # BUG-ME-013: Source displacement triangle_tags has (grid_n - 1)
        # ROWS of triangles (each row has 2 * (grid_n - 1) tag entries).
        # Previously emitted `grid_n` rows (one extra), which is malformed
        # — VBSP accepts the extra row but strict validators may warn.
        # Verified against the Source SDK displacement spec.
        for i in range(grid_n - 1):
            row_str = " ".join("9" for _ in range(2 * (grid_n - 1)))
            lines.append(f'\t\t\t\t\t"row{i}" "{row_str}"')
    lines.append("\t\t\t\t}")

    # allowed_verts block (all 1s = all active)
    lines.append("\t\t\t\tallowed_verts")
    lines.append("\t\t\t\t{")
    lines.append(f'\t\t\t\t\t"allowed_count" "0"')
    # No allowed_verts entries needed if all are allowed.
    lines.append("\t\t\t\t}")

    lines.append("\t\t\t}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Find the displacement's target face
# ---------------------------------------------------------------------------

# Axis alias mapping is shared via map_utils.AXIS_ALIASES (imported lazily
# in find_displacement_face to avoid circular imports at module load time).


def find_displacement_face(brush: Brush, selector: str) -> Optional[Side]:
    """Find the Side of `brush` that matches the displacement's face selector.

    Args:
        brush: the base brush.
        selector: one of "top", "bottom", "+x", "-x", "+y", "-y", "east",
                  "west", "north", "south", or a numeric index string "0",
                  "1", etc.

    Returns:
        The matching Side, or None if no match.
    """
    sel_lower = selector.lower()
    # Numeric index?
    try:
        idx = int(sel_lower)
        if 0 <= idx < len(brush.sides):
            return brush.sides[idx]
        return None
    except ValueError:
        pass

    # Axis alias?
    from map_utils import AXIS_ALIASES
    if sel_lower not in AXIS_ALIASES:
        return None
    target = AXIS_ALIASES[sel_lower]

    # Find the side whose outward normal best matches the target.
    best_side = None
    best_dot = -2.0
    for side in brush.sides:
        if not side.plane:
            continue
        # Compute outward normal (Source convention: normals point inward,
        # so we negate).
        from map_utils import compute_plane_normal as _cpn
        nx, ny, nz = _cpn(side.plane.p1, side.plane.p2, side.plane.p3)
        L = math.sqrt(nx * nx + ny * ny + nz * nz)
        if L < 1e-9:
            continue
        # Negate to get outward normal.
        nx, ny, nz = -nx / L, -ny / L, -nz / L
        d = nx * target[0] + ny * target[1] + nz * target[2]
        if d > best_dot:
            best_dot = d
            best_side = side

    if best_dot < 0.5:
        return None
    return best_side
