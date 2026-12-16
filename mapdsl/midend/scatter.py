#!/usr/bin/env python3
"""MapDSL Scatter — Phase 5 §16 prop scattering system.

Converts a `scatter` block AST node into a list of `Entity` objects
(`prop_static` by default), each with computed `origin` / `angles` /
`model` / `uniformscale`.

Algorithm (per the §16 spec):
  1. Resolve `surface` (a face reference like "terrain1.top") to a Side
     object on a named Brush in the MapFile.
  2. Compute the face's world-space 2D AABB (project onto its dominant plane).
  3. Subdivide the AABB into a grid of `cell × cell` cells.
  4. For each cell: roll the RNG; if `roll < density`, place one item.
  5. Pick an item by weight (cumulative distribution).
  6. Compute random yaw / scale / pitch / roll within the item's ranges.
  7. Offset the placement point along the face's outward normal by `offset`.
  8. Apply exclusion rules (slope, height) before accepting a placement.

Two sampling modes (per §16.5):
  - "uniform"    (default): per-cell Bernoulli trial — fast, but produces
                            clumps and gaps.
  - "stratified": same as uniform but adds per-cell random jitter to the
                  placement point (±30% of cell size). NOTE: this is NOT
                  true stratified sampling (Bridson-style √N×√N grid with
                  one point per cell) — the implementation reuses the
                  uniform grid. BUG-ME-020: the docstring previously
                  described the Bridson-style algorithm, which was
                  misleading. The actual behaviour is jittered uniform.

`poisson_disk` is documented in the spec but not implemented in this
MVP — it's slower (O(N log N)) and the vision-LLM use case doesn't need
blue-noise distribution.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Optional

from mapdsl.frontend.ast_nodes import (
    Brush, Entity, KeyValue, MapFile, Plane, Scatter,
    ScatterExclude, ScatterItem, Side,
)


# ---------------------------------------------------------------------------
# Face reference resolution
# ---------------------------------------------------------------------------

# Map face selector names to canonical axis directions.
# Source convention: normal points OUTWARD from the brush.
# Shared via map_utils.AXIS_ALIASES to avoid triplication.
from mapdsl.midend.map_utils import AXIS_ALIASES as _FACE_SELECTORS
from mapdsl.midend.map_utils import project_points


def parse_face_ref(ref: str) -> tuple[str, tuple[float, float, float]]:
    """Parse a face reference like "terrain1.top" or "floor.+z".

    Returns (brush_name, target_normal).
    Raises ValueError on bad syntax or unknown selector.
    """
    if "." not in ref:
        raise ValueError(
            f"face reference must be 'brush_name.face', got {ref!r}"
        )
    brush_name, _, face_name = ref.rpartition(".")
    face_name_lower = face_name.lower()
    if face_name_lower not in _FACE_SELECTORS:
        raise ValueError(
            f"unknown face selector {face_name!r} in {ref!r}; "
            f"valid: {', '.join(sorted(_FACE_SELECTORS))}"
        )
    return brush_name, _FACE_SELECTORS[face_name_lower]


def compute_plane_normal(plane: Plane) -> tuple[float, float, float]:
    """Compute the (normalized) normal of a plane defined by 3 points."""
    from mapdsl.midend.map_utils import compute_plane_normal as _cpn
    nx, ny, nz = _cpn(plane.p1, plane.p2, plane.p3)
    L = math.sqrt(nx * nx + ny * ny + nz * nz)
    if L < 1e-9:
        # BUG-ME-014: warn instead of silently returning +Z fallback.
        # Degenerate planes (collinear points) indicate geometry corruption.
        import sys
        print(f"scatter: WARNING degenerate plane (p1={plane.p1}, "
              f"p2={plane.p2}, p3={plane.p3}) — cross product magnitude "
              f"{L:.2e} < 1e-9, returning +Z fallback.",
              file=sys.stderr)
        return (0.0, 0.0, 1.0)
    return (nx / L, ny / L, nz / L)


def find_face(brushes: list[Brush], brush_name: str,
              target_normal: tuple[float, float, float],
              tolerance: float = 0.15) -> Optional[tuple[Brush, Side, tuple]]:
    """Find the brush named `brush_name`, then return the Side whose
    outward normal best matches `target_normal`.

    Returns (brush, side, normal) or None if no match.

    We use the emitter's winding convention (normals point INWARD), so we
    flip the computed normal before comparing to target.

    The tolerance is on the dot product (1.0 = exact match).
    """
    target = (target_normal[0], target_normal[1], target_normal[2])
    # Find the named brush.
    brush = None
    for b in brushes:
        if b.name == brush_name:
            brush = b
            break
    if brush is None:
        return None

    # Find the side whose (outward) normal best matches target.
    best_side = None
    best_normal = None
    best_dot = -2.0
    for side in brush.sides:
        if not side.plane:
            continue
        # Compute plane normal — note Source/MapDSL convention: plane points
        # are wound such that the normal points INWARD (toward brush center).
        # So the OUTWARD normal is the negation.
        n_in = compute_plane_normal(side.plane)
        n_out = (-n_in[0], -n_in[1], -n_in[2])
        d = (n_out[0] * target[0] + n_out[1] * target[1]
             + n_out[2] * target[2])
        if d > best_dot:
            best_dot = d
            best_side = side
            best_normal = n_out

    if best_side is None or best_dot < 1.0 - tolerance:
        return None
    return (brush, best_side, best_normal)


# ---------------------------------------------------------------------------
# Face AABB + grid sampling
# ---------------------------------------------------------------------------

@dataclass
class FaceAABB:
    """A face's 2D AABB projected onto its dominant plane.

    Source maps are axis-aligned-heavy, so we project onto the XY, XZ, or
    YZ plane depending on which axis the normal is closest to.

    For a +Z (top) face: project to XY plane. Sample points are (x, y).
    For a +X (east) face: project to YZ plane. Sample points are (y, z).
    For a +Y (north) face: project to XZ plane. Sample points are (x, z).

    The "fixed" coordinate is the constant component (e.g. z=16 for a floor
    at height 16).
    """
    # The two axes we vary (0=x, 1=y, 2=z) and their bounds.
    axis_a: int         # first varying axis
    axis_b: int         # second varying axis
    min_a: float
    max_a: float
    min_b: float
    max_b: float
    # The constant axis and its value.
    fixed_axis: int
    fixed_value: float
    # The outward normal of the face (for offsetting placement).
    normal: tuple[float, float, float]


def compute_face_aabb(side: Side, normal: tuple[float, float, float]) -> FaceAABB:
    """Compute the 2D AABB of a face's vertices projected onto its dominant plane.

    Assumes the face is roughly axis-aligned (which is true for box/cube
    brushes — the only kind scatter is intended for in the MVP).
    """
    # Get the 3 plane points.
    pts = [(side.plane.p1.x, side.plane.p1.y, side.plane.p1.z),
           (side.plane.p2.x, side.plane.p2.y, side.plane.p2.z),
           (side.plane.p3.x, side.plane.p3.y, side.plane.p3.z)]
    # Some brushes may have more plane points stored elsewhere — but Side
    # only has 3. For AABB purposes, 3 points define a triangle in the
    # plane; we use their min/max as the AABB. This is conservative (the
    # actual face may be larger), but it's correct for box brushes where
    # the 3 points are 3 corners of a rectangle.

    # The dominant axis of the normal is the "fixed" axis; project onto the
    # other two (shared with face_ref and displacement via map_utils).
    (min_a, min_b), (max_a, max_b), (axis_a, axis_b, fixed_axis), fixed_value = \
        project_points(pts, normal)

    return FaceAABB(
        axis_a=axis_a, axis_b=axis_b,
        min_a=min_a, max_a=max_a,
        min_b=min_b, max_b=max_b,
        fixed_axis=fixed_axis,
        fixed_value=fixed_value,
        normal=normal,
    )


def aabb_to_world(aabb: FaceAABB, a: float, b: float) -> tuple[float, float, float]:
    """Convert (a, b) sample coords to world (x, y, z)."""
    coords = [0.0, 0.0, 0.0]
    coords[aabb.axis_a] = a
    coords[aabb.axis_b] = b
    coords[aabb.fixed_axis] = aabb.fixed_value
    return (coords[0], coords[1], coords[2])


# ---------------------------------------------------------------------------
# Exclusion tests
# ---------------------------------------------------------------------------

def face_slope_degrees(normal: tuple[float, float, float]) -> float:
    """Return the face's slope in degrees from horizontal.

    0° = horizontal floor/ceiling (normal straight up/down).
    90° = vertical wall (normal horizontal).
    """
    # Angle between the normal and the world Z axis.
    nz = abs(normal[2])
    nz = max(-1.0, min(1.0, nz))
    # 0° slope = normal aligned with Z (horizontal face).
    # 90° slope = normal perpendicular to Z (vertical wall).
    return math.degrees(math.acos(nz))


def is_excluded(point: tuple[float, float, float],
                normal: tuple[float, float, float],
                excludes: list[ScatterExclude],
                brushes: list = None) -> bool:
    """Return True if `point` is excluded by any of the excludes.

    Args:
        point: world-space placement point.
        normal: face normal at the placement point.
        excludes: list of ScatterExclude rules.
        brushes: list of all brushes (needed for volume excludes).
    """
    for ex in excludes:
        if ex.kind == "slope":
            slope = face_slope_degrees(normal)
            if ex.op == ">" and slope > ex.threshold:
                return True
            if ex.op == "<" and slope < ex.threshold:
                return True
        elif ex.kind == "height":
            z = point[2]
            if ex.op == ">" and z > ex.threshold:
                return True
            if ex.op == "<" and z < ex.threshold:
                return True
        elif ex.kind == "volume":
            # Check if the point is inside the named brush's AABB.
            if brushes is None:
                continue
            for brush in brushes:
                if brush.name != ex.volume_name:
                    continue
                # Compute AABB from all plane points.
                all_x, all_y, all_z = [], [], []
                for side in brush.sides:
                    if not side.plane:
                        continue
                    for p in [side.plane.p1, side.plane.p2, side.plane.p3]:
                        all_x.append(p.x)
                        all_y.append(p.y)
                        all_z.append(p.z)
                if not all_x:
                    continue
                if (min(all_x) <= point[0] <= max(all_x) and
                    min(all_y) <= point[1] <= max(all_y) and
                    min(all_z) <= point[2] <= max(all_z)):
                    return True
    return False


# ---------------------------------------------------------------------------
# Weighted item selection
# ---------------------------------------------------------------------------

def pick_item(rng: random.Random,
              items: list[ScatterItem]) -> Optional[ScatterItem]:
    """Pick one item from the list using weighted random selection.

    Returns None if the list is empty.
    """
    if not items:
        return None
    total = sum(it.weight for it in items)
    if total <= 0:
        return None
    r = rng.uniform(0, total)
    cumulative = 0
    for it in items:
        cumulative += it.weight
        if r < cumulative:
            return it
    return items[-1]


def sample_range(rng: random.Random,
                 val: tuple[float, float] | float) -> float:
    """Sample from a (min, max) range or return the constant value."""
    if isinstance(val, tuple):
        return rng.uniform(val[0], val[1])
    return float(val)


# ---------------------------------------------------------------------------
# Rotation: align-to-normal + yaw
# ---------------------------------------------------------------------------

def angles_from_normal_yaw(normal: tuple[float, float, float],
                            yaw_deg: float,
                            tilt_deg: float,
                            rng: random.Random) -> tuple[float, float, float]:
    """Compute Source angles (pitch yaw roll) for a prop placed on a face.

    If the face is +Z (top), angles = (0, yaw, 0).
    If align-to-normal is requested, the entity's "up" axis is rotated to
    match the face normal, then yaw rotates around that normal.

    Source's angle convention (developer.valvesoftware.com/wiki/Angles):
      pitch = rotation around Y axis (positive = look down)
      yaw   = rotation around Z axis (positive = clockwise from north)
      roll  = rotation around X axis

    For MVP, we only fully support the "+Z face" case (top of a floor
    brush). For other faces (walls/ceilings), we apply yaw only.
    """
    # For a +Z (top) face: pitch=0, roll=0, yaw=yaw_deg
    # BUG-ME-015: previously used `abs(normal[2]) > 0.9` which matched
    # BOTH +Z (top) and -Z (ceiling/bottom) — leaving ceiling props
    # upright (clipping through the ceiling) instead of hanging. Now
    # we check the SIGN of normal[2]:
    #   - +Z (floor): prop upright (pitch=0, roll=0)
    #   - -Z (ceiling): prop flipped 180° around X (pitch=180, roll=0)
    if normal[2] > 0.9:
        # Optionally add random tilt
        if tilt_deg > 0:
            pitch = rng.uniform(-tilt_deg, tilt_deg)
            roll = rng.uniform(-tilt_deg, tilt_deg)
        else:
            pitch = 0.0
            roll = 0.0
        return (pitch, yaw_deg, roll)
    if normal[2] < -0.9:
        # Ceiling prop — flip 180° around X so the prop hangs below the
        # ceiling instead of standing on it.
        if tilt_deg > 0:
            pitch = 180.0 + rng.uniform(-tilt_deg, tilt_deg)
            roll = rng.uniform(-tilt_deg, tilt_deg)
        else:
            pitch = 180.0
            roll = 0.0
        return (pitch, yaw_deg, roll)

    # For other faces (walls, etc.): just use yaw. The prop will appear
    # upright in world space, which is wrong for walls/ceilings but
    # acceptable for MVP.
    return (0.0, yaw_deg, 0.0)


# ---------------------------------------------------------------------------
# Main entry point: expand_scatter
# ---------------------------------------------------------------------------

def _expand_scatter_part1(scatter, file_seed, brushes):
    warnings: list[str] = []

    # Validate.
    if not scatter.items:
        warnings.append(f"scatter '{scatter.name}': no items declared — "
                        "no entities emitted.")
        return (1, [], warnings)

    if not scatter.surface:
        warnings.append(f"scatter '{scatter.name}': no surface declared — "
                        "no entities emitted.")
        return (1, [], warnings)

    # Resolve seed (scatter.seed > file_seed > time-based).
    if scatter.seed is not None:
        seed = scatter.seed
    elif file_seed is not None:
        seed = file_seed
    else:
        # BUG-ME-018: previously used `int(time.time())` (seconds since
        # epoch). Two compiles within the same wall-clock second got the
        # same seed. time.time_ns() gives nanosecond precision (still
        # masked to 32 bits for random.Random compatibility).
        import time
        seed = time.time_ns() & 0xFFFFFFFF
        warnings.append(f"scatter '{scatter.name}': no seed in scope; "
                        "placement will be non-deterministic across compiles. "
                        "Add `seed = N` to the scatter block or the file header.")

    rng = random.Random(seed)

    # Resolve the surface reference.
    try:
        brush_name, target_normal = parse_face_ref(scatter.surface)
    except ValueError as e:
        warnings.append(f"scatter '{scatter.name}': {e}")
        return (1, [], warnings)

    found = find_face(brushes, brush_name, target_normal)
    if found is None:
        warnings.append(
            f"scatter '{scatter.name}': surface '{scatter.surface}' not found "
            f"(no brush named '{brush_name}' with the requested face)."
        )
        return (1, [], warnings)
    brush, side, normal = found

    # Compute the face's 2D AABB.
    aabb = compute_face_aabb(side, normal)

    # Apply slope exclusion now (whole-face check).
    for ex in scatter.excludes:
        if ex.kind == "slope":
            slope = face_slope_degrees(normal)
            if ex.op == ">" and slope > ex.threshold:
                warnings.append(
                    f"scatter '{scatter.name}': surface slope is {slope:.1f}° "
                    f"which exceeds exclude slope > {ex.threshold}°. "
                    "No entities emitted."
                )
                return (1, [], warnings)
            if ex.op == "<" and slope < ex.threshold:
                warnings.append(
                    f"scatter '{scatter.name}': surface slope is {slope:.1f}° "
                    f"which is below exclude slope < {ex.threshold}°. "
                    "No entities emitted."
                )
                return (1, [], warnings)

    # Build the cell grid.
    width = aabb.max_a - aabb.min_a
    height = aabb.max_b - aabb.min_b
    return (0, None, warnings, rng, normal, aabb, width, height)


def expand_scatter(scatter: Scatter, brushes: list[Brush],
                   file_seed: Optional[int] = None,
                   ) -> tuple[list[Entity], list[str]]:
    """Expand a Scatter AST node into a list of prop_static entities.

    Args:
        scatter: the parsed Scatter block.
        brushes: list of all brushes in the MapFile (for surface resolution).
        file_seed: optional file-global seed (used if scatter.seed is None).

    Returns:
        (entities, warnings):
          entities — list of Entity objects (prop_static) with computed
                     origin/angles/model/uniformscale.
          warnings — list of human-readable warning strings (e.g. surface
                     not found, no items, etc.).
    """
    _extract_result = _expand_scatter_part1(scatter, file_seed, brushes)
    if _extract_result[0] == 1:
        return _extract_result[1]
    warnings = _extract_result[2]
    rng = _extract_result[3]
    normal = _extract_result[4]
    aabb = _extract_result[5]
    width = _extract_result[6]
    height = _extract_result[7]
    cell = max(scatter.cell, 1.0)
    cells_a = max(1, int(width / cell))
    cells_b = max(1, int(height / cell))
    cell_size_a = width / cells_a
    cell_size_b = height / cells_b

    # Generate candidate cell centers.
    # For "uniform": every cell is a candidate; place if rng < density.
    # For "stratified": same as uniform but jittered within the cell.
    placements: list[tuple[float, float, float]] = []
    for ci in range(cells_a):
        for cj in range(cells_b):
            # Cell center
            center_a = aabb.min_a + (ci + 0.5) * cell_size_a
            center_b = aabb.min_b + (cj + 0.5) * cell_size_b
            # Jitter for stratified
            if scatter.sampling == "stratified":
                center_a += rng.uniform(-0.3, 0.3) * cell_size_a
                center_b += rng.uniform(-0.3, 0.3) * cell_size_b
            # Roll for placement
            if rng.random() >= scatter.density:
                continue
            placements.append((center_a, center_b, 0.0))  # placeholder z

    if not placements:
        warnings.append(
            f"scatter '{scatter.name}': density {scatter.density} produced "
            "0 placements. Lower the density or use a smaller cell size."
        )
        return [], warnings

    # Convert each placement to a world-space point + apply offset +
    # height/slope exclusions.
    entities: list[Entity] = []
    for (a, b, _) in placements:
        world = aabb_to_world(aabb, a, b)
        # Per-point height exclusion
        if is_excluded(world, normal, scatter.excludes, brushes):
            continue

        # Pick an item.
        item = pick_item(rng, scatter.items)
        if item is None:
            break

        # Sample random rotations/scale.
        yaw = sample_range(rng, item.yaw)
        scale = sample_range(rng, item.scale)
        pitch = sample_range(rng, item.pitch)
        roll = sample_range(rng, item.roll)

        # If align_to_normal, override pitch/roll with face-normal-aligned
        # values + random tilt.
        if scatter.align_to_normal:
            (pitch, yaw, roll) = angles_from_normal_yaw(
                normal, yaw, scatter.tilt, rng
            )

        # Apply offset along face normal.
        ox = world[0] + normal[0] * scatter.offset
        oy = world[1] + normal[1] * scatter.offset
        oz = world[2] + normal[2] * scatter.offset

        # Build the entity.
        kvs = [
            KeyValue("origin", f"{ox:.6g} {oy:.6g} {oz:.6g}"),
            KeyValue("angles", f"{pitch:.6g} {yaw:.6g} {roll:.6g}"),
            KeyValue("model", item.model),
        ]
        if scale != 1.0:
            kvs.append(KeyValue("uniformscale", f"{scale:.6g}"))
        # Add per-item keyvalues.
        for k, v in item.keyvalues.items():
            kvs.append(KeyValue(k, v))

        ent = Entity(
            classname="prop_static",
            name=None,
            keyvalues=kvs,
        )
        entities.append(ent)

    if not entities:
        warnings.append(
            f"scatter '{scatter.name}': all candidate placements were excluded."
        )
    return entities, warnings


def expand_all_scatters(m: MapFile) -> list[str]:
    """Expand every Scatter in m.scatters, append the resulting entities
    to m.entities, and return a list of warning strings.

    Also assigns visgroup IDs to scatter entities so they can be tagged
    in the emitted VMF (see emitter.py).
    """
    all_warnings: list[str] = []
    file_seed = m.header.get("seed")
    if isinstance(file_seed, str) and file_seed.isdigit():
        file_seed = int(file_seed)
    elif not isinstance(file_seed, int):
        file_seed = None

    # Visgroup ID counter — start at 1 (visgroup 0 is "no visgroup").
    next_visgroup_id = 1

    for scatter in m.scatters:
        # Assign a visgroup ID for this scatter block.
        scatter.visgroup_id = next_visgroup_id
        next_visgroup_id += 1

        entities, warnings = expand_scatter(scatter, m.brushes, file_seed)
        for ent in entities:
            ent.visgroup_id = scatter.visgroup_id
            # Distinct color per scatter (deterministic from visgroup_id).
            hue = (scatter.visgroup_id * 47) % 360
            r, g, b = hsv_to_rgb(hue, 0.85, 0.95)
            ent.visgroup_color = f"{r} {g} {b}"
        m.entities.extend(entities)
        all_warnings.extend(warnings)

    return all_warnings


def hsv_to_rgb(h: float, s: float, v: float) -> tuple[int, int, int]:
    """Convert HSV (h in degrees, s/v in [0,1]) to RGB ints."""
    import colorsys
    r, g, b = colorsys.hsv_to_rgb((h % 360) / 360.0, s, v)
    return (int(r * 255), int(g * 255), int(b * 255))
