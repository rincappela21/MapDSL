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

from mapdsl.backend.vmf_writer import kv_line
from mapdsl.frontend.ast_nodes import (
    Brush, Displacement, Side,
)
from mapdsl.midend.map_utils import project_points

_EXTRACT_UNBOUND = object()




# ---------------------------------------------------------------------------
# Grid generation
# ---------------------------------------------------------------------------

def grid_size(power: int) -> int:
    """Return the number of vertices per row for a given displacement power."""
    return (1 << power) + 1   # 2^power + 1


def compute_face_corners(side, brush=None) -> tuple[tuple, tuple, tuple, tuple]:
    """Compute the 4 corners of a quad face.

    With a `brush`, the corners come from intersecting the brush's actual
    half-spaces (see `face_frame`), which is exact for every quad — including
    the slanted terrain faces that no axis projection describes.

    Without one, fall back to the historic approximation: the 3 plane points
    define a triangle and the 4th corner is the missing vertex of the
    parallelogram.  That is only right when the face *is* a parallelogram, so
    it is now the fallback rather than the definition.

    Returns (corner0, corner1, corner2, corner3) as (x, y, z) tuples.
    """
    if brush is not None:
        try:
            from mapdsl.midend.face_frame import build_face_frame
            frame = build_face_frame(brush.sides, side)
            if frame is not None:
                return tuple(frame.corners)
        except Exception:
            pass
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
    (min_a, min_b), (max_a, max_b), axes, _fixed_value = \
        project_points(corners, (nx, ny, nz))
    return (min_a, min_b), (max_a, max_b), axes


# ---------------------------------------------------------------------------
# Distance grid computation (paint operations)
# ---------------------------------------------------------------------------

def compute_distance_grid(disp: Displacement, corners: tuple,
                           aabb: tuple, grid_n: int,
                           frame=None) -> list[list[float]]:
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
            if frame is not None:
                # Face-local space: correct for slanted faces, where the
                # axis projection below would paint in the wrong plane.
                world = list(frame.point(u, v))
            else:
                a = min_a + u * (max_a - min_a)
                b = min_b + v * (max_b - min_b)
                # World position (fixed axis value is the face's plane
                # position).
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
                        aabb: tuple, grid_n: int,
                        frame=None) -> list[list[int]]:
    """Compute the per-vertex alpha grid from paint_alpha operations."""
    (min_a, min_b), (max_a, max_b), (a_axis, b_axis, fixed_axis) = aabb
    grid = [[0] * grid_n for _ in range(grid_n)]

    if not any(p.is_alpha for p in disp.paints):
        return grid

    for i in range(grid_n):
        for j in range(grid_n):
            u = j / (grid_n - 1) if grid_n > 1 else 0
            v = i / (grid_n - 1) if grid_n > 1 else 0
            if frame is not None:
                world = list(frame.point(u, v))
            else:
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

def _generate_dispinfo_part1(disp, brush, side):
    grid_n = grid_size(disp.power)
    frame = None
    if brush is not None:
        try:
            from mapdsl.midend.face_frame import build_face_frame
            frame = build_face_frame(brush.sides, side,
                                     origin=disp.startposition)
        except Exception:
            frame = None
    corners = (tuple(frame.corners) if frame is not None
               else compute_face_corners(side))
    aabb = compute_face_aabb_2d(corners)

    # Compute or use provided grids.
    if disp.distances_rows:
        # User-provided distances — use them.
        # Each row is a space-separated string of floats.
        distances_grid = [[float(x) for x in row.split()] for row in disp.distances_rows]
    else:
        distances_grid = compute_distance_grid(disp, corners, aabb, grid_n,
                                               frame=frame)

    if disp.alphas_rows:
        alphas_grid = [[int(float(x)) for x in row.split()] for row in disp.alphas_rows]
    else:
        alphas_grid = compute_alpha_grid(disp, corners, aabb, grid_n,
                                         frame=frame)

    # Auto-generate normals (all pointing along the face's outward normal — flat).
    # We compute the actual outward normal (including sign) from the face corners,
    # so that a `bottom` / `west` / `south` / `-x` / `-y` / `-z` face gets normals
    # pointing in the correct direction (negative axis), not the hardcoded `+1`.
    (min_a, min_b), (max_a, max_b), (a_axis, b_axis, fixed_axis) = aabb
    raw_normal = (frame.normal if frame is not None
                  else compute_face_normal(corners))
    if disp.normal is not None:
        # Explicit override: the reverse converter knows the source face normal
        # and, for a slanted face, the axis-snapped default would be wrong.
        _n = tuple(float(c) for c in disp.normal)
        _L = math.sqrt(sum(c * c for c in _n))
        normal_vec = [c / _L for c in _n] if _L > 1e-9 else [0.0, 0.0, 1.0]
    elif frame is not None:
        # The face has a real frame, so its outward normal is known exactly.
        # Snapping a 2:1 slope's (0.24, 0.97, 0) to (0, 1, 0) would light the
        # surface as if it were a wall.
        _L = math.sqrt(sum(c * c for c in frame.normal))
        normal_vec = ([c / _L for c in frame.normal] if _L > 1e-9
                      else [0.0, 0.0, 1.0])
    else:
        # Legacy path (no brush half-spaces available): approximate by snapping
        # to the dominant axis.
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
    lines.append(kv_line("power", disp.power, "\t\t\t\t"))
    # startposition must be in world (x, y, z) order — NOT (a, b, fixed).
    # The previous code emitted (min_a, min_b, fixed_value) which is wrong
    # for any face not on the +Z axis.
    sp = [0.0, 0.0, 0.0]
    return grid_n, frame, corners, distances_grid, alphas_grid, min_a, min_b, a_axis, b_axis, fixed_axis, normal_vec, lines, sp


def _generate_dispinfo_part2(lines, sp, disp, grid_n, normal_vec, distances_grid):
    i = _EXTRACT_UNBOUND
    row_str = _EXTRACT_UNBOUND
    lines.append(kv_line("startposition", f"[{sp[0] + 0.0:.6g} {sp[1] + 0.0:.6g} "
                         f"{sp[2] + 0.0:.6g} 1]", "\t\t\t\t", escape=False))
    lines.append(kv_line("elevation", f"{disp.elevation:.6g}", "\t\t\t\t", escape=False))
    lines.append(kv_line("subdiv", "1" if disp.subdiv else "0", "\t\t\t\t"))
    # `flags` (2 = no physics, 4 = no hull, 8 = no ray) is accepted by the
    # parser; Hammer omits it when it is 0, so we do the same.
    if disp.flags:
        lines.append(kv_line("flags", disp.flags, "\t\t\t\t"))
    lines.append(kv_line("numnormals", grid_n * grid_n, "\t\t\t\t"))

    # normals block
    lines.append("\t\t\t\tnormals")
    lines.append("\t\t\t\t{")
    if disp.normals_rows:
        for i, row_str in enumerate(disp.normals_rows):
            lines.append(kv_line(f"row{i}", row_str, "\t\t\t\t\t", escape=False))
    else:
        for i in range(grid_n):
            row_parts = []
            for j in range(grid_n):
                row_parts.extend([f"{normal_vec[0]:.6g}", f"{normal_vec[1]:.6g}", f"{normal_vec[2]:.6g}"])
            lines.append(kv_line(f"row{i}", " ".join(row_parts), "\t\t\t\t\t", escape=False))
    lines.append("\t\t\t\t}")

    # distances block
    lines.append("\t\t\t\tdistances")
    lines.append("\t\t\t\t{")
    if disp.distances_rows:
        for i, row_str in enumerate(disp.distances_rows):
            lines.append(kv_line(f"row{i}", row_str, "\t\t\t\t\t", escape=False))
    else:
        for i in range(grid_n):
            row_str = " ".join(f"{distances_grid[i][j]:.6g}" for j in range(grid_n))
            lines.append(kv_line(f"row{i}", row_str, "\t\t\t\t\t", escape=False))
    lines.append("\t\t\t\t}")

    # offsets block. Default is all zeros: Hammer writes zeros even when the
    # `distances` grid is non-zero, and the engine adds both grids, so
    # synthesising offsets from normals x distances would double-apply the
    # displacement. User-supplied rows are emitted verbatim.
    lines.append("\t\t\t\toffsets")
    lines.append("\t\t\t\t{")
    if disp.offsets_rows:
        for i, row_str in enumerate(disp.offsets_rows):
            lines.append(kv_line(f"row{i}", row_str, "\t\t\t\t\t", escape=False))
    else:
        for i in range(grid_n):
            row_str = " ".join("0" for _ in range(grid_n * 3))
            lines.append(kv_line(f"row{i}", row_str, "\t\t\t\t\t", escape=False))
    lines.append("\t\t\t\t}")

    # offset_normals block — user-supplied first, else the normals grid
    # (Hammer writes the face normal when offsets are unused).
    lines.append("\t\t\t\toffset_normals")
    lines.append("\t\t\t\t{")
    if disp.offset_normals_rows:
        for i, row_str in enumerate(disp.offset_normals_rows):
            lines.append(kv_line(f"row{i}", row_str, "\t\t\t\t\t", escape=False))
    elif disp.normals_rows:
        for i, row_str in enumerate(disp.normals_rows):
            lines.append(kv_line(f"row{i}", row_str, "\t\t\t\t\t", escape=False))
    else:
        for i in range(grid_n):
            row_parts = []
            for j in range(grid_n):
                row_parts.extend([f"{normal_vec[0]:.6g}", f"{normal_vec[1]:.6g}", f"{normal_vec[2]:.6g}"])
            lines.append(kv_line(f"row{i}", " ".join(row_parts), "\t\t\t\t\t", escape=False))
    lines.append("\t\t\t\t}")

    # alphas block
    lines.append("\t\t\t\talphas")
    lines.append("\t\t\t\t{")
    return i, row_str


def generate_dispinfo(disp: Displacement, side: Side, brush=None) -> str:
    """Generate the `dispinfo { ... }` VMF block for a displacement.

    Args:
        disp: the Displacement AST node.
        side: the Side of the base brush that this displacement lives on.
        brush: the base brush, when known.  It lets the grid be built in the
            face's real coordinate system instead of a world-axis projection,
            which is the difference between correct and wrong on a slanted
            displacement face.

    Returns:
        VMF text for the `dispinfo` block (to be appended inside the `side`
        block in the emitter).
    """
    grid_n, frame, corners, distances_grid, alphas_grid, min_a, min_b, a_axis, b_axis, fixed_axis, normal_vec, lines, sp = _generate_dispinfo_part1(disp, brush, side)
    if disp.startposition is not None:
        # Verbatim override: the source grid may be addressed from a different
        # corner than our derived one (u/v axis choice), and using the source
        # value keeps the row data pointing at the same vertices.
        sp = [float(c) for c in disp.startposition]
    elif frame is not None:
        # The face's own bottom-left corner, in the basis the grid uses.
        sp = list(frame.origin)
    else:
        sp[a_axis] = min_a
        sp[b_axis] = min_b
        sp[fixed_axis] = sum(c[fixed_axis] for c in corners) / 4
    # `+ 0.0` turns a -0.0 into 0.0: Hammer writes "0", and "-0" in a
    # startposition is confusing to read even though it parses.
    _extract_result = _generate_dispinfo_part2(lines, sp, disp, grid_n, normal_vec, distances_grid)
    i = _extract_result[0]
    row_str = _extract_result[1]
    if disp.alphas_rows:
        for i, row_str in enumerate(disp.alphas_rows):
            lines.append(kv_line(f"row{i}", row_str, "\t\t\t\t\t", escape=False))
    else:
        for i in range(grid_n):
            row_str = " ".join(f"{alphas_grid[i][j]}" for j in range(grid_n))
            lines.append(kv_line(f"row{i}", row_str, "\t\t\t\t\t", escape=False))
    lines.append("\t\t\t\t}")

    # triangle_tags block (all 9s = flat & walkable)
    lines.append("\t\t\t\ttriangle_tags")
    lines.append("\t\t\t\t{")
    if disp.triangle_tags_rows:
        for i, row_str in enumerate(disp.triangle_tags_rows):
            lines.append(kv_line(f"row{i}", row_str, "\t\t\t\t\t", escape=False))
    else:
        # BUG-ME-013: Source displacement triangle_tags has (grid_n - 1)
        # ROWS of triangles (each row has 2 * (grid_n - 1) tag entries).
        # Previously emitted `grid_n` rows (one extra), which is malformed
        # — VBSP accepts the extra row but strict validators may warn.
        # Verified against the Source SDK displacement spec.
        for i in range(grid_n - 1):
            row_str = " ".join("9" for _ in range(2 * (grid_n - 1)))
            lines.append(kv_line(f"row{i}", row_str, "\t\t\t\t\t", escape=False))
    lines.append("\t\t\t\t}")

    # allowed_verts block. Source stores a count followed by up to ten
    # allowed vertex indices; `"allowed_count" "0"` means "no restriction"
    # and is what Hammer writes for an untouched surface.
    lines.append("\t\t\t\tallowed_verts")
    lines.append("\t\t\t\t{")
    if disp.allowed_verts_rows:
        for entry in disp.allowed_verts_rows:
            lines.append(f'\t\t\t\t\t"{entry}"')
    else:
        lines.append(kv_line("allowed_count", "0", "\t\t\t\t\t"))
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
    sel_lower = selector.lower().strip()
    # Numeric index?
    try:
        idx = int(sel_lower)
        if 0 <= idx < len(brush.sides):
            return brush.sides[idx]
        return None
    except ValueError:
        pass

    def _side_outward(side):
        """Unit outward normal of `side`, or None."""
        if not side.plane:
            return None
        from mapdsl.midend.map_utils import compute_plane_normal as _cpn
        nx, ny, nz = _cpn(side.plane.p1, side.plane.p2, side.plane.p3)
        L = math.sqrt(nx * nx + ny * ny + nz * nz)
        if L < 1e-9:
            return None
        # Source stores inward normals; outward is the negation.
        return (-nx / L, -ny / L, -nz / L)

    # `normal(nx ny nz)` — direction match, for faces no axis alias can name
    # (a 2:1 terrain slope, for example).
    if sel_lower.startswith("normal"):
        nums = [p for p in sel_lower.replace("(", " ").replace(")", " ").split()
                if p != "normal"]
        try:
            target = tuple(float(v) for v in nums[:3])
        except ValueError:
            return None
        if len(target) != 3:
            return None
        L = math.sqrt(sum(c * c for c in target))
        if L < 1e-9:
            return None
        target = tuple(c / L for c in target)
        best_side, best_dot = None, -2.0
        for side in brush.sides:
            n = _side_outward(side)
            if n is None:
                continue
            d = n[0] * target[0] + n[1] * target[1] + n[2] * target[2]
            if d > best_dot:
                best_dot, best_side = d, side
        # A direction selector is a positive identification: a near-miss is
        # a different face, not this one with a rounding error.
        return best_side if best_dot > 0.999 else None

    # Axis alias?
    from mapdsl.midend.map_utils import AXIS_ALIASES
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
        from mapdsl.midend.map_utils import compute_plane_normal as _cpn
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


# ---------------------------------------------------------------------------
# Face geometry helpers (used by validation)
# ---------------------------------------------------------------------------

def _side_plane(side: Side):
    """Return (inward_normal, point) for a side, or None if degenerate."""
    if not side.plane:
        return None
    from mapdsl.midend.map_utils import compute_plane_normal
    nx, ny, nz = compute_plane_normal(side.plane.p1, side.plane.p2,
                                      side.plane.p3)
    L = math.sqrt(nx * nx + ny * ny + nz * nz)
    if L < 1e-9:
        return None
    p = side.plane.p1
    return ((nx / L, ny / L, nz / L), (p.x, p.y, p.z))


def _intersect_three(p0, n0, p1, n1, p2, n2):
    """Intersection point of three planes, or None if near-parallel."""
    def dot(u, v):
        return u[0] * v[0] + u[1] * v[1] + u[2] * v[2]

    def cross(u, v):
        return (u[1] * v[2] - u[2] * v[1],
                u[2] * v[0] - u[0] * v[2],
                u[0] * v[1] - u[1] * v[0])

    bc = cross(n1, n2)
    d = dot(n0, bc)
    if abs(d) < 1e-9:
        return None
    ca = cross(n2, n0)
    ab = cross(n0, n1)
    rhs = (dot(n0, p0), dot(n1, p1), dot(n2, p2))
    return ((rhs[0] * bc[0] + rhs[1] * ca[0] + rhs[2] * ab[0]) / d,
            (rhs[0] * bc[1] + rhs[1] * ca[1] + rhs[2] * ab[1]) / d,
            (rhs[0] * bc[2] + rhs[1] * ca[2] + rhs[2] * ab[2]) / d)


def _dedup_inward_planes(brush: Brush):
    """Return distinct half-spaces of `brush` as (inward_normal, point).

    Helper-generated brushes (prism, wedge, ...) can list the same plane twice
    — once per triangle of a quad face — and the two copies do not always wind
    the same way. Containment therefore cannot trust the stored winding: each
    plane's inward direction is decided by the brush centroid (an interior
    point), and coplanar duplicates are dropped.
    """
    raw = []
    for side in brush.sides:
        sp = _side_plane(side)
        if sp is not None:
            raw.append(sp)
    if not raw:
        return []
    # Centroid of every plane point lies inside a convex brush.
    cx = sum(p[0] for _n, p in raw) / len(raw)
    cy = sum(p[1] for _n, p in raw) / len(raw)
    cz = sum(p[2] for _n, p in raw) / len(raw)

    distinct = []
    for (n, p) in raw:
        d = n[0] * p[0] + n[1] * p[1] + n[2] * p[2]
        # Flip so that the centroid is on the inside (positive side).
        if n[0] * cx + n[1] * cy + n[2] * cz - d < 0:
            n = (-n[0], -n[1], -n[2])
            d = -d
        # Same plane already recorded?
        for (n2, _p2, d2) in distinct:
            if (abs(n[0] - n2[0]) < 1e-3 and abs(n[1] - n2[1]) < 1e-3
                    and abs(n[2] - n2[2]) < 1e-3 and abs(d - d2) < 1e-3):
                break
        else:
            distinct.append((n, p, d))
    return [(n, p) for (n, p, _d) in distinct]


def face_vertex_count(brush: Brush, target: Side) -> int:
    """Count the corners of `target`'s face on `brush`.

    Enumerates every triple of planes through the face, keeps the points that
    lie inside the brush, then de-duplicates. A quad returns 4.
    """
    planes = _dedup_inward_planes(brush)
    target_plane = _side_plane(target)
    if target_plane is None or len(planes) < 4:
        return 0

    def inside(x):
        for (n, p) in planes:
            if (n[0] * (x[0] - p[0]) + n[1] * (x[1] - p[1])
                    + n[2] * (x[2] - p[2])) < -1e-3:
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
    return len(pts)


def _brush_aabb(brush: Brush):
    """AABB of every plane point on the brush."""
    xs, ys, zs = [], [], []
    for side in brush.sides:
        if not side.plane:
            continue
        for p in (side.plane.p1, side.plane.p2, side.plane.p3):
            xs.append(p.x); ys.append(p.y); zs.append(p.z)
    if not xs:
        return None
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


# ---------------------------------------------------------------------------
# Validation (§11.6 steps 1, 2, 3, 4, 5)
# ---------------------------------------------------------------------------

def _validate_part3(disp, err, world, in_entity, _Brush):
    if disp.power not in (2, 3, 4):
        err(disp, "displacement_power_invalid",
            f"power must be 2, 3 or 4, got {disp.power}")
        return (3, None)
    if disp.power == 4:
        err(disp, "displacement_power4_physics",
            "power = 4 displacements (17x17) are prone to physics "
            "crashes in Source; prefer power = 3 unless you need the "
            "extra detail", severity="warning")

    # --- base brush ----------------------------------------------
    if disp.base_brush_name:
        brush = world.get(disp.base_brush_name)
        if brush is None:
            if disp.base_brush_name in in_entity:
                ent = in_entity[disp.base_brush_name]
                err(disp, "displacement_on_brush_entity",
                    f"base brush {disp.base_brush_name!r} belongs to "
                    f"entity {ent.classname!r}; displacements must be on "
                    "world brushes (mark the brush as func_detail "
                    "instead of wrapping it in an entity)")
            else:
                err(disp, "displacement_base_missing",
                    f"base brush {disp.base_brush_name!r} is not defined")
            return (3, None)
    elif disp.base_inline_sides:
        brush = _Brush(name=disp.name, sides=disp.base_inline_sides)
    else:
        err(disp, "displacement_base_missing",
            "displacement has no `base`")
        return (3, None)

    # --- non-zero volume ------------------------------------------
    box = _brush_aabb(brush)
    if box is None:
        err(disp, "displacement_base_degenerate",
            "base brush has no usable planes")
        return (3, None)
    (minv, maxv) = box
    extents = [maxv[i] - minv[i] for i in range(3)]
    if min(extents) < 1e-6:
        err(disp, "displacement_base_degenerate",
            f"base brush has zero volume (extents "
            f"{extents[0]:g} x {extents[1]:g} x {extents[2]:g}); use a "
            "thin slab whose face is the displacement surface")
        return (3, None)

    # --- face resolution ------------------------------------------
    if not disp.face_explicit:
        # Default +z is only allowed when it names exactly one quad.
        top_quads = [s for s in brush.sides
                     if s.plane and _is_axis_face(brush, s, (0, 0, 1))
                     and face_vertex_count(brush, s) == 4]
        if len(top_quads) != 1:
            err(disp, "displacement_face_ambiguous",
                f"base has {len(top_quads)} +Z quadrilateral faces; add "
                "`face = ...` to say which one is the displacement "
                "surface")
            return (3, None)

    target = find_displacement_face(brush, disp.face_selector)
    if target is None:
        err(disp, "displacement_face_not_found",
            f"no face of the base matches face = {disp.face_selector!r}")
        return (3, None)
    n_verts = face_vertex_count(brush, target)
    if n_verts != 4:
        err(disp, "displacement_face_not_quad",
            f"selected face has {n_verts} corners; a displacement "
            "surface must be a quadrilateral")
        return (3, None)
    return (0, None)


def validate(m) -> list:
    """Validate every displacement in `m`; return CompileError objects.

    Runs at the end of parsing (so errors are reported like syntax errors and
    affect the exit code) and covers the §11.6 rules that cannot be checked
    while the block is being read:

      1. the base brush exists and has non-zero volume;
      2. the base is a world brush, not part of a brush entity;
      3. an omitted `face` must be unambiguous (exactly one +Z quad);
      4. the selected face must resolve and be a quadrilateral;
      5. `power` must be 2, 3 or 4 (4 warns: physics crash risk).
    """
    from mapdsl.frontend.ast_nodes import Brush as _Brush
    from mapdsl.frontend.diagnostics import diagnostic
    errors = []

    def err(disp, class_name, message, severity="error"):
        errors.append(diagnostic(
            severity=severity, class_name=class_name, message=message,
            block_kind="displacement", block_name=disp.name,
        ))

    # Index world brushes and brush-entity brushes by name.
    world = {}
    for b in m.brushes:
        if b.name:
            world[b.name] = b
    in_entity = {}
    for ent in m.entities:
        for b in getattr(ent, 'brushes', []) or []:
            if b.name:
                in_entity[b.name] = ent

    for disp in m.displacements:
        # --- power ---------------------------------------------------
        _extract_result2 = _validate_part3(disp, err, world, in_entity, _Brush)
        if _extract_result2[0] == 3:
            continue

        # --- grid sizes ------------------------------------------------
        # Vertex grids are n x n; triangle_tags is (n-1) rows of
        # 2*(n-1) per-triangle tags, because a quad grid has two triangles
        # per cell.
        n = grid_size(disp.power)
        for label, rows, want_rows, per_row in (
                ('normals', disp.normals_rows, n, n * 3),
                ('distances', disp.distances_rows, n, n),
                ('offsets', disp.offsets_rows, n, n * 3),
                ('offset_normals', disp.offset_normals_rows, n, n * 3),
                ('alphas', disp.alphas_rows, n, n),
                ('triangle_tags', disp.triangle_tags_rows,
                 n - 1, 2 * (n - 1))):
            if not rows:
                continue
            if len(rows) != want_rows:
                err(disp, "displacement_grid_size",
                    f"{label} has {len(rows)} rows; power = {disp.power} "
                    f"needs {want_rows}", severity="warning")
                continue
            bad = [i for i, r in enumerate(rows) if len(r.split()) != per_row]
            if bad:
                err(disp, "displacement_grid_size",
                    f"{label} row {bad[0]} has "
                    f"{len(rows[bad[0]].split())} values; power = "
                    f"{disp.power} needs {per_row}", severity="warning")

    return errors


def _is_axis_face(brush: Brush, side: Side, direction) -> bool:
    """True if `side`'s outward normal is (nearly) `direction`."""
    sp = _side_plane(side)
    if sp is None:
        return False
    # _side_plane returns the inward normal; outward is its negation.
    nx, ny, nz = -sp[0][0], -sp[0][1], -sp[0][2]
    return (nx * direction[0] + ny * direction[1] + nz * direction[2]) > 0.99
