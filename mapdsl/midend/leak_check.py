"""VBSP-style leak check on a MapDSL AST (before compilation).

A Source map "leaks" when the void outside the map can reach an entity (or the
play space).  VBSP decides this on the BSP tree; this is a bounded grid flood
fill over the world brushes, which is enough to catch it before you spend a
compile on it:

* world brushes (not ``func_detail``) are solid;
* flood from the outside of the expanded world AABB;
* a leak is reported if the flood reaches an entity origin or, in a map with
  no entities, any cell inside the world AABB.

The result includes a coarse path from the outside to the leak so the report
points at a wall gap instead of just saying "leaked".
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np

_EPS = 1e-3
# How many cells of padding around the world AABB the flood starts from.
_MARGIN_CELLS = 2


@dataclass
class LeakResult:
    """Outcome of a leak check."""

    leaked: bool
    path: list = field(default_factory=list)      # world-space waypoints
    entity: str | None = None                     # entity reached, if any
    cell_size: float = 0.0
    cells: int = 0
    reason: str = ""


@dataclass
class _Solid:
    """A brush preprocessed for point-inside tests."""

    planes: list          # [(nx, ny, nz, d)] outward, unit normal
    lo: np.ndarray
    hi: np.ndarray


def _to_solid(brush) -> _Solid | None:
    sides = [s for s in getattr(brush, "sides", ()) if getattr(s, "plane", None)]
    if len(sides) < 4:
        return None
    pts = []
    for s in sides:
        for p in (s.plane.p1, s.plane.p2, s.plane.p3):
            pts.append((float(p.x), float(p.y), float(p.z)))
    centroid = np.mean(np.array(pts), axis=0)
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
        if float(np.dot(n, centroid - p1)) > 0:   # points inward -> flip
            n = -n
        planes.append((float(n[0]), float(n[1]), float(n[2]), float(np.dot(n, p1))))
    if len(planes) < 4:
        return None
    arr = np.array(pts)
    return _Solid(planes=planes, lo=arr.min(axis=0), hi=arr.max(axis=0))


def _entity_origin(ent) -> tuple | None:
    for kv in getattr(ent, "keyvalues", ()) or ():
        if kv.key == "origin":
            try:
                parts = [float(v) for v in kv.value.split()]
            except (TypeError, ValueError):
                return None
            if len(parts) == 3:
                return tuple(parts)
    return None


def _entity_label(ent) -> str:
    return getattr(ent, "name", None) or getattr(ent, "classname", "entity")


def _check_leaks_part1(
    nx,
    ny,
    nz,
    push,
    q,
    flat,
    solid,
    visited,
    parent,
    seed_map,
    outside,
    cell,
    lo,
    origin,
    hi,
):
    for ix in range(nx):
        for iy in range(ny):
            for iz in (0, nz - 1):
                push(ix, iy, iz)
        for iz in range(nz):
            for iy in (0, ny - 1):
                push(ix, iy, iz)
    for iy in range(ny):
        for iz in range(nz):
            for ix in (0, nx - 1):
                push(ix, iy, iz)

    while q:
        ix, iy, iz = q.popleft()
        base = flat(ix, iy, iz)
        for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0),
                          (0, -1, 0), (0, 0, 1), (0, 0, -1)):
            jx, jy, jz = ix + dx, iy + dy, iz + dz
            if not (0 <= jx < nx and 0 <= jy < ny and 0 <= jz < nz):
                continue
            if solid[jx, jy, jz] or visited[jx, jy, jz]:
                continue
            visited[jx, jy, jz] = True
            parent[flat(jx, jy, jz)] = base
            q.append((jx, jy, jz))

    reached = None
    entity = None
    for idx, label in seed_map.items():
        if visited[idx]:
            reached = idx
            entity = label
            break

    if reached is None and outside:
        return (1, LeakResult(leaked=True, path=[], entity=outside[0],
                          cell_size=cell, cells=int(nx * ny * nz),
                          reason="entity lies outside the world bounds"))

    if reached is None and not seed_map:
        # No entities: a leak is the void reaching the world's own interior.
        # Cell centres strictly inside the AABB (the ceil/floor bounds include
        # a boundary layer that is legitimately outside the world).
        i0 = max(0, int(np.ceil((lo[0] - origin[0]) / cell - 0.5)))
        i1 = min(nx - 1, int(np.floor((hi[0] - origin[0]) / cell - 0.5)))
        j0 = max(0, int(np.ceil((lo[1] - origin[1]) / cell - 0.5)))
        j1 = min(ny - 1, int(np.floor((hi[1] - origin[1]) / cell - 0.5)))
        k0 = max(0, int(np.ceil((lo[2] - origin[2]) / cell - 0.5)))
        k1 = min(nz - 1, int(np.floor((hi[2] - origin[2]) / cell - 0.5)))
        inner = visited[i0:i1 + 1, j0:j1 + 1, k0:k1 + 1]
        if inner.any():
            local = np.argwhere(inner)[0]
            reached = (i0 + int(local[0]), j0 + int(local[1]), k0 + int(local[2]))

    if reached is None:
        return (1, LeakResult(leaked=False, cell_size=cell,
                          cells=int(nx * ny * nz), reason="sealed"))

    # Walk the parent chain back to the outer boundary.
    chain = []
    cur = flat(*reached)
    while cur != -1:
        iz = cur % nz
        iy = (cur // nz) % ny
        ix = cur // (ny * nz)
        chain.append((ix, iy, iz))
        cur = int(parent[cur])
    chain.reverse()
    return (0, None, entity, chain)


def check_leaks(brushes, entities=(), *, cell_size: float | None = None,
                max_cells: int = 4_000_000) -> LeakResult:
    """Flood-fill the void around the world and report whether it gets inside.

    ``brushes`` are MapDSL AST brushes; ``entities`` supply the points a leak
    must reach.  ``cell_size`` defaults to a size that keeps the grid under
    ``max_cells`` (never below 16 HU).
    """
    solid_shapes = [_to_solid(b) for b in brushes
                    if getattr(b, "func", None) != "detail"]
    solid_shapes = [s for s in solid_shapes if s is not None]
    if not solid_shapes:
        return LeakResult(leaked=True, reason="no sealing world brushes")

    lo = np.min([s.lo for s in solid_shapes], axis=0)
    hi = np.max([s.hi for s in solid_shapes], axis=0)
    extents = hi - lo
    max_dim = max(float(extents.max()), 1.0)
    if cell_size is None:
        # Keep the grid bounded; 16 HU is the finest default.
        cell_size = max(16.0, max_dim / 150.0)
    cell = float(cell_size)

    origin = lo - _MARGIN_CELLS * cell
    dims = np.ceil((extents + 2 * _MARGIN_CELLS * cell) / cell).astype(int) + 1
    nx, ny, nz = (int(d) for d in dims)
    if nx * ny * nz > max_cells:
        scale = (nx * ny * nz / max_cells) ** (1.0 / 3.0)
        cell *= scale
        origin = lo - _MARGIN_CELLS * cell
        dims = np.ceil((extents + 2 * _MARGIN_CELLS * cell) / cell).astype(int) + 1
        nx, ny, nz = (int(d) for d in dims)

    solid = np.zeros((nx, ny, nz), dtype=bool)
    xs = origin[0] + (np.arange(nx) + 0.5) * cell
    ys = origin[1] + (np.arange(ny) + 0.5) * cell
    zs = origin[2] + (np.arange(nz) + 0.5) * cell

    for shape in solid_shapes:
        i0 = max(0, int(np.floor((shape.lo[0] - origin[0]) / cell)))
        i1 = min(nx - 1, int(np.ceil((shape.hi[0] - origin[0]) / cell)))
        j0 = max(0, int(np.floor((shape.lo[1] - origin[1]) / cell)))
        j1 = min(ny - 1, int(np.ceil((shape.hi[1] - origin[1]) / cell)))
        k0 = max(0, int(np.floor((shape.lo[2] - origin[2]) / cell)))
        k1 = min(nz - 1, int(np.ceil((shape.hi[2] - origin[2]) / cell)))
        if i0 > i1 or j0 > j1 or k0 > k1:
            continue
        yy, zz = np.meshgrid(ys[j0:j1 + 1], zs[k0:k1 + 1], indexing="ij")
        for ix in range(i0, i1 + 1):
            inside = np.ones(yy.shape, dtype=bool)
            for nxc, nyc, nzc, d in shape.planes:
                inside &= (nxc * xs[ix] + nyc * yy + nzc * zz) <= d + _EPS
                if not inside.any():
                    break
            if inside.any():
                solid[ix, j0:j1 + 1, k0:k1 + 1] |= inside

    # Entity seed cells (an origin inside a solid is not in the void).
    seeds = []
    outside = []
    for ent in entities:
        org = _entity_origin(ent)
        if org is None:
            continue
        idx = tuple(int(np.floor((org[i] - origin[i]) / cell)) for i in range(3))
        if not (0 <= idx[0] < nx and 0 <= idx[1] < ny and 0 <= idx[2] < nz):
            # Outside the grid built from the brushes: it is in the void.
            outside.append(_entity_label(ent))
            continue
        if solid[idx]:
            continue
        seeds.append((idx, _entity_label(ent)))
    seed_map = {idx: label for idx, label in seeds}

    visited = np.zeros_like(solid)
    parent = np.full(nx * ny * nz, -1, dtype=np.int64)

    def flat(ix, iy, iz):
        return (ix * ny + iy) * nz + iz

    q = deque()

    def push(ix, iy, iz):
        if solid[ix, iy, iz] or visited[ix, iy, iz]:
            return
        visited[ix, iy, iz] = True
        q.append((ix, iy, iz))

    _extract_result = _check_leaks_part1(nx, ny, nz, push, q, flat, solid, visited, parent, seed_map, outside, cell, lo, origin, hi)
    if _extract_result[0] == 1:
        return _extract_result[1]
    entity = _extract_result[2]
    chain = _extract_result[3]
    if len(chain) > 12:
        step = len(chain) / 12.0
        chain = [chain[int(i * step)] for i in range(12)] + [chain[-1]]
    path = [tuple(round(float(origin[i] + (c[i] + 0.5) * cell), 1)
                  for i in range(3)) for c in chain]

    return LeakResult(leaked=True, path=path, entity=entity, cell_size=cell,
                      cells=int(nx * ny * nz), reason="void reaches the interior")


def format_leak(result: LeakResult, source: str = "") -> str:
    """Human-readable one-block report."""
    if not result.leaked:
        return (f"No leak: {source} is sealed "
                f"({result.cells:,} cells at {result.cell_size:.0f} HU).")
    where = f" at entity {result.entity!r}" if result.entity else ""
    lines = [f"LEAK: the void reaches the map interior{where} ({source})."]
    if result.path:
        pts = " -> ".join(f"({p[0]} {p[1]} {p[2]})" for p in result.path)
        lines.append(f"  path from outside: {pts}")
    lines.append("  Seal the gap, or use `skybox = auto` if an open sky is intended.")
    return "\n".join(lines)
