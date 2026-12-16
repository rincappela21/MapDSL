"""Reachability validator — traces paths from info_player_start to reach_points.

Uses a voxel-based BFS on a coarse 3D grid. For each cell, determines:
  - SOLID: inside any brush (can't walk through)
  - WALKABLE: empty, has floor below (within step height), has headroom above
  - AIR: empty but not walkable (no floor, or not enough headroom)

Movement constraints (Source engine player specs):
  - Walk: adjacent walkable cell at same Z (±18 HU step up without jumping)
  - Jump: walkable cell at +19 to +62 HU above, with horizontal gap ≤ 64 HU
  - Gap jump: walkable cell at same Z, horizontal gap 64-150 HU (requires sprint)
  - Drop: walkable cell below, any height (warn if > 200 HU fall damage)
  - Crouch: player can move through gaps as low as 54 HU tall
  - Crouch-jump: player can jump while crouching to reach slightly higher
  - Ladder: func_ladder brushes allow vertical movement (player climbs)
  - Teleport: trigger_teleport entities instantly move the player to a target

Player bounding box: 32×32 HU, standing height 72 HU, crouch height 54 HU.
"""
import math
from mapdsl.frontend.ast_nodes import Brush
from mapdsl.frontend.diagnostics import diagnostic

_EXTRACT_UNBOUND = object()




# Source engine player movement constants (in Hammer Units)
PLAYER_WIDTH = 32          # player bounding box X/Y
PLAYER_STAND_HEIGHT = 72   # standing eye height is ~64, full body ~72
PLAYER_CROUCH_HEIGHT = 54  # crouched body height
STEP_HEIGHT = 18           # can step up this much without jumping
JUMP_HEIGHT = 62            # max jump-up height (crouch jump)
CROUCH_JUMP_HEIGHT = 67     # crouch+jump gives a few extra HU
GAP_JUMP_DISTANCE = 150     # max horizontal gap with sprint jump
GAP_WALK_DISTANCE = 48      # max horizontal gap with a normal step (1.5 cells)
FALL_DAMAGE_HEIGHT = 200   # warn if dropping more than this

# Voxel grid cell size — smaller = more accurate but slower
CELL_SIZE = 32              # matches player width


def _brush_bounds(brush: Brush) -> tuple[float, float, float, float, float, float]:
    """Compute the AABB of a brush from its sides' plane points."""
    xs, ys, zs = [], [], []
    for side in brush.sides:
        if not side.plane:
            continue
        for p in (side.plane.p1, side.plane.p2, side.plane.p3):
            xs.append(p.x)
            ys.append(p.y)
            zs.append(p.z)
    if not xs:
        return (0, 0, 0, 0, 0, 0)
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


def _point_in_brush(px: float, py: float, pz: float, brush: Brush) -> bool:
    """Test if a point is inside a brush (convex solid).

    A point is inside if it's on the inner side of all the brush's face planes.
    The inner side is the side opposite to the geometric normal.
    """
    # Use the brush center to determine "inside" direction for each face.
    # Compute center from sides.
    bx_min, by_min, bz_min, bx_max, by_max, bz_max = _brush_bounds(brush)
    center_x = (bx_min + bx_max) / 2
    center_y = (by_min + by_max) / 2
    center_z = (bz_min + bz_max) / 2

    for side in brush.sides:
        if not side.plane:
            continue
        p1, p2, p3 = side.plane.p1, side.plane.p2, side.plane.p3
        # Geometric normal via cross product
        v1 = (p2.x - p1.x, p2.y - p1.y, p2.z - p1.z)
        v2 = (p3.x - p1.x, p3.y - p1.y, p3.z - p1.z)
        nx = v1[1] * v2[2] - v1[2] * v2[1]
        ny = v1[2] * v2[0] - v1[0] * v2[2]
        nz = v1[0] * v2[1] - v1[1] * v2[0]
        # Normal points from p1 toward the outside (cross product convention).
        # "Inside" is the side where the center is.
        # Vector from p1 to center:
        to_center = (center_x - p1.x, center_y - p1.y, center_z - p1.z)
        dot_center = nx * to_center[0] + ny * to_center[1] + nz * to_center[2]
        # If dot_center > 0, normal points toward center (inward).
        # If dot_center < 0, normal points away from center (outward).
        # We want the point to be on the same side as the center.
        # Vector from p1 to test point:
        to_point = (px - p1.x, py - p1.y, pz - p1.z)
        dot_point = nx * to_point[0] + ny * to_point[1] + nz * to_point[2]
        if dot_center > 0:
            # Normal is inward — point must have dot >= 0 to be inside
            if dot_point < -1.0:  # small tolerance
                return False
        else:
            # Normal is outward — point must have dot <= 0 to be inside
            if dot_point > 1.0:
                return False
    return True


def _build_voxel_grid_part1(
    np,
    nx,
    ny,
    nz,
    brushes,
    origin_x,
    cell_size,
    origin_y,
    origin_z,
    cell_size_z,
    ladder_brushes,
    grid_info,
):
    solid = np.zeros((nx, ny, nz), dtype=bool)
    ladder = np.zeros((nx, ny, nz), dtype=bool)

    # Multi-sample each cell: check the center + 8 corner samples.
    # This catches thin brushes (8 HU walls, ladders) that fall between
    # cell centers. Without multi-sampling, a 32×32 cell with an 8 HU-thick
    # brush running through it might have its center outside the brush.
    SAMPLE_OFFSETS = [
        (0.0, 0.0, 0.0),       # center
        (-0.25, -0.25, -0.25),  # corner 1
        ( 0.25, -0.25, -0.25),  # corner 2
        (-0.25,  0.25, -0.25),  # corner 3
        ( 0.25,  0.25, -0.25),  # corner 4
        (-0.25, -0.25,  0.25),  # corner 5
        ( 0.25, -0.25,  0.25),  # corner 6
        (-0.25,  0.25,  0.25),  # corner 7
        ( 0.25,  0.25,  0.25),  # corner 8
    ]

    # For each brush, mark all voxels inside it as solid.
    for brush in brushes:
        bx_min, by_min, bz_min, bx_max, by_max, bz_max = _brush_bounds(brush)
        # Convert to grid indices
        ix_min = max(0, int((bx_min - origin_x) / cell_size) - 1)
        ix_max = min(nx, int((bx_max - origin_x) / cell_size) + 2)
        iy_min = max(0, int((by_min - origin_y) / cell_size) - 1)
        iy_max = min(ny, int((by_max - origin_y) / cell_size) + 2)
        iz_min = max(0, int((bz_min - origin_z) / cell_size_z) - 1)
        iz_max = min(nz, int((bz_max - origin_z) / cell_size_z) + 2)

        for ix in range(ix_min, ix_max):
            for iy in range(iy_min, iy_max):
                for iz in range(iz_min, iz_max):
                    if solid[ix, iy, iz]:
                        continue
                    # Multi-sample: check center + corners
                    for ox, oy, oz in SAMPLE_OFFSETS:
                        wx = origin_x + ix * cell_size + cell_size * (0.5 + ox)
                        wy = origin_y + iy * cell_size + cell_size * (0.5 + oy)
                        wz = origin_z + iz * cell_size_z + cell_size_z * (0.5 + oz)
                        if _point_in_brush(wx, wy, wz, brush):
                            solid[ix, iy, iz] = True
                            break

    # Mark ladder cells (func_ladder brushes — player can climb these)
    if ladder_brushes:
        for brush in ladder_brushes:
            bx_min, by_min, bz_min, bx_max, by_max, bz_max = _brush_bounds(brush)
            ix_min = max(0, int((bx_min - origin_x) / cell_size) - 1)
            ix_max = min(nx, int((bx_max - origin_x) / cell_size) + 2)
            iy_min = max(0, int((by_min - origin_y) / cell_size) - 1)
            iy_max = min(ny, int((by_max - origin_y) / cell_size) + 2)
            iz_min = max(0, int((bz_min - origin_z) / cell_size_z) - 1)
            iz_max = min(nz, int((bz_max - origin_z) / cell_size_z) + 2)

            for ix in range(ix_min, ix_max):
                for iy in range(iy_min, iy_max):
                    for iz in range(iz_min, iz_max):
                        # Multi-sample for ladder detection too
                        for ox, oy, oz in SAMPLE_OFFSETS:
                            wx = origin_x + ix * cell_size + cell_size * (0.5 + ox)
                            wy = origin_y + iy * cell_size + cell_size * (0.5 + oy)
                            wz = origin_z + iz * cell_size_z + cell_size_z * (0.5 + oz)
                            if _point_in_brush(wx, wy, wz, brush):
                                ladder[ix, iy, iz] = True
                                # Ladder cells are NOT solid — player moves through them
                                solid[ix, iy, iz] = False
                                break

    return (1, solid, ladder, (origin_x, origin_y, origin_z), (nx, ny, nz), (cell_size, cell_size, cell_size_z), grid_info)
    return (0, None)


def _build_voxel_grid(brushes: list[Brush], bounds: tuple, cell_size: float = CELL_SIZE,
                      ladder_brushes: list = None):
    """Build a 3D voxel grid marking SOLID cells.

    Uses finer vertical resolution (cell_size/2) to catch thin floors/ceilings.

    Returns:
        (solid_grid, ladder_grid, grid_origin, grid_dims, cell_sizes, grid_info)
        - solid_grid: 3D numpy bool array (True = solid)
        - ladder_grid: 3D numpy bool array (True = inside a func_ladder brush)
        - grid_origin: (min_x, min_y, min_z) world coords of grid[0,0,0]
        - grid_dims: (nx, ny, nz) number of cells in each axis
        - cell_sizes: (cs_x, cs_y, cs_z) — may be larger than requested if coarsened
        - grid_info: dict with 'coarsened' (bool), 'cell_size_used' (float),
                    'original_cell_size' (float), 'reason' (str or None)
    """
    import numpy as np

    original_cell_size = cell_size
    coarsened = False
    coarsen_reason = None

    min_x, min_y, min_z, max_x, max_y, max_z = bounds
    # Use finer vertical resolution to catch thin floors (8 HU) and stairs (8 HU steps).
    # Horizontal can be coarser (32 = player width) but vertical needs 8 HU to catch
    # 8-HU-thick floor slabs and 8-HU-tall stair steps.
    cell_size_z = cell_size / 4  # 8 HU vertical
    # Pad by a few cells on each side
    pad = 2
    origin_x = min_x - pad * cell_size
    origin_y = min_y - pad * cell_size
    origin_z = min_z - pad * cell_size_z
    nx = int((max_x - min_x) / cell_size) + 2 * pad + 1
    ny = int((max_y - min_y) / cell_size) + 2 * pad + 1
    nz = int((max_z - min_z) / cell_size_z) + 2 * pad + 1

    # Cap grid size to avoid memory issues on huge maps
    MAX_CELLS = 200  # per axis
    if nx > MAX_CELLS or ny > MAX_CELLS or nz > MAX_CELLS:
        scale = max(nx, ny, nz) / MAX_CELLS
        cell_size = cell_size * scale
        cell_size_z = cell_size_z * scale
        origin_x = min_x - 2 * cell_size
        origin_y = min_y - 2 * cell_size
        origin_z = min_z - 2 * cell_size_z
        nx = int((max_x - min_x) / cell_size) + 5
        ny = int((max_y - min_y) / cell_size) + 5
        nz = int((max_z - min_z) / cell_size_z) + 5
        coarsened = True
        coarsen_reason = (f"map bounds ({max_x-min_x:.0f}×{max_y-min_y:.0f}×{max_z-min_z:.0f} HU) "
                          f"exceed {MAX_CELLS} cells per axis at {original_cell_size} HU resolution")

    grid_info = {
        'coarsened': coarsened,
        'cell_size_used': cell_size,
        'original_cell_size': original_cell_size,
        'reason': coarsen_reason,
    }

    _extract_result = _build_voxel_grid_part1(np, nx, ny, nz, brushes, origin_x, cell_size, origin_y, origin_z, cell_size_z, ladder_brushes, grid_info)
    if _extract_result[0] == 1:
        return _extract_result[1]


def _world_to_grid(wx: float, wy: float, wz: float,
                   origin: tuple, cell_sizes: tuple) -> tuple:
    """Convert world coordinates to grid indices.

    cell_sizes = (cell_size_x, cell_size_y, cell_size_z) — may differ
    (vertical is typically half the horizontal to catch thin floors).
    """
    cs_x, cs_y, cs_z = cell_sizes
    ix = int((wx - origin[0]) / cs_x)
    iy = int((wy - origin[1]) / cs_y)
    iz = int((wz - origin[2]) / cs_z)
    return (ix, iy, iz)


def _is_walkable(solid_grid, ix: int, iy: int, iz: int,
                 grid_dims: tuple, ladder_grid=None) -> bool:
    """Check if a grid cell is walkable (empty, floor below, headroom above).

    Walkable means:
      - The cell itself is NOT solid (player can stand here)
      - The cell directly below is solid (floor) OR the cell below is a ladder cell
        (player can stand on a ladder)
      - There's headroom: cells above are not solid (standing = 72 HU ≈ 9 cells of 8)
        OR enough for crouch (54 HU ≈ 7 cells of 8)

    Returns True if the player can at least crouch here. For "can stand" check,
    use _can_stand() which requires full standing headroom.
    """
    nx, ny, nz = grid_dims
    # Bounds check
    if not (0 <= ix < nx and 0 <= iy < ny and 0 <= iz < nz):
        return False
    # Cell itself must be empty
    if solid_grid[ix, iy, iz]:
        return False
    # Cell below must be solid (floor) OR a ladder (player can stand on ladder)
    if iz == 0:
        return False  # no floor at the very bottom
    has_floor = solid_grid[ix, iy, iz - 1]
    has_ladder = ladder_grid is not None and ladder_grid[ix, iy, iz - 1]
    if not has_floor and not has_ladder:
        return False
    # Headroom: need enough empty cells above for crouch (54 HU ≈ 7 cells of 8)
    # Check at least 5 cells above (40 HU = minimum crouch space)
    for dz in range(1, 5):
        if iz + dz >= nz:
            break
        if solid_grid[ix, iy, iz + dz]:
            return False  # not enough headroom even for crouch
    return True


def _can_stand(solid_grid, ix: int, iy: int, iz: int,
               grid_dims: tuple) -> bool:
    """Check if a cell has enough headroom for the player to STAND (72 HU).

    Stricter than _is_walkable — requires 9 cells of headroom (72 HU).
    Used to warn when a player can only crouch, not stand.
    """
    nx, ny, nz = grid_dims
    if not (0 <= ix < nx and 0 <= iy < ny and 0 <= iz < nz):
        return False
    if solid_grid[ix, iy, iz]:
        return False
    # Need 9 cells above empty (72 HU / 8 HU per cell = 9)
    for dz in range(1, 9):
        if iz + dz >= nz:
            return False
        if solid_grid[ix, iy, iz + dz]:
            return False
    return True


def _can_walk_between(solid_grid, c1: tuple, c2: tuple, grid_dims: tuple,
                      cell_sizes: tuple, ladder_grid=None) -> tuple:
    """Check if the player can move from cell c1 to cell c2.

    cell_sizes = (cs_x, cs_y, cs_z).
    Returns (can_reach, reason).

    Movement modes:
      - Walk: horizontal move ≤ GAP_WALK_DISTANCE, same Z or step up ≤ STEP_HEIGHT
      - Gap jump: horizontal move ≤ GAP_JUMP_DISTANCE, same Z or small vertical
      - Jump up: vertical +19 to JUMP_HEIGHT, horizontal ≤ GAP_JUMP_DISTANCE
      - Crouch-jump up: vertical +19 to CROUCH_JUMP_HEIGHT, horizontal ≤ GAP_JUMP_DISTANCE
      - Drop: vertical down any distance (warn if > FALL_DAMAGE_HEIGHT)
      - Ladder climb: vertical move between ladder cells
    """
    cs_x, cs_y, cs_z = cell_sizes
    ix1, iy1, iz1 = c1
    ix2, iy2, iz2 = c2

    # Both cells must be walkable
    if not _is_walkable(solid_grid, ix2, iy2, iz2, grid_dims, ladder_grid):
        return (False, "destination not walkable")

    dx = ix2 - ix1
    dy = iy2 - iy1
    dz = iz2 - iz1
    horizontal_dist = math.sqrt((dx * cs_x) ** 2 + (dy * cs_y) ** 2)
    vertical_dist = dz * cs_z

    # Same cell — trivially reachable
    if dx == 0 and dy == 0 and dz == 0:
        return (True, "")

    # Ladder climb: if either cell is a ladder cell, allow vertical movement
    # between them (player climbs the ladder).
    if ladder_grid is not None:
        c1_is_ladder = ladder_grid[ix1, iy1, iz1] if 0 <= iz1 < grid_dims[2] else False
        c2_is_ladder = ladder_grid[ix2, iy2, iz2] if 0 <= iz2 < grid_dims[2] else False
        if c1_is_ladder or c2_is_ladder:
            # On a ladder, player can move vertically (up or down) and slightly horizontally
            # to step off onto an adjacent floor.
            if horizontal_dist <= cs_x * 1.5:
                # Mostly vertical move on/near a ladder — allow any vertical distance
                return (True, "")

    # Vertical-only move (same X,Y) — not on a ladder
    if dx == 0 and dy == 0:
        if vertical_dist > 0:
            if vertical_dist <= STEP_HEIGHT:
                return (True, "")  # step up
            elif vertical_dist <= JUMP_HEIGHT:
                return (True, "")  # jump up
            elif vertical_dist <= CROUCH_JUMP_HEIGHT:
                return (True, "")  # crouch-jump up
            else:
                return (False, f"ledge too high ({vertical_dist:.0f} HU > {CROUCH_JUMP_HEIGHT} crouch-jump)")
        else:
            if abs(vertical_dist) > FALL_DAMAGE_HEIGHT:
                return (True, f"fall damage risk ({abs(vertical_dist):.0f} HU drop)")
            return (True, "")

    # Horizontal move (possibly with vertical component)
    if dz == 0:
        # Same level
        if horizontal_dist <= GAP_WALK_DISTANCE:
            return (True, "")  # walk
        elif horizontal_dist <= GAP_JUMP_DISTANCE:
            return (True, "")  # gap jump
        else:
            return (False, f"gap too wide ({horizontal_dist:.0f} HU > {GAP_JUMP_DISTANCE} jump)")
    elif dz > 0:
        # Going up + horizontal
        max_up = CROUCH_JUMP_HEIGHT if horizontal_dist > GAP_WALK_DISTANCE else JUMP_HEIGHT
        if vertical_dist <= max_up and horizontal_dist <= GAP_JUMP_DISTANCE:
            return (True, "")
        else:
            return (False, f"can't jump up {vertical_dist:.0f} HU across {horizontal_dist:.0f} HU")
    else:
        # Going down + horizontal — drop
        if abs(vertical_dist) <= FALL_DAMAGE_HEIGHT and horizontal_dist <= GAP_JUMP_DISTANCE:
            return (True, "")
        elif abs(vertical_dist) > FALL_DAMAGE_HEIGHT:
            return (True, f"fall damage risk ({abs(vertical_dist):.0f} HU drop)")
        else:
            return (False, f"can't drop {abs(vertical_dist):.0f} HU across {horizontal_dist:.0f} HU")


def _bfs_reachable(solid_grid, start: tuple, grid_dims: tuple, cell_sizes: tuple,
                   max_steps: int = 200000, ladder_grid=None,
                   teleport_targets: list = None) -> set:
    """BFS from start cell, returning the set of all reachable walkable cells.

    Explores neighbors in a wider vertical range (±4 cells = ±32 HU) to handle
    stair steps that span multiple cells. Movement constraints (step height,
    jump height, gap distance) are checked by _can_walk_between.

    If ladder_grid is provided, also explores ladder cells (player can climb).
    If teleport_targets is provided, also adds those cells to the reachable set
    (player gets teleported there by trigger_teleport entities).
    """
    import collections
    visited = set()
    queue = collections.deque()
    queue.append(start)
    visited.add(start)
    steps = 0

    # Add teleport targets as additional BFS starts (player gets teleported there)
    if teleport_targets:
        for tt in teleport_targets:
            if tt not in visited:
                visited.add(tt)
                queue.append(tt)

    while queue and steps < max_steps:
        current = queue.popleft()
        steps += 1
        ix, iy, iz = current

        # Explore neighbors in all 26 directions (3D) plus wider vertical range
        # to handle stairs that span multiple cells.
        for dix in (-1, 0, 1):
            for diy in (-1, 0, 1):
                if dix == 0 and diy == 0:
                    # Vertical-only moves (step up/down)
                    for diz in (-4, -3, -2, -1, 1, 2, 3, 4):
                        neighbor = (ix + dix, iy + diy, iz + diz)
                        if neighbor in visited:
                            continue
                        can_reach, _ = _can_walk_between(
                            solid_grid, current, neighbor, grid_dims, cell_sizes,
                            ladder_grid
                        )
                        if can_reach:
                            visited.add(neighbor)
                            queue.append(neighbor)
                    continue
                # Horizontal moves (with optional vertical component)
                for diz in (-4, -3, -2, -1, 0, 1, 2, 3, 4):
                    neighbor = (ix + dix, iy + diy, iz + diz)
                    if neighbor in visited:
                        continue
                    can_reach, _ = _can_walk_between(
                        solid_grid, current, neighbor, grid_dims, cell_sizes,
                        ladder_grid
                    )
                    if can_reach:
                        visited.add(neighbor)
                        queue.append(neighbor)

    return visited


def _validate_reachability_part2(
    cell_sizes,
    cs_x,
    filtered,
    ladder_brushes,
    validator_warnings,
    min_x,
    min_y,
    min_z,
    max_x,
    max_y,
    max_z,
    m,
):
    dz = _EXTRACT_UNBOUND
    cs_z = cell_sizes[2]  # 8 HU vertical
    # Multi-sample offset is 25% of cell size; brushes thinner than this can
    # fall between sample points if they're at a cell boundary.
    min_detectable_xy = cs_x * 0.25  # 8 HU
    min_detectable_z = cs_z * 0.25   # 2 HU
    checked_brushes = filtered + ladder_brushes
    for b in checked_brushes:
        if not b.sides:
            continue
        bx_min, by_min, bz_min, bx_max, by_max, bz_max = _brush_bounds(b)
        dx = bx_max - bx_min
        dy = by_max - by_min
        dz = bz_max - bz_min

        # Skip skybox brushes — they're always thin by design and never block movement
        is_skybox = (hasattr(b, 'helper_params') and b.helper_params.get('_is_skybox'))
        if not is_skybox:
            is_skybox = any(hasattr(s, 'material') and s.material and 'skybox' in s.material.lower()
                           for s in b.sides)
        if is_skybox:
            continue

        is_ladder = b in ladder_brushes

        thin_dims = []
        if is_ladder:
            # For ladders: warn if thinner than the cell size in any dimension
            if dx < cs_x: thin_dims.append(("X", dx, cs_x))
            if dy < cs_x: thin_dims.append(("Y", dy, cs_x))
            if dz < cs_z: thin_dims.append(("Z", dz, cs_z))
        else:
            # For other brushes: only warn if below multi-sample resolution
            if dx < min_detectable_xy: thin_dims.append(("X", dx, min_detectable_xy))
            if dy < min_detectable_xy: thin_dims.append(("Y", dy, min_detectable_xy))
            if dz < min_detectable_z: thin_dims.append(("Z", dz, min_detectable_z))

        if not thin_dims:
            continue

        brush_kind = "func_ladder brush" if is_ladder else "brush"
        name_str = f" \"{b.name}\"" if b.name else ""
        thin_desc = ", ".join(f"{axis}={dim:.0f} HU (threshold {thresh:.0f})"
                             for axis, dim, thresh in thin_dims)
        ladder_hint = (" Ladders are especially affected — the player's climb path "
                      "depends on ladder cells being detected. Consider making the "
                      f"brush at least {cs_x:.0f} HU thick in X/Y."
                      if is_ladder else
                      " This brush is below the multi-sample resolution and likely "
                      "to be missed by the voxelizer. Consider making it thicker.")
        validator_warnings.append(diagnostic(
            severity="warning",
            class_name="thin_brush_in_reachability",
            message=(f"{brush_kind}{name_str} is thin ({thin_desc}) — "
                    f"bounds {bx_min:.0f},{by_min:.0f},{bz_min:.0f} to "
                    f"{bx_max:.0f},{by_max:.0f},{bz_max:.0f}. "
                    f"It may be missed by the voxelizer, causing paths through/on it "
                    f"to read as unreachable.{ladder_hint}"),
        ))

    # Find skybox bounds — the player can't walk outside the skybox.
    # If there's no skybox, use the map bounds + a small margin.
    skybox_min = [min_x, min_y, min_z]
    skybox_max = [max_x, max_y, max_z]
    for b in m.brushes:
        is_sky = (hasattr(b, 'helper_params') and b.helper_params.get('_is_skybox'))
        if not is_sky:
            is_sky = any(hasattr(s, 'material') and s.material and 'skybox' in s.material.lower()
                         for s in b.sides)
        if is_sky:
            bx_min, by_min, bz_min, bx_max, by_max, bz_max = _brush_bounds(b)
            skybox_min = [min(skybox_min[0], bx_min), min(skybox_min[1], by_min), min(skybox_min[2], bz_min)]
            skybox_max = [max(skybox_max[0], bx_max), max(skybox_max[1], by_max), max(skybox_max[2], bz_max)]
    return dz


def _validate_reachability_part3(spawn_positions, m):
    if not spawn_positions:
        if m.reach_points:
            return (1, [diagnostic(
                severity="warning",
                class_name="reachability_no_spawns",
                message="reach_point declarations exist but no info_player_start found — cannot validate reachability",
            )])
        return (1, [])

    if not m.reach_points:
        return (1, [])

    # Collect all world brushes (including instance-expanded ones, CSG outputs, etc.)
    # We INCLUDE skybox brushes because they form the player's movement boundary.
    all_brushes = list(m.brushes)
    # Only filter out toolstrigger and toolsinvisible — these don't block player movement
    # NOTE: toolsinvisibleladder is NOT filtered here — those brushes belong to func_ladder
    # entities and are collected separately as ladder_brushes below.
    filtered = []
    for b in all_brushes:
        is_nonsolid = False
        for s in b.sides:
            if hasattr(s, 'material') and s.material:
                mat = s.material.lower()
                # Triggers and invisible brushes don't block the player
                if 'toolstrigger' in mat or 'toolsinvisible' in mat:
                    is_nonsolid = True
                    break
        if not is_nonsolid:
            filtered.append(b)

    # Collect ladder brushes (func_ladder entities) — player can climb these
    ladder_brushes = []
    for ent in m.entities:
        if ent.classname == 'func_ladder':
            ladder_brushes.extend(ent.brushes)

    # Collect teleport targets (trigger_teleport → info_target / info_player_start)
    # Player touching a trigger_teleport gets instantly moved to the target's origin.
    teleport_target_positions = []
    # First, build a map of entity name → origin for all named entities
    named_entity_origins = {}
    for ent in m.entities:
        if ent.name:
            for kv in ent.keyvalues:
                if kv.key == 'origin':
                    parts = kv.value.split()
                    if len(parts) == 3:
                        named_entity_origins[ent.name] = (float(parts[0]), float(parts[1]), float(parts[2]))
                    break
    # Then, find all trigger_teleport entities and extract their target
    for ent in m.entities:
        if ent.classname == 'trigger_teleport':
            for kv in ent.keyvalues:
                if kv.key == 'target':
                    target_name = kv.value
                    if target_name in named_entity_origins:
                        teleport_target_positions.append(named_entity_origins[target_name])
                    break

    # Also include brush entities (func_door, etc.) — EXCEPT triggers and ladders
    # (player passes through triggers; ladders are collected above)
    for ent in m.entities:
        if ent.classname in ('trigger_multiple', 'trigger_once', 'trigger_push',
                              'trigger_teleport', 'func_ladder', 'func_door',
                              'func_door_rotating', 'func_movelinear'):
            continue  # these don't block player movement
        all_brushes.extend(ent.brushes)

    # Compute map bounds
    all_bounds = [_brush_bounds(b) for b in filtered if b.sides]
    return (0, None, filtered, ladder_brushes, teleport_target_positions, all_bounds)


def _validate_reachability_part4(
    spawn_positions,
    origin,
    cell_sizes,
    grid_dims,
    solid_grid,
    ladder_grid,
    teleport_target_cells,
    m,
    validator_warnings,
):
    all_reachable = set()
    for sx, sy, sz in spawn_positions:
        start_cell = _world_to_grid(sx, sy, sz, origin, cell_sizes)
        ix, iy, iz = start_cell
        nx, ny, nz = grid_dims
        if not (0 <= ix < nx and 0 <= iy < ny and 0 <= iz < nz):
            continue
        # Search for the nearest walkable cell. Prefer cells AT the spawn Z
        # or slightly below (player stands on floor, feet at spawn Z).
        # Search in expanding rings: dz=0, -1, +1, -2, +2, ... so we find
        # the closest floor rather than a distant skybox floor.
        best_start = None
        for ring in range(20):
            for dz in ([0] if ring == 0 else
                       list(range(-ring, ring + 1))):
                if abs(dz) != ring and ring > 0:
                    continue
                check = (ix, iy, iz + dz)
                if 0 <= check[2] < nz and _is_walkable(solid_grid, *check, grid_dims, ladder_grid):
                    best_start = check
                    break
            if best_start:
                break
        if best_start:
            reachable = _bfs_reachable(
                solid_grid, best_start, grid_dims, cell_sizes,
                ladder_grid=ladder_grid,
                teleport_targets=teleport_target_cells,
            )
            all_reachable |= reachable

    # Check each reach_point
    errors = []
    for rp in m.reach_points:
        rp_cell = _world_to_grid(rp.pos.x, rp.pos.y, rp.pos.z, origin, cell_sizes)
        ix, iy, iz = rp_cell
        nx, ny, nz = grid_dims
        found = False
        # Search both upward and downward for a walkable cell.
        # The reach_point Z might be on the floor surface (inside the solid)
        # or floating above it. We need to find the nearest walkable cell.
        for dz in list(range(0, 6)) + list(range(-1, -8, -1)):
            check = (ix, iy, iz + dz)
            if not (0 <= check[0] < nx and 0 <= check[1] < ny and 0 <= check[2] < nz):
                continue
            if check in all_reachable:
                found = True
                break
            if _is_walkable(solid_grid, *check, grid_dims, ladder_grid):
                # Walkable but not reachable
                break
        if not found:
            # Check if the reach_point itself is in solid
            if 0 <= ix < nx and 0 <= iy < ny and 0 <= iz < nz and solid_grid[ix, iy, iz]:
                errors.append(diagnostic(
                    severity="warning",
                    class_name="reach_point_inside_solid",
                    message=f"reach_point \"{rp.name}\" at ({rp.pos.x:.0f} {rp.pos.y:.0f} {rp.pos.z:.0f}) is inside a solid brush — player cannot stand here",
                    line=rp.line,
                ))
            else:
                errors.append(diagnostic(
                    severity="warning",
                    class_name="reach_point_unreachable",
                    message=f"reach_point \"{rp.name}\" at ({rp.pos.x:.0f} {rp.pos.y:.0f} {rp.pos.z:.0f}) is not reachable from any info_player_start — no plausible path exists (check for walls blocking the path, ledges too high to jump, gaps too wide to cross, or holes too small to walk through)",
                    line=rp.line,
                ))
    return (1, validator_warnings + errors)
    return (0, None)


def validate_reachability(m, emitter) -> list:
    """Validate that all reach_points are reachable from info_player_start entities.

    Returns a list of CompileError warnings/errors.
    """

    # Collect spawn positions
    spawn_positions = []
    for ent in m.entities:
        if ent.classname in ('info_player_start', 'info_player_deathmatch'):
            for kv in ent.keyvalues:
                if kv.key == 'origin':
                    parts = kv.value.split()
                    if len(parts) == 3:
                        spawn_positions.append((float(parts[0]), float(parts[1]), float(parts[2])))
                    break

    _extract_result3 = _validate_reachability_part3(spawn_positions, m)
    if _extract_result3[0] == 1:
        return _extract_result3[1]
    filtered = _extract_result3[2]
    ladder_brushes = _extract_result3[3]
    teleport_target_positions = _extract_result3[4]
    all_bounds = _extract_result3[5]
    if not all_bounds:
        return []

    min_x = min(b[0] for b in all_bounds)
    min_y = min(b[1] for b in all_bounds)
    min_z = min(b[2] for b in all_bounds)
    max_x = max(b[3] for b in all_bounds)
    max_y = max(b[4] for b in all_bounds)
    max_z = max(b[5] for b in all_bounds)

    bounds = (min_x, min_y, min_z, max_x, max_y, max_z)

    # Build voxel grid (including ladder grid)
    try:
        solid_grid, ladder_grid, origin, grid_dims, cell_sizes, grid_info = _build_voxel_grid(
            filtered, bounds, ladder_brushes=ladder_brushes
        )
    except Exception as e:
        return [diagnostic(
            severity="warning",
            class_name="reachability_grid_failed",
            message=f"could not build voxel grid for reachability check: {e}",
        )]

    # Collect validator warnings (thin brushes, grid coarsening)
    validator_warnings = []

    # Warn if the grid was coarsened (cell size increased to fit map bounds)
    if grid_info.get('coarsened'):
        validator_warnings.append(diagnostic(
            severity="warning",
            class_name="reachability_grid_coarsened",
            message=(f"reachability grid cell size increased from "
                     f"{grid_info['original_cell_size']:.1f} HU to "
                     f"{grid_info['cell_size_used']:.1f} HU to fit map bounds — "
                     f"{grid_info['reason']}. Thin brushes (<{grid_info['cell_size_used']:.0f} HU) "
                     f"or narrow gaps may be missed, causing false 'unreachable' warnings. "
                     f"Consider reducing the map size or splitting into smaller regions."),
        ))

    # Warn about thin brushes that might be missed by the voxelizer.
    # The multi-sample approach (9 samples per cell at ±25% offsets) reliably
    # catches brushes down to ~8 HU thick (cell_size * 0.25). We warn for:
    #   1. func_ladder brushes thinner than the cell size (32 HU) — these are
    #      critical: a missed ladder means the player's climb path is invisible
    #   2. ANY brush thinner than the multi-sample resolution (~8 HU for X/Y,
    #      ~2 HU for Z) — critically thin, likely missed even with multi-sampling
    # Standard 8-16 HU walls and floors are NOT warned (multi-sampling handles them).
    cs_x = cell_sizes[0]  # 32 HU horizontal
    _extract_result2 = _validate_reachability_part2(cell_sizes, cs_x, filtered, ladder_brushes, validator_warnings, min_x, min_y, min_z, max_x, max_y, max_z, m)
    dz = _extract_result2[0]

    # BFS from each spawn — merge reachable cells
    # Convert teleport target positions to grid cells
    teleport_target_cells = []
    for tx, ty, tz in teleport_target_positions:
        tc = _world_to_grid(tx, ty, tz, origin, cell_sizes)
        nx, ny, nz = grid_dims
        if 0 <= tc[0] < nx and 0 <= tc[1] < ny and 0 <= tc[2] < nz:
            # Find nearest walkable cell to the teleport target
            for ring in range(10):
                for dz in ([0] if ring == 0 else list(range(-ring, ring + 1))):
                    if abs(dz) != ring and ring > 0:
                        continue
                    check = (tc[0], tc[1], tc[2] + dz)
                    if 0 <= check[2] < nz and _is_walkable(solid_grid, *check, grid_dims, ladder_grid):
                        teleport_target_cells.append(check)
                        break
                else:
                    continue
                break

    _extract_result4 = _validate_reachability_part4(spawn_positions, origin, cell_sizes, grid_dims, solid_grid, ladder_grid, teleport_target_cells, m, validator_warnings)
    if _extract_result4[0] == 1:
        return _extract_result4[1]


def validate_outputs(m) -> list:
    """Validate that all entity output connections target existing entities.

    Returns a list of CompileError warnings for dangling outputs.
    """

    # Collect all named entities
    named_entities = set()
    for ent in m.entities:
        if ent.name:
            named_entities.add(ent.name)

    # Spec §4.13: `!activator`, `!caller`, `!self`, `!player` and `!world`
    # are runtime targets, not map entities — they are never dangling.
    SPECIAL_TARGETS = ('!activator', '!caller', '!self', '!player', '!world')

    errors = []
    for ent in m.entities:
        for conn in ent.connections:
            if conn.target.startswith('!'):
                if conn.target not in SPECIAL_TARGETS:
                    errors.append(diagnostic(
                        severity="warning",
                        class_name="unknown_special_target",
                        message=f"output target {conn.target!r} is not one of "
                                f"{', '.join(SPECIAL_TARGETS)}",
                    ))
                continue
            if conn.target and conn.target not in named_entities:
                # Find the entity's line for error reporting
                line = 0
                errors.append(diagnostic(
                    severity="warning",
                    class_name="dangling_output",
                    message=f"entity \"{ent.name or ent.classname}\" output \"{conn.output} -> {conn.target}.{conn.input_name}()\" targets nonexistent entity \"{conn.target}\" — no entity with that name exists in the map",
                    line=line,
                ))
    return errors


def validate_spawn_facing(m) -> list:
    """Check that player spawns don't face directly into a wall within 64 HU.

    A spawn facing a wall is valid for reachability (player can turn around)
    but bad for gameplay (player spawns looking at a wall). Warns if the
    forward direction from a spawn hits a solid brush within 64 HU.

    Returns a list of CompileError warnings.
    """

    # Collect spawn positions + angles
    spawns = []
    for ent in m.entities:
        if ent.classname in ('info_player_start', 'info_player_deathmatch'):
            origin = None
            angles = None
            for kv in ent.keyvalues:
                if kv.key == 'origin':
                    parts = kv.value.split()
                    if len(parts) == 3:
                        origin = (float(parts[0]), float(parts[1]), float(parts[2]))
                elif kv.key == 'angles':
                    parts = kv.value.split()
                    if len(parts) == 3:
                        angles = (float(parts[0]), float(parts[1]), float(parts[2]))
            if origin:
                spawns.append((origin, angles or (0, 0, 0)))

    if not spawns:
        return []

    # Collect solid brushes (for raycasting)
    filtered = []
    for b in m.brushes:
        is_nonsolid = False
        for s in b.sides:
            if hasattr(s, 'material') and s.material:
                mat = s.material.lower()
                if 'toolstrigger' in mat or 'toolsinvisible' in mat:
                    is_nonsolid = True
                    break
        if not is_nonsolid:
            filtered.append(b)

    errors = []
    CHECK_DIST = 64  # HU — warn if a wall is closer than this in front of spawn
    for origin, angles in spawns:
        # Source angle convention: pitch (X), yaw (Y), roll (Z)
        # Yaw=0 means facing +X, yaw=90 means +Y, etc.
        yaw_rad = math.radians(angles[1])
        # Forward direction in XY plane (player eye level, ignore pitch for this check)
        fx = math.cos(yaw_rad)
        fy = math.sin(yaw_rad)
        # Sample points along the forward ray at 16 HU intervals
        for dist in range(8, int(CHECK_DIST) + 1, 16):
            px = origin[0] + fx * dist
            py = origin[1] + fy * dist
            pz = origin[2]  # eye level
            for b in filtered:
                if _point_in_brush(px, py, pz, b):
                    errors.append(diagnostic(
                        severity="warning",
                        class_name="spawn_faces_wall",
                        message=f"player_spawn at ({origin[0]:.0f} {origin[1]:.0f} {origin[2]:.0f}) faces a wall {dist} HU away (yaw {angles[1]:.0f}°) — player will spawn looking at a wall",
                    ))
                    break
            else:
                continue
            break  # found a wall, stop checking further distances
    return errors
