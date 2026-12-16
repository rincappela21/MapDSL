#!/usr/bin/env python3
"""MapDSL Brush Helpers — converts high-level brush generators to plane-based sides.

Each helper function takes parameters (coords, sizes, counts) and returns a
list of Side objects with correctly-wound planes (inward normals).

Helpers implemented:
  box(min, max)              — 6-sided axis-aligned box
  cube(center, size)          — shortcut for box with equal dimensions
  wedge(min, max, dir)       — 5-sided ramp/wedge
  cylinder(center, r, h, n)  — N-sided cylinder
  polyhedron(points)         — convex hull of points (limited: only axis-aligned boxes for now)
  stairs(w, h, count, dir)   — staircase made of wedge steps
  arch(r, w, h, n, a1, a2)  — arch made of wedge segments
  hollow(brush, t)            — hollow out a box (make a room)
  subtract(a, b)              — CSG subtract (placeholder: returns a only)
  mirror(brush, plane)       — mirror a brush across a plane
  array(brush, n, offset)    — repeat a brush N times along a vector
  translate(brush, dx,dy,dz) — move a brush
  rotate(brush, axis, angle) — rotate a brush (placeholder: axis-aligned only)
  scale(brush, factor)       — scale a brush
  angled_wall(center, dim, ang) — rotated box (general box with angle)
  prism(profile, height, axis) — extrude 2D polygon
  bevel(min, max, edge, amt)  — box with chamfered edge
  clip(brush, point, normal)   — slice brush along plane
"""
from __future__ import annotations
import math
from typing import TYPE_CHECKING
from mapdsl.frontend.ast_nodes import Coord, Plane, Side, Brush

if TYPE_CHECKING:  # numpy is imported locally where it is actually used
    import numpy as np


def make_side(p1x, p1y, p1z, p2x, p2y, p2z, p3x, p3y, p3z,
              material="concrete/concretefloor023a") -> Side:
    """Convenience: create a Side from 9 bare coordinates."""
    return Side(
        plane=Plane(
            Coord(p1x, p1y, p1z),
            Coord(p2x, p2y, p2z),
            Coord(p3x, p3y, p3z),
        ),
        material=material,
    )


def make_box_sides(x1, y1, z1, x2, y2, z2, material="concrete/concretefloor023a") -> list[Side]:
    """Generate 6 sides for an axis-aligned box (min=x1,y1,z1 max=x2,y2,z2).

    Uses the winding pattern from the Hammer reference VMF:
    all normals point INWARD (toward the box center).
    """
    return [
        # TOP (+Z face, z=z2)
        make_side(x1, y2, z2,  x2, y2, z2,  x2, y1, z2,  material),
        # BOTTOM (-Z face, z=z1)
        make_side(x1, y1, z1,  x2, y1, z1,  x2, y2, z1,  material),
        # WEST (-X face, x=x1)
        make_side(x1, y2, z2,  x1, y1, z2,  x1, y1, z1,  material),
        # EAST (+X face, x=x2)
        make_side(x2, y2, z1,  x2, y1, z1,  x2, y1, z2,  material),
        # NORTH (+Y face, y=y2)
        make_side(x2, y2, z2,  x1, y2, z2,  x1, y2, z1,  material),
        # SOUTH (-Y face, y=y1)
        make_side(x2, y1, z1,  x1, y1, z1,  x1, y1, z2,  material),
    ]


# ─── Box ──────────────────────────────────────────────────────────────────────

def box(min_coord: Coord, max_coord: Coord, material="concrete/concretefloor023a",
        angle: tuple = None, scale: tuple = None, shear: tuple = None) -> list[Side]:
    """Create a 6-sided box, optionally rotated, scaled, and/or sheared.

    Usage:
        box((-256 -256 0), (256 256 192))                               # axis-aligned
        box((-256 -256 0), (256 256 192), "dev/wall", angle=(0 0 45)) # 45° around Z
        box((-256 -256 0), (256 256 192), scale=(2 1 1))               # 2x X, 1x Y, 1x Z
        box((-256 -256 0), (256 256 192), shear=(0.5 0 0))             # shear X by Y
        box((-256 -256 0), (256 256 192), shear=(0.5 0 0.3 0 0 0))    # full 6-param shear
    """
    no_angle = angle is None or angle == (0, 0, 0) or angle == (0.0, 0.0, 0.0)
    if no_angle and scale is None and shear is None:
        # Axis-aligned — use fast path
        return make_box_sides(
            min_coord.x, min_coord.y, min_coord.z,
            max_coord.x, max_coord.y, max_coord.z,
            material,
        )

    # Build axis-aligned sides first, then apply transforms in order:
    # scale → shear → rotation
    sides = make_box_sides(
        min_coord.x, min_coord.y, min_coord.z,
        max_coord.x, max_coord.y, max_coord.z,
        material,
    )

    # Apply scale first (in local frame, before shear and rotation)
    if scale is not None:
        # Box's geometric center (from side vertices) IS the box center
        # (the 8 corner vertices are symmetric around the center), so the
        # default center=None is correct.
        sides = _apply_scale_to_sides(sides, scale)

    # The box center, from min/max.  NOT optional: `_apply_rotation_to_sides`
    # defaults to the mean of the side-plane points, and that mean is biased by
    # triangulation (some faces carry more triangles than others), so rotating
    # about it shifts the whole brush.  For `box((-8 -64 0) (8 64 128),
    # angle=(30 0 0))` the bias was (0, -0.95, +3.55) HU -- the emitted brush
    # was 3.5 HU higher than the MapDSL asked for, which is both a geometry bug
    # and the reason the reverse converter could not re-derive a `box()` that
    # reproduced its own output.
    box_center = (
        (min_coord.x + max_coord.x) / 2,
        (min_coord.y + max_coord.y) / 2,
        (min_coord.z + max_coord.z) / 2,
    )

    # Apply shear (after scale, before rotation)
    if shear is not None:
        sides = _apply_shear_to_sides(sides, shear, center=box_center)

    # Then apply rotation about the SAME center as shear, so the combined
    # transform is truly R @ S around one point.
    if not no_angle:
        sides = _apply_rotation_to_sides(sides, angle, center=box_center)

    return sides


# ─── Frustum (tapered box) ────────────────────────────────────────────────────

# The six sides of a box, as corner keys, in the winding `make_box_sides` uses
# (all normals point inward).  A frustum reuses the winding verbatim: only the
# positions of the tapered cap's four corners move, so every face keeps the
# orientation the box convention gives it.
_BOX_FACE_KEYS = (
    (("x1", "y2", "z2"), ("x2", "y2", "z2"), ("x2", "y1", "z2")),   # TOP
    (("x1", "y1", "z1"), ("x2", "y1", "z1"), ("x2", "y2", "z1")),   # BOTTOM
    (("x1", "y2", "z2"), ("x1", "y1", "z2"), ("x1", "y1", "z1")),   # WEST
    (("x2", "y2", "z1"), ("x2", "y1", "z1"), ("x2", "y1", "z2")),   # EAST
    (("x2", "y2", "z2"), ("x1", "y2", "z2"), ("x1", "y2", "z1")),   # NORTH
    (("x2", "y1", "z1"), ("x1", "y1", "z1"), ("x1", "y1", "z2")),   # SOUTH
)


def frustum(min_coord: Coord, max_coord: Coord, top_scale=0.5, axis="z",
            material="concrete/concretefloor023a") -> list[Side]:
    """A box whose `max`-end cap is scaled about the solid's centre.

    Usage:
        frustum((-24 -24 0), (24 24 128), 0.5)          # 48x48 base, 24x24 top
        frustum((0 0 0), (24 24 128), 0.667, "z", "dev/wall")

    Unlike `prism()` the two caps are not congruent, and unlike `wedge()` all
    four side faces slope (a wedge has one slope and one full-height wall): the
    four sides become trapezoids.  `top_scale` scales BOTH in-plane axes of the
    max-end cap, so 0 < top_scale <= 1 (a shape wanting a wider top is the same
    solid with the caps swapped, which the reverse converter emits the other
    way round).  `axis` names the axis the taper runs along.

    Real map case: byre 222, a 24x24 -> 16x16 playerclip volume.
    """
    lo = [float(min_coord.x), float(min_coord.y), float(min_coord.z)]
    hi = [float(max_coord.x), float(max_coord.y), float(max_coord.z)]
    s = float(top_scale)
    ai = {"x": 0, "y": 1, "z": 2}.get(str(axis).lower())
    if ai is None:
        raise ValueError(f"frustum(): axis must be 'x', 'y' or 'z', got {axis!r}")
    if not (0.0 < s <= 1.0):
        raise ValueError(
            f"frustum(): top_scale must be in (0, 1], got {top_scale!r}"
            " — for a wider top, swap min and max")
    centre = [(lo[i] + hi[i]) / 2.0 for i in range(3)]
    side_axes = [i for i in range(3) if i != ai]

    def corner(key):
        pt = [lo[i] if key[i] == f"{'xyz'[i]}1" else hi[i] for i in range(3)]
        if pt[ai] == hi[ai]:                       # the tapered cap
            for i in side_axes:
                pt[i] = centre[i] + (pt[i] - centre[i]) * s
        return pt

    return [
        make_side(*corner(k[0]), *corner(k[1]), *corner(k[2]), material)
        for k in _BOX_FACE_KEYS
    ]


# ─── Skybox helper ────────────────────────────────────────────────────────────

SKYBOX_MATERIAL = "tools/toolsskybox"
SKYBOX_DEFAULT_MARGIN = 512   # HU gap between map geometry and skybox walls


def make_skybox_sides(mins: tuple, maxs: tuple, margin: float = SKYBOX_DEFAULT_MARGIN,
                       thickness: float = 16.0) -> list[list[Side]]:
    """Generate 6 skybox wall brushes around the given AABB.

    Args:
        mins: (min_x, min_y, min_z) of the map geometry.
        maxs: (max_x, max_y, max_z) of the map geometry.
        margin: gap between map geometry and skybox walls (in HU).
        thickness: how thick the skybox walls are (in HU).

    Returns:
        List of 6 side-lists (one per wall brush): floor, ceiling, north,
        south, east, west. Each is a list[Side] ready for a Brush.
    """
    inner_min = (mins[0] - margin, mins[1] - margin, mins[2] - margin)
    inner_max = (maxs[0] + margin, maxs[1] + margin, maxs[2] + margin)
    outer_min = (inner_min[0] - thickness, inner_min[1] - thickness, inner_min[2] - thickness)
    outer_max = (inner_max[0] + thickness, inner_max[1] + thickness, inner_max[2] + thickness)

    # 6 wall brushes (hollow box — inner face is the skybox surface)
    walls = []

    # Floor (bottom)
    walls.append(make_box_sides(
        outer_min[0], outer_min[1], outer_min[2],
        outer_max[0], outer_max[1], inner_min[2],
        SKYBOX_MATERIAL,
    ))
    # Ceiling (top)
    walls.append(make_box_sides(
        outer_min[0], outer_min[1], inner_max[2],
        outer_max[0], outer_max[1], outer_max[2],
        SKYBOX_MATERIAL,
    ))
    # North wall (+Y)
    walls.append(make_box_sides(
        outer_min[0], inner_max[1], outer_min[2],
        outer_max[0], outer_max[1], outer_max[2],
        SKYBOX_MATERIAL,
    ))
    # South wall (-Y)
    walls.append(make_box_sides(
        outer_min[0], outer_min[1], outer_min[2],
        outer_max[0], inner_min[1], outer_max[2],
        SKYBOX_MATERIAL,
    ))
    # East wall (+X)
    walls.append(make_box_sides(
        inner_max[0], outer_min[1], outer_min[2],
        outer_max[0], outer_max[1], outer_max[2],
        SKYBOX_MATERIAL,
    ))
    # West wall (-X)
    walls.append(make_box_sides(
        outer_min[0], outer_min[1], outer_min[2],
        inner_min[0], outer_max[1], outer_max[2],
        SKYBOX_MATERIAL,
    ))

    return walls


# ─── Cube ─────────────────────────────────────────────────────────────────────

def cube(center: Coord, size: float, material="concrete/concretefloor023a") -> list[Side]:
    """Create a cube centered at `center` with edge length `size`.

    Usage: cube((0 0 32), 64)
    """
    half = size / 2
    return make_box_sides(
        center.x - half, center.y - half, center.z - half,
        center.x + half, center.y + half, center.z + half,
        material,
    )


def _apply_rotation_to_sides(sides: list, angle: tuple, center=None) -> list[Side]:
    """Apply Euler rotation (rx,ry,rz) to a list of Side objects around a center.

    Rotates each side's 3 points directly (preserves face structure).
    Does NOT use ConvexHull — this preserves non-convex faces like wedge slopes.
    If center is None, uses the geometric center of the sides.
    """
    if angle is None or angle == (0, 0, 0) or angle == (0.0, 0.0, 0.0):
        return sides

    import math
    import numpy as _np

    # Collect all vertices to compute center
    pts = []
    for s in sides:
        pts.append((s.plane.p1.x, s.plane.p1.y, s.plane.p1.z))
        pts.append((s.plane.p2.x, s.plane.p2.y, s.plane.p2.z))
        pts.append((s.plane.p3.x, s.plane.p3.y, s.plane.p3.z))
    if not pts:
        return sides

    if center is None:
        n = len(pts)
        center = (
            sum(p[0] for p in pts) / n,
            sum(p[1] for p in pts) / n,
            sum(p[2] for p in pts) / n,
        )
    cx, cy, cz = center

    # Parse angle
    if hasattr(angle, 'x'):
        rx_deg, ry_deg, rz_deg = angle.x, angle.y, angle.z
    else:
        rx_deg, ry_deg, rz_deg = angle[0], angle[1], angle[2]

    rx = math.radians(rx_deg)
    ry = math.radians(ry_deg)
    rz = math.radians(rz_deg)
    cx_r, sx_r = math.cos(rx), math.sin(rx)
    cy_r, sy_r = math.cos(ry), math.sin(ry)
    cz_r, sz_r = math.cos(rz), math.sin(rz)

    # R = Rz @ Ry @ Rx
    R = _np.array([
        [cz_r * cy_r, cz_r * sy_r * sx_r - sz_r * cx_r, cz_r * sy_r * cx_r + sz_r * sx_r],
        [sz_r * cy_r, sz_r * sy_r * sx_r + cz_r * cx_r, sz_r * sy_r * cx_r - cz_r * sx_r],
        [-sy_r,       cy_r * sx_r,                      cy_r * cx_r],
    ])

    # Rotate each side's 3 points directly (preserve face structure)
    def rot_point(px, py, pz):
        v = _np.array([px - cx, py - cy, pz - cz])
        rv = R @ v
        return Coord(cx + rv[0], cy + rv[1], cz + rv[2])

    new_sides = []
    for s in sides:
        p = s.plane
        new_sides.append(Side(
            plane=Plane(
                rot_point(p.p1.x, p.p1.y, p.p1.z),
                rot_point(p.p2.x, p.p2.y, p.p2.z),
                rot_point(p.p3.x, p.p3.y, p.p3.z),
            ),
            material=s.material,
            uaxis=s.uaxis, vaxis=s.vaxis,
            rotation=s.rotation, lightmapscale=s.lightmapscale,
            smoothing_groups=s.smoothing_groups,
        ))
    return new_sides


def _apply_translation_to_sides(sides: list, offset) -> list[Side]:
    """Translate a list of Side objects by an (dx, dy, dz) offset.

    Phase 5.2b: lets text-authored prisms sit at a real world position. The
    plain prism() grammar anchors the profile at the cross-section plane and
    extrudes 0..height along the axis, so a prism recognised from a solid
    whose cap planes sit at, e.g., x=-1440, can only round-trip when it can
    state that anchor. Plane points shift by the offset; uaxis/vaxis axes
    and rotation/lightmap-scale attributes are carried over unchanged (they
    are basis/attribute data, not positions).
    """
    if offset is None:
        return sides
    if hasattr(offset, 'x'):
        dx, dy, dz = float(offset.x), float(offset.y), float(offset.z)
    else:
        dx, dy, dz = (float(v) for v in offset)
    if dx == 0.0 and dy == 0.0 and dz == 0.0:
        return sides
    new_sides = []
    for s in sides:
        p = s.plane
        new_sides.append(Side(
            plane=Plane(
                Coord(p.p1.x + dx, p.p1.y + dy, p.p1.z + dz),
                Coord(p.p2.x + dx, p.p2.y + dy, p.p2.z + dz),
                Coord(p.p3.x + dx, p.p3.y + dy, p.p3.z + dz),
            ),
            material=s.material,
            uaxis=s.uaxis, vaxis=s.vaxis,
            rotation=s.rotation, lightmapscale=s.lightmapscale,
            smoothing_groups=s.smoothing_groups,
        ))
    return new_sides


def _apply_scale_to_sides(sides: list, scale: tuple, center=None) -> list[Side]:
    """Apply per-axis scale (sx, sy, sz) to a list of Side objects around a center.

    If center is None, uses the geometric center of the sides.
    """
    if scale is None:
        return sides

    # Parse scale
    if hasattr(scale, 'x'):
        sx, sy, sz = float(scale.x), float(scale.y), float(scale.z)
    elif isinstance(scale, (tuple, list)):
        sx, sy, sz = float(scale[0]), float(scale[1]), float(scale[2])
    elif isinstance(scale, (int, float)):
        sx = sy = sz = float(scale)
    else:
        return sides

    if sx == 1.0 and sy == 1.0 and sz == 1.0:
        return sides

    # Collect all vertices to compute center
    pts = []
    for s in sides:
        pts.append((s.plane.p1.x, s.plane.p1.y, s.plane.p1.z))
        pts.append((s.plane.p2.x, s.plane.p2.y, s.plane.p2.z))
        pts.append((s.plane.p3.x, s.plane.p3.y, s.plane.p3.z))
    if not pts:
        return sides

    if center is None:
        n = len(pts)
        center = (
            sum(p[0] for p in pts) / n,
            sum(p[1] for p in pts) / n,
            sum(p[2] for p in pts) / n,
        )
    cx, cy, cz = center

    mat = sides[0].material if sides and hasattr(sides[0], 'material') else "concrete/concretefloor023a"

    # Scale each vertex relative to center
    scaled_pts = []
    for x, y, z in pts:
        scaled_pts.append((
            cx + (x - cx) * sx,
            cy + (y - cy) * sy,
            cz + (z - cz) * sz,
        ))

    # Rebuild sides from scaled points
    # Group vertices into triangles (same order as input sides)
    new_sides = []
    for i, s in enumerate(sides):
        p1 = scaled_pts[i * 3]
        p2 = scaled_pts[i * 3 + 1]
        p3 = scaled_pts[i * 3 + 2]
        new_sides.append(Side(
            plane=Plane(
                Coord(p1[0], p1[1], p1[2]),
                Coord(p2[0], p2[1], p2[2]),
                Coord(p3[0], p3[1], p3[2]),
            ),
            material=mat,
        ))
    return new_sides


def _apply_shear_to_sides(sides: list, shear: tuple, center=None) -> list[Side]:
    """Apply shear to a list of Side objects around a center.

    Shear is specified as a 6-tuple (sxy, sxz, syx, syz, szx, szy) where:
      sxy = shift X by Y (x' = x + sxy*y)
      sxz = shift X by Z (x' = x + sxz*z)
      syx = shift Y by X (y' = y + syx*x)
      syz = shift Y by Z (y' = y + syz*z)
      szx = shift Z by X (z' = z + szx*x)
      szy = shift Z by Y (z' = z + szy*y)

    The shear is applied relative to a center point: each vertex is
    translated so the center is at origin, sheared, then translated back.

    If center is None, uses the geometric center of the sides.

    Also accepts a 3-tuple (sxy, syx, szx) for the common case of
    in-plane shears only (no Z-dependent shifts).
    """
    if shear is None:
        return sides

    # Parse shear
    if hasattr(shear, 'x'):
        # Coord object — but Coord only has x,y,z. Use them as (sxy, syx, szx)
        # for the 3-parameter shorthand.
        sxy, syx, szx = float(shear.x), float(shear.y), float(shear.z)
        sxz = syz = szy = 0.0
    elif isinstance(shear, (tuple, list)):
        if len(shear) == 6:
            sxy, sxz, syx, syz, szx, szy = (float(s) for s in shear)
        elif len(shear) == 3:
            # Shorthand: (sxy, syx, szx) — in-plane shears only
            sxy, syx, szx = (float(s) for s in shear)
            sxz = syz = szy = 0.0
        elif len(shear) == 1:
            # Single value: uniform shear in XY plane (sxy=syx=val)
            sxy = syx = float(shear[0])
            sxz = syz = szx = szy = 0.0
        else:
            return sides
    else:
        return sides

    if sxy == 0.0 and sxz == 0.0 and syx == 0.0 and syz == 0.0 and szx == 0.0 and szy == 0.0:
        return sides

    # Collect all vertices to compute center
    pts = []
    for s in sides:
        pts.append((s.plane.p1.x, s.plane.p1.y, s.plane.p1.z))
        pts.append((s.plane.p2.x, s.plane.p2.y, s.plane.p2.z))
        pts.append((s.plane.p3.x, s.plane.p3.y, s.plane.p3.z))
    if not pts:
        return sides

    if center is None:
        n = len(pts)
        center = (
            sum(p[0] for p in pts) / n,
            sum(p[1] for p in pts) / n,
            sum(p[2] for p in pts) / n,
        )
    cx, cy, cz = center

    mat = sides[0].material if sides and hasattr(sides[0], 'material') else "concrete/concretefloor023a"

    # Shear each vertex relative to center
    sheared_pts = []
    for x, y, z in pts:
        # Translate to origin
        dx = x - cx
        dy = y - cy
        dz = z - cz
        # Apply shear
        new_dx = dx + sxy * dy + sxz * dz
        new_dy = dy + syx * dx + syz * dz
        new_dz = dz + szx * dx + szy * dy
        # Translate back
        sheared_pts.append((cx + new_dx, cy + new_dy, cz + new_dz))

    # Rebuild sides from sheared points
    new_sides = []
    for i, s in enumerate(sides):
        p1 = sheared_pts[i * 3]
        p2 = sheared_pts[i * 3 + 1]
        p3 = sheared_pts[i * 3 + 2]
        new_sides.append(Side(
            plane=Plane(
                Coord(p1[0], p1[1], p1[2]),
                Coord(p2[0], p2[1], p2[2]),
                Coord(p3[0], p3[1], p3[2]),
            ),
            material=mat,
        ))
    return new_sides


# ─── Wedge / Ramp ────────────────────────────────────────────────────────────

def wedge(min_coord: Coord, max_coord: Coord, direction: str = "n",
          material="concrete/concretefloor023a",
          angle: tuple = None, shear: tuple = None) -> list[Side]:
    """Create a 5-sided wedge (ramp).

    direction: which way the ramp slopes UP toward.
    'n' (north/+Y), 's' (south/-Y), 'e' (east/+X), 'w' (west/-X)

    The wedge has a sloped face going from z=min at the bottom edge
    to z=max at the top edge.
    """
    x1, y1, z1 = min_coord.x, min_coord.y, min_coord.z
    x2, y2, z2 = max_coord.x, max_coord.y, max_coord.z

    if direction == "n":  # slopes up toward +Y
        sides = [
            # Bottom (z=z1)
            make_side(x1, y1, z1,  x2, y1, z1,  x2, y2, z1,  material),
            # Tall wall (y=y2, the back where the ramp starts)
            # BUG-ME-008: previously make_side(x1,y2,z1,  x1,y2,z2,  x2,y2,z2)
            # had geometric normal = +Y (OUTWARD), violating the MapDSL
            # convention (INWARD normals). Swapped p2 and p3 to flip winding.
            make_side(x1, y2, z1,  x2, y2, z2,  x1, y2, z2,  material),
            # Short wall (y=y1, the front where ramp ends) — BUG-ME-008 swap.
            make_side(x2, y1, z1,  x1, y1, z2,  x2, y1, z2,  material),
            # Left side (x=x1) — triangle from z2 at back to z1 at front
            make_side(x1, y1, z1,  x1, y2, z1,  x1, y2, z2,  material),
            # Right side (x=x2) — triangle from z2 at back to z1 at front
            make_side(x2, y2, z2,  x2, y2, z1,  x2, y1, z1,  material),
            # Sloped face (from front-top to back-bottom) — BUG-ME-008 swap.
            make_side(x1, y1, z2,  x2, y2, z1,  x2, y1, z2,  material),
        ]
    elif direction == "s":  # slopes up toward -Y
        sides = [
            # Bottom (z=z1)
            make_side(x1, y2, z1,  x2, y2, z1,  x2, y1, z1,  material),
            # Tall wall (y=y1, the front where the ramp starts)
            make_side(x1, y1, z1,  x1, y1, z2,  x2, y1, z2,  material),
            # Short wall (y=y2, the back where ramp ends)
            make_side(x2, y2, z2,  x2, y2, z1,  x1, y2, z1,  material),
            # Left side (x=x1) — triangle
            make_side(x1, y1, z1,  x1, y1, z2,  x1, y2, z1,  material),
            # Right side (x=x2) — triangle
            make_side(x2, y2, z1,  x2, y1, z2,  x2, y1, z1,  material),
            # Sloped face
            make_side(x1, y2, z1,  x1, y1, z2,  x2, y1, z2,  material),
        ]
    elif direction == "e":  # slopes up toward +X
        sides = [
            # Bottom (z=z1)
            make_side(x1, y1, z1,  x2, y1, z1,  x2, y2, z1,  material),
            # Tall wall (x=x1, the back where the ramp starts)
            make_side(x1, y1, z1,  x1, y2, z1,  x1, y2, z2,  material),
            # Short wall (x=x2, the front where ramp ends)
            make_side(x2, y2, z2,  x2, y2, z1,  x2, y1, z1,  material),
            # Left side (y=y1) — triangle from z2 to z1
            make_side(x1, y1, z1,  x1, y1, z2,  x2, y1, z1,  material),
            # Right side (y=y2) — triangle from z2 to z1
            make_side(x1, y2, z2,  x1, y2, z1,  x2, y2, z1,  material),
            # Sloped face
            make_side(x1, y1, z2,  x1, y2, z2,  x2, y2, z1,  material),
        ]
    elif direction == "w":  # slopes up toward -X
        sides = [
            # Bottom (z=z1)
            make_side(x1, y1, z1,  x2, y1, z1,  x2, y2, z1,  material),
            # Tall wall (x=x1, where the ramp starts)
            make_side(x1, y1, z1,  x1, y2, z1,  x1, y2, z2,  material),
            # Short wall (x=x2, where ramp ends)
            make_side(x2, y2, z2,  x2, y2, z1,  x2, y1, z1,  material),
            # Front side (y=y1) — triangle
            make_side(x1, y1, z1,  x1, y1, z2,  x2, y1, z1,  material),
            # Back side (y=y2) — triangle
            make_side(x1, y2, z2,  x1, y2, z1,  x2, y2, z1,  material),
            # Sloped face
            make_side(x1, y1, z2,  x1, y2, z2,  x2, y2, z1,  material),
        ]
    else:
        raise ValueError(f"unknown wedge direction: {direction}")

    # Apply shear (before rotation)
    if shear is not None:
        wedge_center = (
            (min_coord.x + max_coord.x) / 2,
            (min_coord.y + max_coord.y) / 2,
            (min_coord.z + max_coord.z) / 2,
        )
        sides = _apply_shear_to_sides(sides, shear, center=wedge_center)

    return _apply_rotation_to_sides(sides, angle)


# ─── Cylinder ────────────────────────────────────────────────────────────────

def cylinder(center: Coord, radius: float, height: float, segments: int = 8,
             axis: str = "z", material="concrete/concretefloor023a",
             angle: tuple = None, scale: tuple = None, shear: tuple = None) -> list[Side]:
    """Create an N-sided cylinder along the given axis, optionally rotated/scaled/sheared.

    axis: 'x', 'y', or 'z' (default 'z' = vertical cylinder).
    angle: optional (rx, ry, rz) in degrees. When provided, the cylinder
          is rotated around its CENTER (not world origin) by the given
          Euler angles. Rotation order is ZYX (Rz @ Ry @ Rx).
    scale: optional (sx, sy, sz) per-axis scale (for elliptical cylinders).
    shear: optional (sxy, sxz, syx, syz, szx, szy) shear transform.
    """
    # Build the cylinder along the given axis, centered at origin
    # (we'll translate after rotation if angle is provided)
    sides = []
    n = int(segments)
    cx, cy, cz = center.x, center.y, center.z

    # If no angle, use the fast path (build in-place at the center)
    if angle is None or angle == (0, 0, 0) or angle == (0.0, 0.0, 0.0):
        for i in range(n):
            a1 = (i / n) * 2 * math.pi
            a2 = ((i + 1) / n) * 2 * math.pi

            if axis == "z":
                x1 = cx + radius * math.cos(a1)
                y1 = cy + radius * math.sin(a1)
                x2 = cx + radius * math.cos(a2)
                y2 = cy + radius * math.sin(a2)
                sides.append(make_side(x1, y1, cz, x1, y1, cz + height, x2, y2, cz + height, material))
            elif axis == "x":
                y1 = cy + radius * math.cos(a1)
                z1 = cz + radius * math.sin(a1)
                y2 = cy + radius * math.cos(a2)
                z2 = cz + radius * math.sin(a2)
                sides.append(make_side(cx, y1, z1, cx + height, y1, z1, cx + height, y2, z2, material))
            elif axis == "y":
                x1 = cx + radius * math.cos(a1)
                z1 = cz + radius * math.sin(a1)
                x2 = cx + radius * math.cos(a2)
                z2 = cz + radius * math.sin(a2)
                sides.append(make_side(x1, cy, z1, x1, cy + height, z1, x2, cy + height, z2, material))
            else:
                raise ValueError(f"cylinder axis must be 'x', 'y', or 'z', got {axis!r}")

        if axis == "z":
            sides.append(make_side(cx + radius, cy, cz, cx, cy + radius, cz, cx - radius, cy, cz, material))
            sides.append(make_side(cx + radius, cy, cz + height, cx - radius, cy, cz + height, cx, cy + radius, cz + height, material))
        elif axis == "x":
            sides.append(make_side(cx, cy + radius, cz, cx, cy, cz + radius, cx, cy - radius, cz, material))
            sides.append(make_side(cx + height, cy + radius, cz, cx + height, cy - radius, cz, cx + height, cy, cz + radius, material))
        elif axis == "y":
            sides.append(make_side(cx + radius, cy, cz, cx - radius, cy, cz, cx, cy, cz + radius, material))
            sides.append(make_side(cx + radius, cy + height, cz, cx, cy + height, cz + radius, cx - radius, cy + height, cz, material))

        # Apply scale (in local frame, before rotation)
        if scale is not None:
            # Scale around the cylinder center (cx, cy, cz), NOT the geometric
            # center of the side vertices — the latter is biased by cap triangle
            # vertices which are not symmetric around the axis.
            sides = _apply_scale_to_sides(sides, scale, center=(cx, cy, cz))

        # Apply shear (after scale, before rotation)
        if shear is not None:
            sides = _apply_shear_to_sides(sides, shear, center=(cx, cy, cz))

        return sides

    # --- Rotated cylinder path ---
    # Build the cylinder centered at ORIGIN along the given axis,
    # then rotate all points and translate to the target center.
    import numpy as _np
    from scipy.spatial import ConvexHull

    # Build vertices: N side vertices at z=0 and z=height, plus cap centers
    # We build along the default axis first, then rotate.
    all_pts = []
    for i in range(n):
        a = (i / n) * 2 * math.pi
        if axis == "z":
            x, y, z = radius * math.cos(a), radius * math.sin(a), 0.0
        elif axis == "x":
            x, y, z = 0.0, radius * math.cos(a), radius * math.sin(a)
        elif axis == "y":
            x, y, z = radius * math.cos(a), 0.0, radius * math.sin(a)
        else:
            raise ValueError(f"cylinder axis must be 'x', 'y', or 'z', got {axis!r}")
        all_pts.append([x, y, z])
        # Top vertex
        if axis == "z":
            all_pts.append([x, y, height])
        elif axis == "x":
            all_pts.append([height, y, z])
        elif axis == "y":
            all_pts.append([x, height, z])

    # Add cap center points (to ensure caps are present in the hull)
    if axis == "z":
        all_pts.append([0, 0, 0])
        all_pts.append([0, 0, height])
    elif axis == "x":
        all_pts.append([0, 0, 0])
        all_pts.append([height, 0, 0])
    elif axis == "y":
        all_pts.append([0, 0, 0])
        all_pts.append([0, height, 0])

    # Apply scale to local-frame vertices (before rotation, around origin).
    # Scale is applied per-axis in the local cylinder frame:
    #   axis=z → scale (sx, sy, sz) applies to (x, y, z) of the local frame
    #   axis=x → scale applies to (y, z, x) (i.e. the two cross-section axes first)
    #   axis=y → scale applies to (x, z, y)
    # To keep semantics consistent with the axis-aligned path, the scale
    # tuple is interpreted in WORLD order (sx, sy, sz), and we apply it
    # to the local frame's (x, y, z) — which is the same as world for axis=z,
    # but for axis=x the cylinder is built along x so the local y/z become
    # world y/z and scale is naturally applied per world axis.
    if scale is not None:
        if hasattr(scale, 'x'):
            sx, sy, sz = float(scale.x), float(scale.y), float(scale.z)
        elif isinstance(scale, (tuple, list)):
            sx, sy, sz = float(scale[0]), float(scale[1]), float(scale[2])
        else:
            sx = sy = sz = float(scale)
        scaled_pts = []
        for pt in all_pts:
            scaled_pts.append([pt[0] * sx, pt[1] * sy, pt[2] * sz])
        all_pts = scaled_pts

    # Apply shear to local-frame vertices (before rotation, around origin).
    # Same center reasoning as scale — the cylinder is built centered at
    # origin, so shear around (0, 0, height/2) which is the local center.
    if shear is not None:
        # Parse shear parameters
        if hasattr(shear, 'x'):
            sxy, syx, szx = float(shear.x), float(shear.y), float(shear.z)
            sxz = syz = szy = 0.0
        elif isinstance(shear, (tuple, list)):
            if len(shear) == 6:
                sxy, sxz, syx, syz, szx, szy = (float(s) for s in shear)
            elif len(shear) == 3:
                sxy, syx, szx = (float(s) for s in shear)
                sxz = syz = szy = 0.0
            else:
                sxy = sxz = syx = syz = szx = szy = 0.0
        else:
            sxy = sxz = syx = syz = szx = szy = 0.0
        # Local center is (0, 0, height/2) for axis=z, etc.
        local_cz = height / 2 if axis == "z" else 0
        local_cx = height / 2 if axis == "x" else 0
        local_cy = height / 2 if axis == "y" else 0
        sheared_pts = []
        for pt in all_pts:
            dx = pt[0] - local_cx
            dy = pt[1] - local_cy
            dz = pt[2] - local_cz
            sheared_pts.append([
                local_cx + dx + sxy * dy + sxz * dz,
                local_cy + dy + syx * dx + syz * dz,
                local_cz + dz + szx * dx + szy * dy,
            ])
        all_pts = sheared_pts

    # Parse angle
    if hasattr(angle, 'x'):
        rx_deg, ry_deg, rz_deg = angle.x, angle.y, angle.z
    else:
        rx_deg, ry_deg, rz_deg = angle[0], angle[1], angle[2]

    rx = math.radians(rx_deg)
    ry = math.radians(ry_deg)
    rz = math.radians(rz_deg)
    cx_r, sx_r = math.cos(rx), math.sin(rx)
    cy_r, sy_r = math.cos(ry), math.sin(ry)
    cz_r, sz_r = math.cos(rz), math.sin(rz)

    # R = Rz @ Ry @ Rx
    R = _np.array([
        [cz_r * cy_r, cz_r * sy_r * sx_r - sz_r * cx_r, cz_r * sy_r * cx_r + sz_r * sx_r],
        [sz_r * cy_r, sz_r * sy_r * sx_r + cz_r * cx_r, sz_r * sy_r * cx_r - cz_r * sx_r],
        [-sy_r,       cy_r * sx_r,                      cy_r * cx_r],
    ])

    # Rotate all points and translate to center
    rotated_pts = []
    for pt in all_pts:
        v = _np.array(pt)
        rv = R @ v
        rotated_pts.append((cx + rv[0], cy + rv[1], cz + rv[2]))

    # Build convex hull → triangulated faces
    pts = _np.array(rotated_pts, dtype=float)
    hull = ConvexHull(pts)
    sides = []
    for simplex in hull.simplices:
        v0 = pts[simplex[0]]
        v1 = pts[simplex[1]]
        v2 = pts[simplex[2]]
        sides.append(make_side(
            v0[0], v0[1], v0[2],
            v2[0], v2[1], v2[2],
            v1[0], v1[1], v1[2],
            material,
        ))
    # NOTE: do NOT call _apply_rotation_to_sides here — the vertices have
    # already been rotated by R above. Calling it again would double-rotate
    # the side planes and misalign them from the actual geometry.
    return sides


# ─── Stairs ──────────────────────────────────────────────────────────────────

def stairs(width: float, height: float, count: int, direction: str = "n",
            material="concrete/concretefloor023a",
            step_depth: float = None,
            angle: tuple = None) -> list[Brush]:
    """Generate a staircase as a list of Brush objects (one per step).

    Each step is a wedge that rises by height/count.
    direction: 'n' (+Y), 's' (-Y), 'e' (+X), 'w' (-X)

    Args:
        width: the width of the staircase (perpendicular to step direction).
        height: total rise of the staircase.
        count: number of steps.
        direction: 'n', 's', 'e', or 'w'.
        material: material for all sides.
        step_depth: depth of each step (along the step direction).
            If None (default), step_depth = width / count (backwards compatible).
            If provided, allows arbitrary width/depth ratios (e.g., a wide
            staircase with shallow steps, or a narrow staircase with deep steps).

    Returns a list of Brush objects (each with sides).

    Usage:
        stairs(128, 128, 8, "n")                           # step_depth = 16
        stairs(128, 128, 8, "n", step_depth=8)              # shallow steps
        stairs(128, 128, 8, "n", step_depth=32)             # deep steps
        stairs(40, 40, 5, "n", step_depth=16)               # width ≠ step_depth * count
    """
    if step_depth is None:
        step_depth = width / count
    step_height = height / count
    brushes = []

    # Determine which side index is the "riser" (front of step) based on direction.
    # make_box_sides order: 0=TOP(+Z), 1=BOTTOM(-Z), 2=WEST(-X), 3=EAST(+X),
    #                        4=NORTH(+Y), 5=SOUTH(-Y)
    riser_idx = {"n": 4, "s": 5, "e": 3, "w": 2}.get(direction, 4)
    side_indices = [i for i in range(6) if i not in (0, 1, riser_idx)]

    for i in range(int(count)):
        if direction == "n":
            x1 = -width / 2
            x2 = width / 2
            y1 = i * step_depth
            y2 = (i + 1) * step_depth
            z1 = i * step_height
            z2 = (i + 1) * step_height
        elif direction == "s":
            x1 = -width / 2
            x2 = width / 2
            y1 = -((i + 1) * step_depth)
            y2 = -(i * step_depth)
            z1 = i * step_height
            z2 = (i + 1) * step_height
        elif direction == "e":
            x1 = i * step_depth
            x2 = (i + 1) * step_depth
            y1 = -width / 2
            y2 = width / 2
            z1 = i * step_height
            z2 = (i + 1) * step_height
        elif direction == "w":
            x1 = -((i + 1) * step_depth)
            x2 = -(i * step_depth)
            y1 = -width / 2
            y2 = width / 2
            z1 = i * step_height
            z2 = (i + 1) * step_height

        step_sides = make_box_sides(x1, y1, z1, x2, y2, z2, material)

        # Tag sides for helper-alias resolution (§14.5).
        step_sides[0]._helper_alias = "treads"       # TOP
        step_sides[riser_idx]._helper_alias = "risers"  # front face
        for si in side_indices:
            step_sides[si]._helper_alias = "sides"   # left/right caps

        brushes.append(Brush(name=f"step_{i}", sides=step_sides))

    if angle is not None:
        brushes = [Brush(name=b.name, sides=_apply_rotation_to_sides(b.sides, angle)) for b in brushes]
    return brushes


# ─── Hollow ──────────────────────────────────────────────────────────────────

def hollow(min_coord: Coord, max_coord: Coord, wall_thickness: float,
           material="concrete/concretefloor023a",
           angle: tuple = None) -> list[Brush]:
    """Create a hollow box (room) from a solid box.

    Returns 6 brushes: 4 walls + floor + ceiling.
    """
    t = wall_thickness
    x1, y1, z1 = min_coord.x, min_coord.y, min_coord.z
    x2, y2, z2 = max_coord.x, max_coord.y, max_coord.z

    brushes = []

    # Floor
    brushes.append(Brush(name="floor", sides=make_box_sides(x1, y1, z1, x2, y2, z1 + t, material)))
    # Ceiling
    brushes.append(Brush(name="ceiling", sides=make_box_sides(x1, y1, z2 - t, x2, y2, z2, material)))
    # North wall (y=y2)
    brushes.append(Brush(name="wall_n", sides=make_box_sides(x1, y2 - t, z1, x2, y2, z2, material)))
    # South wall (y=y1)
    brushes.append(Brush(name="wall_s", sides=make_box_sides(x1, y1, z1, x2, y1 + t, z2, material)))
    # East wall (x=x2)
    brushes.append(Brush(name="wall_e", sides=make_box_sides(x2 - t, y1, z1, x2, y2, z2, material)))
    # West wall (x=x1)
    brushes.append(Brush(name="wall_w", sides=make_box_sides(x1, y1, z1, x1 + t, y2, z2, material)))

    if angle is not None:
        brushes = [Brush(name=b.name, sides=_apply_rotation_to_sides(b.sides, angle)) for b in brushes]
    return brushes


# ─── Transform operations ────────────────────────────────────────────────────

def _apply_texture_lock(brush: Brush, new_sides: list) -> list:
    """Carry the texture axes through a geometry transform (spec §6.3).

    `lock = true` (the default) means the texture stays glued to the surface:
    moving, rotating, mirroring or scaling a brush must not make its texture
    slide. Hammer implements this by transforming `uaxis`/`vaxis` along with
    the geometry.

    Instead of duplicating the maths in every transform, recover the affine map
    `p' = A p + t` from the paired plane points (old side i -> new side i), then
    push the axes through it:

        u' = A^-T u        (so dot(p', u') == dot(p, u))
        offset' = offset - dot(t, u')

    with the scale field untouched.  The inverse transpose is what makes this
    correct for non-uniform scale and shear too, not just rotation.

    Faces without explicit axes keep their (default) world-aligned projection:
    the compiler derives those at emit time and has no per-face tuple to move.
    """
    if not brush.helper_params.get('lock', True):
        return new_sides

    try:
        import numpy as np
    except ImportError:            # pragma: no cover - numpy is a hard dep
        return new_sides

    V, W = [], []
    for old, new in zip(brush.sides, new_sides):
        if old.plane is None or new.plane is None:
            continue
        op = np.array([[old.plane.p1.x, old.plane.p1.y, old.plane.p1.z],
                       [old.plane.p2.x, old.plane.p2.y, old.plane.p2.z],
                       [old.plane.p3.x, old.plane.p3.y, old.plane.p3.z]])
        np_ = np.array([[new.plane.p1.x, new.plane.p1.y, new.plane.p1.z],
                        [new.plane.p2.x, new.plane.p2.y, new.plane.p2.z],
                        [new.plane.p3.x, new.plane.p3.y, new.plane.p3.z]])
        for i, j in ((1, 0), (2, 0), (2, 1)):
            V.append(op[j] - op[i])
            W.append(np_[j] - np_[i])
    if len(V) < 3:
        return new_sides

    V = np.array(V)
    W = np.array(W)
    # W = V A^T  ->  A^T = lstsq(V, W).  lstsq (not a hand-picked basis) so a
    # degenerate vertex set cannot produce a singular solve.
    AT, _res, rank, _sv = np.linalg.lstsq(V, W, rcond=None)
    if rank < 3:
        return new_sides
    A = AT.T
    if abs(float(np.linalg.det(A))) < 1e-12:
        return new_sides

    # Translation: p' - A p is the same for every point; average for stability.
    t = np.array([0.0, 0.0, 0.0])
    n_pts = 0
    for old, new in zip(brush.sides, new_sides):
        if old.plane is None or new.plane is None:
            continue
        for op, np_pt in ((old.plane.p1, new.plane.p1),
                          (old.plane.p2, new.plane.p2),
                          (old.plane.p3, new.plane.p3)):
            p = np.array([op.x, op.y, op.z])
            q = np.array([np_pt.x, np_pt.y, np_pt.z])
            t += q - A @ p
            n_pts += 1
    if n_pts:
        t /= n_pts

    A_inv_T = np.linalg.inv(A).T

    def _move(axis):
        if not axis:
            return axis
        d = np.array([float(axis[0]), float(axis[1]), float(axis[2])])
        if float(np.linalg.norm(d)) < 1e-9:
            return axis
        d2 = A_inv_T @ d
        off2 = float(axis[3]) - float(t @ d2)
        return (float(d2[0]), float(d2[1]), float(d2[2]), off2, float(axis[4]))

    for side in new_sides:
        if side.uaxis is not None and side.vaxis is not None:
            side.uaxis = _move(side.uaxis)
            side.vaxis = _move(side.vaxis)
    return new_sides


def translate_brush(brush: Brush, dx: float, dy: float, dz: float) -> Brush:
    """Move a brush by (dx, dy, dz). Returns a new Brush."""
    new_sides = []
    for side in brush.sides:
        p = side.plane
        new_side = Side(
            plane=Plane(
                Coord(p.p1.x + dx, p.p1.y + dy, p.p1.z + dz),
                Coord(p.p2.x + dx, p.p2.y + dy, p.p2.z + dz),
                Coord(p.p3.x + dx, p.p3.y + dy, p.p3.z + dz),
            ),
            material=side.material,
            uaxis=side.uaxis,
            vaxis=side.vaxis,
            rotation=side.rotation,
            lightmapscale=side.lightmapscale,
            smoothing_groups=side.smoothing_groups,
        )
        new_sides.append(new_side)
    new_sides = _apply_texture_lock(brush, new_sides)
    return Brush(name=brush.name, sides=new_sides, func=brush.func, grid=brush.grid)


def mirror_brush(brush: Brush, axis: str = "x", offset: float = 0) -> Brush:
    """Mirror a brush across a plane perpendicular to the given axis.

    axis: 'x', 'y', or 'z'
    offset: the position of the mirror plane along that axis
    """
    new_sides = []
    for side in brush.sides:
        p = side.plane
        if axis == "x":
            np1 = Coord(2 * offset - p.p1.x, p.p1.y, p.p1.z)
            np2 = Coord(2 * offset - p.p2.x, p.p2.y, p.p2.z)
            np3 = Coord(2 * offset - p.p3.x, p.p3.y, p.p3.z)
            # Swap p2 and p3 to flip the normal back
            np2, np3 = np3, np2
        elif axis == "y":
            np1 = Coord(p.p1.x, 2 * offset - p.p1.y, p.p1.z)
            np2 = Coord(p.p2.x, 2 * offset - p.p2.y, p.p2.z)
            np3 = Coord(p.p3.x, 2 * offset - p.p3.y, p.p3.z)
            np2, np3 = np3, np2
        elif axis == "z":
            np1 = Coord(p.p1.x, p.p1.y, 2 * offset - p.p1.z)
            np2 = Coord(p.p2.x, p.p2.y, 2 * offset - p.p2.z)
            np3 = Coord(p.p3.x, p.p3.y, 2 * offset - p.p3.z)
            np2, np3 = np3, np2
        else:
            raise ValueError(f"unknown axis: {axis}")

        new_sides.append(Side(
            plane=Plane(np1, np2, np3),
            material=side.material,
            uaxis=side.uaxis,
            vaxis=side.vaxis,
            rotation=side.rotation,
            lightmapscale=side.lightmapscale,
            smoothing_groups=side.smoothing_groups,
        ))
    new_sides = _apply_texture_lock(brush, new_sides)
    return Brush(name=brush.name, sides=new_sides, func=brush.func, grid=brush.grid)


def array_brush(brush: Brush, count: int, dx: float, dy: float, dz: float) -> list[Brush]:
    """Repeat a brush `count` times, offset by (dx, dy, dz) each time."""
    result = []
    for i in range(int(count)):
        offset_x = dx * i
        offset_y = dy * i
        offset_z = dz * i
        b = translate_brush(brush, offset_x, offset_y, offset_z)
        b.name = f"{brush.name}_{i}" if brush.name else None
        result.append(b)
    return result


# ─── Phase 5 §5: Additional brush helpers ────────────────────────────────────

def rotate_brush(brush: Brush, axis: str = "z", angle_deg: float = 0) -> Brush:
    """Rotate a brush around its CENTER by `angle_deg` degrees.

    axis: 'x', 'y', or 'z' (rotation around that world axis).
    The brush is rotated around its geometric center, not the world origin.
    """
    import math
    angle = math.radians(angle_deg)
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)

    # Compute brush centroid (center of all plane points)
    n_pts = 0
    cx, cy, cz = 0.0, 0.0, 0.0
    for side in brush.sides:
        p = side.plane
        cx += p.p1.x + p.p2.x + p.p3.x
        cy += p.p1.y + p.p2.y + p.p3.y
        cz += p.p1.z + p.p2.z + p.p3.z
        n_pts += 3
    if n_pts > 0:
        cx, cy, cz = cx / n_pts, cy / n_pts, cz / n_pts

    new_sides = []
    for side in brush.sides:
        p = side.plane
        if axis == "z":
            # Rotate around Z (relative to center): translate to origin, rotate, translate back
            def rot(px, py, pz):
                dx, dy = px - cx, py - cy
                return Coord(cx + dx * cos_a - dy * sin_a,
                             cy + dx * sin_a + dy * cos_a, pz)
        elif axis == "x":
            def rot(px, py, pz):
                dy, dz = py - cy, pz - cz
                return Coord(px, cy + dy * cos_a - dz * sin_a,
                             cz + dy * sin_a + dz * cos_a)
        elif axis == "y":
            def rot(px, py, pz):
                dx, dz = px - cx, pz - cz
                return Coord(cx + dz * sin_a + dx * cos_a, py,
                             cz + dz * cos_a - dx * sin_a)
        else:
            raise ValueError(f"unknown axis: {axis}")
        new_sides.append(Side(
            plane=Plane(rot(p.p1.x, p.p1.y, p.p1.z),
                        rot(p.p2.x, p.p2.y, p.p2.z),
                        rot(p.p3.x, p.p3.y, p.p3.z)),
            material=side.material,
            uaxis=side.uaxis, vaxis=side.vaxis,
            rotation=side.rotation, lightmapscale=side.lightmapscale,
            smoothing_groups=side.smoothing_groups,
        ))
    new_sides = _apply_texture_lock(brush, new_sides)
    return Brush(name=brush.name, sides=new_sides, func=brush.func, grid=brush.grid)


def scale_brush(brush: Brush, factor=None, fy=None, fz=None) -> Brush:
    """Scale a brush around its CENTER.

    Can be called as:
        scale_brush(brush, 2.0)           # uniform scale by 2x
        scale_brush(brush, 2.0, 1.0, 0.5) # per-axis: x=2x, y=1x, z=0.5x
    The brush is scaled relative to its geometric center, not the world origin.
    """
    # Normalize arguments: support both uniform and per-axis
    if fy is None:
        # Uniform scale: factor applies to all axes
        if isinstance(factor, (int, float)):
            sx = sy = sz = float(factor)
        elif hasattr(factor, 'x'):
            sx, sy, sz = float(factor.x), float(factor.y), float(factor.z)
        elif isinstance(factor, (tuple, list)):
            sx, sy, sz = float(factor[0]), float(factor[1]), float(factor[2])
        else:
            sx = sy = sz = 1.0
    else:
        sx = float(factor) if factor is not None else 1.0
        sy = float(fy) if fy is not None else 1.0
        sz = float(fz) if fz is not None else 1.0

    # Compute brush centroid
    n_pts = 0
    cx, cy, cz = 0.0, 0.0, 0.0
    for side in brush.sides:
        p = side.plane
        cx += p.p1.x + p.p2.x + p.p3.x
        cy += p.p1.y + p.p2.y + p.p3.y
        cz += p.p1.z + p.p2.z + p.p3.z
        n_pts += 3
    if n_pts > 0:
        cx, cy, cz = cx / n_pts, cy / n_pts, cz / n_pts

    new_sides = []
    for side in brush.sides:
        p = side.plane
        # Scale relative to center: translate to origin, scale, translate back
        new_sides.append(Side(
            plane=Plane(
                Coord(cx + (p.p1.x - cx) * sx, cy + (p.p1.y - cy) * sy, cz + (p.p1.z - cz) * sz),
                Coord(cx + (p.p2.x - cx) * sx, cy + (p.p2.y - cy) * sy, cz + (p.p2.z - cz) * sz),
                Coord(cx + (p.p3.x - cx) * sx, cy + (p.p3.y - cy) * sy, cz + (p.p3.z - cz) * sz),
            ),
            material=side.material,
            uaxis=side.uaxis, vaxis=side.vaxis,
            rotation=side.rotation, lightmapscale=side.lightmapscale,
            smoothing_groups=side.smoothing_groups,
        ))
    new_sides = _apply_texture_lock(brush, new_sides)
    return Brush(name=brush.name, sides=new_sides, func=brush.func, grid=brush.grid)


def shear_brush(brush: Brush, sxy=0.0, sxz=0.0, syx=0.0, syz=0.0, szx=0.0, szy=0.0) -> Brush:
    """Shear a brush around its CENTER.

    Can be called as:
        shear_brush(brush, 0.5, 0, 0)                        # shear X by Y
        shear_brush(brush, 0.5, 0, 0.3, 0, 0, 0)              # full 6-param
        shear_brush(brush, sxy=0.5)                           # keyword form

    Parameters (each defaults to 0):
      sxy = shift X by Y (x' = x + sxy*y)
      sxz = shift X by Z (x' = x + sxz*z)
      syx = shift Y by X (y' = y + syx*x)
      syz = shift Y by Z (y' = y + syz*z)
      szx = shift Z by X (z' = z + szx*x)
      szy = shift Z by Y (z' = z + szy*y)

    The brush is sheared relative to its geometric center, not the world origin.
    """
    # Compute brush centroid
    n_pts = 0
    cx, cy, cz = 0.0, 0.0, 0.0
    for side in brush.sides:
        p = side.plane
        cx += p.p1.x + p.p2.x + p.p3.x
        cy += p.p1.y + p.p2.y + p.p3.y
        cz += p.p1.z + p.p2.z + p.p3.z
        n_pts += 3
    if n_pts > 0:
        cx, cy, cz = cx / n_pts, cy / n_pts, cz / n_pts

    sxy, sxz, syx, syz, szx, szy = (float(v) for v in (sxy, sxz, syx, syz, szx, szy))

    new_sides = []
    for side in brush.sides:
        p = side.plane
        def shear_pt(px, py, pz):
            dx, dy, dz = px - cx, py - cy, pz - cz
            return Coord(
                cx + dx + sxy * dy + sxz * dz,
                cy + dy + syx * dx + syz * dz,
                cz + dz + szx * dx + szy * dy,
            )
        new_sides.append(Side(
            plane=Plane(
                shear_pt(p.p1.x, p.p1.y, p.p1.z),
                shear_pt(p.p2.x, p.p2.y, p.p2.z),
                shear_pt(p.p3.x, p.p3.y, p.p3.z),
            ),
            material=side.material,
            uaxis=side.uaxis, vaxis=side.vaxis,
            rotation=side.rotation, lightmapscale=side.lightmapscale,
            smoothing_groups=side.smoothing_groups,
        ))
    new_sides = _apply_texture_lock(brush, new_sides)
    return Brush(name=brush.name, sides=new_sides, func=brush.func, grid=brush.grid)


def polyhedron(points: list) -> list[Side]:
    """Create a convex polyhedron from a list of points (convex hull).

    Args:
        points: list of Coord objects (at least 4 non-coplanar points).

    Returns:
        list of Side objects (triangulated faces).

    Uses scipy.spatial.ConvexHull to compute the convex hull, then converts
    each hull face to a Side with the correct winding (outward normal).
    """
    import numpy as _np
    from scipy.spatial import ConvexHull

    if len(points) < 4:
        raise ValueError(f"polyhedron needs >= 4 points, got {len(points)}")

    # Convert to numpy array.
    pts = _np.array([(p.x, p.y, p.z) for p in points], dtype=float)
    hull = ConvexHull(pts)

    sides = []
    for simplex in hull.simplices:
        v0 = pts[simplex[0]]
        v1 = pts[simplex[1]]
        v2 = pts[simplex[2]]
        # Hull simplices have outward-facing normals by convention,
        # but we want inward (Source/MapDSL convention). Swap v1 and v2.
        sides.append(make_side(
            v0[0], v0[1], v0[2],
            v2[0], v2[1], v2[2],
            v1[0], v1[1], v1[2],
        ))
    return sides


def extrude(profile: list, direction: str = "z",
            distance: float = 64.0, material: str = "concrete/concretefloor023a") -> list[Side]:
    """Extrude a 2D profile along a direction.

    Args:
        profile: list of Coord objects (the 2D profile — only 2 of the 3
                 components matter, depending on `direction`).
        direction: 'x', 'y', or 'z' (extrude along this axis).
        distance: extrusion length in HU.
        material: material for all faces.

    Returns:
        list of Side objects forming the extruded brush.

    The profile is treated as a polygon in the plane perpendicular to
    `direction`. For `direction = 'z'`, the profile's (x, y) components
    define the polygon, and z is ignored (treated as 0).
    """
    if len(profile) < 3:
        raise ValueError(f"extrude profile needs >= 3 points, got {len(profile)}")

    # Validate direction (the actual axis mapping is done per-point below).
    if direction not in ("x", "y", "z"):
        raise ValueError(f"unknown direction: {direction}")

    # Extract 2D profile points.
    profile_2d = []
    for p in profile:
        if direction == "z":
            profile_2d.append((p.x, p.y))
        elif direction == "x":
            profile_2d.append((p.y, p.z))
        elif direction == "y":
            profile_2d.append((p.x, p.z))

    # Compute the profile's signed area to determine winding.
    # If positive (CCW), the front face points +direction; if negative, flip.
    area = 0.0
    n = len(profile_2d)
    for i in range(n):
        x1, y1 = profile_2d[i]
        x2, y2 = profile_2d[(i + 1) % n]
        area += (x2 - x1) * (y2 + y1)
    if area < 0:
        profile_2d = list(reversed(profile_2d))

    # Build the 3D vertices: bottom (z=0) and top (z=distance).
    bottom_pts = []
    top_pts = []
    for (x, y) in profile_2d:
        if direction == "z":
            bottom_pts.append(Coord(x, y, 0))
            top_pts.append(Coord(x, y, distance))
        elif direction == "x":
            bottom_pts.append(Coord(0, x, y))
            top_pts.append(Coord(distance, x, y))
        elif direction == "y":
            bottom_pts.append(Coord(x, 0, y))
            top_pts.append(Coord(x, distance, y))

    # Build sides: for each profile edge, create a quad (2 triangles).
    # Plus top and bottom caps.
    sides = []
    # Bottom cap (normal -direction, wound so normal points -direction).
    for i in range(1, n - 1):
        sides.append(make_side(
            bottom_pts[0].x, bottom_pts[0].y, bottom_pts[0].z,
            bottom_pts[i + 1].x, bottom_pts[i + 1].y, bottom_pts[i + 1].z,
            bottom_pts[i].x, bottom_pts[i].y, bottom_pts[i].z,
            material,
        ))
    # Top cap (normal +direction).
    for i in range(1, n - 1):
        sides.append(make_side(
            top_pts[0].x, top_pts[0].y, top_pts[0].z,
            top_pts[i].x, top_pts[i].y, top_pts[i].z,
            top_pts[i + 1].x, top_pts[i + 1].y, top_pts[i + 1].z,
            material,
        ))
    # Side quads.
    for i in range(n):
        j = (i + 1) % n
        # Quad: bottom[i], bottom[j], top[j], top[i]
        # Two triangles: (b_i, b_j, t_j) and (b_i, t_j, t_i)
        sides.append(make_side(
            bottom_pts[i].x, bottom_pts[i].y, bottom_pts[i].z,
            bottom_pts[j].x, bottom_pts[j].y, bottom_pts[j].z,
            top_pts[j].x, top_pts[j].y, top_pts[j].z,
            material,
        ))
        sides.append(make_side(
            bottom_pts[i].x, bottom_pts[i].y, bottom_pts[i].z,
            top_pts[j].x, top_pts[j].y, top_pts[j].z,
            top_pts[i].x, top_pts[i].y, top_pts[i].z,
            material,
        ))
    return sides


def _revolve_profile_2d(point, axis: str) -> tuple:
    """Reduce a profile point to (radius, axial) in the revolution plane.

    revolve() derives the radius from the two components perpendicular to
    `axis`, so two points that differ only in their angle around that axis
    are the same profile vertex.
    """
    import math
    if axis == "z":
        return (math.hypot(point.x, point.y), point.z)
    if axis == "x":
        return (math.hypot(point.y, point.z), point.x)
    return (math.hypot(point.x, point.z), point.y)


def _side_plane_key(side: Side):
    """Normalised (normal, distance) key for a side's plane, or None.

    Source stores a brush face as a plane, so two triangles of the same
    quad are the *same face* to VBSP and one of them must be dropped.  The
    key rounds below any real geometry tolerance (0.0001 in the normal,
    0.001 HU in distance) while keeping distinct grid-snapped planes apart.
    """
    if side.plane is None:
        return None
    p1, p2, p3 = side.plane.p1, side.plane.p2, side.plane.p3
    ux, uy, uz = p2.x - p1.x, p2.y - p1.y, p2.z - p1.z
    vx, vy, vz = p3.x - p1.x, p3.y - p1.y, p3.z - p1.z
    nx = uy * vz - uz * vy
    ny = uz * vx - ux * vz
    nz = ux * vy - uy * vx
    length = math.sqrt(nx * nx + ny * ny + nz * nz)
    if length < 1e-9:
        return None
    nx, ny, nz = nx / length, ny / length, nz / length
    d = -(nx * p1.x + ny * p1.y + nz * p1.z)
    # Canonicalise the plane's sign.  ConvexHull triangles are not guaranteed
    # to wind consistently, so two triangles of one face can arrive with
    # opposite winding; they are still the same plane, and fix_winding() later
    # orients the survivor.  A genuinely opposite face has a different
    # distance (a brush through the origin is degenerate anyway).
    for component in (nx, ny, nz):
        if abs(component) > 5e-5:
            if component < 0:
                nx, ny, nz, d = -nx, -ny, -nz, -d
            break
    return (tuple(0.0 if abs(v) < 5e-5 else round(v, 4) for v in (nx, ny, nz)),
            round(d, 3))


def _side_attrs(side: Side) -> tuple:
    """Face attributes that must agree before coplanar sides can be merged."""
    def _axis(a):
        return tuple(a) if a is not None else None
    return (side.material, _axis(side.uaxis), _axis(side.vaxis),
            side.rotation, side.lightmapscale, side.smoothing_groups)


def collapse_duplicate_planes(sides: list[Side]) -> tuple[list[Side], list[dict]]:
    """Merge sides that describe the same plane, keeping the first.

    Helpers build a flat face as a fan of triangles (a 4-point revolve
    profile's cap is two triangles; a convex hull's octagon cap is six).
    VMF sides *are* planes, so those extra triangles are duplicate planes:
    VBSP warns about every one, and each becomes another face in the BSP.
    On a 32-sector ring this is 12 sides for 6 real faces; Crownspire had
    2214 redundant sides (47.7% of its output).

    Attributes are checked, not silently discarded: if two coplanar
    triangles disagree on material or texture axes, the survivor keeps the
    first and the caller reports a conflict.  A displacement attached to a
    dropped side is carried onto the survivor, and explicit axes are adopted
    when the survivor has none.

    Returns ``(unique_sides, conflicts)``.
    """
    kept: list[Side] = []
    seen: dict = {}
    conflicts: list[dict] = []
    for side in sides:
        key = _side_plane_key(side)
        if key is None:
            kept.append(side)
            continue
        first = seen.get(key)
        if first is None:
            seen[key] = side
            kept.append(side)
            continue

        if _side_attrs(side) != _side_attrs(first):
            conflicts.append({
                "plane": key,
                "kept_material": first.material,
                "dropped_material": side.material,
            })

        # A displacement lives on exactly one face; never lose it just because
        # its face happened to be a later triangle of the same plane.
        for attr in ("_displacement", "_disp_brush"):
            if (getattr(first, attr, None) is None
                    and getattr(side, attr, None) is not None):
                setattr(first, attr, getattr(side, attr))
        # Same for textures the survivor may not carry explicitly.
        if first.uaxis is None and first.vaxis is None \
                and side.uaxis is not None and side.vaxis is not None:
            first.uaxis, first.vaxis = side.uaxis, side.vaxis
        for attr in ("align_mode", "tex_scale"):
            if getattr(first, attr, None) is None and getattr(side, attr, None) is not None:
                setattr(first, attr, getattr(side, attr))

    return kept, conflicts


def revolve(profile: list, axis: str = "z", segments: int = 8,
            angle_deg: float = 360.0,
            material: str = "concrete/concretefloor023a") -> list[Brush]:
    """Revolve a 2D profile around an axis to create a lathe shape.

    Args:
        profile: list of Coord objects (the profile curve).
        axis: 'x', 'y', or 'z' (revolution axis).
        segments: number of segments around the revolution.
        angle_deg: total angle to revolve (default 360° = full revolution).
        material: material for all faces.

    Returns:
        list of Brush objects (one per segment).
    """
    import math
    if len(profile) < 2:
        raise ValueError(f"revolve profile needs >= 2 points, got {len(profile)}")
    if segments < 3:
        raise ValueError(f"revolve needs >= 3 segments, got {segments}")
    # Parser arguments arrive as floats; range() needs an int (arch does this too).
    segments = int(segments)

    angle_step = math.radians(angle_deg) / segments
    brushes = []
    for seg in range(segments):
        a0 = seg * angle_step
        a1 = (seg + 1) * angle_step
        # Build a list of 3D points for this segment's cross-section.
        # Each profile point gets rotated to a0 and a1.
        # For a 'z' axis revolution, we rotate around Z.
        bottom_pts = []   # at angle a0
        top_pts = []      # at angle a1
        for p in profile:
            if axis == "z":
                r = math.sqrt(p.x ** 2 + p.y ** 2)
                z = p.z
                bottom_pts.append(Coord(r * math.cos(a0), r * math.sin(a0), z))
                top_pts.append(Coord(r * math.cos(a1), r * math.sin(a1), z))
            elif axis == "x":
                r = math.sqrt(p.y ** 2 + p.z ** 2)
                x = p.x
                bottom_pts.append(Coord(x, r * math.cos(a0), r * math.sin(a0)))
                top_pts.append(Coord(x, r * math.cos(a1), r * math.sin(a1)))
            elif axis == "y":
                r = math.sqrt(p.x ** 2 + p.z ** 2)
                y = p.y
                bottom_pts.append(Coord(r * math.cos(a0), y, r * math.sin(a0)))
                top_pts.append(Coord(r * math.cos(a1), y, r * math.sin(a1)))
        # Build a brush from this segment's profile (extruded from a0 to a1).
        # The brush is a "wedge" of the revolve.
        sides = []
        n = len(bottom_pts)
        # Side faces (between consecutive profile points).
        for i in range(n - 1):
            # Quad: bottom[i], bottom[i+1], top[i+1], top[i]
            sides.append(make_side(
                bottom_pts[i].x, bottom_pts[i].y, bottom_pts[i].z,
                bottom_pts[i + 1].x, bottom_pts[i + 1].y, bottom_pts[i + 1].z,
                top_pts[i + 1].x, top_pts[i + 1].y, top_pts[i + 1].z,
                material,
            ))
            sides.append(make_side(
                bottom_pts[i].x, bottom_pts[i].y, bottom_pts[i].z,
                top_pts[i + 1].x, top_pts[i + 1].y, top_pts[i + 1].z,
                top_pts[i].x, top_pts[i].y, top_pts[i].z,
                material,
            ))
        # Close the profile loop: the edge from the last point back to the
        # first is a real wall unless the profile ends on the axis.  Without
        # it the plane set is open on that side and the solid reaches the
        # axis, so a ring profile (an annulus) comes out as a solid disc.
        first_2d = _revolve_profile_2d(profile[0], axis)
        last_2d = _revolve_profile_2d(profile[-1], axis)
        if abs(first_2d[0] - last_2d[0]) > 1e-6 or abs(first_2d[1] - last_2d[1]) > 1e-6:
            i = n - 1
            sides.append(make_side(
                bottom_pts[i].x, bottom_pts[i].y, bottom_pts[i].z,
                bottom_pts[0].x, bottom_pts[0].y, bottom_pts[0].z,
                top_pts[0].x, top_pts[0].y, top_pts[0].z,
                material,
            ))
            sides.append(make_side(
                bottom_pts[i].x, bottom_pts[i].y, bottom_pts[i].z,
                top_pts[0].x, top_pts[0].y, top_pts[0].z,
                top_pts[i].x, top_pts[i].y, top_pts[i].z,
                material,
            ))
        # End caps (at a0 and a1).
        for i in range(1, n - 1):
            sides.append(make_side(
                bottom_pts[0].x, bottom_pts[0].y, bottom_pts[0].z,
                bottom_pts[i + 1].x, bottom_pts[i + 1].y, bottom_pts[i + 1].z,
                bottom_pts[i].x, bottom_pts[i].y, bottom_pts[i].z,
                material,
            ))
            sides.append(make_side(
                top_pts[0].x, top_pts[0].y, top_pts[0].z,
                top_pts[i].x, top_pts[i].y, top_pts[i].z,
                top_pts[i + 1].x, top_pts[i + 1].y, top_pts[i + 1].z,
                material,
            ))
        brushes.append(Brush(sides=sides))
    return brushes


def arch(radius: float, width: float, height: float, segments: int = 8,
          start_angle: float = 0, end_angle: float = 180,
          material: str = "concrete/concretewall001a",
          origin=None) -> list[Brush]:
    """Create an arch made of wedge segments.

    Args:
        radius: inner radius of the arch.
        width: thickness of the arch (radial).
        height: depth of the arch (perpendicular to the arc plane).
        segments: number of wedge segments.
        start_angle, end_angle: arc range in degrees.
        material: material for all faces.

    Returns:
        list of Brush objects (one per segment).
    """
    import math
    if segments < 1:
        raise ValueError(f"arch needs >= 1 segment, got {segments}")
    segments = int(segments)
    if origin is None:
        ox = oy = oz = 0.0
    elif hasattr(origin, 'x'):
        ox, oy, oz = float(origin.x), float(origin.y), float(origin.z)
    else:
        ox, oy, oz = (float(v) for v in origin)
    angle_span = math.radians(end_angle - start_angle)
    angle_step = angle_span / segments
    outer_r = radius + width
    brushes = []
    for seg in range(segments):
        a0 = math.radians(start_angle) + seg * angle_step
        a1 = a0 + angle_step
        # 8 corners of this wedge segment (a box-like piece of the arch).
        # Inner radius at a0 and a1, outer radius at a0 and a1.
        # Height extends from -height/2 to +height/2 in Z.
        z0 = -height / 2
        z1 = height / 2
        # 8 corners: (inner/outer) x (a0/a1) x (z0/z1)
        corners = {
            'i0_low': Coord(ox + radius * math.cos(a0), oy + radius * math.sin(a0), oz + z0),
            'i0_high': Coord(ox + radius * math.cos(a0), oy + radius * math.sin(a0), oz + z1),
            'i1_low': Coord(ox + radius * math.cos(a1), oy + radius * math.sin(a1), oz + z0),
            'i1_high': Coord(ox + radius * math.cos(a1), oy + radius * math.sin(a1), oz + z1),
            'o0_low': Coord(ox + outer_r * math.cos(a0), oy + outer_r * math.sin(a0), oz + z0),
            'o0_high': Coord(ox + outer_r * math.cos(a0), oy + outer_r * math.sin(a0), oz + z1),
            'o1_low': Coord(ox + outer_r * math.cos(a1), oy + outer_r * math.sin(a1), oz + z0),
            'o1_high': Coord(ox + outer_r * math.cos(a1), oy + outer_r * math.sin(a1), oz + z1),
        }
        # Build 6 faces (like a box, but with curved sides approximated by
        # the angle a0/a1 endpoints).
        c = corners
        sides = [
            # Top (+Z)
            make_side(c['i0_high'].x, c['i0_high'].y, c['i0_high'].z,
                      c['o0_high'].x, c['o0_high'].y, c['o0_high'].z,
                      c['o1_high'].x, c['o1_high'].y, c['o1_high'].z, material),
            # Bottom (-Z)
            make_side(c['i0_low'].x, c['i0_low'].y, c['i0_low'].z,
                      c['o1_low'].x, c['o1_low'].y, c['o1_low'].z,
                      c['o0_low'].x, c['o0_low'].y, c['o0_low'].z, material),
            # Inner (facing center)
            make_side(c['i0_high'].x, c['i0_high'].y, c['i0_high'].z,
                      c['i1_low'].x, c['i1_low'].y, c['i1_low'].z,
                      c['i0_low'].x, c['i0_low'].y, c['i0_low'].z, material),
            # Outer (facing away from center)
            make_side(c['o0_high'].x, c['o0_high'].y, c['o0_high'].z,
                      c['o0_low'].x, c['o0_low'].y, c['o0_low'].z,
                      c['o1_low'].x, c['o1_low'].y, c['o1_low'].z, material),
            # Side at a0
            make_side(c['i0_high'].x, c['i0_high'].y, c['i0_high'].z,
                      c['i0_low'].x, c['i0_low'].y, c['i0_low'].z,
                      c['o0_low'].x, c['o0_low'].y, c['o0_low'].z, material),
            # Side at a1
            make_side(c['i1_high'].x, c['i1_high'].y, c['i1_high'].z,
                      c['o1_low'].x, c['o1_low'].y, c['o1_low'].z,
                      c['i1_low'].x, c['i1_low'].y, c['i1_low'].z, material),
        ]
        brushes.append(Brush(sides=sides))
    return brushes


def subtract_brushes(a, b, consume: bool = True) -> list[Brush]:
    """CSG subtract: remove the volume of B (or [B1, B2, ...]) from A.

    A can be a single Brush OR a list of Brushes (for nested CSG — when
    the result of a previous subtract is used as input to the next).
    When A is a list, the cutter is applied to EACH brush in the list.
    """
    # Normalize A: if it's a list, process each one
    if isinstance(a, list):
        all_results = []
        for single_a in a:
            all_results.extend(subtract_brushes(single_a, b, consume))
        return all_results

    # Normalize: if b is a single Brush, wrap in a list
    if isinstance(b, Brush):
        cutters = [b]
    elif isinstance(b, list):
        cutters = b
    else:
        cutters = [b]

    working_pieces = [a]

    for cutter in cutters:
        if cutter is None:
            continue

        # Get cutter's half-spaces
        b_hs, b_centroid = _brush_to_halfspaces(cutter)
        if b_hs is None:
            continue

        # Cutter AABB
        cx_min = min(p.x for s in cutter.sides for p in [s.plane.p1, s.plane.p2, s.plane.p3]) if cutter.sides else 0
        cx_max = max(p.x for s in cutter.sides for p in [s.plane.p1, s.plane.p2, s.plane.p3]) if cutter.sides else 0
        cy_min = min(p.y for s in cutter.sides for p in [s.plane.p1, s.plane.p2, s.plane.p3]) if cutter.sides else 0
        cy_max = max(p.y for s in cutter.sides for p in [s.plane.p1, s.plane.p2, s.plane.p3]) if cutter.sides else 0
        cz_min = min(p.z for s in cutter.sides for p in [s.plane.p1, s.plane.p2, s.plane.p3]) if cutter.sides else 0
        cz_max = max(p.z for s in cutter.sides for p in [s.plane.p1, s.plane.p2, s.plane.p3]) if cutter.sides else 0

        next_pieces = []
        for piece in working_pieces:
            # AABB overlap check
            if piece.sides:
                px_min = min(p.x for s in piece.sides for p in [s.plane.p1, s.plane.p2, s.plane.p3])
                px_max = max(p.x for s in piece.sides for p in [s.plane.p1, s.plane.p2, s.plane.p3])
                py_min = min(p.y for s in piece.sides for p in [s.plane.p1, s.plane.p2, s.plane.p3])
                py_max = max(p.y for s in piece.sides for p in [s.plane.p1, s.plane.p2, s.plane.p3])
                pz_min = min(p.z for s in piece.sides for p in [s.plane.p1, s.plane.p2, s.plane.p3])
                pz_max = max(p.z for s in piece.sides for p in [s.plane.p1, s.plane.p2, s.plane.p3])

                # No overlap → piece survives this cutter unchanged
                # Clone it so the consumed original isn't the same object
                if (px_max < cx_min or px_min > cx_max or
                    py_max < cy_min or py_min > cy_max or
                    pz_max < cz_min or pz_min > cz_max):
                    import copy
                    next_pieces.append(copy.deepcopy(piece))
                    continue

            # Split-and-commit: for each face plane of the cutter,
            # split the piece and keep the outside part
            working = piece

            for i in range(len(b_hs)):
                if working is None:
                    break
                nx, ny, nz, d = b_hs[i]
                outside_piece, inside_piece = _split_brush_by_plane(
                    working, nx, ny, nz, d)

                if outside_piece is not None:
                    next_pieces.append(outside_piece)
                working = inside_piece

            # 'working' is A∩B (inside the cutter) → discard it

        working_pieces = next_pieces

    return working_pieces


def _split_brush_by_plane(brush: Brush, nx: float, ny: float, nz: float,
                            d: float) -> tuple:
    """Split a brush by a plane into inside/outside pieces.

    The plane is defined by n·x + d = 0 where n=(nx,ny,nz) is the OUTWARD
    normal of B's face. "Inside B" = n·x + d < 0. "Outside B" = n·x + d > 0.

    Returns (outside_brush, inside_brush). Either may be None if the brush
    is entirely on one side.

    Implementation: converts brush to half-spaces, adds the new plane
    (or its reverse) to get each piece, then converts back to a brush
    via HalfspaceIntersection + ConvexHull.
    """
    import math
    import numpy as np
    from scipy.spatial import HalfspaceIntersection, ConvexHull

    # Get the brush's half-spaces (inward normals: n·x + d <= 0 = inside).
    halfspaces, centroid = _brush_to_halfspaces(brush)
    if halfspaces is None:
        return None, None

    # Build the new half space for the clip plane.
    # The brush's half-spaces use inward normals (inside = n·x + d <= 0).
    # B's face plane has outward normal (nx, ny, nz).
    # To keep the OUTSIDE of B (n·x + d > 0), we add a half-space that
    # constrains the result to n·x + d >= 0, i.e. -(nx)*x - (ny)*y - (nz)*z - d <= 0.
    # In half-space format (A,B,C,D with Ax+By+Cz+D <= 0 = inside):
    clip_outside = np.array([-nx, -ny, -nz, -d])
    # To keep the INSIDE of B (n·x + d <= 0):
    clip_inside = np.array([nx, ny, nz, d])

    # Build outside piece: original half-spaces + clip_outside
    outside_brush = None
    inside_brush = None

    # Try outside piece.
    outside_hs = np.vstack([halfspaces, clip_outside.reshape(1, 4)])
    outside_brush = _halfspaces_to_brush(outside_hs, centroid, brush)

    # Try inside piece.
    inside_hs = np.vstack([halfspaces, clip_inside.reshape(1, 4)])
    inside_brush = _halfspaces_to_brush(inside_hs, centroid, brush)

    return outside_brush, inside_brush


def _brush_to_halfspaces(brush: Brush) -> tuple:
    """Convert a brush's sides to numpy half-spaces + centroid.

    Returns (halfspaces_array, centroid) or (None, None) if degenerate.
    Half-spaces are (N, 4): each row (A,B,C,D) with Ax+By+Cz+D <= 0 = inside.
    """
    import math
    import numpy as np

    halfspaces = []
    centroid = np.zeros(3)
    n_points = 0

    for side in brush.sides:
        if not side.plane:
            continue
        p1, p2, p3 = side.plane.p1, side.plane.p2, side.plane.p3
        v1 = (p2.x - p1.x, p2.y - p1.y, p2.z - p1.z)
        v2 = (p3.x - p2.x, p3.y - p2.y, p3.z - p2.z)
        nx = v1[1] * v2[2] - v1[2] * v2[1]
        ny = v1[2] * v2[0] - v1[0] * v2[2]
        nz = v1[0] * v2[1] - v1[1] * v2[0]
        L = math.sqrt(nx * nx + ny * ny + nz * nz)
        if L < 1e-9:
            continue
        nx, ny, nz = nx / L, ny / L, nz / L
        d = -(nx * p1.x + ny * p1.y + nz * p1.z)
        halfspaces.append([nx, ny, nz, d])
        centroid += np.array([p1.x, p1.y, p1.z])
        n_points += 1
        centroid += np.array([p2.x, p2.y, p2.z])
        n_points += 1
        centroid += np.array([p3.x, p3.y, p3.z])
        n_points += 1

    if not halfspaces or n_points == 0:
        return None, None

    halfspaces = np.array(halfspaces, dtype=np.float64)
    centroid = centroid / n_points

    # Orient half-spaces so centroid is inside (n·centroid + d < 0).
    signs = np.sign(halfspaces[:, :3] @ centroid + halfspaces[:, 3])
    halfspaces[signs >= 0] *= -1

    return halfspaces, centroid


def _halfspaces_to_brush(halfspaces: 'np.ndarray', fallback_centroid: 'np.ndarray',
                          template_brush: Brush) -> 'Brush | None':
    """Convert half-spaces back to a Brush via HalfspaceIntersection + ConvexHull.

    Returns None if the half-spaces produce an empty or degenerate brush.
    """
    import math
    import numpy as np
    from scipy.spatial import HalfspaceIntersection, ConvexHull
    from scipy.optimize import linprog

    # Find interior point (Chebyshev center).
    n_h = len(halfspaces)
    A_ub = np.hstack([halfspaces[:, :3], np.ones((n_h, 1))])
    b_ub = -halfspaces[:, 3]
    c = np.zeros(4)
    c[3] = -1.0
    try:
        res = linprog(c, A_ub=A_ub, b_ub=b_ub,
                      bounds=[(None, None)] * 3 + [(0, None)],
                      method="highs")
        if res.success:
            interior = res.x[:3]
        else:
            interior = fallback_centroid
    except Exception:
        interior = fallback_centroid

    # Check that interior is actually inside all half-spaces.
    slacks = halfspaces[:, :3] @ interior + halfspaces[:, 3]
    if np.any(slacks >= 0):
        # Interior is not inside → the brush is empty/degenerate.
        return None

    try:
        hs = HalfspaceIntersection(halfspaces, interior)
    except Exception:
        return None

    verts = hs.intersections
    if len(verts) < 4:
        return None
    if not np.all(np.isfinite(verts)):
        return None

    try:
        hull = ConvexHull(verts)
    except Exception:
        return None

    # Dedup hull equations (scipy triangulates, so a cube gives 12 not 6).
    eqs = hull.equations[:, :4]  # (F, 4): normal + offset
    rounded = np.round(eqs, 6)
    unique_mask = np.ones(len(eqs), dtype=bool)
    for i in range(len(eqs)):
        if not unique_mask[i]:
            continue
        for j in range(i + 1, len(eqs)):
            if unique_mask[j]:
                if np.allclose(rounded[i], rounded[j], atol=1e-4):
                    unique_mask[j] = False
    unique_eqs = eqs[unique_mask]

    hull_verts = verts  # vertices from HalfspaceIntersection (used below)

    # Drop numerically-generated sliver facets.  A clip plane tangent to an
    # axis face (within the emitted plane's rounding) reproduces that axis
    # face as a ~0.03 HU-wide strip: no VMF plane quantum (0.25 HU) can
    # express it, so keeping it breaks the recognition guard's exact
    # half-space comparison.  Width = 2*area/diameter of the facet polygon.
    kept_eqs = []
    for eq in unique_eqs:
        nx, ny, nz, d = eq
        ln = math.sqrt(nx * nx + ny * ny + nz * nz)
        if ln < 1e-9:
            kept_eqs.append(eq)
            continue
        n_unit = np.array([nx, ny, nz]) / ln
        dist = hull_verts[:, 0] * nx + hull_verts[:, 1] * ny + hull_verts[:, 2] * nz + d
        on_plane = hull_verts[np.abs(dist) < 1e-5]
        drop = False
        if len(on_plane) >= 3:
            try:
                if abs(n_unit[2]) < 0.9:
                    u = np.cross(n_unit, [0, 0, 1])
                else:
                    u = np.cross(n_unit, [0, 1, 0])
                u = u / np.linalg.norm(u)
                v = np.cross(n_unit, u)
                pts2 = np.stack([on_plane @ u, on_plane @ v], axis=1)
                fhull = ConvexHull(pts2)
                area = fhull.volume  # area for a 2D hull
                hv = on_plane[fhull.vertices]
                from scipy.spatial.distance import pdist
                dia = float(pdist(hv).max()) if len(hv) > 1 else 0.0
                if dia > 1e-6 and (2.0 * area / dia) < 0.05:
                    drop = True
            except Exception:
                drop = False  # cannot measure - keep the facet
        if not drop:
            kept_eqs.append(eq)
    unique_eqs = kept_eqs

    # Convert unique plane equations to Side objects.
    # Instead of using _plane_to_points (which generates tiny unit-length
    # offset vectors that get snapped to 0 by the grid snapper), we find
    # actual vertices from the hull that lie on each face.
    mat = template_brush.sides[0].material if template_brush.sides else "concrete/concretefloor023a"
    sides = []
    for eq in unique_eqs:
        nx, ny, nz, d = eq
        # Find 3 actual vertices that lie on (or very close to) this plane.
        # n·x + d should be ~0 for points on the plane.
        distances = np.abs(hull_verts[:, 0] * nx + hull_verts[:, 1] * ny +
                           hull_verts[:, 2] * nz + d)
        # Sort vertices by distance to the plane (closest first).
        sorted_idx = np.argsort(distances)
        # Take the 3 closest vertices that are non-collinear.
        plane_pts = []
        for idx in sorted_idx:
            v = hull_verts[idx]
            # Check this point isn't collinear with the ones we already have.
            if len(plane_pts) < 2:
                plane_pts.append(v)
            elif len(plane_pts) == 2:
                # Check non-collinearity
                a = plane_pts[1] - plane_pts[0]
                b = v - plane_pts[1]
                cross = np.cross(a, b)
                if np.linalg.norm(cross) > 1e-6:
                    plane_pts.append(v)
            if len(plane_pts) >= 3:
                break
        if len(plane_pts) < 3:
            # Fallback: use _plane_to_points with larger offsets
            pts = _plane_to_points(nx, ny, nz, d)
            if pts is None:
                continue
            plane_pts = [np.array(p) for p in pts]

        p1, p2, p3 = plane_pts[0], plane_pts[1], plane_pts[2]
        sides.append(Side(
            plane=Plane(
                Coord(float(p1[0]), float(p1[1]), float(p1[2])),
                Coord(float(p2[0]), float(p2[1]), float(p2[2])),
                Coord(float(p3[0]), float(p3[1]), float(p3[2])),
            ),
            material=mat,
        ))

    if len(sides) < 4:
        return None

    return Brush(sides=sides)


def _plane_to_points(nx: float, ny: float, nz: float, d: float):
    """Find 3 non-collinear points on the plane n·x + d = 0.

    Returns (p1, p2, p3) as (x,y,z) tuples, or None if degenerate.
    """
    import numpy as np
    n = np.array([nx, ny, nz])
    L = np.linalg.norm(n)
    if L < 1e-9:
        return None
    n = n / L

    # Find a point on the plane: project origin onto the plane.
    # p0 = -d * n / |n|²  (but n is unit, so p0 = -d * n)
    p0 = -d * n

    # Find two orthogonal vectors in the plane.
    if abs(n[2]) < 0.9:
        u = np.cross(n, [0, 0, 1])
    else:
        u = np.cross(n, [0, 1, 0])
    u = u / np.linalg.norm(u)
    v = np.cross(n, u)
    v = v / np.linalg.norm(v)

    # Three points on the plane.
    p1 = p0 + u
    p2 = p0 + v
    p3 = p0 + u + v

    return (tuple(p1), tuple(p2), tuple(p3))


def intersect_brushes(a: Brush, b: Brush) -> Brush:
    """CSG intersect: keep only the volume where A and B overlap.

    Simply unions the half-spaces from both brushes and re-derives the
    intersection. The result is always convex.

    Returns a Brush, or None if A and B don't overlap.
    """
    hs_a, centroid_a = _brush_to_halfspaces(a)
    hs_b, centroid_b = _brush_to_halfspaces(b)

    if hs_a is None or hs_b is None:
        return None

    import numpy as np
    # Union of half-spaces.
    combined = np.vstack([hs_a, hs_b])

    # Use A's centroid as the starting point (it's inside A, may be inside B).
    return _halfspaces_to_brush(combined, centroid_a, a)


def union_brushes(a: Brush, b: Brush) -> list[Brush]:
    """CSG union: combine A and B into a brush group.

    For VMF, this is just [A, B] (VMF doesn't support non-convex brushes).

    BUG-ME-023: previously the docstring claimed "If one brush fully
    contains the other, returns just the containing one." — this
    containment short-circuit was never implemented. The docstring
    now reflects the actual behaviour (no deduplication). Hammer
    handles duplicate solids fine; the only cost is slightly larger
    VMF output.

    The result is a COPY of each input, not the input objects themselves.
    The parser marks a CSG helper's `ref()` arguments `_csg_consumed` *after*
    calling the helper, so returning the inputs made `union` consume its own
    result: both brushes vanished with no error (a silent geometry deletion).
    Copies get their own `helper_params` dict, so the flag lands only on the
    originals — which is exactly what "consume the inputs" should mean.
    """
    import copy as _copy

    def _detached(brush: Brush) -> Brush:
        clone = _copy.copy(brush)
        clone.sides = list(brush.sides)
        clone.helper_params = {k: v for k, v in brush.helper_params.items()
                               if k != '_csg_consumed'}
        return clone

    return [_detached(a), _detached(b)]


def hull_brushes(a: Brush, b: Brush) -> Brush:
    """Convex hull of two brushes — compute the convex envelope.

    Collects all vertices from both brushes, runs ConvexHull, converts back.
    Uses actual hull vertices as plane points (not synthetic unit vectors).
    """
    import numpy as np
    from scipy.spatial import ConvexHull

    # Collect vertices from both brushes.
    all_verts = []
    for brush in [a, b]:
        for side in brush.sides:
            if not side.plane:
                continue
            for p in [side.plane.p1, side.plane.p2, side.plane.p3]:
                all_verts.append([p.x, p.y, p.z])

    if len(all_verts) < 4:
        return a

    pts = np.array(all_verts, dtype=np.float64)
    try:
        hull = ConvexHull(pts)
    except Exception:
        return a

    # Dedup hull equations.
    eqs = hull.equations[:, :4]
    rounded = np.round(eqs, 6)
    unique_mask = np.ones(len(eqs), dtype=bool)
    for i in range(len(eqs)):
        if not unique_mask[i]:
            continue
        for j in range(i + 1, len(eqs)):
            if unique_mask[j]:
                if np.allclose(rounded[i], rounded[j], atol=1e-4):
                    unique_mask[j] = False
    unique_eqs = eqs[unique_mask]

    # Use actual hull vertices as plane points (same approach as _halfspaces_to_brush).
    hull_verts = pts  # original input vertices
    mat = a.sides[0].material if a.sides else "concrete/concretefloor023a"
    sides = []
    for eq in unique_eqs:
        nx, ny, nz, d = eq
        # Find 3 actual vertices on this plane.
        distances = np.abs(hull_verts[:, 0] * nx + hull_verts[:, 1] * ny +
                           hull_verts[:, 2] * nz + d)
        sorted_idx = np.argsort(distances)
        plane_pts = []
        for idx in sorted_idx:
            v = hull_verts[idx]
            if len(plane_pts) < 2:
                plane_pts.append(v)
            elif len(plane_pts) == 2:
                cross = np.cross(plane_pts[1] - plane_pts[0], v - plane_pts[1])
                if np.linalg.norm(cross) > 1e-6:
                    plane_pts.append(v)
            if len(plane_pts) >= 3:
                break
        if len(plane_pts) < 3:
            continue

        p1, p2, p3 = plane_pts[0], plane_pts[1], plane_pts[2]
        sides.append(Side(
            plane=Plane(
                Coord(float(p1[0]), float(p1[1]), float(p1[2])),
                Coord(float(p2[0]), float(p2[1]), float(p2[2])),
                Coord(float(p3[0]), float(p3[1]), float(p3[2])),
            ),
            material=mat,
        ))

    if len(sides) < 4:
        return a

    return Brush(sides=sides)



# ─── New helpers: angled_wall, prism, bevel, clip ──────────────────────────

def angled_wall(center, dimensions, angle: float = 0, axis: str = "z",
                material="concrete/concretewall001a") -> list[Side]:
    """Create a rotated box centered at `center`.

    Args:
        center: Coord — the center of the box.
        dimensions: Coord — full dimensions (width x, depth y, height z).
        angle: rotation in degrees around `axis` (default 0 = axis-aligned).
        axis: 'x', 'y', or 'z' (default 'z' — rotate in the XY plane).
        material: material for all sides.

    Usage:
        angled_wall((0 0 64), (256 16 128), 45, "z")
    """
    from mapdsl.frontend.ast_nodes import Coord
    # Convert center+dims to min+max
    w2 = dimensions.x / 2
    d2 = dimensions.y / 2
    h2 = dimensions.z / 2
    min_coord = Coord(center.x - w2, center.y - d2, center.z - h2)
    max_coord = Coord(center.x + w2, center.y + d2, center.z + h2)
    # Convert single axis+angle to angle tuple (rx, ry, rz)
    if axis == "x":
        angle_tuple = (angle, 0.0, 0.0)
    elif axis == "y":
        angle_tuple = (0.0, angle, 0.0)
    else:  # "z"
        angle_tuple = (0.0, 0.0, angle)
    return box(min_coord, max_coord, material, angle=angle_tuple)


def _triangulate_polygon_2d(pts_2d: list) -> list:
    """Triangulate a 2D polygon (possibly concave) using ear clipping.

    Args:
        pts_2d: list of (x, y) tuples in CCW order.

    Returns:
        List of (i, j, k) index triples forming triangles.
    """
    n = len(pts_2d)
    if n < 3:
        return []
    if n == 3:
        return [(0, 1, 2)]

    # Copy points with indices
    indices = list(range(n))

    # Ensure CCW winding
    area = 0.0
    for i in range(n):
        x1, y1 = pts_2d[i]
        x2, y2 = pts_2d[(i + 1) % n]
        area += (x2 - x1) * (y2 + y1)
    if area > 0:  # CW → reverse
        indices.reverse()

    triangles = []
    while len(indices) > 2:
        n = len(indices)
        ear_found = False
        for i in range(n):
            ip = (i - 1) % n
            inn = (i + 1) % n
            v0 = pts_2d[indices[ip]]
            v1 = pts_2d[indices[i]]
            v2 = pts_2d[indices[inn]]
            # Check if v1 is a convex vertex (CCW triangle)
            cross = (v1[0] - v0[0]) * (v2[1] - v0[1]) - (v1[1] - v0[1]) * (v2[0] - v0[0])
            if cross <= 0:
                continue  # reflex vertex, not an ear
            # Check no other point is inside this triangle
            ear_ok = True
            for j in range(n):
                if j in (ip, i, inn):
                    continue
                p = pts_2d[indices[j]]
                # Barycentric check
                d1 = (p[0] - v1[0]) * (v0[1] - v1[1]) - (v0[0] - v1[0]) * (p[1] - v1[1])
                d2 = (p[0] - v2[0]) * (v1[1] - v2[1]) - (v1[0] - v2[0]) * (p[1] - v2[1])
                d3 = (p[0] - v0[0]) * (v2[1] - v0[1]) - (v2[0] - v0[0]) * (p[1] - v0[1])
                has_neg = (d1 < 0) or (d2 < 0) or (d3 < 0)
                has_pos = (d1 > 0) or (d2 > 0) or (d3 > 0)
                if not (has_neg and has_pos):
                    ear_ok = False
                    break
            if ear_ok:
                triangles.append((indices[ip], indices[i], indices[inn]))
                del indices[i]
                ear_found = True
                break
        if not ear_found:
            # Degenerate — fall back to fan triangulation
            for i in range(1, n - 1):
                triangles.append((indices[0], indices[i], indices[i + 1]))
            break
    return triangles


def _is_profile_concave(pts_2d: list) -> bool:
    """Check if a 2D polygon is concave (has any reflex vertex)."""
    n = len(pts_2d)
    if n < 4:
        return False
    signs = []
    for i in range(n):
        p0 = pts_2d[i]
        p1 = pts_2d[(i + 1) % n]
        p2 = pts_2d[(i + 2) % n]
        cross = (p1[0] - p0[0]) * (p2[1] - p1[1]) - (p1[1] - p0[1]) * (p2[0] - p1[0])
        if cross != 0:
            signs.append(cross > 0)
    return len(set(signs)) > 1


def _split_concave_profile(pts_2d: list) -> list:
    """Split a concave 2D polygon into convex sub-polygons.

    For axis-aligned L/T/U-shapes, the reflex vertex has one axis-aligned
    edge in and one axis-aligned edge out. The split line extends from
    the reflex vertex along the "bisector" (the direction that's NOT
    covered by the two adjacent edges) until it hits the opposite edge.
    A new vertex is inserted at the intersection point, and the polygon
    is split into two non-overlapping convex pieces.

    Returns a list of sub-polygons (each a list of (x,y) tuples).
    """
    if not _is_profile_concave(pts_2d):
        return [pts_2d]

    n = len(pts_2d)
    # Find the first reflex vertex
    for i in range(n):
        p0 = pts_2d[i]
        p1 = pts_2d[(i + 1) % n]
        p2 = pts_2d[(i + 2) % n]
        cross = (p1[0] - p0[0]) * (p2[1] - p1[1]) - (p1[1] - p0[1]) * (p2[0] - p1[0])
        if cross < 0:
            reflex_idx = (i + 1) % n
            reflex = pts_2d[reflex_idx]
            prev_v = pts_2d[i]
            next_v = pts_2d[(i + 2) % n]

            # Determine the split direction. The two edges at the reflex vertex
            # are prev_v→reflex and reflex→next_v. The split goes in the direction
            # that bisects the reflex angle (pointing into the polygon interior).
            # For axis-aligned edges, this is the direction OPPOSITE to both edges
            # when viewed FROM the reflex vertex.
            # Direction FROM reflex toward prev_v: (prev_v - reflex)
            # Direction FROM reflex toward next_v: (next_v - reflex)
            dx1 = prev_v[0] - reflex[0]  # direction from reflex to prev_v
            dy1 = prev_v[1] - reflex[1]
            dx2 = next_v[0] - reflex[0]  # direction from reflex to next_v
            dy2 = next_v[1] - reflex[1]

            # The split direction is axis-aligned, not diagonal.
            # For edge1 horizontal + edge2 vertical:
            #   - The reflex vertex has the interior in the quadrant opposite to both edges
            #   - Split horizontally (perpendicular to the vertical edge2)
            #   - Direction: opposite to edge1's direction FROM the reflex vertex
            # For edge1 vertical + edge2 horizontal:
            #   - Split vertically (perpendicular to the horizontal edge2)
            #   - Direction: opposite to edge1's direction FROM the reflex vertex
            if abs(dy1) < 0.001 and abs(dx2) < 0.001:
                # edge1 horizontal, edge2 vertical → split horizontally
                split_dx = -1 if dx1 > 0 else (1 if dx1 < 0 else 0)
                split_dy = 0
            elif abs(dx1) < 0.001 and abs(dy2) < 0.001:
                # edge1 vertical, edge2 horizontal → split vertically
                split_dx = 0
                split_dy = -1 if dy1 > 0 else (1 if dy1 < 0 else 0)
            else:
                # Non-axis-aligned edges — fall back to vertex-to-vertex split
                for j in range(n):
                    if j == i or j == (i + 2) % n or j == reflex_idx:
                        continue
                    poly_a = []
                    k = reflex_idx
                    while True:
                        poly_a.append(pts_2d[k])
                        if k == j:
                            break
                        k = (k + 1) % n
                    poly_b = []
                    k = j
                    while True:
                        poly_b.append(pts_2d[k])
                        if k == reflex_idx:
                            break
                        k = (k + 1) % n
                    if not _is_profile_concave(poly_a) and not _is_profile_concave(poly_b):
                        return [poly_a, poly_b]
                break

            # Extend the split line from the reflex vertex in direction (split_dx, split_dy)
            # until it hits an edge of the polygon.
            # Find the intersection with each non-adjacent edge.
            best_t = float('inf')
            best_edge = -1
            best_point = None
            for j in range(n):
                if j == i or j == reflex_idx or j == (i + 2) % n:
                    continue
                ea = pts_2d[j]
                eb = pts_2d[(j + 1) % n]
                # Ray: reflex + t * (split_dx, split_dy), t > 0
                # Edge: ea + s * (eb - ea), 0 <= s <= 1
                # Solve: reflex + t * d = ea + s * (eb - ea)
                edx = eb[0] - ea[0]
                edy = eb[1] - ea[1]
                # reflex_x + t * split_dx = ea_x + s * edx
                # reflex_y + t * split_dy = ea_y + s * edy
                # Matrix: [split_dx, -edx] [t]   [ea_x - reflex_x]
                #         [split_dy, -edy] [s] = [ea_y - reflex_y]
                det = split_dx * (-edy) - split_dy * (-edx)
                if abs(det) < 1e-9:
                    continue
                t = ((-edy) * (ea[0] - reflex[0]) - (-edx) * (ea[1] - reflex[1])) / det
                s = (split_dx * (ea[1] - reflex[1]) - split_dy * (ea[0] - reflex[0])) / det
                if t > 1e-6 and -1e-6 <= s <= 1 + 1e-6:
                    if t < best_t:
                        best_t = t
                        best_edge = j
                        best_point = (reflex[0] + t * split_dx, reflex[1] + t * split_dy)

            if best_point is None:
                # Can't find intersection — fall back to vertex-to-vertex
                for j in range(n):
                    if j == i or j == (i + 2) % n or j == reflex_idx:
                        continue
                    poly_a = []
                    k = reflex_idx
                    while True:
                        poly_a.append(pts_2d[k])
                        if k == j:
                            break
                        k = (k + 1) % n
                    poly_b = []
                    k = j
                    while True:
                        poly_b.append(pts_2d[k])
                        if k == reflex_idx:
                            break
                        k = (k + 1) % n
                    if not _is_profile_concave(poly_a) and not _is_profile_concave(poly_b):
                        return [poly_a, poly_b]
                break

            # Insert the split point into the polygon and split into two pieces.
            # Polygon A: reflex_idx → ... → best_edge → best_point → back to reflex_idx
            # Polygon B: best_point → best_edge+1 → ... → reflex_idx → back to best_point
            poly_a = [reflex]
            k = (reflex_idx + 1) % n
            while True:
                poly_a.append(pts_2d[k])
                if k == best_edge:
                    poly_a.append(best_point)
                    break
                k = (k + 1) % n

            poly_b = [best_point]
            k = (best_edge + 1) % n
            while True:
                poly_b.append(pts_2d[k])
                if k == reflex_idx:
                    break
                k = (k + 1) % n

            # Recursively split if either piece is still concave
            result = []
            for poly in [poly_a, poly_b]:
                sub_result = _split_concave_profile(poly)
                result.extend(sub_result)
            return result
            break
    # Fallback: can't split cleanly, return as-is
    return [pts_2d]


def prism(profile: list, height: float = 64.0, axis: str = "z",
          material="concrete/concretewall001a",
          angle: tuple = None, shear: tuple = None,
          origin: object = None) -> list[Side]:
    """Extrude a 2D polygon profile along an axis to create a prism.

    Args:
        profile: list of Coord objects defining the 2D polygon (>= 3 points).
                 For axis="z", use (x, y) components.
                 CONCAVE profiles (like L-shapes) are automatically split into
                 multiple convex sub-prisms — each becomes a separate brush.
        height: extrusion distance along the axis.
        axis: 'x', 'y', or 'z'.
        material: material for all sides.

    Usage:
        prism([(0 0), (128 0), (128 64), (64 64), (64 128), (0 128)], 256, "z")
    """
    if len(profile) < 3:
        raise ValueError(f"prism needs >= 3 profile points, got {len(profile)}")

    if axis == "z":
        ax_a, ax_b, ax_c = 0, 1, 2
    elif axis == "x":
        ax_a, ax_b, ax_c = 1, 2, 0
    elif axis == "y":
        ax_a, ax_b, ax_c = 0, 2, 1
    else:
        raise ValueError(f"unknown axis: {axis}")

    pts_2d = []
    for p in profile:
        a = getattr(p, ['x','y','z'][ax_a])
        b = getattr(p, ['x','y','z'][ax_b])
        pts_2d.append((a, b))

    # Check if the profile is concave BEFORE reversing winding.
    # The split must happen on the original winding to produce correct
    # non-overlapping sub-polygons. Reversing changes which vertex is
    # the reflex vertex, producing wrong splits.
    if _is_profile_concave(pts_2d):
        sub_profiles = _split_concave_profile(pts_2d)
        if len(sub_profiles) > 1:
            # Build each sub-profile as a separate brush
            brushes = []
            for sub_pts in sub_profiles:
                # Convert (x,y) tuples back to Coord-like objects
                sub_profile = [Coord(0,0,0) for _ in sub_pts]
                for i, (a, b) in enumerate(sub_pts):
                    setattr(sub_profile[i], ['x','y','z'][ax_a], a)
                    setattr(sub_profile[i], ['x','y','z'][ax_b], b)
                # Pass shear through to the recursive call (sub-prisms are
                # convex, so they take the normal code path which applies shear).
                sub_sides = prism(sub_profile, height, axis, material, shear=shear)
                sub_sides = _apply_translation_to_sides(sub_sides, origin)
                brushes.append(Brush(sides=sub_sides))
            # Apply rotation to each brush's sides
            if angle is not None:
                for b in brushes:
                    b.sides = _apply_translation_to_sides(
                        _apply_rotation_to_sides(b.sides, angle), origin)
            return brushes  # Return list[Brush] instead of list[Side]

    # Now safe to reverse winding for convex profiles (affects cap triangulation)
    area = 0.0
    n = len(pts_2d)
    for i in range(n):
        x1, y1 = pts_2d[i]
        x2, y2 = pts_2d[(i + 1) % n]
        area += (x2 - x1) * (y2 + y1)
    if area < 0:
        pts_2d.reverse()

    def to_3d(a, b, c):
        coords = [0.0, 0.0, 0.0]
        coords[ax_a] = a
        coords[ax_b] = b
        coords[ax_c] = c
        return coords

    bottom_3d = [to_3d(a, b, 0.0) for a, b in pts_2d]
    top_3d = [to_3d(a, b, height) for a, b in pts_2d]

    sides = []
    n = len(pts_2d)

    # Bottom cap — use ear clipping for concave polygons
    # (fan triangulation from vertex 0 only works for convex polygons)
    bottom_tris = _triangulate_polygon_2d(pts_2d)
    for tri in bottom_tris:
        p0 = bottom_3d[tri[0]]
        p1 = bottom_3d[tri[1]]
        p2 = bottom_3d[tri[2]]
        sides.append(make_side(p0[0],p0[1],p0[2], p1[0],p1[1],p1[2], p2[0],p2[1],p2[2], material))

    # Top cap — reverse winding for inward normal
    for tri in bottom_tris:
        p0 = top_3d[tri[0]]
        p1 = top_3d[tri[2]]
        p2 = top_3d[tri[1]]
        sides.append(make_side(p0[0],p0[1],p0[2], p1[0],p1[1],p1[2], p2[0],p2[1],p2[2], material))

    # Side walls
    for i in range(n):
        j = (i + 1) % n
        b0 = bottom_3d[i]
        b1 = bottom_3d[j]
        t1 = top_3d[j]
        t0 = top_3d[i]
        sides.append(make_side(b0[0],b0[1],b0[2], b1[0],b1[1],b1[2], t1[0],t1[1],t1[2], material))
        sides.append(make_side(b0[0],b0[1],b0[2], t1[0],t1[1],t1[2], t0[0],t0[1],t0[2], material))

    # Apply shear (before rotation)
    if shear is not None:
        sides = _apply_shear_to_sides(sides, shear)
    # Phase 5.2b: origin shifts the extrusion anchor so a text prism can sit
    # anywhere in the world (rotate first, then translate — translation
    # commutes with rotation only intrinsically, and "rotate about the
    # authored origin then move" is the intuitive semantics).
    return _apply_translation_to_sides(_apply_rotation_to_sides(sides, angle),
                                       origin)


def _slice_brush(brush: Brush, nx: float, ny: float, nz: float, d: float,
                 keep: str = "negative") -> Brush:
    """Slice a brush along a plane and keep one side.

    Shared implementation for clip_brush and bevel_brush (Phase A refactor).
    Takes a brush and a clip plane (nx, ny, nz, d where n·x + d ≤ 0 = interior),
    returns a new brush with the plane applied.

    Args:
        brush: the brush to slice.
        nx, ny, nz: clip plane normal (points away from kept side when keep="negative").
        d: clip plane offset (n·x + d = 0 is the plane).
        keep: 'negative' (keep n·x+d ≤ 0 side) or 'positive' (keep n·x+d ≥ 0 side).

    Returns a new Brush, or the original brush if the slice is degenerate.
    """
    import numpy as np
    from scipy.spatial import HalfspaceIntersection, ConvexHull

    halfspaces, centroid = _brush_to_halfspaces(brush)
    if halfspaces is None:
        return brush

    if keep == "negative":
        clip_hs = np.array([[nx, ny, nz, d]])
    elif keep == "positive":
        clip_hs = np.array([[-nx, -ny, -nz, -d]])
    else:
        raise ValueError(f"keep must be 'positive' or 'negative'")

    all_halfspaces = np.vstack([halfspaces, clip_hs])
    centroid_arr = np.array(centroid)

    # Check if centroid is strictly inside all halfspaces (not on boundary).
    # If it's on the boundary, use linprog to find a strictly interior point.
    margin = np.all(all_halfspaces[:, :3] @ centroid_arr + all_halfspaces[:, 3] < -1e-6)
    if not margin:
        from scipy.optimize import linprog
        c = np.zeros(3)
        A_ub = all_halfspaces[:, :3]
        b_ub = -all_halfspaces[:, 3]
        b_ub_margin = b_ub - 0.1
        res = linprog(c, A_ub=A_ub, b_ub=b_ub_margin, bounds=[(None, None)] * 3)
        if res.success:
            centroid_arr = res.x
        else:
            res = linprog(c, A_ub=A_ub, b_ub=b_ub, bounds=[(None, None)] * 3)
            if res.success:
                centroid_arr = res.x
            else:
                return brush

    try:
        hs_int = HalfspaceIntersection(all_halfspaces, centroid_arr)
    except Exception:
        return brush

    # HalfspaceIntersection emits a row for every plane triple, including
    # degenerate ones (parallel pairs) that solve to NaN — filter them out
    # before the vertex-based face reconstruction.
    verts = hs_int.intersections
    finite = np.isfinite(verts).all(axis=1)
    verts = verts[finite]

    # Preserve material from the original brush
    materials = [s.material for s in brush.sides if s.material]
    material = materials[0] if materials else "concrete/concretewall001a"

    # One face per unique plane equation, with sliver facets dropped, instead
    # of one small face per ConvexHull simplex.  When the clip plane grazes a
    # box edge (within decompiler/compiler rounding), the hull triangulation
    # emits a ~1e-2 HU sliver facet that no VMF plane quantum (0.25 HU) can
    # express; it survives as an extra plane and makes the recognition guard
    # reject an otherwise exact shape.
    eqs = []
    seen = set()
    for row in all_halfspaces:
        nx, ny, nz, d = (float(v) for v in row)
        ln = math.sqrt(nx * nx + ny * ny + nz * nz)
        if ln < 1e-12:
            continue
        ux, uy, uz, du = nx / ln, ny / ln, nz / ln, d / ln
        key = (round(ux, 6), round(uy, 6), round(uz, 6), round(du, 4))
        neg_key = (round(-ux, 6), round(-uy, 6), round(-uz, 6), round(-du, 4))
        if key in seen or neg_key in seen:
            continue
        seen.add(key)
        eqs.append(row)

    # Width = 2*area/diameter of the facet polygon on that plane.
    kept_eqs = []
    for eq in eqs:
        nx, ny, nz, d = eq
        ln = math.sqrt(nx * nx + ny * ny + nz * nz)
        if ln < 1e-9:
            kept_eqs.append(eq)
            continue
        n_unit = np.array([nx, ny, nz]) / ln
        dist = verts[:, 0] * nx + verts[:, 1] * ny + verts[:, 2] * nz + d
        on_plane = verts[np.abs(dist) < 1e-5]
        drop = False
        if len(on_plane) >= 3:
            try:
                if abs(n_unit[2]) < 0.9:
                    u = np.cross(n_unit, [0, 0, 1])
                else:
                    u = np.cross(n_unit, [0, 1, 0])
                u = u / np.linalg.norm(u)
                v = np.cross(n_unit, u)
                pts2 = np.stack([on_plane @ u, on_plane @ v], axis=1)
                fhull = ConvexHull(pts2)
                area = fhull.volume  # area for a 2D hull
                hv = on_plane[fhull.vertices]
                from scipy.spatial.distance import pdist
                dia = float(pdist(hv).max()) if len(hv) > 1 else 0.0
                if dia > 1e-6 and (2.0 * area / dia) < 0.05:
                    drop = True
            except Exception:
                drop = False  # cannot measure - keep the facet
        if not drop:
            kept_eqs.append(eq)

    sides = []
    for eq in kept_eqs:
        nx, ny, nz, d = eq
        # Find 3 vertices lying on (or very close to) this plane whose triple
        # is non-degenerate AT THE VMF'S WRITTEN PRECISION: the VMF rounds
        # plane coordinates to 6 significant digits, so two hull vertices that
        # differ below that (a ~1e-4 HU doublet near a noisy decompiled corner
        # is enough) collapse into identical plane points and the re-parsed
        # plane normal becomes NaN.  Accept a vertex only if it keeps the
        # triangle's area above the plane-quantum floor after that rounding.
        distances = np.abs(verts[:, 0] * nx + verts[:, 1] * ny +
                           verts[:, 2] * nz + d)
        sorted_idx = np.argsort(distances)
        cand = []
        for idx in sorted_idx:
            v = verts[idx]
            if not np.isfinite(v).all() or distances[idx] > 1e-4:
                break
            cand.append(v)
        # Greedy max-area plane triple. When the clip plane grazes a box
        # corner, the hull yields two vertices ~1e-4 HU apart at that
        # corner; taking the two closest vertices as p0/p1 made every later
        # candidate's cross product fall below the area floor, silently
        # dropping a LIVE face (the slicer then wrote an unbounded solid and
        # the recognition guard rejected an otherwise faithful claim).
        # Pick a well-separated base pair, then the third point maximizing
        # the triangle area.
        plane_pts = []
        if len(cand) >= 3:
            p0 = cand[0]
            p1 = max(cand[1:], key=lambda q: float(np.linalg.norm(q - p0)))
            best_a = -1.0
            best_v = None
            for q in cand:
                if q is p0 or q is p1:
                    continue
                area = float(np.linalg.norm(np.cross(p1 - p0, q - p0)))
                if area > best_a:
                    best_a, best_v = area, q
            # 2*triangle area; require >= the plane quantum squared
            if best_v is not None and best_a >= 0.125:
                plane_pts = [p0, p1, best_v]
        if len(plane_pts) < 3:
            # The plane has no real face on the hull (fewer than 3 finite
            # near-plane vertices, e.g. a redundant post-slice decoration):
            # skip it rather than inventing a face from synthetic points.
            continue
        # Re-check at the written precision (6 significant digits): if the
        # rounded triple is degenerate, swap in a farther vertex if one keeps
        # the area floor; otherwise skip the face.
        def _r6(c):
            return float(f"{c:.6g}")
        spread_found = False
        for idx2 in sorted_idx:
            if distances[idx2] > 1e-4 or not np.isfinite(verts[idx2]).all():
                continue
            if any(np.array_equal(verts[idx2], pp) for pp in plane_pts):
                continue
            v2 = np.array([_r6(c) for c in verts[idx2]])
            rp = [np.array([_r6(c) for c in pp]) for pp in plane_pts]
            a2 = rp[1] - rp[0]
            b2 = v2 - rp[1]
            if np.linalg.norm(np.cross(a2, b2)) >= 0.125:
                if not spread_found:
                    plane_pts[2] = v2
                spread_found = True
                break
        if not spread_found:
            a2 = np.array([_r6(c) for c in plane_pts[1]]) - \
                np.array([_r6(c) for c in plane_pts[0]])
            b2 = np.array([_r6(c) for c in plane_pts[2]]) - \
                np.array([_r6(c) for c in plane_pts[1]])
            if np.linalg.norm(np.cross(a2, b2)) < 0.125:
                continue
        p1, p2, p3 = plane_pts
        sides.append(Side(
            plane=Plane(
                Coord(float(p1[0]), float(p1[1]), float(p1[2])),
                Coord(float(p2[0]), float(p2[1]), float(p2[2])),
                Coord(float(p3[0]), float(p3[1]), float(p3[2])),
            ),
            material=material,
        ))
    return Brush(name=brush.name, sides=sides, func=brush.func, grid=brush.grid)


# ─── Private implementations (Phase A refactor: renamed from public) ────────
# These contain the actual logic. The public bevel/clip_brush/bevel_brush
# functions remain as thin wrappers for backward compatibility, and will
# become aliases for chamfer() in Phase B.

def _bevel_impl(min_coord, max_coord, edge: str, amount: float = 16.0,
                material="concrete/concretewall001a") -> list[Side]:
    """Create a box with one edge chamfered at 45 degrees.

    This is the implementation body of the bevel() helper. Renamed to _bevel_impl
    in Phase A so that bevel() can become a chamfer() alias in Phase B.
    """
    x1, y1, z1 = min_coord.x, min_coord.y, min_coord.z
    x2, y2, z2 = max_coord.x, max_coord.y, max_coord.z

    FACE_MAP = {
        'top': ('z', 1), 'bottom': ('z', -1),
        'north': ('y', 1), 'south': ('y', -1),
        'east': ('x', 1), 'west': ('x', -1),
        '+z': ('z', 1), '-z': ('z', -1),
        '+y': ('y', 1), '-y': ('y', -1),
        '+x': ('x', 1), '-x': ('x', -1),
    }
    parts = edge.lower().replace(' ', '').split('+')
    if len(parts) != 2 or parts[0] not in FACE_MAP or parts[1] not in FACE_MAP:
        raise ValueError(f"invalid edge selector: {edge!r}")
    f1 = FACE_MAP[parts[0]]
    f2 = FACE_MAP[parts[1]]
    if f1[0] == f2[0]:
        raise ValueError(f"edge must be on two different axes")

    edge_axis = {'x', 'y', 'z'} - {f1[0], f2[0]}
    edge_axis = edge_axis.pop()

    s1, s2 = f1[1], f2[1]
    signs = {f1[0]: s1, f2[0]: s2}

    def corner_at(x_sign, y_sign, z_sign):
        return (x2 if x_sign > 0 else x1, y2 if y_sign > 0 else y1, z2 if z_sign > 0 else z1)

    signs[edge_axis] = -1
    c1 = corner_at(signs.get('x', 0), signs.get('y', 0), signs.get('z', 0))
    signs[edge_axis] = 1
    c2 = corner_at(signs.get('x', 0), signs.get('y', 0), signs.get('z', 0))

    def shift_corner(c):
        cx, cy, cz = c
        for f, s in [(f1, s1), (f2, s2)]:
            if f[0] == 'x': cx -= s * amount
            elif f[0] == 'y': cy -= s * amount
            elif f[0] == 'z': cz -= s * amount
        return (cx, cy, cz)

    c1_shifted = shift_corner(c1)
    c2_shifted = shift_corner(c2)

    # The edge axis goes from c1 to c2 (or c1_shifted to c2_shifted).
    # The two face axes are f1[0] and f2[0].
    # For each of the 7 faces, we need 3-4 vertices in CCW order (viewed from outside).

    # Determine the range along the edge axis
    ea_idx = {'x': 0, 'y': 1, 'z': 2}[edge_axis]
    ea_min = min(c1[ea_idx], c2[ea_idx])
    ea_max = max(c1[ea_idx], c2[ea_idx])
    # And the shifted versions
    ea_min_s = min(c1_shifted[ea_idx], c2_shifted[ea_idx])
    ea_max_s = max(c1_shifted[ea_idx], c2_shifted[ea_idx])

    # For each axis, determine the "other" (non-edge) bounds
    # f1 axis: the face that's being trimmed (e.g. top = z=max)
    # f2 axis: the other face being trimmed (e.g. north = y=max)
    f1_idx = {'x': 0, 'y': 1, 'z': 2}[f1[0]]
    f2_idx = {'x': 0, 'y': 1, 'z': 2}[f2[0]]

    # f1 face value (original): s1>0 → max, s1<0 → min
    f1_val = x2 if f1[0] == 'x' and s1 > 0 else (x1 if f1[0] == 'x' else
             (y2 if f1[0] == 'y' and s1 > 0 else (y1 if f1[0] == 'y' else
             (z2 if s1 > 0 else z1))))
    f1_shifted_val = f1_val - s1 * amount

    f2_val = x2 if f2[0] == 'x' and s2 > 0 else (x1 if f2[0] == 'x' else
             (y2 if f2[0] == 'y' and s2 > 0 else (y1 if f2[0] == 'y' else
             (z2 if s2 > 0 else z1))))
    f2_shifted_val = f2_val - s2 * amount

    # The "other" bounds for each axis (the ones NOT on the beveled edge)
    axis_bounds = {
        'x': (x1, x2),
        'y': (y1, y2),
        'z': (z1, z2),
    }

    sides = []

    def add_quad(p1, p2, p3, p4, mat=material):
        """Add a quad face as 2 triangles (inward normals)."""
        sides.append(make_side(p1[0],p1[1],p1[2], p2[0],p2[1],p2[2], p3[0],p3[1],p3[2], mat))
        sides.append(make_side(p1[0],p1[1],p1[2], p3[0],p3[1],p3[2], p4[0],p4[1],p4[2], mat))

    # Build the 4 unchanged faces (the ones NOT on the beveled edge)
    # These are the faces whose normal axis is NOT f1 or f2.
    # Actually, ALL 6 original faces are potentially affected.
    # The 4 unchanged faces are: the ones opposite to f1 and f2 on each axis,
    # plus the 2 faces on the edge_axis.
    # Let me just build all 7 faces explicitly.

    # Face 1: f1 face (e.g. top) — MODIFIED, trimmed at the beveled edge
    # This face goes from the opposite side to the shifted value
    f1_opp_val = x1 if f1[0] == 'x' and s1 > 0 else (x2 if f1[0] == 'x' else
                 (y1 if f1[0] == 'y' and s1 > 0 else (y2 if f1[0] == 'y' else
                 (z1 if s1 > 0 else z2))))
    # The f1 face corners: 4 points at f1_val (or f1_shifted_val near the edge)
    # 2 corners away from edge (unchanged) + 2 shifted corners
    ea_lo, ea_hi = axis_bounds[edge_axis]
    f2_opp_val = x1 if f2[0] == 'x' and s2 > 0 else (x2 if f2[0] == 'x' else
                 (y1 if f2[0] == 'y' and s2 > 0 else (y2 if f2[0] == 'y' else
                 (z1 if s2 > 0 else z2))))

    def make_point(axis_vals):
        """Create a point from (x_val, y_val, z_val)."""
        return (axis_vals[0], axis_vals[1], axis_vals[2])

    # Build face vertices based on axis configuration
    # For top+north (f1=z+, f2=y+, edge=x):
    #   top face (z=f1_val): (x1,f2_opp,f1_val), (x2,f2_opp,f1_val), (x2,f2_shifted,f1_shifted), (x1,f2_shifted,f1_shifted)
    #   north face (y=f2_val): (x1,f2_val,z1), (x2,f2_val,z1), (x2,f2_val,f1_shifted), (x1,f2_val,f1_shifted)
    #   Wait, north face: y=f2_val, z goes from z1 to f1_shifted_val
    #   north face: (ea_lo,f2_val,f1_opp), (ea_hi,f2_val,f1_opp), (ea_hi,f2_val,f1_shifted), (ea_lo,f2_val,f1_shifted)

    # Generic face builder: given a fixed axis+value, and the 2 varying axes with their ranges
    def add_face(fixed_axis, fixed_val, var1_axis, var1_lo, var1_hi, var2_axis, var2_lo, var2_hi, mat=material):
        """Add a quad face. var1 varies from lo to hi, var2 varies from lo to hi."""
        axes = {'x': 0, 'y': 1, 'z': 2}
        fa = axes[fixed_axis]
        v1a = axes[var1_axis]
        v2a = axes[var2_axis]
        p1 = [0,0,0]; p1[fa] = fixed_val; p1[v1a] = var1_lo; p1[v2a] = var2_lo
        p2 = [0,0,0]; p2[fa] = fixed_val; p2[v1a] = var1_hi; p2[v2a] = var2_lo
        p3 = [0,0,0]; p3[fa] = fixed_val; p3[v1a] = var1_hi; p3[v2a] = var2_hi
        p4 = [0,0,0]; p4[fa] = fixed_val; p4[v1a] = var1_lo; p4[v2a] = var2_hi
        add_quad(tuple(p1), tuple(p2), tuple(p3), tuple(p4), mat)

    # The 3 axes
    all_axes = ['x', 'y', 'z']
    # Face 1: f1 face (modified — uses shifted values near the edge)
    f1_opp = f1_opp_val
    add_face(f1[0], f1_val, edge_axis, ea_lo, ea_hi, f2[0], f2_opp_val, f2_shifted_val)
    # Face 2: f2 face (modified — uses shifted values near the edge)
    f1_opp2 = x1 if f1[0] == 'x' and s1 > 0 else (x2 if f1[0] == 'x' else
               (y1 if f1[0] == 'y' and s1 > 0 else (y2 if f1[0] == 'y' else
               (z1 if s1 > 0 else z2))))
    add_face(f2[0], f2_val, edge_axis, ea_lo, ea_hi, f1[0], f1_opp2, f1_shifted_val)
    # Face 3: opposite of f1 (unchanged)
    add_face(f1[0], f1_opp_val, edge_axis, ea_lo, ea_hi, f2[0], axis_bounds[f2[0]][0], axis_bounds[f2[0]][1])
    # Face 4: opposite of f2 (unchanged)
    add_face(f2[0], f2_opp_val, edge_axis, ea_lo, ea_hi, f1[0], axis_bounds[f1[0]][0], axis_bounds[f1[0]][1])
    # Face 5: edge_axis face 1 (unchanged)
    add_face(edge_axis, ea_lo, f1[0], axis_bounds[f1[0]][0], axis_bounds[f1[0]][1], f2[0], axis_bounds[f2[0]][0], axis_bounds[f2[0]][1])
    # Face 6: edge_axis face 2 (unchanged)
    add_face(edge_axis, ea_hi, f1[0], axis_bounds[f1[0]][0], axis_bounds[f1[0]][1], f2[0], axis_bounds[f2[0]][0], axis_bounds[f2[0]][1])
    # Face 7: CHAMFER face — the new 45° face.
    #
    # The chamfer face connects SINGLY-shifted corners:
    #   - 2 corners on f1's face (at f1_val, with f2 shifted by amount)
    #   - 2 corners on f2's face (at f2_val, with f1 shifted by amount)
    #
    # The OLD code used doubly-shifted corners (c1_shifted, c2_shifted) which
    # land at the OPPOSITE corner of the box — producing a chamfer face on
    # the WRONG corner. The singly-shifted approach places the chamfer face
    # correctly at the specified corner.
    ea_i = {'x': 0, 'y': 1, 'z': 2}[edge_axis]
    f1_i = {'x': 0, 'y': 1, 'z': 2}[f1[0]]
    f2_i = {'x': 0, 'y': 1, 'z': 2}[f2[0]]

    def chamfer_corner(ea_val, face_axis, face_val, other_val):
        p = [0.0, 0.0, 0.0]
        p[ea_i] = ea_val
        p[face_axis] = face_val
        other_i = 3 - ea_i - face_axis
        p[other_i] = other_val
        return tuple(p)

    ca1 = chamfer_corner(ea_lo, f1_i, f1_val, f2_shifted_val)
    ca2 = chamfer_corner(ea_hi, f1_i, f1_val, f2_shifted_val)
    cb1 = chamfer_corner(ea_hi, f2_i, f2_val, f1_shifted_val)
    cb2 = chamfer_corner(ea_lo, f2_i, f2_val, f1_shifted_val)

    add_quad(ca1, ca2, cb1, cb2)

    return sides


# ─── Public wrapper functions (Phase A: thin wrappers for backward compat) ──

def bevel(min_coord, max_coord, edge: str, amount: float = 16.0,
          material="concrete/concretewall001a") -> list[Side]:
    """Create a box with a 45° chamfer on one edge.

    Usage:
        bevel((0 0 0) (128 128 128), "top+north", 32)
    """
    return chamfer(min_coord, max_coord, edge, amount, material, angle=45)


def _clip_brush_impl(brush: Brush, point, normal,
                     keep: str = "negative", material=None) -> Brush:
    """Slice a brush along an arbitrary plane and keep one side.

    Implementation body of clip_brush(). Renamed in Phase A so clip_brush()
    can become a chamfer() alias in Phase B.
    """
    nx, ny, nz = normal.x, normal.y, normal.z
    d = -(nx * point.x + ny * point.y + nz * point.z)

    result = _slice_brush(brush, nx, ny, nz, d, keep)

    # Apply material override if specified
    if material is not None and result is not brush:
        for side in result.sides:
            side.material = material

    return result


def clip_brush(brush: Brush, point, normal,
               keep: str = "negative", material=None) -> Brush:
    """Clip a brush by a plane.

    Usage:
        clip(ref("my_box"), (64 64 32), (0 0 1), "negative")
    """
    return chamfer(brush, point, normal, keep, material)


def _bevel_brush_impl(brush: Brush, edge: str, amount: float = 16.0,
                      material=None) -> Brush:
    """Apply a 45° chamfer to one edge of an existing brush.

    Implementation body of bevel_brush(). Renamed in Phase A so bevel_brush()
    can become a chamfer() alias in Phase B.
    """
    # Parse the edge specifier
    FACE_MAP = {
        'top': ('z', 1), 'bottom': ('z', -1),
        'north': ('y', 1), 'south': ('y', -1),
        'east': ('x', 1), 'west': ('x', -1),
        '+z': ('z', 1), '-z': ('z', -1),
        '+y': ('y', 1), '-y': ('y', -1),
        '+x': ('x', 1), '-x': ('x', -1),
    }
    parts = edge.lower().replace(' ', '').split('+')
    if len(parts) != 2 or parts[0] not in FACE_MAP or parts[1] not in FACE_MAP:
        raise ValueError(f"invalid edge selector: {edge!r}")
    f1 = FACE_MAP[parts[0]]
    f2 = FACE_MAP[parts[1]]
    if f1[0] == f2[0]:
        raise ValueError(f"edge must be on two different axes")

    # Compute the brush's AABB from its sides
    xs, ys, zs = [], [], []
    for side in brush.sides:
        if not side.plane:
            continue
        for p in (side.plane.p1, side.plane.p2, side.plane.p3):
            xs.append(p.x); ys.append(p.y); zs.append(p.z)
    if not xs:
        return brush
    bx_min, by_min, bz_min = min(xs), min(ys), min(zs)
    bx_max, by_max, bz_max = max(xs), max(ys), max(zs)

    # Compute the bevel plane normal
    axis_idx = {'x': 0, 'y': 1, 'z': 2}
    normal = [0.0, 0.0, 0.0]
    normal[axis_idx[f1[0]]] = f1[1]
    normal[axis_idx[f2[0]]] = f2[1]

    # The bevel plane passes through the shifted corner
    edge_axis = {'x', 'y', 'z'} - {f1[0], f2[0]}
    edge_axis = edge_axis.pop()
    bounds = {'x': (bx_min, bx_max), 'y': (by_min, by_max), 'z': (bz_min, bz_max)}
    point = [0.0, 0.0, 0.0]
    point[axis_idx[edge_axis]] = (bounds[edge_axis][0] + bounds[edge_axis][1]) / 2
    f1_val = bounds[f1[0]][1] if f1[1] > 0 else bounds[f1[0]][0]
    f2_val = bounds[f2[0]][1] if f2[1] > 0 else bounds[f2[0]][0]
    point[axis_idx[f1[0]]] = f1_val - f1[1] * amount
    point[axis_idx[f2[0]]] = f2_val - f2[1] * amount

    nx, ny, nz = normal
    d = -(nx * point[0] + ny * point[1] + nz * point[2])

    result = _slice_brush(brush, nx, ny, nz, d, "negative")

    # Apply material override if specified
    if material is not None and result is not brush:
        for side in result.sides:
            side.material = material

    return result


def bevel_brush(brush: Brush, edge: str, amount: float = 16.0,
                material=None) -> Brush:
    """Apply a 45° chamfer to one edge of an existing brush.

    Usage:
        bevel_brush(ref("my_box"), "top+north", 32)
    """
    return chamfer(brush, edge, amount, material, angle=45)


# ─── Unified chamfer() helper (Phase B: additive, no removals) ─────────────
# chamfer() subsumes bevel(), clip_brush(), and bevel_brush() into a single
# helper that accepts both edge-selector and point+normal plane specs.
#
# Syntax (4 forms):
#   chamfer((min) (max), "edge", amount)                 → create box + 45° chamfer
#   chamfer((min) (max), "edge", amount, angle=N)        → create box + angled chamfer
#   chamfer((min) (max), (point), (normal))              → create box + arbitrary clip
#   chamfer(ref("src"), "edge", amount)                  → chamfer existing brush
#   chamfer(ref("src"), (point), (normal))               → clip existing brush
#
# Form detection: first arg is Coord → create box; first arg is Brush → transform.
# Second arg is str → edge selector; second arg is Coord → point+normal.

def chamfer(*args, keep="negative", material=None, angle=None):
    """Unified chamfer/clip transform.

    Subsumes bevel(), clip_brush(), and bevel_brush() into a single helper.
    Form detection is based on argument types:
      - args[0] is Coord pair → create new box from (min, max)
      - args[0] is Brush → transform existing brush
      - args[1] is str → edge selector form ("top+north", amount)
      - args[1] is Coord → point+normal form ((point), (normal))

    Args (edge selector form):
        chamfer((min) (max), "edge", amount, material="...", angle=45)
        chamfer(ref("src"), "edge", amount, material="...", angle=45)

    Args (point+normal form):
        chamfer((min) (max), (point), (normal), keep="negative", material="...")
        chamfer(ref("src"), (point), (normal), keep="negative", material="...")

    Returns:
        list[Side] when creating a new box (for use inside brush blocks)
        Brush when transforming an existing brush (for use at top level)
    """
    if len(args) < 2:
        raise ValueError("chamfer() needs at least 2 arguments")

    source = args[0]

    # Detect form: create-new-box vs transform-existing
    if isinstance(source, Coord):
        # Create-new-box form: args = (min, max, ...)
        if len(args) < 3:
            raise ValueError("chamfer((min)(max), ...) needs min and max")
        min_coord = args[0]
        max_coord = args[1]
        rest = args[2:]
        source_is_box = True
    elif isinstance(source, Brush):
        # Transform-existing form: args = (brush, ...)
        brush = args[0]
        rest = args[1:]
        source_is_box = False
    else:
        raise TypeError(f"chamfer() first arg must be Coord or Brush, got {type(source).__name__}")

    if not rest:
        raise ValueError("chamfer() needs plane specification (edge selector or point+normal)")

    # Detect plane form: edge selector vs point+normal
    if isinstance(rest[0], str):
        # Edge selector form: ("top+north", amount)
        edge = rest[0]
        amount = rest[1] if len(rest) > 1 else 16.0
        # Override material/angle from kwargs
        mat = material if material is not None else "concrete/concretewall001a"
        ang = angle if angle is not None else 45.0

        if source_is_box:
            if abs(ang - 45.0) < 0.01:
                # Standard 45° bevel — use direct construction
                return _bevel_impl(min_coord, max_coord, edge, amount, mat)
            else:
                # Non-45° chamfer — create box then apply angled slice
                from mapdsl.frontend.ast_nodes import Brush as Brush2
                box_sides = box(min_coord, max_coord, mat)
                box_brush = Brush2(sides=box_sides)
                result = _bevel_brush_impl_angle(box_brush, edge, amount, ang, mat)
                return result.sides
        else:
            if abs(ang - 45.0) < 0.01:
                return _bevel_brush_impl(brush, edge, amount, mat)
            else:
                return _bevel_brush_impl_angle(brush, edge, amount, ang, mat)

    elif isinstance(rest[0], Coord):
        # Point+normal form: ((point), (normal))
        point = rest[0]
        if len(rest) < 2 or not isinstance(rest[1], Coord):
            raise ValueError("chamfer() point+normal form needs (point) and (normal)")
        normal_coord = rest[1]

        if source_is_box:
            # Create box then clip
            from mapdsl.frontend.ast_nodes import Brush as Brush2
            box_sides = box(min_coord, max_coord,
                            material if material else "concrete/concretewall001a")
            box_brush = Brush2(sides=box_sides)
            result = _clip_brush_impl(box_brush, point, normal_coord, keep, material)
            return result.sides
        else:
            return _clip_brush_impl(brush, point, normal_coord, keep, material)
    else:
        raise TypeError(f"chamfer() plane spec must be str (edge) or Coord (point), got {type(rest[0]).__name__}")


def _bevel_brush_impl_angle(brush: Brush, edge: str, amount: float = 16.0,
                            angle_deg: float = 45.0, material=None) -> Brush:
    """Apply a chamfer at a non-45° angle to one edge of an existing brush.

    Extends _bevel_brush_impl to support arbitrary chamfer angles.
    For 45°, this is equivalent to _bevel_brush_impl.
    """
    import math

    # Parse the edge specifier
    FACE_MAP = {
        'top': ('z', 1), 'bottom': ('z', -1),
        'north': ('y', 1), 'south': ('y', -1),
        'east': ('x', 1), 'west': ('x', -1),
        '+z': ('z', 1), '-z': ('z', -1),
        '+y': ('y', 1), '-y': ('y', -1),
        '+x': ('x', 1), '-x': ('x', -1),
    }
    parts = edge.lower().replace(' ', '').split('+')
    if len(parts) != 2 or parts[0] not in FACE_MAP or parts[1] not in FACE_MAP:
        raise ValueError(f"invalid edge selector: {edge!r}")
    f1 = FACE_MAP[parts[0]]
    f2 = FACE_MAP[parts[1]]
    if f1[0] == f2[0]:
        raise ValueError(f"edge must be on two different axes")

    # Compute the brush's AABB
    xs, ys, zs = [], [], []
    for side in brush.sides:
        if not side.plane:
            continue
        for p in (side.plane.p1, side.plane.p2, side.plane.p3):
            xs.append(p.x); ys.append(p.y); zs.append(p.z)
    if not xs:
        return brush
    bx_min, by_min, bz_min = min(xs), min(ys), min(zs)
    bx_max, by_max, bz_max = max(xs), max(ys), max(zs)

    # Compute the chamfer plane normal at the given angle.
    # The angle is measured from face 1's normal toward face 2's normal.
    # At 45°, the normal has equal components on both axes.
    # At angle θ, face 1 inset = amount, face 2 inset = amount * tan(θ).
    axis_idx = {'x': 0, 'y': 1, 'z': 2}
    rad = math.radians(angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)

    normal = [0.0, 0.0, 0.0]
    normal[axis_idx[f1[0]]] = f1[1] * cos_a
    normal[axis_idx[f2[0]]] = f2[1] * sin_a

    # The chamfer plane passes through the shifted corner
    edge_axis = {'x', 'y', 'z'} - {f1[0], f2[0]}
    edge_axis = edge_axis.pop()
    bounds = {'x': (bx_min, bx_max), 'y': (by_min, by_max), 'z': (bz_min, bz_max)}
    point = [0.0, 0.0, 0.0]
    point[axis_idx[edge_axis]] = (bounds[edge_axis][0] + bounds[edge_axis][1]) / 2
    f1_val = bounds[f1[0]][1] if f1[1] > 0 else bounds[f1[0]][0]
    f2_val = bounds[f2[0]][1] if f2[1] > 0 else bounds[f2[0]][0]
    point[axis_idx[f1[0]]] = f1_val - f1[1] * amount
    point[axis_idx[f2[0]]] = f2_val - f2[1] * amount * math.tan(rad)

    # Normalize the normal
    n_mag = math.sqrt(sum(c*c for c in normal))
    if n_mag < 1e-9:
        return brush
    nx, ny, nz = normal[0]/n_mag, normal[1]/n_mag, normal[2]/n_mag
    d = -(nx * point[0] + ny * point[1] + nz * point[2])

    result = _slice_brush(brush, nx, ny, nz, d, "negative")

    if material is not None and result is not brush:
        for side in result.sides:
            side.material = material

    return result


# ─── Helper registry ─────────────────────────────────────────────────────────

HELPERS = {
    # Shape generators (return list[Side] or list[Brush])
    "box": box,
    "cube": cube,
    "wedge": wedge,
    "cylinder": cylinder,
    "stairs": stairs,
    "hollow": hollow,
    "polyhedron": polyhedron,
    "extrude": extrude,
    "revolve": revolve,
    "arch": arch,
    "angled_wall": angled_wall,
    "prism": prism,
    "frustum": frustum,
    "bevel": bevel,
    "chamfer": chamfer,  # Phase B: unified chamfer/clip/bevel_brush
    # Brush transforms (take Brush, return Brush or list[Brush])
    "translate": translate_brush,
    "mirror": mirror_brush,
    "array": array_brush,
    "rotate": rotate_brush,
    "scale": scale_brush,
    "shear": shear_brush,
    "clip": clip_brush,
    "bevel_brush": bevel_brush,
    # CSG operations (return list[Brush])
    "subtract": subtract_brushes,
    "intersect": intersect_brushes,
    "union": union_brushes,
    "hull": hull_brushes,
}
