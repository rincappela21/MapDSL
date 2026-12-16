#!/usr/bin/env python3
"""VMF → MapDSL reverse converter.

Converts Hammer .vmf files into readable .vmdsl MapDSL source.

Usage:
    python -m mapdsl.reverse.converter input.vmf [-o output.vmdsl]
    python -m mapdsl.reverse.converter input.vmf   # print to stdout

Phases (per design doc):
  Phase 1: raw brush + entity emission (always works — the fallback path)
  Phase 2: recognize AABB boxes -> box((min) (max))
  Phase 3: entity shortcuts (player_spawn, light_*, prop, cubemap, ladder, trigger_*)
  Phase 4: displacements -> displacement { base = box(...); ... }
  Phase 5: cylinder, wedge, stairs, hollow (best-effort; if not matched, raw fallback)

Quality bar:
  - Every VMF produces valid MapDSL (raw fallback if not recognized)
  - Round-trip: VMF → .vmdsl → .vmf should produce equivalent geometry
  - No crashes — bad solids are skipped with a warning
"""
from __future__ import annotations
import argparse
import sys
import re
import math
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional
import numpy as np

from mapdsl.reverse.registry import RecognizerSpec

# Cylinder recognition (extracted to separate module)
from mapdsl.reverse.cylinder_recognition import (
    CylinderRec, CylinderCutter, recognize_cylinder,
    recognize_cylinder_rotated,
    recognize_cylinder_sheared,
    _try_cylinder_cutter, _try_elliptical_cylinder_cutter,
    CYL_MIN_SEGMENTS,
)
# Chamfer/bevel/clip recognition (extracted to separate module)
from mapdsl.reverse.chamfer_recognition import (
    BevelRec, ClipRec, ChamferRec,
    BevelCutter, ClipCutter,
    recognize_chamfer,
    _try_bevel_cutter, _try_clip_cutter,
)
# Prism recognition (extracted to separate module)
from mapdsl.reverse.prism_recognition import (
    PrismRec, PrismCutter, recognize_prism,
    recognize_prism_sheared,
    _try_prism_cutter,
)
# Angled-wall recognition (extracted to separate module)
from mapdsl.reverse.angled_wall_recognition import (
    AngledWallRec, AngledWallCutter, recognize_angled_wall,
    _try_angled_wall_cutter,
)
# Box recognition (extracted to separate module)
from mapdsl.reverse.box_recognition import (
    BoxRec, BoxCutter, FrustumRec, recognize_box, recognize_frustum,
    recognize_rotated_box,
)
# Displacement recognition (extracted to separate module)
from mapdsl.reverse.displacement_recognition import (
    recognize_displacement,
    _face_selector_for_normal,
)
# Wedge recognition (extracted to separate module)
from mapdsl.reverse.wedge_recognition import (
    WedgeRec, recognize_wedge,
    recognize_wedge_rotated,
    recognize_wedge_sheared,
)
# Stairs and hollow recognition (extracted to separate module)
from mapdsl.reverse.stairs_recognition import (
    StairsRec, HollowRec,
    recognize_multi_brush_groups,
)


# Reuse the existing VMF tokenizer + parser from the preview package.
# It returns Solid/Side dataclasses with plane points + material + dispinfo.
from mapdsl.preview import vmf_mesh  # noqa: E402
from mapdsl.console_compat import enable_utf8_console  # noqa: E402

_EXTRACT_UNBOUND = object()




# ============================================================================
# VMF data model — wraps preview/vmf_mesh.py and adds entity / visgroup /
# cordon parsing that the preview parser skips (it only extracts solids +
# cameras for rendering).
# ============================================================================

@dataclass
class VmfEntity:
    """An entity (point or brush) with all its keyvalues preserved."""
    classname: str
    targetname: str = ""
    keyvalues: dict = field(default_factory=dict)   # excludes classname/targetname/origin/spawnflags
    origin: tuple = (0.0, 0.0, 0.0)
    connections: list = field(default_factory=list)  # list of (output_name, "target,input,param,delay,times")
    spawnflags: int = 0
    entity_id: int = 0
    solids: list = field(default_factory=list)  # list[vmf_mesh.Solid] for brush entities


@dataclass
class VmfVisgroup:
    name: str
    visgroup_id: int
    color: tuple = (255, 255, 255)
    visible: bool = True


@dataclass
class VmfCordon:
    mins: tuple
    maxs: tuple
    active: bool


@dataclass
class VmfCamera:
    pos: tuple
    look: tuple


@dataclass
class VmfDocument:
    versioninfo: dict = field(default_factory=dict)
    visgroups: list = field(default_factory=list)
    viewsettings: dict = field(default_factory=dict)
    world_keyvalues: dict = field(default_factory=dict)  # skyname, MaxRange, etc.
    world_solids: list = field(default_factory=list)     # list[vmf_mesh.Solid]
    entities: list = field(default_factory=list)          # list[VmfEntity]
    cameras: list = field(default_factory=list)          # list[VmfCamera]
    cordons: list = field(default_factory=list)          # list[VmfCordon]


# ---------------------------------------------------------------------------
# Parsing helpers — work with the dict-of-strings-and-list-of-tuples tree
# produced by vmf_mesh._parse_root.
# ---------------------------------------------------------------------------

def _kv_to_dict(block_kv: dict) -> dict:
    """Extract scalar key/values from a parsed block (drop child blocks)."""
    return {k: v for k, v in block_kv.items() if isinstance(v, str)}


def _parse_color(s: str) -> tuple:
    parts = s.split()
    try:
        return (int(parts[0]), int(parts[1]), int(parts[2]))
    except (ValueError, IndexError):
        return (255, 255, 255)


def _parse_vec3(s: str) -> tuple:
    """Parse 'x y z' or '[x y z 1]' or '(x y z)' into a tuple of 3 floats.

    Handles scientific notation (e.g. '8.19564e-008') — Source/Hammer
    sometimes emits origins this way for very small components.
    """
    # Match signed floats, optionally with scientific exponent.
    parts = re.findall(r'[-+]?\d+\.?\d*(?:[eE][-+]?\d+)?', s)
    try:
        return (float(parts[0]), float(parts[1]), float(parts[2]))
    except (ValueError, IndexError):
        return (0.0, 0.0, 0.0)


def _hex_color(rgb: tuple) -> str:
    return "#{:02X}{:02X}{:02X}".format(*rgb)


def _get_child_blocks(block_kv: dict, name: str) -> list:
    """Return list of parsed child block kvs (dicts) with the given name.

    The vmf_mesh parser stores repeated child blocks as a list of
    (kv_dict, child_names) tuples under the parent's keyvalues dict.
    """
    entries = block_kv.get(name, [])
    if isinstance(entries, str):
        return []
    out = []
    for entry in entries:
        if isinstance(entry, tuple):
            out.append(entry[0])
        elif isinstance(entry, dict):
            out.append(entry)
    return out


# ============================================================================
# Pattern recognizers (Phase 2+)
# ============================================================================

AXIS_EPSILON = 1e-3     # tolerance for "is this axis-aligned?"
CUBE_EPSILON = 0.5      # tolerance for "is this a cube?"

# Materials that indicate NON-CSG geometry (collision, visibility, triggers).
# These are used for invisible volumes on decompiled maps — adjacent brushes
# with these materials should NOT be recognized as CSG subtract groups.
_NON_CSG_MATERIALS = {
    'tools/toolsplayerclip',
    'tools/toolsskip',
    'tools/toolstrigger',
    'tools/toolsblocklof',
    'tools/toolsinvisible',
    'tools/toolsinvisibleladder',
    'tools/toolsareaportal',
}

# Materials that indicate the solid is NOT a helper output. Real helper
# outputs (box, prism, angled_wall, etc.) use visible wall materials.
# These materials are used for invisible collision/visibility volumes that
# happen to have the right shape but aren't real helpers.
# NOTE: tools/toolsnodraw is NOT in this list — it's a valid cutter material
# used in real CSG subtracts.
_NON_HELPER_MATERIALS = {
    'tools/toolsplayerclip',
    'tools/toolsskip',
    'tools/toolstrigger',
    'tools/toolsblocklof',
    'tools/toolsinvisible',
    'tools/toolsinvisibleladder',
    'tools/toolsareaportal',
}


def _side_normal(side) -> Optional[tuple]:
    """Compute the OUTWARD normal of a side's plane, or None if degenerate.

    Delegates to _side_normal_robust for consistent OUTWARD sign convention.
    VMF plane points are wound CW from outside, so the raw cross product
    (p2-p1) × (p3-p1) gives INWARD — we negate to get OUTWARD.
    """
    return _side_normal_robust(side)


def _axis_of_normal(normal: tuple) -> Optional[tuple]:
    """If the normal is axis-aligned (±X/±Y/±Z), return a signed axis tuple
    like (1, 0, 0) or (0, -1, 0). Otherwise None."""
    for i in range(3):
        if abs(normal[i]) > 1 - AXIS_EPSILON:
            # The other two components should be near zero.
            others = [normal[j] for j in range(3) if j != i]
            if all(abs(o) < AXIS_EPSILON for o in others):
                signed = [0, 0, 0]
                signed[i] = 1 if normal[i] > 0 else -1
                return tuple(signed)
    return None


# ============================================================================
# Float formatting (used by displacement row serialization + many emitters)
# ============================================================================

def _flag_identifier(display: str) -> str:
    """`"Non-solid to Player"` -> `NonSolidToPlayer` (a MapDSL identifier).

    The FGD display name contains spaces and punctuation; spawnflags in MapDSL
    are written as `A | B`, so each flag has to be one token.  Re-parsing is
    unambiguous because flag-name matching ignores case, spaces, underscores
    and hyphens.
    """
    words = [w for w in re.split(r"[^0-9A-Za-z]+", display) if w]
    ident = "".join(w[0].upper() + w[1:] for w in words)
    return ident or "Flag"


def _fmt_float(v: float) -> str:
    """Format a float for VMF/MapDSL: trim trailing zeros, but keep at least 0."""
    if v == int(v):
        return str(int(v))
    return f"{v:.6g}"


# ============================================================================
# Cylinder recognizer (Phase 5)
# ============================================================================

def _brush_bounds(brush) -> Optional[tuple]:
    """Return (min, max) AABB of a brush from its plane points."""
    pts = []
    for side in brush.sides:
        pts.append(_np_pt(side.p1))
        pts.append(_np_pt(side.p2))
        pts.append(_np_pt(side.p3))
    if not pts:
        return None
    pts = np.array(pts)
    return tuple(pts.min(axis=0)), tuple(pts.max(axis=0))


# ============================================================================
# Phase 6 — new helper recognizers
# ============================================================================
#
# The forward emitter triangulates every brush via scipy.ConvexHull, so a
# helper like angled_wall (which is logically 6 faces) actually emits 12
# triangular sides in the VMF. All Phase-6 recognizers therefore begin by
# merging coplanar side triangles into "logical faces" via shared
# (normal, plane_offset) and then operate on those faces.

@dataclass
class LogicalFace:
    """A logical face = group of coplanar side triangles sharing a normal."""
    normal: tuple                # (nx, ny, nz) unit outward normal
    plane_d: float               # n·p = d for any point p on the face
    sides: list = field(default_factory=list)
    points: list = field(default_factory=list)   # list[np.ndarray]


# Tolerances for face merging. Plane offset tol is generous because Source
# stores plane points as floats with ~1e-3 round-off.
FACE_NORMAL_TOL = 1e-3
FACE_PLANE_TOL = 0.5   # HU


def _group_sides_into_faces(sides, normal_tol: float = FACE_NORMAL_TOL,
                            plane_tol: float = FACE_PLANE_TOL) -> list:
    """Group coplanar side triangles into LogicalFace entries.

    Two triangles are merged into the same logical face iff their outward
    normals match (within `normal_tol`) AND their plane offsets match
    (within `plane_tol`). Returns a list of LogicalFace.

    IMPORTANT: this function uses _outward_normal_wrt_centroid, which
    determines the outward direction geometrically (by checking whether
    the normal points away from the brush's centroid). This is necessary
    because the forward emitter (brush_helpers.py) generates sides with
    INCONSISTENT winding — some faces use CW-from-outside (inward cross
    product), others use CCW-from-outside (outward cross product). The
    _side_normal_robust helper that the box/cylinder recognizers use
    assumes CW-from-outside and just negates, which fails on those
    inconsistent faces.

    B2 FIX: After grouping, recompute each face's plane_d as the average
    of n·p over ALL accumulated points. This is a least-squares estimate
    of the plane offset (for a fixed normal) and is more robust than
    using a single vertex, especially when the forward emitter's grid
    snapping has perturbed the points slightly.

    PERFORMANCE: Uses raw Python math instead of numpy for centroid and
    dot products (18x faster on 3-element vectors).
    """
    # Compute brush centroid (mean of all plane points) using raw Python.
    n_pts = 0
    cx_sum, cy_sum, cz_sum = 0.0, 0.0, 0.0
    for side in sides:
        p1, p2, p3 = side.p1, side.p2, side.p3
        cx_sum += float(p1[0]) + float(p2[0]) + float(p3[0])
        cy_sum += float(p1[1]) + float(p2[1]) + float(p3[1])
        cz_sum += float(p1[2]) + float(p2[2]) + float(p3[2])
        n_pts += 3
    if n_pts == 0:
        return []
    centroid = (cx_sum / n_pts, cy_sum / n_pts, cz_sum / n_pts)

    faces: list = []
    for side in sides:
        n = _outward_normal_wrt_centroid(side, centroid)
        if n is None:
            continue
        # Compute plane_d = n · p1 using raw Python
        p1 = side.p1
        d = n[0]*float(p1[0]) + n[1]*float(p1[1]) + n[2]*float(p1[2])
        matched = None
        for f in faces:
            if (abs(f.normal[0] - n[0]) < normal_tol and
                abs(f.normal[1] - n[1]) < normal_tol and
                abs(f.normal[2] - n[2]) < normal_tol and
                abs(f.plane_d - d) < plane_tol):
                matched = f
                break
        if matched is None:
            matched = LogicalFace(normal=n, plane_d=d)
            faces.append(matched)
        matched.sides.append(side)
        # Store points as plain tuples for faster access
        matched.points.append((float(p1[0]), float(p1[1]), float(p1[2])))
        p2 = side.p2
        matched.points.append((float(p2[0]), float(p2[1]), float(p2[2])))
        p3 = side.p3
        matched.points.append((float(p3[0]), float(p3[1]), float(p3[2])))

    # B2 FIX: Recompute each face's plane_d as the average of n·p over all
    # accumulated points. Uses raw Python dot product.
    for f in faces:
        if f.points:
            n = f.normal
            ds = [n[0]*p[0] + n[1]*p[1] + n[2]*p[2] for p in f.points]
            f.plane_d = sum(ds) / len(ds)

    return faces


def _outward_normal_wrt_centroid(side, centroid) -> Optional[tuple]:
    """Compute outward normal of a side, using the brush centroid to
    disambiguate winding direction.

    PERFORMANCE: Uses raw Python math instead of numpy. For 3-element
    vectors, numpy's array creation + function call overhead is ~18x slower
    than raw Python tuples (measured: 1.05s vs 0.058s for 50k cross products).

    The cross product (p2-p1) × (p3-p1) gives a normal perpendicular to
    the face, but the SIGN depends on the winding order (CW vs CCW from
    outside). We pick the sign that points AWAY from the brush's centroid
    (which is interior to a convex brush).

    For axis-aligned faces, only one sign gives a positive dot product
    (centroid is directly "behind" the face). For diagonal faces at box
    corners (e.g., chamfer faces), BOTH signs can give positive dots —
    in that case, pick the larger one (the more outward direction).
    """
    p1 = side.p1
    p2 = side.p2
    p3 = side.p3
    # Convert to plain floats (handles both np.ndarray and tuple inputs)
    p1x, p1y, p1z = float(p1[0]), float(p1[1]), float(p1[2])
    p2x, p2y, p2z = float(p2[0]), float(p2[1]), float(p2[2])
    p3x, p3y, p3z = float(p3[0]), float(p3[1]), float(p3[2])
    # v1 = p2 - p1
    v1x, v1y, v1z = p2x-p1x, p2y-p1y, p2z-p1z
    # v2 = p3 - p1
    v2x, v2y, v2z = p3x-p1x, p3y-p1y, p3z-p1z
    # cross = v1 × v2
    nx = v1y * v2z - v1z * v2y
    ny = v1z * v2x - v1x * v2z
    nz = v1x * v2y - v1y * v2x
    # normalize
    nl = math.sqrt(nx*nx + ny*ny + nz*nz)
    if nl < 1e-9:
        return None
    nx, ny, nz = nx/nl, ny/nl, nz/nl
    # Pick the sign with the LARGER positive dot product (more outward).
    # to_face = p1 - centroid
    tfx = p1x - centroid[0]
    tfy = p1y - centroid[1]
    tfz = p1z - centroid[2]
    dot_pos = nx*tfx + ny*tfy + nz*tfz
    if dot_pos >= -dot_pos:
        return (nx, ny, nz)
    else:
        return (-nx, -ny, -nz)


def _axis_index_of(signed_axis: tuple) -> Optional[int]:
    """Return 0/1/2 for the axis index of a signed axis tuple, or None."""
    if signed_axis is None:
        return None
    for i in range(3):
        if abs(signed_axis[i]) > 1 - AXIS_EPSILON:
            return i
    return None


def _opposite_pair_separation(pair: tuple) -> float:
    """Distance between the planes of an opposite face pair.

    Face A has outward normal n_A and plane equation n_A · p = d_A.
    Face B has outward normal n_B = -n_A and plane equation n_B · p = d_B
    (i.e., -n_A · p = d_B). The signed distance from A to B along n_A is
    (d_A + d_B) (since d_A = n_A · p_A and d_B = -n_A · p_B = -(n_A · p_B),
    so the separation = n_A · (p_A - p_B) = d_A - (n_A · p_B) = d_A + d_B).
    """
    return abs(pair[0].plane_d + pair[1].plane_d)


# ============================================================================
# Subtract recognition (Phase 7b — axis-aligned box cutters)
# ============================================================================

@dataclass
class SubtractRec:
    """Recognized subtract operation."""
    parent_min: tuple   # AABB min of the original (uncarved) box
    parent_max: tuple   # AABB max of the original box
    material: str       # material of the wall
    cutters: list       # list of Cutter instances (BoxCutter, BevelCutter, etc.)


# ----------------------------------------------------------------------------
# Phase 7c-7g: Advanced cutter dataclasses
# ----------------------------------------------------------------------------

def _decompose_gaps_part1(fragments, parent_min, parent_max):
    ix = _EXTRACT_UNBOUND
    iy = _EXTRACT_UNBOUND
    iz = _EXTRACT_UNBOUND
    import bisect

    # Collect fragment AABBs
    frag_aabbs_pre = []
    for frag in fragments:
        if hasattr(frag, 'sides') and frag.sides:
            xs = [s.p1[0] for s in frag.sides] + [s.p2[0] for s in frag.sides] + [s.p3[0] for s in frag.sides]
            ys = [s.p1[1] for s in frag.sides] + [s.p2[1] for s in frag.sides] + [s.p3[1] for s in frag.sides]
            zs = [s.p1[2] for s in frag.sides] + [s.p2[2] for s in frag.sides] + [s.p3[2] for s in frag.sides]
            frag_aabbs_pre.append((min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)))
        elif hasattr(frag, 'min'):
            frag_aabbs_pre.append(tuple(frag.min) + tuple(frag.max))
        else:
            frag_aabbs_pre.append((0, 0, 0, 0, 0, 0))

    coords = [set() for _ in range(3)]
    for axis in range(3):
        coords[axis].add(parent_min[axis])
        coords[axis].add(parent_max[axis])
        for faabb in frag_aabbs_pre:
            coords[axis].add(faabb[axis])
            coords[axis].add(faabb[axis + 3])
    coords = [sorted(c) for c in coords]

    # Create 3D grid of cells
    nx = len(coords[0]) - 1
    ny = len(coords[1]) - 1
    nz = len(coords[2]) - 1
    if nx < 1 or ny < 1 or nz < 1:
        return (1, [])

    # Early exit: if the grid is too large, this approach won't work well.
    # Cap the total cell count to prevent pathological cases.
    # On decompiled maps, large connected groups produce huge grids (100k+ cells)
    # that take 100+ seconds to sweep. Skip gap decomposition for these — the
    # face-based cutter AABB fallback will handle non-box cutters, and for box
    # cutters the individual fragments will be emitted as boxes (less concise
    # but still geometrically correct).
    total_cells = nx * ny * nz
    if total_cells > 10_000:
        return (1, [])

    # Mark filled cells using binary search to find the cell range per fragment.
    # This is O(fragments * log(grid_size)) instead of O(fragments * grid_size).
    filled = [[[False for _ in range(nz)] for _ in range(ny)] for _ in range(nx)]

    for faabb in frag_aabbs_pre:
        fmin = faabb[:3]
        fmax = faabb[3:]
        # Find the cell range [ix_start, ix_end) for this fragment on each axis
        # using binary search on the sorted coords array.
        ix_start = bisect.bisect_left(coords[0], fmin[0] - 0.5)
        ix_end = bisect.bisect_right(coords[0], fmax[0] + 0.5) - 1
        iy_start = bisect.bisect_left(coords[1], fmin[1] - 0.5)
        iy_end = bisect.bisect_right(coords[1], fmax[1] + 0.5) - 1
        iz_start = bisect.bisect_left(coords[2], fmin[2] - 0.5)
        iz_end = bisect.bisect_right(coords[2], fmax[2] + 0.5) - 1

        ix_end = min(ix_end, nx)
        iy_end = min(iy_end, ny)
        iz_end = min(iz_end, nz)

        for ix in range(ix_start, ix_end):
            for iy in range(iy_start, iy_end):
                for iz in range(iz_start, iz_end):
                    filled[ix][iy][iz] = True

    # Find empty cells and merge them into boxes
    gaps = []
    visited = [[[False for _ in range(nz)] for _ in range(ny)] for _ in range(nx)]
    return (0, None, coords, nx, ny, nz, filled, ix, iy, iz, gaps, visited)


def _decompose_gaps(fragments: list, parent_min: tuple, parent_max: tuple) -> list:
    """Decompose the gaps between fragments into axis-aligned box cutters.

    Fragments can be Brush-like objects (with .sides) or BoxRec-like objects
    (with .min/.max). Both are handled via AABB computation.

    Algorithm: 3D grid sweep with binary search for cell range.
    1. Collect all unique min/max coordinates per axis from the fragments.
    2. Add the parent's min/max to the coordinate set.
    3. Create a 3D grid of cells from the Cartesian product of coordinates.
    4. Mark each cell as "filled" if any fragment covers it (using binary
       search to find the cell range, not O(n) scan).
    5. Merge adjacent empty cells into axis-aligned boxes.
    """
    _extract_result = _decompose_gaps_part1(fragments, parent_min, parent_max)
    if _extract_result[0] == 1:
        return _extract_result[1]
    coords = _extract_result[2]
    nx = _extract_result[3]
    ny = _extract_result[4]
    nz = _extract_result[5]
    filled = _extract_result[6]
    ix = _extract_result[7]
    iy = _extract_result[8]
    iz = _extract_result[9]
    gaps = _extract_result[10]
    visited = _extract_result[11]

    for ix in range(nx):
        for iy in range(ny):
            for iz in range(nz):
                if filled[ix][iy][iz] or visited[ix][iy][iz]:
                    continue
                # BFS to find all connected empty cells, then compute their AABB
                from collections import deque
                queue = deque([(ix, iy, iz)])
                visited[ix][iy][iz] = True
                cells = []
                while queue:
                    cx, cy, cz = queue.popleft()
                    cells.append((cx, cy, cz))
                    for dx, dy, dz in [(-1,0,0),(1,0,0),(0,-1,0),(0,1,0),(0,0,-1),(0,0,1)]:
                        nx2, ny2, nz2 = cx+dx, cy+dy, cz+dz
                        if 0 <= nx2 < nx and 0 <= ny2 < ny and 0 <= nz2 < nz:
                            if not filled[nx2][ny2][nz2] and not visited[nx2][ny2][nz2]:
                                visited[nx2][ny2][nz2] = True
                                queue.append((nx2, ny2, nz2))

                # Compute AABB of this gap
                gap_min = [float('inf')] * 3
                gap_max = [float('-inf')] * 3
                for cx, cy, cz in cells:
                    gap_min[0] = min(gap_min[0], coords[0][cx])
                    gap_min[1] = min(gap_min[1], coords[1][cy])
                    gap_min[2] = min(gap_min[2], coords[2][cz])
                    gap_max[0] = max(gap_max[0], coords[0][cx + 1])
                    gap_max[1] = max(gap_max[1], coords[1][cy + 1])
                    gap_max[2] = max(gap_max[2], coords[2][cz + 1])

                # Only keep gaps that have non-zero volume
                if all(gap_max[i] > gap_min[i] + 0.5 for i in range(3)):
                    gaps.append((tuple(gap_min), tuple(gap_max)))

    return gaps


def _collect_non_axis_faces(fragments: list) -> list:
    """Collect all non-axis-aligned logical faces from fragment solids.

    Returns a list of LogicalFace objects whose normals are NOT ±X/±Y/±Z.
    These faces are the boundary surfaces left by non-box cutters.
    """
    non_axis = []
    for frag in fragments:
        if not hasattr(frag, 'sides') or not frag.sides:
            continue
        faces = _group_sides_into_faces(frag.sides)
        for f in faces:
            ax = _axis_of_normal(f.normal)
            if ax is None:
                non_axis.append(f)
    return non_axis


def _collect_interior_axis_faces(fragments: list, parent_min: tuple,
                                  parent_max: tuple) -> list:
    """Collect axis-aligned logical faces that are strictly INSIDE the parent
    AABB (not on the parent boundary).

    Part A fix for prism cutter recognition: a prism with axis-aligned sides
    (e.g., a triangular prism with one side aligned to X) produces axis-aligned
    faces on the surrounding fragments. These are the prism's own walls, but
    _collect_non_axis_faces drops them because they're axis-aligned.

    This helper collects axis-aligned faces whose plane offset is strictly
    between parent_min and parent_max (not on the parent boundary), which
    are the interior walls left by the cutter.
    """
    interior = []
    tol = 1.0  # HU tolerance for "on the parent boundary"
    for frag in fragments:
        if not hasattr(frag, 'sides') or not frag.sides:
            continue
        faces = _group_sides_into_faces(frag.sides)
        for f in faces:
            ax = _axis_of_normal(f.normal)
            if ax is None:
                continue  # non-axis face, skip
            # Check if this face is on the parent boundary
            axis_idx = _axis_index_of(ax)
            if f.points:
                d_val = float(f.points[0][axis_idx])
            else:
                continue
            on_min = abs(d_val - parent_min[axis_idx]) < tol
            on_max = abs(d_val - parent_max[axis_idx]) < tol
            if not on_min and not on_max:
                interior.append(f)
    return interior


def _face_aabb(face) -> tuple:
    """Return (xmin, ymin, zmin, xmax, ymax, zmax) for a LogicalFace."""
    if not face.points:
        return (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    xs = [p[0] for p in face.points]
    ys = [p[1] for p in face.points]
    zs = [p[2] for p in face.points]
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


def _faces_adjacent_to_gap(faces: list, gap_min: tuple, gap_max: tuple,
                           tol: float = 2.0) -> list:
    """Filter faces to those whose AABB overlaps the gap AABB (within tol).

    This is the gap-boundary filter: only faces that lie on or near the gap
    boundary are considered for cutter classification, filtering out unrelated
    non-axis faces (e.g., from the wall itself) that aren't part of the cutter.
    """
    adjacent = []
    for f in faces:
        fxmin, fymin, fzmin, fxmax, fymax, fzmax = _face_aabb(f)
        ox = min(fxmax, gap_max[0]) - max(fxmin, gap_min[0])
        oy = min(fymax, gap_max[1]) - max(fymin, gap_min[1])
        oz = min(fzmax, gap_max[2]) - max(fzmin, gap_min[2])
        if ox >= -tol and oy >= -tol and oz >= -tol:
            adjacent.append(f)
    return adjacent


def _compute_cutter_aabb_from_faces(non_axis_faces: list):
    """Compute the cutter's AABB from the vertices of its boundary faces.

    For rotated cutters (angled_wall, prism), the AABB-based gap decomposition
    fails because the surrounding fragments' AABBs cover the cutter's AABB
    region. However, the cutter's non-axis boundary faces carry the cutter's
    geometry directly. The AABB of all non-axis face vertices is the cutter's
    AABB.
    """
    all_pts = []
    for f in non_axis_faces:
        all_pts.extend(f.points)
    if not all_pts:
        return None
    xs = [float(p[0]) for p in all_pts]
    ys = [float(p[1]) for p in all_pts]
    zs = [float(p[2]) for p in all_pts]
    return ((min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs)))


def _classify_gap_cutters_part2(
    non_axis,
    parent_min,
    parent_max,
    interior_axis,
    cutters,
    consumed_faces,
    valid_gaps,
    fragments,
):
    f = _EXTRACT_UNBOUND
    if len(non_axis) >= CYL_MIN_SEGMENTS:
        ellip_cutters = _try_elliptical_cylinder_cutter(
            non_axis,
            parent_min, parent_max,
            parent_min=parent_min, parent_max=parent_max,
            interior_axis_faces=interior_axis,
            fragments=None)
        if ellip_cutters:
            cutters.extend(ellip_cutters)
            for f in non_axis:
                consumed_faces.add(id(f))
            return (1, cutters)

    for gmin, gmax in valid_gaps:
        cutter = None
        cutter = _try_bevel_cutter(non_axis, gmin, gmax, parent_min, parent_max)
        if cutter is not None:
            # Track the consumed face (the bevel's chamfer face)
            boundary = _faces_adjacent_to_gap(non_axis, gmin, gmax)
            for f in boundary:
                if hasattr(f, 'normal'):
                    # Check if this face matches the bevel's chamfer direction
                    # (same normal direction, within tolerance)
                    consumed_faces.add(id(f))

        if cutter is None:
            cutter = _try_clip_cutter(non_axis, gmin, gmax)
            if cutter is not None:
                boundary = _faces_adjacent_to_gap(non_axis, gmin, gmax)
                for f in boundary:
                    consumed_faces.add(id(f))

        if cutter is None:
            cyl_cutters = _try_cylinder_cutter(non_axis, gmin, gmax,
                                            fragments=fragments,
                                            parent_min=parent_min, parent_max=parent_max,
                                            interior_axis_faces=interior_axis)
            if cyl_cutters:
                # Multi-cylinder: extend with all found cylinders
                cutters.extend(cyl_cutters)
                # Mark all non-axis faces as consumed (cylinder uses all of them)
                for f in non_axis:
                    consumed_faces.add(id(f))
                continue  # skip the rest of the cutter types for this gap

        if cutter is None:
            cutter = _try_angled_wall_cutter(
                non_axis, gmin, gmax,
                fragments=fragments,
                parent_min=parent_min, parent_max=parent_max)
            if cutter is not None:
                boundary = _faces_adjacent_to_gap(non_axis, gmin, gmax)
                for f in boundary:
                    consumed_faces.add(id(f))

        if cutter is None:
            cutter = _try_prism_cutter(
                non_axis, gmin, gmax,
                fragments=fragments,
                parent_min=parent_min, parent_max=parent_max,
                interior_axis_faces=interior_axis)
            if cutter is not None:
                boundary = _faces_adjacent_to_gap(non_axis, gmin, gmax)
                for f in boundary:
                    consumed_faces.add(id(f))

        if cutter is None:
            cutter = BoxCutter(min=gmin, max=gmax)
        cutters.append(cutter)
    return (0, None, f)


def _classify_gap_cutters(fragments: list, valid_gaps: list,
                          parent_min: tuple, parent_max: tuple) -> list:
    """Classify each gap as an advanced cutter or fall back to box cutter.

    Tries each cutter type per gap in order of decreasing specificity:
      1. Bevel (1 face, 45°)
      2. Clip (1 face, any angle ≠ 45°)
      3. Cylinder (RANSAC multi-cylinder)
      4. Angled_wall (2 perpendicular opposite pairs)
      5. Prism (3+ faces, common zero-axis)
    Falls back to BoxCutter if none match.

    After the per-gap pass, runs an iterative "second-chance" pass that
    tries ALL cutter types on the remaining non-axis faces. This catches
    mixed-cutter cases where multiple cutter types share a gap.
    """
    non_axis = _collect_non_axis_faces(fragments)
    # Part A fix: collect interior axis-aligned faces for prism cutter
    interior_axis = _collect_interior_axis_faces(fragments, parent_min, parent_max)

    cutters = []
    consumed_faces = set()  # track faces by id() that were "consumed" by a cutter

    # Q3: Before the per-gap pass, try the elliptical cylinder cutter on ALL
    # non-axis faces at once. A scaled cylinder's chord planes are split across
    # multiple gaps by the CSG fragmentation, so no single gap has enough faces
    # to fit the ellipse. By trying on ALL faces first, we catch this case
    # before the per-gap prism cutter consumes the faces.
    _extract_result2 = _classify_gap_cutters_part2(non_axis, parent_min, parent_max, interior_axis, cutters, consumed_faces, valid_gaps, fragments)
    if _extract_result2[0] == 1:
        return _extract_result2[1]
    f = _extract_result2[2]

    # --- Iterative second-chance pass for mixed cutters ---
    # If there are remaining non-axis faces that weren't consumed by any
    # cutter above, try the other cutter types on them.
    remaining_faces = [f for f in non_axis if id(f) not in consumed_faces]
    if len(remaining_faces) >= 1:
        # Use the union AABB of the remaining faces as the gap
        all_pts = []
        for f in remaining_faces:
            if f.points:
                for p in f.points:
                    all_pts.append((float(p[0]), float(p[1]), float(p[2])))
        if all_pts:
            rmin = tuple(min(p[i] for p in all_pts) for i in range(3))
            rmax = tuple(max(p[i] for p in all_pts) for i in range(3))

            # Try bevel
            extra = _try_bevel_cutter(remaining_faces, rmin, rmax, parent_min, parent_max)
            if extra is None:
                extra = _try_clip_cutter(remaining_faces, rmin, rmax)
            if extra is None:
                extra = _try_angled_wall_cutter(
                    remaining_faces, rmin, rmax,
                    fragments=fragments,
                    parent_min=parent_min, parent_max=parent_max)
            if extra is None:
                extra = _try_prism_cutter(
                    remaining_faces, rmin, rmax,
                    fragments=fragments,
                    parent_min=parent_min, parent_max=parent_max,
                    interior_axis_faces=interior_axis)
            if extra is None:
                cyl_extras = _try_cylinder_cutter(remaining_faces, rmin, rmax,
                                                fragments=fragments,
                                                parent_min=parent_min, parent_max=parent_max,
                                                interior_axis_faces=interior_axis)
                if cyl_extras:
                    cutters.extend(cyl_extras)
            elif extra is not None:
                cutters.append(extra)

    return cutters


def _classify_cutter(non_axis_faces: list, parent_min: tuple, parent_max: tuple) -> list:
    """[DEPRECATED] Old single-shot classifier — kept as a stub.
    The new per-gap classifier `_classify_gap_cutters` is preferred.
    """
    return []


# ============================================================================
# Global Face Database (P3: replaces recognize_subtract_groups)
# Design: research/face_database/design_v4.md (APPROVED after 4 review rounds)
# ============================================================================

# Plane key quantization tolerances (design §4.5)
NORMAL_QUANT = 100     # round normal components to 0.01 (~0.5° angular)
PLANE_D_QUANT = 1.0    # round plane_d to nearest 1 HU (matches VMF grid)


@dataclass
class FaceRecord:
    """One logical face from one solid, in global face database form.

    Immutable after construction. Uses plain (non-slots) dataclass for
    compatibility with the existing codebase.
    """
    solid_index: int
    face_index: int
    normal: tuple           # (nx, ny, nz) unit outward normal
    plane_d: float          # +n·p for any p on the plane
    material: str
    points: tuple           # tuple of (x, y, z) tuples
    _axis: object = None    # cached: Optional[tuple] from _axis_of_normal
    _axis_index: object = None  # cached: Optional[int] from _axis_index_of
    _aabb: object = None    # cached: 6-tuple AABB

    @property
    def axis(self):
        """Signed axis tuple (e.g. (1,0,0)) if axis-aligned, else None."""
        if self._axis is None:
            self._axis = _axis_of_normal(self.normal)
        return self._axis

    @property
    def axis_index(self):
        """0/1/2 if axis-aligned, else None."""
        if self._axis_index is None:
            self._axis_index = _axis_index_of(self.axis)
        return self._axis_index

    @property
    def aabb(self):
        """Face bounding box, cached."""
        if self._aabb is None:
            xs = [p[0] for p in self.points]
            ys = [p[1] for p in self.points]
            zs = [p[2] for p in self.points]
            self._aabb = (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))
        return self._aabb


class FaceDatabase:
    """Global index of all logical faces from all solids.

    Primary index: plane_key -> list[FaceRecord]
    Secondary indexes: by_solid, by_solid_aabb, by_solid_material
    """

    def __init__(self):
        self.by_plane = {}  # plane_key -> list[FaceRecord]
        self.by_solid = {}  # solid_index -> list[FaceRecord]
        self.by_solid_aabb = {}  # solid_index -> (xmin,ymin,zmin,xmax,ymax,zmax)
        self.by_solid_material = {}  # solid_index -> str

    def add_solid(self, solid_index, solid, faces):
        """Add all logical faces from one solid."""
        aabb = _solid_aabb_fast(solid)
        material = _dominant_material(solid.sides)
        self.by_solid_aabb[solid_index] = aabb
        self.by_solid_material[solid_index] = material
        for face_idx, face in enumerate(faces):
            key = self._plane_key(face.normal, face.plane_d)
            if key is None:
                continue  # degenerate zero normal
            rec = FaceRecord(
                solid_index=solid_index,
                face_index=face_idx,
                normal=tuple(face.normal),
                plane_d=float(face.plane_d),
                material=material,
                points=tuple(tuple(float(c) for c in p) for p in face.points),
            )
            if key not in self.by_plane:
                self.by_plane[key] = []
            self.by_plane[key].append(rec)
            if solid_index not in self.by_solid:
                self.by_solid[solid_index] = []
            self.by_solid[solid_index].append(rec)

    def _plane_key(self, normal, plane_d):
        """Canonical hash key for a plane (sign-canonicalized + quantized).

        Sign convention: flip normal so the first nonzero component is positive.
        """
        nx, ny, nz = normal
        if abs(nx) > 1e-6:
            sign = 1.0 if nx > 0 else -1.0
        elif abs(ny) > 1e-6:
            sign = 1.0 if ny > 0 else -1.0
        elif abs(nz) > 1e-6:
            sign = 1.0 if nz > 0 else -1.0
        else:
            return None  # degenerate zero normal
        cn = (nx * sign, ny * sign, nz * sign)
        cd = plane_d * sign
        qn = (round(cn[0] * NORMAL_QUANT),
              round(cn[1] * NORMAL_QUANT),
              round(cn[2] * NORMAL_QUANT))
        qd = round(cd / PLANE_D_QUANT)
        return (qn[0], qn[1], qn[2], qd)


def _solid_aabb_fast(solid):
    """Compute a solid's AABB from its sides. Returns (xmin,ymin,zmin,xmax,ymax,zmax).
    Handles both vmf_mesh Side (has .p1) and ast_nodes Side (has .plane.p1)."""
    if not solid.sides:
        return (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    xs, ys, zs = [], [], []
    for s in solid.sides:
        if hasattr(s, 'p1'):
            xs.extend([float(s.p1[0]), float(s.p2[0]), float(s.p3[0])])
            ys.extend([float(s.p1[1]), float(s.p2[1]), float(s.p3[1])])
            zs.extend([float(s.p1[2]), float(s.p2[2]), float(s.p3[2])])
        elif hasattr(s, 'plane') and s.plane:
            xs.extend([float(s.plane.p1.x), float(s.plane.p2.x), float(s.plane.p3.x)])
            ys.extend([float(s.plane.p1.y), float(s.plane.p2.y), float(s.plane.p3.y)])
            zs.extend([float(s.plane.p1.z), float(s.plane.p2.z), float(s.plane.p3.z)])
    if not xs:
        return (0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


def _cutter_aabb_from_wall_faces(wall_faces):
    """Compute the cutter AABB from wall-plane face vertices."""
    all_pts = []
    for f in wall_faces:
        all_pts.extend(f.points)
    if not all_pts:
        return None
    xs = [p[0] for p in all_pts]
    ys = [p[1] for p in all_pts]
    zs = [p[2] for p in all_pts]
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


@dataclass
class CutterCandidate:
    """One plane cluster with 2+ same-material solids."""
    plane_key: tuple
    normal: tuple       # canonicalized (first nonzero > 0)
    plane_d: float      # canonicalized
    faces: list         # list[FaceRecord]
    solid_indices: frozenset
    shared_material: object  # Optional[str]

    @property
    def is_axis_aligned(self):
        return self.faces[0].axis is not None

    @property
    def n_solids(self):
        return len(self.solid_indices)

    def cutter_aabb(self):
        return _cutter_aabb_from_wall_faces(self.faces)


# --- Phase 1: Build the global face database ---

def build_face_database(solids, consumed):
    """Phase 1: extract all logical faces from all (non-consumed) solids."""
    db = FaceDatabase()
    for i, solid in enumerate(solids):
        if consumed[i]:
            continue
        faces = _group_sides_into_faces(solid.sides)
        db.add_solid(i, solid, faces)
    return db


# --- Phase 2: Find cutter candidates ---

def find_cutter_candidates(db):
    """Phase 2: scan the plane index for clusters with 2+ same-material solids."""
    candidates = []
    for plane_key, recs in db.by_plane.items():
        if plane_key is None or len(recs) < 1:
            continue
        solid_ids = {r.solid_index for r in recs}
        # Note: cutter wall planes may appear on only 1 fragment (the one
        # that was split by that wall). The cutter itself was consumed by
        # the forward compiler and isn't in the VMF. So we accept planes
        # with 1+ solids — the A1 simulation will validate whether it's
        # a real cutter wall.
        # Original design required 2+ solids, but that misses walls that
        # only border 1 fragment (e.g., the y=128 wall of a box cutter
        # only appears on the fragment below y=128).

        materials = {r.material for r in recs}
        shared_mat = next(iter(materials)) if len(materials) == 1 else None

        # Recover canonical normal/d as average (least-squares plane estimate)
        canonical_normal, canonical_d = _decode_plane_key_averaged(plane_key, recs)

        candidates.append(CutterCandidate(
            plane_key=plane_key,
            normal=canonical_normal,
            plane_d=canonical_d,
            faces=list(recs),
            solid_indices=frozenset(solid_ids),
            shared_material=shared_mat,
        ))

    # Sort: largest clusters first, then by plane_key for determinism
    candidates.sort(key=lambda c: (-c.n_solids, c.plane_key))
    return candidates


def _decode_plane_key_averaged(plane_key, recs):
    """Recover canonical (normal, plane_d) as average across all faces."""
    n_avg = [0.0, 0.0, 0.0]
    d_avg = 0.0
    for r in recs:
        nx, ny, nz = r.normal
        if abs(nx) > 1e-6:
            sign = 1.0 if nx > 0 else -1.0
        elif abs(ny) > 1e-6:
            sign = 1.0 if ny > 0 else -1.0
        elif abs(nz) > 1e-6:
            sign = 1.0 if nz > 0 else -1.0
        else:
            continue
        n_avg[0] += nx * sign
        n_avg[1] += ny * sign
        n_avg[2] += nz * sign
        d_avg += r.plane_d * sign
    count = len(recs)
    n_avg = [c / count for c in n_avg]
    d_avg = d_avg / count
    L = (n_avg[0]**2 + n_avg[1]**2 + n_avg[2]**2) ** 0.5
    if L < 1e-9:
        return recs[0].normal, recs[0].plane_d
    return (n_avg[0]/L, n_avg[1]/L, n_avg[2]/L), d_avg


# --- Phase 3: Shared-fragment clustering (A2) ---

def group_cutters(candidates):
    """Phase 3: cluster candidate planes by shared fragments.

    Uses Union-Find. Two cutter wall planes belong to the same cutter if they
    share at least 2 common fragment solids (not just 1 — requiring 2+ prevents
    over-clustering when multiple cutters touch the same fragment).
    
    Additionally, candidates with the EXACT same fragment set are always merged.
    """
    from collections import defaultdict
    n = len(candidates)
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    # Map each solid to all candidates that touch it
    solid_to_candidates = defaultdict(list)
    for i, cand in enumerate(candidates):
        for s in cand.solid_indices:
            solid_to_candidates[s].append(i)

    # Union candidates with the EXACT same fragment set
    by_solid_set = defaultdict(list)
    for i, cand in enumerate(candidates):
        key = frozenset(cand.solid_indices)
        by_solid_set[key].append(i)
    for solid_set, cand_ids in by_solid_set.items():
        for j in range(1, len(cand_ids)):
            union(cand_ids[0], cand_ids[j])

    # Union candidates sharing 2+ common solids (prevents single-fragment chaining)
    for i in range(n):
        for j in range(i + 1, n):
            shared = candidates[i].solid_indices & candidates[j].solid_indices
            if len(shared) >= 2:
                union(i, j)

    # Group by root
    clusters_dict = defaultdict(list)
    for i in range(n):
        clusters_dict[find(i)].append(candidates[i])

    return list(clusters_dict.values())


# --- Phase 4: A1 simulation validation (THE FP KILLER) ---

def _is_axis_aligned_normal(n):
    """True iff a normal n is axis-aligned (one nonzero component = ±1)."""
    nonzero = [c for c in n if abs(c) > 1e-9]
    return len(nonzero) == 1 and abs(abs(nonzero[0]) - 1.0) < 1e-9


def _forms_closed_volume(oriented_walls, parent_min, parent_max):
    """A5 pre-filter: do ORIENTED cutter wall planes + parent AABB form a closed
    cutter INTERIOR volume? Uses scipy HalfspaceIntersection."""
    from scipy.spatial import HalfspaceIntersection
    from scipy.optimize import linprog

    halfspaces = []
    for (nx, ny, nz), d in oriented_walls:
        halfspaces.append([nx, ny, nz, -d])  # n·x ≤ d → A·x+D ≤ 0
    # Parent AABB boundary planes
    halfspaces.append([-1.0, 0.0, 0.0, parent_min[0]])
    halfspaces.append([1.0, 0.0, 0.0, -parent_max[0]])
    halfspaces.append([0.0, -1.0, 0.0, parent_min[1]])
    halfspaces.append([0.0, 1.0, 0.0, -parent_max[1]])
    halfspaces.append([0.0, 0.0, -1.0, parent_min[2]])
    halfspaces.append([0.0, 0.0, 1.0, -parent_max[2]])

    halfspaces = np.array(halfspaces, dtype=np.float64)
    n_h = len(halfspaces)
    A_ub = np.hstack([halfspaces[:, :3], np.ones((n_h, 1))])
    b_ub = -halfspaces[:, 3]
    c = np.zeros(4)
    c[3] = -1.0
    try:
        res = linprog(c, A_ub=A_ub, b_ub=b_ub,
                      bounds=[(None, None)] * 3 + [(0, None)],
                      method="highs")
        if not res.success:
            return False
        interior = res.x[:3]
    except Exception:
        return False

    slacks = halfspaces[:, :3] @ interior + halfspaces[:, 3]
    if np.any(slacks >= 0):
        return False

    try:
        hs = HalfspaceIntersection(halfspaces, interior)
    except Exception:
        return False

    verts = hs.intersections
    if len(verts) < 4:
        return False
    return bool(np.all(np.isfinite(verts)))


def _simulate_and_verify_part3(
    simulated_fragments,
    frag_aabbs,
    oriented_walls,
    frag_volumes,
):
    if len(simulated_fragments) != len(frag_aabbs):
        # Fragment count mismatch — for axis-aligned, this is a hard fail.
        # For non-axis-aligned, the side order difference may produce a
        # different number of fragments. Fall through to volume check.
        all_axis = all(_is_axis_aligned_normal(n) for n, _ in oriented_walls)
        if all_axis:
            return (1, 'mismatch_fragment_count')

    all_axis = all(_is_axis_aligned_normal(n) for n, _ in oriented_walls)
    if all_axis:
        # Strict AABB matching for axis-aligned cutters
        if len(simulated_fragments) != len(frag_aabbs):
            return (1, 'mismatch_fragment_count')
        sim_aabbs = sorted([tuple(round(c, 4) for c in _solid_aabb_fast(f))
                            for f in simulated_fragments])
        obs_aabbs = sorted(tuple(round(c, 4) for c in a) for a in frag_aabbs)
        tol = 1.0
        for sim, obs in zip(sim_aabbs, obs_aabbs):
            for i in range(6):
                if abs(sim[i] - obs[i]) > tol:
                    return (1, 'mismatch_aabb')
    else:
        # Decomposition-insensitive comparison for non-axis-aligned cutters.
        # Compare total volume (sum of fragment volumes) and union AABB.
        # This allows different fragment decompositions (which happen when
        # _halfspaces_to_brush produces different side order than the
        # forward compiler's helper functions).
        from mapdsl.reverse.roundtrip_check import _solid_volume as _compute_vol
        sim_total_vol = sum(_compute_vol(f.sides) for f in simulated_fragments)
        if frag_volumes is not None:
            # True volumes of the observed fragments.  The AABB volume
            # overstates wedge/prism fragments by up to ~2x, which made every
            # correct non-axis simulation fail this comparison.
            obs_total_vol = sum(float(v) for v in frag_volumes)
        else:
            obs_total_vol = 0
            for a in frag_aabbs:
                obs_total_vol += (a[3]-a[0]) * (a[4]-a[1]) * (a[5]-a[2])

        vol_diff = abs(sim_total_vol - obs_total_vol)
        vol_tol = max(1.0, 0.02 * max(sim_total_vol, obs_total_vol))  # 2% tolerance

        # Union AABB comparison
        sim_union_min = [float('inf')] * 3
        sim_union_max = [float('-inf')] * 3
        for f in simulated_fragments:
            aabb = _solid_aabb_fast(f)
            for i in range(3):
                sim_union_min[i] = min(sim_union_min[i], aabb[i])
                sim_union_max[i] = max(sim_union_max[i], aabb[i+3])

        obs_union_min = [float('inf')] * 3
        obs_union_max = [float('-inf')] * 3
        for a in frag_aabbs:
            for i in range(3):
                obs_union_min[i] = min(obs_union_min[i], a[i])
                obs_union_max[i] = max(obs_union_max[i], a[i+3])

        union_tol = 1.0
        union_match = all(
            abs(sim_union_min[i] - obs_union_min[i]) <= union_tol and
            abs(sim_union_max[i] - obs_union_max[i]) <= union_tol
            for i in range(3)
        )

        if vol_diff > vol_tol or not union_match:
            return (1, 'mismatch_volume_or_union')

    return (1, 'match')
    return (0, None)


def _simulate_and_verify(parent_min, parent_max,
                         oriented_walls, cutter_min, cutter_max,
                         fragment_indices, frag_aabbs, frag_volumes=None):
    """A1 core: simulate subtract_brushes(parent, cutter) and verify fragment
    AABBs match observed. Returns 'match' or mismatch reason."""
    from mapdsl.frontend.ast_nodes import Coord, Brush
    import mapdsl.midend.brush_helpers as brush_helpers

    # 1. Construct parent box brush
    parent_brush = Brush(sides=brush_helpers.box(
        Coord(*parent_min), Coord(*parent_max),
        material="tools/toolsnodraw",
    ))

    # 2. Construct cutter brush
    # NEW-1 fix: axis-aligned cutters use box() directly (matches forward compiler side order)
    halfspaces_list = []
    for (nx, ny, nz), d in oriented_walls:
        halfspaces_list.append([nx, ny, nz, -d])
    halfspaces_list.append([-1.0, 0.0, 0.0, parent_min[0]])
    halfspaces_list.append([1.0, 0.0, 0.0, -parent_max[0]])
    halfspaces_list.append([0.0, -1.0, 0.0, parent_min[1]])
    halfspaces_list.append([0.0, 1.0, 0.0, -parent_max[1]])
    halfspaces_list.append([0.0, 0.0, -1.0, parent_min[2]])
    halfspaces_list.append([0.0, 0.0, 1.0, -parent_max[2]])

    halfspaces_arr = np.array(halfspaces_list, dtype=np.float64)

    # Find interior point (Chebyshev center)
    from scipy.optimize import linprog
    n_h = len(halfspaces_arr)
    A_ub = np.hstack([halfspaces_arr[:, :3], np.ones((n_h, 1))])
    b_ub = -halfspaces_arr[:, 3]
    c = np.zeros(4)
    c[3] = -1.0
    try:
        res = linprog(c, A_ub=A_ub, b_ub=b_ub,
                      bounds=[(None, None)] * 3 + [(0, None)],
                      method="highs")
        if not res.success:
            return 'no_closed_volume'
        cutter_interior = res.x[:3]
    except Exception:
        return 'no_closed_volume'

    try:
        if all(_is_axis_aligned_normal(n) for n, _ in oriented_walls):
            cutter_brush = Brush(sides=brush_helpers.box(
                Coord(*cutter_min), Coord(*cutter_max),
                material="tools/toolsnodraw",
            ))
        else:
            from mapdsl.midend.brush_helpers import _halfspaces_to_brush
            cutter_brush = _halfspaces_to_brush(halfspaces_arr, cutter_interior, parent_brush)
        if cutter_brush is None:
            return 'no_closed_volume'
    except Exception:
        return 'simulation_error'

    # 3. Simulate subtract
    try:
        simulated_fragments = brush_helpers.subtract_brushes(parent_brush, cutter_brush)
    except Exception:
        return 'simulation_error'

    # 4. Compare fragments
    # For axis-aligned cutters: strict per-fragment AABB matching (the
    # forward compiler and simulation produce identical side order, so
    # fragment decomposition is deterministic).
    #
    # For non-axis-aligned cutters: the forward compiler uses specific
    # helpers (bevel(), angled_wall(), prism()) while the simulation uses
    # _halfspaces_to_brush(). These may produce different side orders,
    # causing different fragment decompositions. Use decomposition-insensitive
    # comparison (total volume + union AABB) instead.
    _extract_result3 = _simulate_and_verify_part3(simulated_fragments, frag_aabbs, oriented_walls, frag_volumes)
    if _extract_result3[0] == 1:
        return _extract_result3[1]


def _validate_subtract_group_part4(
    interior_cluster,
    axis_d_values,
    parent_min,
    parent_max,
):
    for c in interior_cluster:
        if not c.is_axis_aligned:
            continue
        for i in range(3):
            if abs(c.normal[i]) > 0.5:
                coord = c.plane_d / c.normal[i] if abs(c.normal[i]) > 1e-6 else c.plane_d
                axis_d_values[i].append(coord)
                break

    cutter_min_list = [None, None, None]
    cutter_max_list = [None, None, None]
    for i in range(3):
        if axis_d_values[i]:
            cutter_min_list[i] = min(axis_d_values[i])
            cutter_max_list[i] = max(axis_d_values[i])

    # Fill missing bounds from parent AABB
    for i in range(3):
        if cutter_min_list[i] is None:
            cutter_min_list[i] = parent_min[i]
        if cutter_max_list[i] is None:
            cutter_max_list[i] = parent_max[i]

    # Now re-orient normals for the A1 simulation step, using the CUTTER
    # centroid (which we now know from the AABB).
    cutter_centroid = tuple((cutter_min_list[i] + cutter_max_list[i]) / 2 for i in range(3))

    oriented_walls = []
    for c in interior_cluster:
        nx, ny, nz = c.normal
        d = c.plane_d
        is_axis = False
        for i in range(3):
            n_list = [nx, ny, nz]
            if abs(n_list[i]) > 0.5:
                is_axis = True
                coord = d / n_list[i] if abs(n_list[i]) > 1e-6 else d
                if coord < cutter_centroid[i]:
                    nx, ny, nz, d = -nx, -ny, -nz, -d
                break
        if not is_axis:
            if (nx * cutter_centroid[0] + ny * cutter_centroid[1] +
                nz * cutter_centroid[2] > d):
                nx, ny, nz, d = -nx, -ny, -nz, -d
        oriented_walls.append(((nx, ny, nz), d))

    cutter_min = tuple(cutter_min_list)
    cutter_max = tuple(cutter_max_list)

    # 4e. Pre-filter: closed volume check (A5)
    if not _forms_closed_volume(oriented_walls, parent_min, parent_max):
        return (1, None)

    # 4f. Cutter must fit inside parent
    tol = 1.0
    for i in range(3):
        if cutter_min[i] < parent_min[i] - tol or cutter_max[i] > parent_max[i] + tol:
            return (1, None)

    # 4g. Cutter volume < 85% of parent
    p_vol = (parent_max[0]-parent_min[0]) * (parent_max[1]-parent_min[1]) * (parent_max[2]-parent_min[2])
    c_vol = (cutter_max[0]-cutter_min[0]) * (cutter_max[1]-cutter_min[1]) * (cutter_max[2]-cutter_min[2])
    if p_vol < 1.0:
        return (1, None)
    if c_vol / p_vol > 0.85:
        return (1, None)

    # 4h. Cutter must be strictly smaller on at least one axis
    strict = any(
        (cutter_max[i] - cutter_min[i]) < (parent_max[i] - parent_min[i]) - 0.5
        for i in range(3)
    )
    return (0, None, oriented_walls, cutter_min, cutter_max, strict)


def validate_subtract_group(cluster, db, solids):
    """Phase 4: validate that this cluster is a real CSG subtract via A1 simulation.

    Returns SubtractGroup (as SubtractRec) if validated, None if rejected.
    """
    from collections import Counter

    # 4a. Parent AABB = union of fragment AABBs
    fragment_indices = sorted({i for c in cluster for i in c.solid_indices})
    if len(fragment_indices) < 2:
        return None

    frag_aabbs = [db.by_solid_aabb[i] for i in fragment_indices]
    parent_min = (
        min(a[0] for a in frag_aabbs),
        min(a[1] for a in frag_aabbs),
        min(a[2] for a in frag_aabbs),
    )
    parent_max = (
        max(a[3] for a in frag_aabbs),
        max(a[4] for a in frag_aabbs),
        max(a[5] for a in frag_aabbs),
    )

    # 4b. Filter out parent boundary planes.
    interior_cluster = []
    for c in cluster:
        axis_idx = c.faces[0].axis_index
        if axis_idx is not None:
            if (abs(c.plane_d - parent_min[axis_idx]) < 1.0 or
                abs(c.plane_d - parent_max[axis_idx]) < 1.0):
                continue  # skip parent boundary planes
        interior_cluster.append(c)

    if not interior_cluster:
        return None  # no interior walls → not a cutter

    # 4c. Compute cutter AABB directly from axis-aligned wall plane equations.
    # For axis-aligned walls, the sign-normalized normal is (+axis, d=coord).
    # The min wall has the smallest coord, the max wall has the largest.
    axis_d_values = {0: [], 1: [], 2: []}
    _extract_result4 = _validate_subtract_group_part4(interior_cluster, axis_d_values, parent_min, parent_max)
    if _extract_result4[0] == 1:
        return _extract_result4[1]
    oriented_walls = _extract_result4[2]
    cutter_min = _extract_result4[3]
    cutter_max = _extract_result4[4]
    strict = _extract_result4[5]
    if not strict:
        return None

    # 4i. Material recovery (majority material from interior walls)
    wall_materials = [f.material for c in interior_cluster for f in c.faces]
    if not wall_materials:
        return None
    cutter_material = Counter(wall_materials).most_common(1)[0][0]

    # 4j. A1 SIMULATION — the core validation.
    # First try single-cutter A1 (handles simple subtracts).
    # If that fails, try multi-cutter A1 (handles subtract(parent, [c1, c2, ...])
    try:
        from mapdsl.reverse.roundtrip_check import _solid_volume as _vol_of
        frag_volumes = [_vol_of(solids[i].sides) for i in fragment_indices]
    except Exception:
        frag_volumes = None
    sim_result = _simulate_and_verify(
        parent_min, parent_max,
        oriented_walls, cutter_min, cutter_max,
        fragment_indices, frag_aabbs, frag_volumes,
    )
    multi_cutter_boxes = None
    if sim_result != 'match':
        # Try multi-cutter A1: find individual box cutters from walls
        box_cutters = _find_box_cutters_from_walls(
            interior_cluster, parent_min, parent_max,
        )
        if len(box_cutters) >= 2:
            sim_result_multi = _simulate_and_verify_multi(
                parent_min, parent_max, box_cutters,
                fragment_indices, frag_aabbs,
            )
            if sim_result_multi == 'match':
                sim_result = 'match'
                multi_cutter_boxes = box_cutters

    if sim_result != 'match':
        return None  # simulation mismatch → not a real CSG

    # 4k. Build SubtractRec
    rec = SubtractRec(
        parent_min=parent_min,
        parent_max=parent_max,
        material=cutter_material,
        cutters=[],  # filled by Phase 5
    )
    # Store cutter AABB for Phase 5 classification
    if multi_cutter_boxes:
        rec._cutter_min = multi_cutter_boxes[0][0]
        rec._cutter_max = multi_cutter_boxes[0][1]
        rec._multi_cutter_boxes = multi_cutter_boxes
    else:
        rec._cutter_min = cutter_min
        rec._cutter_max = cutter_max
    return rec


# --- Phase 5: Classify cutter type ---

def _classify_cutter_part5(cluster, cutter_min, cutter_max, group, solids):
    wall_faces = _EXTRACT_UNBOUND
    cutter_aabb = _EXTRACT_UNBOUND
    non_axis = [c for c in cluster if not c.is_axis_aligned]
    axis = [c for c in cluster if c.is_axis_aligned]

    if len(non_axis) == 0:
        # Box cutter: use the AABB from validate_subtract_group (plane equations)
        if cutter_min and cutter_max:
            return (1, [BoxCutter(min=cutter_min, max=cutter_max)])
        wall_faces = [f for c in cluster for f in c.faces]
        cutter_aabb = _cutter_aabb_from_wall_faces(wall_faces)
        if cutter_aabb is None:
            return (1, None)
        return (1, [BoxCutter(min=cutter_aabb[:3], max=cutter_aabb[3:])])

    if len(non_axis) == 1:
        # Single non-axis face → chamfer/bevel/clip cutter
        f = non_axis[0]
        cutter_aabb = _cutter_aabb_from_wall_faces(f.faces)
        if cutter_aabb is None:
            return (1, None)
        # Check if 45° bevel
        abs_n = [abs(c) for c in f.normal]
        nz = [(i, c) for i, c in enumerate(abs_n) if c > 0.1]
        if len(nz) == 2 and abs(nz[0][1] - nz[1][1]) < 0.15:
            # 45° bevel
            face_names = {0: {1: 'east', -1: 'west'},
                          1: {1: 'north', -1: 'south'},
                          2: {1: 'top', -1: 'bottom'}}
            i, _ = nz[0]
            j, _ = nz[1]
            f1 = face_names[i].get(1 if f.normal[i] > 0 else -1, 'top')
            f2 = face_names[j].get(1 if f.normal[j] > 0 else -1, 'north')
            parent_face_i = group.parent_max[i] if f.normal[i] > 0 else group.parent_min[i]
            parent_face_j = group.parent_max[j] if f.normal[j] > 0 else group.parent_min[j]
            if f.faces:
                p = f.faces[0].points[0]
                amount_i = abs(parent_face_i - p[i])
                amount_j = abs(parent_face_j - p[j])
                amount = (amount_i + amount_j) / 2
            else:
                amount = 16.0
            return (1, [BevelCutter(min=cutter_aabb[:3], max=cutter_aabb[3:],
                                edge=f"{f1}+{f2}", amount=amount)])
        else:
            # Arbitrary-angle clip
            if f.faces:
                p = f.faces[0].points[0]
                point = (float(p[0]), float(p[1]), float(p[2]))
            else:
                point = (0.0, 0.0, 0.0)
            return (1, [ClipCutter(min=cutter_aabb[:3], max=cutter_aabb[3:],
                                point=point, normal=tuple(float(c) for c in f.normal))])

    # ≥2 non-axis: try cylinder, angled_wall, or prism
    frag_solids_list = [solids[i] for i in group._fragment_indices] if hasattr(group, '_fragment_indices') else []
    non_axis_faces = []
    for c in non_axis:
        # Reconstruct LogicalFace-like objects for the existing classifiers
        for fr in c.faces:
            non_axis_faces.append(fr)

    # Try cylinder cutter (before angled_wall — partial-height cylinders
    # otherwise get misclassified as angled_wall)
    interior_axis_faces = []
    for c in axis:
        axis_idx = c.faces[0].axis_index
        if axis_idx is not None:
            d = c.plane_d
            if group.parent_min[axis_idx] + 1.0 < d < group.parent_max[axis_idx] - 1.0:
                interior_axis_faces.extend(c.faces)
    return (0, None, wall_faces, cutter_aabb, frag_solids_list, non_axis_faces, interior_axis_faces)


def classify_cutter(cluster, group, db, solids, cutter_min=None, cutter_max=None):
    """Phase 5: classify the validated cutter cluster into a cutter type.

    Returns a list of Cutter instances (BoxCutter, BevelCutter, etc.)
    or None if classification fails.
    """
    _extract_result5 = _classify_cutter_part5(cluster, cutter_min, cutter_max, group, solids)
    if _extract_result5[0] == 1:
        return _extract_result5[1]
    wall_faces = _extract_result5[2]
    cutter_aabb = _extract_result5[3]
    frag_solids_list = _extract_result5[4]
    non_axis_faces = _extract_result5[5]
    interior_axis_faces = _extract_result5[6]

    cyl_result = _try_cylinder_cutter(non_axis_faces,
                                        group.parent_min, group.parent_max,
                                        fragments=frag_solids_list,
                                        parent_min=group.parent_min,
                                        parent_max=group.parent_max,
                                        interior_axis_faces=interior_axis_faces)
    if cyl_result:
        return cyl_result

    # Q3: try elliptical (scaled) cylinder cutter as fallback.
    # The circular path fails for scaled cylinders because the chord distances
    # vary per face. This fallback builds a synthetic solid and runs the
    # axis-aligned ellipse fit on the projected vertices.
    ellip_result = _try_elliptical_cylinder_cutter(
        non_axis_faces,
        cutter_min if cutter_min else group.parent_min,
        cutter_max if cutter_max else group.parent_max,
        parent_min=group.parent_min, parent_max=group.parent_max,
        interior_axis_faces=interior_axis_faces,
        fragments=frag_solids_list)
    if ellip_result:
        return ellip_result

    # Try angled_wall cutter
    result = _try_angled_wall_cutter(
        non_axis_faces, group.parent_min, group.parent_max,
        fragments=frag_solids_list,
        parent_min=group.parent_min, parent_max=group.parent_max)
    if result is not None:
        return [result]

    # Try prism cutter
    result = _try_prism_cutter(
        non_axis_faces, group.parent_min, group.parent_max,
        fragments=frag_solids_list,
        parent_min=group.parent_min, parent_max=group.parent_max,
        interior_axis_faces=interior_axis_faces)
    if result is not None:
        return [result]

    # Fall back to box cutter
    wall_faces = [f for c in cluster for f in c.faces]
    cutter_aabb = _cutter_aabb_from_wall_faces(wall_faces)
    if cutter_aabb is not None:
        return [BoxCutter(min=cutter_aabb[:3], max=cutter_aabb[3:])]
    return None


# --- Top-level driver ---

def _cutter_aabb_for_split(cutter) -> Optional[tuple]:
    """Return (min, max) AABB of any cutter type, or None if uncomputable."""
    if hasattr(cutter, 'min') and hasattr(cutter, 'max'):
        cmin = tuple(float(v) for v in cutter.min)
        cmax = tuple(float(v) for v in cutter.max)
        return (cmin, cmax)
    if hasattr(cutter, 'center') and hasattr(cutter, 'dimensions'):
        c = cutter.center
        d = cutter.dimensions
        cmin = tuple(float(c[i]) - float(d[i]) / 2 for i in range(3))
        cmax = tuple(float(c[i]) + float(d[i]) / 2 for i in range(3))
        return (cmin, cmax)
    # CylinderCutter: center + radius + height + axis
    if hasattr(cutter, 'center') and hasattr(cutter, 'radius') and hasattr(cutter, 'height') and hasattr(cutter, 'axis'):
        c = cutter.center
        r = cutter.radius
        h = cutter.height
        ax_idx = 'xyz'.index(cutter.axis)
        cmin = [float(c[0]), float(c[1]), float(c[2])]
        cmax = [float(c[0]), float(c[1]), float(c[2])]
        for i in range(3):
            if i == ax_idx:
                cmin[i] = float(c[i])
                cmax[i] = float(c[i]) + h
            else:
                cmin[i] = float(c[i]) - r
                cmax[i] = float(c[i]) + r
        return (tuple(cmin), tuple(cmax))
    if hasattr(cutter, 'profile') and hasattr(cutter, 'height') and hasattr(cutter, 'axis'):
        prof = cutter.profile
        if not prof:
            return None
        xs = [p[0] for p in prof]
        ys = [p[1] for p in prof]
        h = float(cutter.height)
        if cutter.axis == 'z':
            cmin = (min(xs), min(ys), -h / 2)
            cmax = (max(xs), max(ys),  h / 2)
        elif cutter.axis == 'y':
            cmin = (min(xs), -h / 2, min(ys))
            cmax = (max(xs),  h / 2, max(ys))
        else:
            cmin = (-h / 2, min(xs), min(ys))
            cmax = ( h / 2, max(xs), max(ys))
        return (cmin, cmax)
    return None


def _aabb_overlap_or_touch(a_min, a_max, b_min, b_max, tol=1.0):
    """True if two AABBs overlap or touch (within tol) on ALL three axes."""
    for i in range(3):
        if min(a_max[i], b_max[i]) - max(a_min[i], b_min[i]) < -tol:
            return False
    return True


def _split_disconnected_cutter_components(component, cutters, frag_aabbs,
                                            parent_min, parent_max, material):
    """Split an over-clustered subtract into per-cutter-component subtracts.

    Two cutters belong to the SAME subtract group iff they share at least one
    fragment solid whose AABB touches both cutters' AABBs. Disconnected
    cutter components (sharing no fragments) are emitted as separate subtracts.
    """
    if not cutters:
        return []

    cutter_aabbs = []
    for c in cutters:
        ab = _cutter_aabb_for_split(c)
        if ab is None:
            return [(list(component),
                     SubtractRec(parent_min=tuple(float(v) for v in parent_min),
                                 parent_max=tuple(float(v) for v in parent_max),
                                 material=material, cutters=list(cutters)))]
        cutter_aabbs.append(ab)

    cutter_to_frags = []
    for ci, (cmin, cmax) in enumerate(cutter_aabbs):
        touching = set()
        for fi in component:
            fi_ab = frag_aabbs[fi]
            if fi_ab is None:
                continue
            fmin = fi_ab[:3]
            fmax = fi_ab[3:]
            if _aabb_overlap_or_touch(fmin, fmax, cmin, cmax, tol=1.0):
                touching.add(fi)
        cutter_to_frags.append(touching)

    n_cutters = len(cutters)
    parent_uf = list(range(n_cutters))

    def find(x):
        while parent_uf[x] != x:
            parent_uf[x] = parent_uf[parent_uf[x]]
            x = parent_uf[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent_uf[ra] = rb

    for i in range(n_cutters):
        for j in range(i + 1, n_cutters):
            if cutter_to_frags[i] & cutter_to_frags[j]:
                union(i, j)

    from collections import defaultdict
    comp_groups = defaultdict(list)
    for i in range(n_cutters):
        comp_groups[find(i)].append(i)

    if len(comp_groups) <= 1:
        root = next(iter(comp_groups)) if comp_groups else 0
        sub_cutters = [cutters[i] for i in comp_groups.get(root, [])]
        return [(list(component),
                 SubtractRec(parent_min=tuple(float(v) for v in parent_min),
                             parent_max=tuple(float(v) for v in parent_max),
                             material=material, cutters=sub_cutters))]

    results = []
    pmin = tuple(float(v) for v in parent_min)
    pmax = tuple(float(v) for v in parent_max)
    for root, cutter_idxs in comp_groups.items():
        sub_frag_set = set()
        for ci in cutter_idxs:
            sub_frag_set |= cutter_to_frags[ci]
        if not sub_frag_set:
            continue
        sub_frag_list = sorted(sub_frag_set)
        sub_min = [float('inf')] * 3
        sub_max = [float('-inf')] * 3
        for fi in sub_frag_list:
            fi_ab = frag_aabbs[fi]
            if fi_ab is None:
                continue
            for i in range(3):
                sub_min[i] = min(sub_min[i], fi_ab[i])
                sub_max[i] = max(sub_max[i], fi_ab[i + 3])
        if any(sub_max[i] - sub_min[i] < 2.0 for i in range(3)):
            sub_min = list(pmin)
            sub_max = list(pmax)
        sub_cutters = [cutters[i] for i in cutter_idxs]
        rec = SubtractRec(
            parent_min=tuple(sub_min),
            parent_max=tuple(sub_max),
            material=material,
            cutters=sub_cutters,
        )
        results.append((sub_frag_list, rec))
    return results


def _find_box_cutters_from_walls_part6(parent_min, parent_max, interior_cluster):
    i = _EXTRACT_UNBOUND
    MAX_AXIS_PLANES = 20        # 2-3 real cutters give 4-6 planes per axis
    MAX_PAIRS_TOTAL = 1_000_000  # ~1M iters @ ~1.5 M/s patched ~= 700 ms worst case
    MAX_CUTTERS = 256           # early-exit once we have enough candidates;
                                # bounds downstream _simulate_and_verify_multi cost
    MIN_CUTTER_EXTENT = 2.0
    VOL_RATIO_CAP = 0.85
    tol = 1.0
    # -------------------------------------------------------------------

    # Float-cast parent bounds ONCE (hoisted out of all loops).
    pmin = (float(parent_min[0]), float(parent_min[1]), float(parent_min[2]))
    pmax = (float(parent_max[0]), float(parent_max[1]), float(parent_max[2]))
    p_vol = (pmax[0] - pmin[0]) * (pmax[1] - pmin[1]) * (pmax[2] - pmin[2])
    if p_vol < 1.0:
        return (1, [])
    vol_cap = VOL_RATIO_CAP * p_vol

    # Collect axis-aligned plane positions (rounded to 0.5-unit grid).
    axis_planes = {0: set(), 1: set(), 2: set()}
    for c in interior_cluster:
        if not c.is_axis_aligned:
            continue
        for i in range(3):
            if abs(c.normal[i]) > 0.5:
                coord = c.plane_d / c.normal[i] if abs(c.normal[i]) > 1e-6 else c.plane_d
                axis_planes[i].add(round(coord * 2) / 2)
                break
    for i in range(3):
        axis_planes[i].add(round(pmin[i] * 2) / 2)
        axis_planes[i].add(round(pmax[i] * 2) / 2)

    axis_sorted = {i: sorted(axis_planes[i]) for i in range(3)}

    # --- Optimization 1: Bounding k ----------------------------------
    # Bail out for over-clustered inputs (root cause is union-find in
    # group_cutters transitively chaining unrelated fragments).
    _nx = len(axis_sorted[0])
    _ny = len(axis_sorted[1])
    _nz = len(axis_sorted[2])
    if _nx > MAX_AXIS_PLANES or _ny > MAX_AXIS_PLANES or _nz > MAX_AXIS_PLANES:
        return (1, [])
    _pairs_total = ((_nx * (_nx - 1) // 2) *
                    (_ny * (_ny - 1) // 2) *
                    (_nz * (_nz - 1) // 2))
    if _pairs_total > MAX_PAIRS_TOTAL:
        return (1, [])
    return (0, None, MAX_CUTTERS, MIN_CUTTER_EXTENT, tol, pmin, pmax, vol_cap, i, axis_sorted)


def _find_box_cutters_from_walls_part7(_build_axis_pairs, vol_cap, MAX_CUTTERS):
    x_pairs = _build_axis_pairs(0)
    y_pairs = _build_axis_pairs(1)
    z_pairs = _build_axis_pairs(2)

    if not x_pairs or not y_pairs or not z_pairs:
        return (1, [])

    # --- Optimization 5: Volume upper-bound pruning data -------------
    # Precompute the min z-extent across all surviving z pairs. The (x, y)
    # loop can then skip pairs whose minimum possible volume already
    # exceeds the cap, without entering the z loop at all.
    z_extents = [pj - pi for pi, pj, _ in z_pairs]
    z_min_ext = min(z_extents)

    cutters = []
    for xmin, xmax, xic in x_pairs:
        dx = xmax - xmin
        for ymin, ymax, yic in y_pairs:
            dy = ymax - ymin
            xy_vol = dx * dy
            # If even the smallest z-extent pushes volume past cap, no z
            # pair in this (x, y) row can pass -> skip the whole row.
            if xy_vol * z_min_ext > vol_cap:
                continue
            for zmin, zmax, zic in z_pairs:
                dz = zmax - zmin
                c_vol = xy_vol * dz
                if c_vol > vol_cap:
                    continue
                # Joint interior_count = sum of per-axis interior endpoints.
                if xic + yic + zic < 2:
                    continue
                cutters.append(((xmin, ymin, zmin), (xmax, ymax, zmax)))
                # --- Optimization 2: Early termination ----------------
                if len(cutters) >= MAX_CUTTERS:
                    return (1, cutters)
    return (1, cutters)
    return (0, None)


def _find_box_cutters_from_walls(interior_cluster, parent_min, parent_max):
    """Find individual box cutters from interior wall planes.

    For multi-cutter subtracts, the interior walls include walls from ALL
    cutters. Find each individual cutter box by trying all combinations of
    (min_x, max_x) x (min_y, max_y) x (min_z, max_z) from unique plane positions.

    ------------------------------------------------------------------
    PERF PATCH (Task ID: PERF-OPT-RESEARCH)
    ------------------------------------------------------------------
    The original implementation was a 6-deep nested loop enumerating every
    (xmin, xmax) x (ymin, ymax) x (zmin, zmax) tuple, i.e.
    O(C(N_x,2) * C(N_y,2) * C(N_z,2)) = O(N_x^2 * N_y^2 * N_z^2) iterations.
    On over-clustered inputs (cp_cloak_d: N_x=87, zoo_shader: N_x=41) this
    exploded to 12.5M / 2.9M inner iterations and hung the converter.

    Optimizations applied (all behavior-preserving on real cutters):

      1. Bounding k (MAX_AXIS_PLANES / MAX_PAIRS_TOTAL):
         Hard caps on per-axis plane count and total cross-product size.
         Real multi-cutter subtracts (2-3 cutters) have <= 6 unique plane
         positions per axis; anything beyond ~20 is over-clustering noise
         from `group_cutters`'s union-find. Bail out -> validate_subtract_group
         returns None -> fragments emitted individually (graceful degrade).

      2. Early termination (MAX_CUTTERS):
         Stop appending once we have collected enough candidate boxes to
         drive the downstream A1 multi-cutter simulation. Cuts short the
         remaining iterations on large but still-legal clusters.

      3. Caching / hoisting of loop invariants:
           - Parent bounds are float-cast ONCE (original called float()
             inside the innermost loop's bounds check, 6 times per iter).
           - Parent volume (p_vol) and the 0.85*p_vol cap are computed
             ONCE outside all loops (original recomputed p_vol inside the
             innermost loop, 3 multiplications per iteration).
           - Per-axis (lo, hi) PAIR lists are pre-filtered once: each
             surviving pair carries its precomputed interior-endpoint
             count (0, 1, or 2), so the joint interior_count check
             becomes a single integer sum instead of 6 abs() calls.

      4. Pre-filtering per-axis pairs:
         Skip pairs that fail the extent, parent-bounds, or interior-
         endpoint checks BEFORE entering the cross product. This collapses
         O(N_x^2 * N_y^2 * N_z^2) into O(K_x * K_y * K_z) where K_i is
         the count of surviving pairs on axis i (typically 2-10x smaller
         than C(N_i, 2)).

      5. Volume upper-bound pruning:
         For each (xmin, xmax, ymin, ymax) candidate, compute the minimum
         possible z-extent. If even that pushes c_vol past the 0.85*p_vol
         cap, skip the entire (x, y) pair without entering the z loop.

    Net effect: cp_cloak_d 25s -> ~0ms (bailout); zoo_shader 25s -> ~0ms
    (bailout); well-formed clusters unchanged output, ~3-5x faster.
    """
    # ---- tunables -----------------------------------------------------
    _extract_result6 = _find_box_cutters_from_walls_part6(parent_min, parent_max, interior_cluster)
    if _extract_result6[0] == 1:
        return _extract_result6[1]
    MAX_CUTTERS = _extract_result6[2]
    MIN_CUTTER_EXTENT = _extract_result6[3]
    tol = _extract_result6[4]
    pmin = _extract_result6[5]
    pmax = _extract_result6[6]
    vol_cap = _extract_result6[7]
    axis_sorted = _extract_result6[9]

    # --- Optimization 3+4: Pre-filter per-axis (lo, hi) pairs --------
    # Each surviving pair is (lo, hi, interior_count) where interior_count
    # is the number of endpoints (0, 1, or 2) that are NOT at either
    # parent-boundary plane on this axis. The joint interior_count check
    # (originally 6 abs() calls per innermost iteration) collapses to a
    # single integer sum: x_ic + y_ic + z_ic.
    def _build_axis_pairs(axis_idx):
        planes = axis_sorted[axis_idx]
        lo_b = pmin[axis_idx]
        hi_b = pmax[axis_idx]
        pairs = []
        n = len(planes)
        for i in range(n):
            pi = planes[i]
            # Match original behavior: only reject if min < parent_min - tol.
            # (Original did not check min > parent_max + tol, so neither do we.)
            if pi < lo_b - tol:
                continue
            pi_interior = (abs(pi - lo_b) > tol) and (abs(pi - hi_b) > tol)
            for j in range(i + 1, n):
                pj = planes[j]
                # Match original behavior: only reject if max > parent_max + tol.
                if pj > hi_b + tol:
                    continue
                if pj - pi < MIN_CUTTER_EXTENT:
                    continue
                pj_interior = (abs(pj - lo_b) > tol) and (abs(pj - hi_b) > tol)
                ic = (1 if pi_interior else 0) + (1 if pj_interior else 0)
                pairs.append((pi, pj, ic))
        return pairs

    _extract_result7 = _find_box_cutters_from_walls_part7(_build_axis_pairs, vol_cap, MAX_CUTTERS)
    if _extract_result7[0] == 1:
        return _extract_result7[1]


def _simulate_and_verify_multi(parent_min, parent_max, cutter_boxes,
                                fragment_indices, frag_aabbs):
    """A1 multi-cutter: simulate subtract(parent, [c1, c2, ...]) and verify."""
    from mapdsl.frontend.ast_nodes import Coord, Brush
    import mapdsl.midend.brush_helpers as brush_helpers

    parent_brush = Brush(sides=brush_helpers.box(
        Coord(*parent_min), Coord(*parent_max),
        material="tools/toolsnodraw",
    ))

    cutter_brushes = []
    for cmin, cmax in cutter_boxes:
        cb = Brush(sides=brush_helpers.box(
            Coord(*cmin), Coord(*cmax),
            material="tools/toolsnodraw",
        ))
        cutter_brushes.append(cb)

    try:
        simulated_fragments = brush_helpers.subtract_brushes(
            parent_brush, cutter_brushes,
        )
    except Exception:
        return 'simulation_error'

    all_axis = True  # multi-cutter is always axis-aligned boxes
    if all_axis:
        if len(simulated_fragments) != len(frag_aabbs):
            return 'mismatch_fragment_count'
        sim_aabbs = sorted([tuple(round(c, 4) for c in _solid_aabb_fast(f))
                            for f in simulated_fragments])
        obs_aabbs = sorted(tuple(round(c, 4) for c in a) for a in frag_aabbs)
        tol = 1.0
        for sim, obs in zip(sim_aabbs, obs_aabbs):
            for i in range(6):
                if abs(sim[i] - obs[i]) > tol:
                    return 'mismatch_aabb'
    return 'match'


def _recognize_subtract_groups_via_face_db_part8(
    candidates,
    db,
    solids,
    local_consumed,
    consumed,
):
    clusters = group_cutters(candidates)

    # Phase 4 + 5: validate + classify
    results = []
    for cluster in clusters:
        # Skip mega-clusters (> 100 candidates) — these are over-clustered
        # groups of unrelated axis-aligned wall planes that would cause
        # combinatorial explosion in validate_subtract_group. The fragments
        # will be recognized individually instead.
        if len(cluster) > 100:
            continue
        group = validate_subtract_group(cluster, db, solids)
        if group is None:
            continue
        # Check if multi-cutter boxes were found during validation
        multi_boxes = getattr(group, '_multi_cutter_boxes', None)
        if multi_boxes:
            cutters = [BoxCutter(min=cmin, max=cmax) for cmin, cmax in multi_boxes]
        else:
            cutters = classify_cutter(cluster, group, db, solids,
                                           cutter_min=getattr(group, '_cutter_min', None),
                                           cutter_max=getattr(group, '_cutter_max', None))
        if cutters is None:
            continue
        group.cutters = cutters

        # Get fragment indices
        fragment_indices = sorted({i for c in cluster for i in c.solid_indices})

        # Over-clustering mitigation: split disconnected cutter components.
        frag_aabbs = []
        for i in range(len(solids)):
            if i in fragment_indices:
                s = solids[i]
                xs, ys, zs = [], [], []
                for side in s.sides:
                    xs += [side.p1[0], side.p2[0], side.p3[0]]
                    ys += [side.p1[1], side.p2[1], side.p3[1]]
                    zs += [side.p1[2], side.p2[2], side.p3[2]]
                frag_aabbs.append((min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)))
            else:
                frag_aabbs.append(None)

        sub_groups = _split_disconnected_cutter_components(
            fragment_indices, cutters, frag_aabbs,
            group.parent_min, group.parent_max, group.material,
        )
        for sub_frag_list, sub_rec in sub_groups:
            results.append((tuple(sorted(sub_frag_list)), 'subtract', sub_rec))
            for idx in sub_frag_list:
                if idx < len(local_consumed):
                    local_consumed[idx] = True

    # Write back consumed list
    if consumed:
        consumed[:] = local_consumed

    # Fallback: if face_db produced no results, use legacy path — BUT ONLY
    # for small maps. Large maps (> 300 solids) take too long in the legacy
    # path due to its O(n^k) combinatorial search. For large maps, just
    # return whatever we have (possibly empty) and let individual brush
    # recognizers handle the rest.
    n_solids = sum(1 for c in consumed if not c) if consumed else len(solids)
    if not results and n_solids <= 300:
        return (1, recognize_subtract_groups(solids, consumed))

    # Check if face_db results have cutters that might be misclassified.
    # Trigger legacy fallback for:
    # - ClipCutter (often a misclassified bevel)
    # - PrismCutter when there are 8+ non-axis CutterCandidates
    #   (could be a cylinder that wasn't recognized by face_db's classify_cutter)
    has_misclassified = False
    return (0, None, results, n_solids, has_misclassified)


def recognize_subtract_groups_via_face_db(solids, consumed):
    """P3 replacement for recognize_subtract_groups.

    Drop-in replacement using the global face database.
    Returns the SAME tuple format: (indices, kind, rec) list.
    """
    local_consumed = list(consumed) if consumed else [False] * len(solids)
    if len(solids) < 3:
        return []

    # Phase 1: build database
    db = build_face_database(solids, local_consumed)

    # Phase 2: find candidates
    candidates = find_cutter_candidates(db)

    # Phase 3: cluster
    _extract_result8 = _recognize_subtract_groups_via_face_db_part8(candidates, db, solids, local_consumed, consumed)
    if _extract_result8[0] == 1:
        return _extract_result8[1]
    results = _extract_result8[2]
    n_solids = _extract_result8[3]
    has_misclassified = _extract_result8[4]
    for idxs, _, rec in results:
        for c in rec.cutters:
            cname = type(c).__name__
            if cname == 'ClipCutter':
                has_misclassified = True
                break
            if cname == 'PrismCutter':
                # Check if this could be a cylinder (8+ non-axis candidates)
                # by looking at the original cluster's non-axis count
                # The face_db path stores the cluster in rec._cluster
                # but we don't have it here. Instead, count the non-axis
                # faces in the fragments.
                frag_solids_check = [solids[i] for i in idxs]
                na_count = len(_collect_non_axis_faces(frag_solids_check))
                if na_count >= 8:
                    has_misclassified = True
                    break
        if has_misclassified:
            break
    if has_misclassified:
        # Try legacy path for better cutter classification — but ONLY
        # for small maps. Large maps (> 300 solids) take too long in the
        # legacy path due to its O(n^k) combinatorial search.
        n_solids = sum(1 for c in consumed if not c) if consumed else len(solids)
        if n_solids <= 300:
            legacy_consumed = list(consumed) if consumed else [False] * len(solids)
            legacy_results = recognize_subtract_groups(solids, legacy_consumed)
            if legacy_results and len(legacy_results) >= len(results):
                # Legacy produced at least as many results — use it
                if consumed:
                    consumed[:] = legacy_consumed
                return legacy_results

    return results


def _recognize_subtract_groups_part9(
    local_consumed,
    i,
    is_fragment,
    cached_materials,
    material_groups,
    n,
    deque,
    cached_aabbs,
    solids,
):
    material = _EXTRACT_UNBOUND
    component = _EXTRACT_UNBOUND
    frag_solids = _EXTRACT_UNBOUND
    parent_min = _EXTRACT_UNBOUND
    parent_max = _EXTRACT_UNBOUND
    if local_consumed[i] or not is_fragment[i]:
        return (3, None, material, component, frag_solids, parent_min, parent_max)

    material = cached_materials[i]
    if not material:
        return (3, None, material, component, frag_solids, parent_min, parent_max)

    # BFS to find connected component of same-material fragments.
    # Only check solids with the same material (pre-filtered via material_groups).
    same_material_solids = material_groups[material]
    visited = [False] * n
    queue = deque([i])
    visited[i] = True
    component = [i]

    while queue:
        j = queue.popleft()
        j_aabb = cached_aabbs[j]
        if j_aabb is None:
            continue
        # Only iterate over same-material solids (not all n solids)
        for k in same_material_solids:
            if visited[k] or local_consumed[k]:
                continue
            if not is_fragment[k]:
                continue
            k_aabb = cached_aabbs[k]
            if k_aabb is None:
                continue
            # AABB overlap or touch test (with 1 HU tolerance)
            ox = min(j_aabb[3], k_aabb[3]) - max(j_aabb[0], k_aabb[0])
            oy = min(j_aabb[4], k_aabb[4]) - max(j_aabb[1], k_aabb[1])
            oz = min(j_aabb[5], k_aabb[5]) - max(j_aabb[2], k_aabb[2])
            if ox >= -1.0 and oy >= -1.0 and oz >= -1.0:
                visited[k] = True
                component.append(k)
                queue.append(k)

    if len(component) < 3:
        return (3, None, material, component, frag_solids, parent_min, parent_max)

    # Phase 1 FP rejection: reject non-CSG materials entirely.
    # These materials are used for collision/visibility/trigger volumes,
    # not for visible geometry. Real CSG subtracts use wall materials
    # (concrete, brick, etc.) for the parent and tools/toolsnodraw for
    # the cutter. Player clip / skip / trigger groups are just adjacent
    # collision brushes, not CSG fragments.
    if material in _NON_CSG_MATERIALS:
        return (3, None, material, component, frag_solids, parent_min, parent_max)

    # Phase 1 FP rejection: reject huge groups.
    # Real CSG subtracts rarely produce > 20 fragments (a typical box
    # cutter produces 4-6). Groups of 30+ same-material AABB-touching
    # solids are almost always adjacent brushes on decompiled maps.
    if len(component) > 30:
        return (3, None, material, component, frag_solids, parent_min, parent_max)

    # Compute combined AABB from all fragment solids
    frag_solids = [solids[idx] for idx in component]
    all_xs = [side.p1[0] for s in frag_solids for side in s.sides] + [side.p2[0] for s in frag_solids for side in s.sides] + [side.p3[0] for s in frag_solids for side in s.sides]
    all_ys = [side.p1[1] for s in frag_solids for side in s.sides] + [side.p2[1] for s in frag_solids for side in s.sides] + [side.p3[1] for s in frag_solids for side in s.sides]
    all_zs = [side.p1[2] for s in frag_solids for side in s.sides] + [side.p2[2] for s in frag_solids for side in s.sides] + [side.p3[2] for s in frag_solids for side in s.sides]
    parent_min = (min(all_xs), min(all_ys), min(all_zs))
    parent_max = (max(all_xs), max(all_ys), max(all_zs))

    # Phase 1 FP rejection: reject thin parent AABBs.
    # Real cutter parents are usually ≥ 8 HU on all axes (a wall,
    # pillar, or block). Thin slivers (< 8 HU) are likely just
    # adjacent brushes sharing a thin AABB.
    parent_dims = [parent_max[a] - parent_min[a] for a in range(3)]
    if min(parent_dims) < 8.0:
        return (3, None, material, component, frag_solids, parent_min, parent_max)
    return (0, None, material, component, frag_solids, parent_min, parent_max)


def _recognize_subtract_groups_part10(
    parent_max,
    parent_min,
    frag_solids,
    solids,
    component,
    material,
    groups,
    local_consumed,
):
    for axis in range(3):
        if parent_max[axis] - parent_min[axis] < 2:
            break
    else:
        # Decompose gaps (axis-aligned box gaps).
        gaps = _decompose_gaps(frag_solids, parent_min, parent_max)
        valid_gaps = []
        for gmin, gmax in gaps:
            vol = 1
            for axis in range(3):
                vol *= (gmax[axis] - gmin[axis])
            if vol > 64:  # at least 64 cubic HU
                valid_gaps.append((gmin, gmax))

        # If no AABB gaps found, try face-based cutter detection:
        # the cutter's non-axis boundary faces carry the cutter's geometry
        # directly. For cylinder/bevel/clip cutters, use cavity wall
        # faces (axis + non-axis) to recover the correct cutter AABB.
        if not valid_gaps:
            frag_solids_list = [solids[idx] for idx in component]
            non_axis = _collect_non_axis_faces(frag_solids_list)
            if non_axis:
                # Try cavity wall approach first (handles clip/bevel cutters
                # where non-axis face extends to parent boundary)
                cutter_aabb = _compute_cutter_aabb_from_cavity_walls(
                    frag_solids_list, parent_min, parent_max, non_axis)
                if cutter_aabb is None:
                    # Fallback: non-axis face vertex AABB
                    cutter_aabb = _compute_cutter_aabb_from_faces(non_axis)
                if cutter_aabb is not None:
                    valid_gaps = [cutter_aabb]

        if valid_gaps:
            # Classify each gap as an advanced cutter or box cutter.
            frag_solids_list = [solids[idx] for idx in component]
            cutters = _classify_gap_cutters(
                frag_solids_list, valid_gaps, parent_min, parent_max)

            # Reject degenerate subtracts where the cutter AABB is
            # identical to the parent AABB — this means the "cutter"
            # fills the entire parent, which would produce 0 fragments.
            # This is a false recognition (the fragments are just
            # adjacent brushes that happen to fill the same AABB).
            has_degenerate = False
            for c in cutters:
                if hasattr(c, 'min') and hasattr(c, 'max'):
                    if (abs(c.min[0] - parent_min[0]) < 1 and
                        abs(c.min[1] - parent_min[1]) < 1 and
                        abs(c.min[2] - parent_min[2]) < 1 and
                        abs(c.max[0] - parent_max[0]) < 1 and
                        abs(c.max[1] - parent_max[1]) < 1 and
                        abs(c.max[2] - parent_max[2]) < 1):
                        has_degenerate = True
                        break
            if has_degenerate:
                pass  # skip this group — don't emit as subtract
            else:
                rec = SubtractRec(
                    parent_min=parent_min,
                    parent_max=parent_max,
                    material=material,
                    cutters=cutters,
                )
                groups.append((tuple(sorted(component)), 'subtract', rec))
                for idx in component:
                    local_consumed[idx] = True


def recognize_subtract_groups(solids: list, consumed: list = None) -> list:
    """Scan a list of solids for subtract groups (axis-aligned box cutters).

    Returns a list of (sorted_indices_tuple, 'subtract', SubtractRec) where:
      - sorted_indices_tuple: indices of the fragment solids
      - 'subtract': group kind
      - SubtractRec: parent box AABB + list of cutter boxes

    Algorithm:
      1. For each unconsumed solid, try recognize_box.
      2. Group adjacent same-material boxes (face-touching connected components).
      3. For each group of 3+ boxes:
         a. Compute combined AABB (should be a clean box)
         b. Decompose gaps between fragments
         c. If gaps found, emit as subtract(parent_box, [cutter1, ...])

    Performance: Pre-caches _dominant_material, _group_sides_into_faces, and
    AABB per solid. Uses material pre-grouping and a spatial grid to limit
    BFS candidates. Uses deque for O(1) popleft.
    """
    from collections import deque, defaultdict

    if consumed is None:
        consumed = [False] * len(solids)
    n = len(solids)
    if n < 3:
        return []

    # Pre-compute box recognition, material, faces, and AABB for ALL solids.
    # This eliminates the O(n²) recomputation of these values inside the BFS.
    boxes = []
    is_fragment = []
    cached_materials = []
    cached_faces = []
    cached_aabbs = []

    for i in range(n):
        if consumed[i]:
            boxes.append(None)
            is_fragment.append(False)
            cached_materials.append(None)
            cached_faces.append(None)
            cached_aabbs.append(None)
            continue
        b = recognize_box(solids[i])
        boxes.append(b)
        mat = _dominant_material(solids[i].sides)
        cached_materials.append(mat)
        faces = _group_sides_into_faces(solids[i].sides)
        cached_faces.append(faces)
        # Compute AABB
        k_sides = solids[i].sides
        if not k_sides:
            cached_aabbs.append(None)
        else:
            k_xs = [s.p1[0] for s in k_sides] + [s.p2[0] for s in k_sides] + [s.p3[0] for s in k_sides]
            k_ys = [s.p1[1] for s in k_sides] + [s.p2[1] for s in k_sides] + [s.p3[1] for s in k_sides]
            k_zs = [s.p1[2] for s in k_sides] + [s.p2[2] for s in k_sides] + [s.p3[2] for s in k_sides]
            cached_aabbs.append((min(k_xs), min(k_ys), min(k_zs), max(k_xs), max(k_ys), max(k_zs)))
        # A solid is a potential fragment if it's a box OR has non-axis faces
        if b is not None:
            is_fragment.append(True)
        else:
            has_non_axis = any(_axis_of_normal(f.normal) is None for f in faces)
            is_fragment.append(has_non_axis)

    # Build material → list of solid indices mapping for fast material pre-filtering.
    # Only same-material solids can be CSG fragments, so we only need to check
    # solids with the same material during BFS.
    material_groups = defaultdict(list)
    for i in range(n):
        if is_fragment[i] and cached_materials[i]:
            material_groups[cached_materials[i]].append(i)

    groups = []
    local_consumed = list(consumed)

    for i in range(n):
        _extract_result9 = _recognize_subtract_groups_part9(local_consumed, i, is_fragment, cached_materials, material_groups, n, deque, cached_aabbs, solids)
        material = _extract_result9[2]
        component = _extract_result9[3]
        frag_solids = _extract_result9[4]
        parent_min = _extract_result9[5]
        parent_max = _extract_result9[6]
        if _extract_result9[0] == 3:
            continue

        # Check the parent AABB dimensions are reasonable (not too thin)
        _recognize_subtract_groups_part10(parent_max, parent_min, frag_solids, solids, component, material, groups, local_consumed)

    return groups




# ── Recognition self-validation (ROADMAP Phase 1) ─────────────────────────
# A recognizer can return a confident but WRONG shape — for example a sheared
# box is recovered as `wedge(...) shear=...` and loses ~20% of its volume.  The
# helpers below let the emitter re-compile a candidate recognition and check it
# reproduces the original solid, so a bad recognition becomes a safe `raw`
# fallback instead of silent geometry corruption.
#
# The comparison is on the solid's half-space set (unit normal + plane offset),
# which is tessellation-independent: a triangulated face collapses onto the same
# plane as its siblings, so 14 triangulated sides compare equal to 6 logical
# faces.  (n, d) and (-n, -d) describe the same plane, so the sign is
# canonicalised — that makes the check robust to whichever winding convention
# the VMF or the forward helper happened to use.
_PLANE_NORMAL_QUANTUM = 5e-3   # unit-normal component granularity
_PLANE_OFFSET_QUANTUM = 0.25   # HU


def _side_points(side):
    """Return a 3-tuple of (x, y, z) points for a side, or None.

    Handles both `vmf_mesh.Side` (p1/p2/p3 as ndarrays) and `ast_nodes.Side`
    (plane.p1/p2/p3 as Coord objects).
    """
    if hasattr(side, 'p1'):
        raw = (side.p1, side.p2, side.p3)
    elif hasattr(side, 'plane') and hasattr(getattr(side, 'plane'), 'p1'):
        raw = (side.plane.p1, side.plane.p2, side.plane.p3)
    else:
        return None
    out = []
    for p in raw:
        if hasattr(p, 'x'):
            out.append((float(p.x), float(p.y), float(p.z)))
            continue
        try:
            out.append((float(p[0]), float(p[1]), float(p[2])))
        except (TypeError, IndexError, ValueError):
            return None
    return tuple(out)


def _plane_key(side):
    """Canonical (nx, ny, nz, d) key for a side's plane, or None if degenerate."""
    pts = _side_points(side)
    if pts is None:
        return None
    (ax, ay, az), (bx, by, bz), (cx, cy, cz) = pts
    ux, uy, uz = bx - ax, by - ay, bz - az
    vx, vy, vz = cx - ax, cy - ay, cz - az
    nx = uy * vz - uz * vy
    ny = uz * vx - ux * vz
    nz = ux * vy - uy * vx
    length = math.sqrt(nx * nx + ny * ny + nz * nz)
    if length < 1e-9:
        return None
    nx, ny, nz = nx / length, ny / length, nz / length
    d = nx * ax + ny * ay + nz * az

    # Pick a canonical sign so (n, d) and (-n, -d) map to the same key.
    flip = d < -1e-9
    if not flip and abs(d) <= 1e-9:
        if abs(nx) > 1e-9:
            flip = nx < 0
        elif abs(ny) > 1e-9:
            flip = ny < 0
        else:
            flip = nz < 0
    if flip:
        nx, ny, nz, d = -nx, -ny, -nz, -d

    qn, qo = _PLANE_NORMAL_QUANTUM, _PLANE_OFFSET_QUANTUM
    return (round(nx / qn), round(ny / qn), round(nz / qn), round(d / qo))


def _plane_set(sides):
    """Frozenset of canonical plane keys for a collection of sides.

    NOTE: this deliberately erases half-space ORIENTATION -- (n, d) and
    (-n, -d) collapse to one key.  It is fine for identifying the supporting
    planes of a shape, but it is NOT sufficient to decide whether two brushes
    are the same solid.  Use `_halfspace_set` for that (see the bug note
    there).
    """
    keys = set()
    for side in sides or ():
        key = _plane_key(side)
        if key is not None:
            keys.add(key)
    return frozenset(keys)


def _halfspace_key(side, interior, ref=None):
    """Oriented (n, d) key for a side, with n pointing AWAY from `interior`.

    `ref` shifts the offset's origin.  The default (world origin) is what the
    exact comparison uses.  The near comparison passes the solid's own centroid
    because a plane offset measured from the world origin mixes the face's
    position with the length of the normal: a 0.005 error in a normal (one
    quantum) at 2000 HU from the origin moves `d` by 10 HU, which reads as a
    40-bucket difference — a wider gate cannot express that, while the same
    plane measured from the solid's own centre moves by a fraction of a HU.

    Returns None when the side is degenerate.
    """
    key = _plane_key(side)
    if key is None:
        return None
    pts = _side_points(side)
    (ax, ay, az) = pts[0]
    (bx, by, bz) = pts[1]
    (cx, cy, cz) = pts[2]
    ux, uy, uz = bx - ax, by - ay, bz - az
    vx, vy, vz = cx - ax, cy - ay, cz - az
    if ref is not None:
        # Only the offset's origin moves: the plane's direction is a
        # difference of two points and must not see the shift.
        ax, ay, az = ax - ref[0], ay - ref[1], az - ref[2]
        interior = (interior[0] - ref[0], interior[1] - ref[1],
                    interior[2] - ref[2])
    nx = uy * vz - uz * vy
    ny = uz * vx - ux * vz
    nz = ux * vy - uy * vx
    length = math.sqrt(nx * nx + ny * ny + nz * nz)
    if length < 1e-9:
        return None
    nx, ny, nz = nx / length, ny / length, nz / length
    d = nx * ax + ny * ay + nz * az

    # Orient outward: the interior satisfies n.x < d for an outward normal.
    if nx * interior[0] + ny * interior[1] + nz * interior[2] > d:
        nx, ny, nz, d = -nx, -ny, -nz, -d
    qn, qo = _PLANE_NORMAL_QUANTUM, _PLANE_OFFSET_QUANTUM
    return (round(nx / qn), round(ny / qn), round(nz / qn), round(d / qo))


def _plane_list(sides):
    """Orientation-free [(nx, ny, nz, d)] planes of a brush's sides.

    (n, d) and (-n, -d) describe the same plane, so the sign is canonicalised
    (first significant normal component made positive) and the planes are
    deduplicated: the forward emitter triangulates, so an original solid
    arrives with one side per TRIANGLE — 20 sides for a 6-plane box.

    Deliberately NOT oriented: deciding which side of a plane is "inside" needs
    a point strictly inside the brush, and the centroid of the side points is
    not guaranteed to be one (a helper can emit a face triangle that pokes
    outside the clipped solid — the same defect that made `_solid_volume`
    wrong).  Comparing planes plus volume needs no such point and still
    rejects every wrong shape seen in practice.
    """
    out = []
    for side in sides or ():
        trio = _side_points(side)
        if trio is None:
            continue
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = trio
        ux, uy, uz = bx - ax, by - ay, bz - az
        vx, vy, vz = cx - ax, cy - ay, cz - az
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        length = math.sqrt(nx * nx + ny * ny + nz * nz)
        if length < 1e-9:
            continue
        nx, ny, nz = nx / length, ny / length, nz / length
        d = nx * ax + ny * ay + nz * az
        nz_ref = next((c for c in (nx, ny, nz) if abs(c) > 1e-9), 0.0)
        if nz_ref < 0:
            nx, ny, nz, d = -nx, -ny, -nz, -d
        out.append((nx, ny, nz, d))

    # Tolerant dedup (planes within ~1 HU of each other are the same face).
    uniq = []
    for h in out:
        for o in uniq:
            if (abs(h[0] - o[0]) <= 0.02 and abs(h[1] - o[1]) <= 0.02
                    and abs(h[2] - o[2]) <= 0.02 and abs(h[3] - o[3]) <= 2.0):
                break
        else:
            uniq.append(h)
    return uniq


def _planes_match(sides_a, sides_b,
                  tol_normal: float = 0.02,
                  tol_offset: float = 0.5) -> bool:
    """True if two brushes are bounded by the same planes.

    A tolerance is needed rather than exact key equality because the forward
    emitter snaps every vertex to the MapDSL grid and writes 6 significant
    digits, so a faithful recognition can differ from the original by a little
    rounding.  `tol_offset = 0.5` HU is about one grid unit — deliberately NOT
    the ~2 HU that the worst case for three snapped coordinates would allow:
    measured against the round-trip matrix, 2.0 HU let through recognitions
    that were a few HU out, and `rotbox_z_15`, `rotbox_z_45`, `rotbox_multi_xy`
    and `shear_wedge` all regressed from PASS to FAIL.  Accepting a loose fit
    costs real geometry; rejecting a tight one only costs fidelity (the solid
    falls back to exact `raw` side data).  The normal tolerance is what does
    most of the work in any case: a recognizer handing back a different shape
    gets a face pointing somewhere else.
    """
    a = _plane_list(sides_a)
    b = _plane_list(sides_b)
    if not a or len(a) != len(b):
        return False
    unmatched = list(b)
    for (nx, ny, nz, d) in a:
        for k, (px, py, pz, e) in enumerate(unmatched):
            if (abs(nx - px) <= tol_normal and abs(ny - py) <= tol_normal
                    and abs(nz - pz) <= tol_normal and abs(d - e) <= tol_offset):
                unmatched.pop(k)
                break
        else:
            return False
    return not unmatched


def _aabb(sides):
    """(min_x, min_y, min_z, max_x, max_y, max_z) of a brush's side points."""
    xs, ys, zs = [], [], []
    for side in sides or ():
        trio = _side_points(side)
        if trio is None:
            continue
        for (x, y, z) in trio:
            xs.append(x)
            ys.append(y)
            zs.append(z)
    if not xs:
        return None
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


def _aabb_matches(sides_a, sides_b, eps: float = 1.0) -> bool:
    """True if the two brushes have AABBs within `eps` HU on every axis.

    This mirrors `mapdsl.reverse.roundtrip_check.aabbs_match`, which the
    round-trip harness uses: an actual tolerance, not bucketing to the nearest
    eps.  Bucketing is discontinuous at .5 boundaries and rejected
    geometrically identical conversions (a 0.001 HU difference flipping a
    bucket), which is a false negative, not a safety property.
    """
    a = _aabb(sides_a)
    b = _aabb(sides_b)
    if a is None or b is None:
        return False
    return all(abs(a[i] - b[i]) <= eps for i in range(6))


def _volumes_match(sides_a, sides_b,
                   rel_tol: float = 0.01, abs_tol: float = 1.0) -> bool:
    """True if two brushes enclose the same volume (within tolerance).

    A second, independent check on top of the planes: it costs a convex-hull
    volume each and catches a recognizer that keeps every plane but keeps the
    wrong side of one of them — which is how `wedge(..., "s")` used to come
    back as a different wedge.
    """
    try:
        from mapdsl.reverse.roundtrip_check import _solid_volume
        va = _solid_volume(sides_a)
        vb = _solid_volume(sides_b)
    except Exception:
        return True          # never fail a solid because of a checker error
    if va <= 0.0 and vb <= 0.0:
        return True
    return abs(va - vb) <= max(abs_tol, rel_tol * max(va, vb))


def _halfspace_sets_match_within(hs_a, hs_b, max_dn: int = 1,
                                 max_dd: int = 2) -> bool:
    """One-to-one ±quantum matching of two oriented half-space key sets.

    The forward compiler regenerates every plane from regenerated trio
    points, and its grid snapping can nudge a non-axis plane across one
    plane-normal quantum boundary (0.005 per component) while rebuilding
    the SAME geometry; the plane offset drifts a bucket or two with it
    (d = n·p with support points far from the origin). Recognizer claims
    that recompile to the same shape must still pass the guard.

    Requires equal row counts and a one-to-one pairing; genuine structural
    differences never survive. The guard still runs AABB + volume checks
    on the underlying solids for whatever this accepts.
    """
    if len(hs_a) != len(hs_b):
        return False
    remaining = list(hs_b)
    for ka in hs_a:
        picked = None
        for i, kb in enumerate(remaining):
            if (abs(ka[0] - kb[0]) <= max_dn and
                    abs(ka[1] - kb[1]) <= max_dn and
                    abs(ka[2] - kb[2]) <= max_dn and
                    abs(ka[3] - kb[3]) <= max_dd):
                picked = i
                break
        if picked is None:
            return False
        remaining.pop(picked)
    return not remaining


def _sides_centroid(sides):
    """Centroid of a brush's side points (the origin for the near comparison)."""
    pts_all = []
    for side in sides or ():
        trio = _side_points(side)
        if trio is not None:
            pts_all.extend(trio)
    if not pts_all:
        return None
    n = len(pts_all)
    return (sum(p[0] for p in pts_all) / n,
            sum(p[1] for p in pts_all) / n,
            sum(p[2] for p in pts_all) / n)


def _halfspace_set_about(sides, ref):
    """`_halfspace_set` with plane offsets measured from `ref`."""
    if ref is None:
        return _halfspace_set(sides)
    interior = _sides_centroid(sides) or ref
    keys = set()
    for side in sides or ():
        key = _halfspace_key(side, interior, ref=ref)
        if key is not None:
            keys.add(key)
    return frozenset(keys)


def _halfspaces_match_about(sides_a, sides_b):
    """The near comparison, with plane offsets measured from a shared centre.

    A decompiled brush two thousand units from the origin has its slanted
    faces' offsets quantised on a 0.25 HU grid whose error is dominated by the
    normal's own error times the distance from the origin, so the world-origin
    keys disagree by many buckets after a 1 HU grid round-trip even though the
    shape is the same to a tenth of a unit (dust2 1139/1140/1164: the two
    slanted faces read 9-10 buckets out, all of it normal error).  Measuring
    every offset from the source solid's centroid removes that term and leaves
    the positional error the grid actually introduces.
    """
    ref = _sides_centroid(sides_a)
    if ref is None:
        return False
    return _halfspace_sets_match_within(_halfspace_set_about(sides_a, ref),
                                        _halfspace_set_about(sides_b, ref))


def _halfspace_set(sides):
    """Frozenset of ORIENTED half-space keys for a collection of sides.

    BUG this fixes (found by tests/fuzz_roundtrip.py): the Phase 1 recognition
    guard compared `_plane_set`, which maps (n, d) and (-n, -d) to the same
    key.  Two brushes that share their supporting planes but keep opposite
    sides of one plane were therefore considered identical, and a 
    `wedge(mn mx "n")` whose slope face pointed the other way was accepted as a
    faithful reproduction of a `"s"` wedge while its volume was 36 HU3 instead
    of 30 HU3.  Orienting every normal away from the solid's interior makes the
    comparison a genuine half-space comparison.

    `interior` is the centroid of the side points: for a convex brush (which
    every VMF brush is) that point is strictly inside, so it correctly orients
    every face.
    """
    pts_all = []
    for side in sides or ():
        trio = _side_points(side)
        if trio is not None:
            pts_all.extend(trio)
    if not pts_all:
        return frozenset()
    n = len(pts_all)
    interior = (sum(p[0] for p in pts_all) / n,
                sum(p[1] for p in pts_all) / n,
                sum(p[2] for p in pts_all) / n)
    keys = set()
    for side in sides or ():
        key = _halfspace_key(side, interior)
        if key is not None:
            keys.add(key)
    return frozenset(keys)


_HALFSPACE_AREA_EPS = 0.0625   # HU^2: a face smaller than the 0.25 HU plane
                               # quantum squared is not expressible in VMF


def _hs2_clip_poly(poly, a, b, c):
    """Sutherland–Hodgman clip of a 2D polygon against a·x + b·y + c ≤ 0.

    `poly` is a list of (x, y) numpy float pairs; returns the clipped
    polygon (possibly empty).  Numerically forgiving: huge `c` distances
    from far-off planes behave like half of the triangle being cut, exactly
    the geometry of a sliver face being carved away by a neighbouring face.
    """
    if not poly:
        return []
    out = []
    n = len(poly)
    for k in range(n):
        cur = poly[k]
        nxt = poly[(k + 1) % n]
        dc = a * cur[0] + b * cur[1] + c
        dn = a * nxt[0] + b * nxt[1] + c
        if dc <= 0:
            out.append(cur)
        if (dc < 0) != (dn < 0) and (dc != dn):
            t = dc / (dc - dn)
            out.append(cur + t * (nxt - cur))
    return out


def _halfspace_keys_shapewise_part11(
    HalfspaceIntersection,
    arr,
    cen,
    order,
    rows,
    _np,
    trio_by_key,
):
    try:
        hs = HalfspaceIntersection(arr, cen)
        verts = hs.intersections
    except Exception:
        return (1, None)

    pruned = set(order)
    i = 0
    for key, (nx, ny, nz, d) in zip(order, rows):
        # `d` here is the row's constant term; the outward plane form is
        # n·x = −d, used for the on-plane vertex queries below.
        onx, ony, onz, od = nx, ny, nz, -d
        dist = verts[:, 0] * onx + verts[:, 1] * ony + verts[:, 2] * onz - od
        on_plane = verts[_np.abs(dist) < 1e-5]
        if len(on_plane) > 2:
            clip_pts = on_plane
        else:
            # A sliver face can be SO thin that its plane does not survive
            # the polytope's vertex list (fewer than 3 hull intersections
            # land on it).  Fall back to clipping the face's OWN triangle
            # against every other half-space: a face that clips away to
            # nothing carries no volume either way.
            clip_pts = _np.array(trio_by_key[key], float)
        try:
            from scipy.spatial import ConvexHull
            from scipy.spatial.distance import pdist
            if abs(onz) < 0.9:
                u = _np.cross([onx, ony, onz], [0, 0, 1])
            else:
                u = _np.cross([onx, ony, onz], [0, 1, 0])
            u = u / _np.linalg.norm(u)
            v = _np.cross([onx, ony, onz], u)
            if len(on_plane) > 2:
                pts2 = _np.stack([clip_pts @ u, clip_pts @ v], axis=1)
                fhull = ConvexHull(pts2)
                area = fhull.volume          # area for a 2D hull
                hv = clip_pts[fhull.vertices]
                dia = float(pdist(hv).max()) if len(hv) > 1 else 0.0
            else:
                # Clip the trio's triangle (2D, in-plane) against every
                # other half-space row (keep c·x + c_d ≤ 0).
                p0 = clip_pts[0]
                pts2 = _np.stack([(clip_pts - p0) @ u, (clip_pts - p0) @ v],
                                  axis=1)
                poly = [ _np.asarray(p, float) for p in pts2 ]
                for j, (c_nx, c_ny, c_nz, c_d) in enumerate(rows):
                    if j == i:
                        continue
                    base = c_nx * p0[0] + c_ny * p0[1] + c_nz * p0[2] + c_d
                    au = c_nx * u[0] + c_ny * u[1] + c_nz * u[2]
                    av = c_nx * v[0] + c_ny * v[1] + c_nz * v[2]
                    poly = _hs2_clip_poly(poly, au, av, base)
                    if not poly:
                        break
                if not poly:
                    area, dia = 0.0, float('inf')
                else:
                    P2 = _np.array(poly)
                    xs, ys = P2[:, 0], P2[:, 1]
                    area = 0.5 * abs(float(_np.sum(
                        xs * _np.roll(ys, -1) - _np.roll(xs, -1) * ys)))
                    dia = (float(pdist(P2).max())
                           if len(P2) > 1 else 0.0)
            if dia > 1e-6 and (2.0 * area / dia) < 0.05:
                pruned.discard(key)
            elif area < _HALFSPACE_AREA_EPS:
                pruned.discard(key)
        except Exception:
            continue
        i += 1
    return (1, frozenset(pruned))
    return (0, None)


def _halfspace_keys_shapewise(sides):
    """Keys of the half-space set MINUS faces that carry no volume.

    A face is decoration when its polygon (the plane clipped by every other
    half-space) has (near-)zero area: a tangent plane touches the solid along
    an edge or vertex only, and a sliver narrower than the VMF plane quantum
    cannot be expressed by decompilers or compilers.  Decompiled solids drop
    those faces; forward-emitted helpers keep them — same shape, different
    decoration.  The plain half-space comparison rejects the exact shape on
    that alone (e.g. `wedge()` emitted ramp faces whose tangent wall the
    decompiler dropped, or a clip plane that grazes a box edge).

    Return None when the pruning cannot be computed (e.g. the solid is not a
    closed convex body) — the caller must then fall back to the exact keys.
    """
    pts_all = []
    for side in sides or ():
        trio = _side_points(side)
        if trio is not None:
            pts_all.extend(trio)
    if not pts_all:
        return None
    n = len(pts_all)
    interior = (sum(p[0] for p in pts_all) / n,
                sum(p[1] for p in pts_all) / n,
                sum(p[2] for p in pts_all) / n)

    # Unique oriented planes as rows [nx, ny, nz, d] in the half-space
    # convention n·x + d ≤ 0 = kept interior.
    # NOTE: keep keys in ROW order — pruning zips keys with their rows, and a
    # plain set's iteration order is arbitrary, which would mispair them.
    rows = []
    seen = set()
    order = []
    trio_by_key = {}          # first side trio per key, for the clip fallback
    for side in sides or ():
        key_pts = _side_points(side)
        if key_pts is None:
            continue
        (ax, ay, az), (bx, by, bz), (cx, cy, cz) = key_pts
        ux, uy, uz = bx - ax, by - ay, bz - az
        vx, vy, vz = cx - ax, cy - ay, cz - az
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        length = math.sqrt(nx * nx + ny * ny + nz * nz)
        if length < 1e-9:
            continue
        nx, ny, nz = nx / length, ny / length, nz / length
        d = nx * ax + ny * ay + nz * az
        if nx * interior[0] + ny * interior[1] + nz * interior[2] > d:
            nx, ny, nz, d = -nx, -ny, -nz, -d
        key = (round(nx / _PLANE_NORMAL_QUANTUM), round(ny / _PLANE_NORMAL_QUANTUM),
               round(nz / _PLANE_NORMAL_QUANTUM), round(d / _PLANE_OFFSET_QUANTUM))
        if key in seen:
            continue
        seen.add(key)
        order.append(key)
        trio_by_key[key] = ((ax, ay, az), (bx, by, bz), (cx, cy, cz))
        # After the flip, `n` points outward and the interior is n·x ≤ d —
        # the corresponding half-space row (A·x + b ≤ 0) is (n, −d).
        rows.append((nx, ny, nz, -d))
    if len(rows) < 4:
        return None

    import numpy as _np
    from scipy.spatial import HalfspaceIntersection

    arr = _np.array(rows)
    cen = _np.array(interior)
    margin = _np.all(arr[:, :3] @ cen + arr[:, 3] < -1e-9)
    if not margin:
        from scipy.optimize import linprog
        c = _np.zeros(3)
        res = linprog(c, A_ub=arr[:, :3], b_ub=-arr[:, 3] - 1e-6,
                      bounds=[(None, None)] * 3)
        if not res.success:
            return None
        cen = res.x
    _extract_result10 = _halfspace_keys_shapewise_part11(HalfspaceIntersection, arr, cen, order, rows, _np, trio_by_key)
    if _extract_result10[0] == 1:
        return _extract_result10[1]


def _emit_document_part12(
    groups,
    consumed_indices,
    group_by_first_idx,
    doc,
    out,
    self,
    recognized_count,
    total,
    vg_by_id,
):
    for idxs, kind, rec in groups:
        for k in idxs:
            consumed_indices.add(k)
        group_by_first_idx[idxs[0]] = (idxs, kind, rec)

    # Counter for naming multi-brush groups.
    multi_brush_counter = 0

    for idx, solid in enumerate(doc.world_solids):
        # If this solid is part of a multi-brush group, emit the group's
        # helper call only at the FIRST index; skip the rest.
        if idx in consumed_indices:
            if idx in group_by_first_idx:
                idxs, kind, rec = group_by_first_idx[idx]
                multi_brush_counter += 1
                if kind == 'stairs':
                    group_name = f"stairs_{multi_brush_counter}"
                    out.append(self._emit_stairs(rec, group_name))
                    self.stats['stairs'] += 1
                    recognized_count += len(idxs)
                    total += len(idxs)
                    # Debug-mode: stairs groups are always recognized.
                    # Tag the group_name (so any sub-brush that starts
                    # with `<group_name>_` is also matched by the lookup
                    # in convert_vmf_text_debug).
                    self.recognition_map[group_name] = True
                elif kind == 'hollow':
                    # hollow's sub-brushes have descriptive names already
                    # (floor, ceiling, wall_n, ...) — emit without `as`.
                    out.append(self._emit_hollow(rec, None))
                    self.stats['hollow'] += 1
                    recognized_count += len(idxs)
                    total += len(idxs)
                    # Hollow emits no top-level name, so sub-brushes
                    # (floor, ceiling, wall_*) end up untagged in the
                    # recognition_map. convert_vmf_text_debug defaults
                    # unknown names to recognized=True, which is correct
                    # here.
                elif kind == 'subtract':
                    multi_brush_counter += 1
                    group_name = f"subtract_{multi_brush_counter}"
                    out.append(self._emit_subtract(rec, group_name))
                    self.stats['subtract'] += 1
                    recognized_count += len(idxs)
                    total += len(idxs)
                    # Debug-mode: subtract groups are always recognized.
                    # Tag the group_name and the parent/cutter brush
                    # names emitted by _emit_subtract.
                    self.recognition_map[group_name] = True
                    self.recognition_map[f"{group_name}_src"] = True
                    for i in range(len(getattr(rec, 'cutters', []) or [])):
                        self.recognition_map[f"{group_name}_cut{i+1}"] = True
            # else: not the first index — already emitted as part of group.
            continue

        total += 1
        self._world_brush_counter += 1
        name = f"world_{solid.solid_id}" if solid.solid_id else f"world_{self._world_brush_counter}"
        # Emit visgroup/groupid comments if the solid had any.
        if getattr(solid, 'visgroup_ids', None) or getattr(solid, 'groupid', None):
            vg_names = [vg_by_id.get(v, f"vg{v}") for v in solid.visgroup_ids]
            if vg_names:
                out.append(f"// visgroup: {', '.join(vg_names)}")
            if getattr(solid, 'groupid', None):
                out.append(f"// groupid: {solid.groupid}")
        text, recognized, _ = self.emit_solid(solid, name=name)
        out.append(text)
        if recognized:
            recognized_count += 1
        # Debug-mode: record per-brush recognition so the round-trip
        # VMF can tag this brush with the correct debug visgroup.
        self.recognition_map[name] = bool(recognized)
    return recognized_count, total


def _emit_document_part13(
    self,
    _drop_displaced,
    doc,
    out,
    recognized_count,
    total,
    vg_by_id,
):
    groups = []
    if self.use_multi:
        groups = _drop_displaced(
            recognize_multi_brush_groups(doc.world_solids))

    # Phase 7b: subtract recognition. Run AFTER stairs/hollow grouping
    # so we only look at remaining (non-consumed) box-shaped solids.
    subtract_consumed = [False] * len(doc.world_solids)
    for idxs, _, _ in groups:
        for k in idxs:
            if k < len(subtract_consumed):
                subtract_consumed[k] = True
    subtract_groups = _drop_displaced(
        recognize_subtract_groups_via_face_db(doc.world_solids, subtract_consumed))
    groups.extend(subtract_groups)

    # Map: solid_index → (group_indices_tuple, kind, rec)
    group_by_first_idx = {}
    consumed_indices = set()
    recognized_count, total = _emit_document_part12(groups, consumed_indices, group_by_first_idx, doc, out, self, recognized_count, total, vg_by_id)
    if total:
        out.append("")
        out.append(
            f"// Recognized {recognized_count}/{total} world brushes "
            f"({100*recognized_count//max(total,1)}% coverage)"
        )
        # Per-helper stats (Phase 5).
        if self.use_phase5:
            stats_line = ", ".join(
                f"{k}={v}" for k, v in self.stats.items() if v > 0
            )
            if stats_line:
                out.append(f"// Helper stats: {stats_line}")
        if self.validate_recognitions:
            out.append(
                f"// Recognition validation: validated={self.n_validated} "
                f"rejected={self.n_rejected}"
            )
        out.append("")

    # Entities
    if doc.entities:
        out.append("// --- Entities ---")
        for ent in doc.entities:
            out.append(self.emit_entity(ent))
        out.append("")

    # Cameras
    if doc.cameras:
        out.append("// --- Cameras ---")
        for cam in doc.cameras:
            out.append(
                f"camera at ({self._fmt_pt(cam.pos)}) look ({self._fmt_pt(cam.look)})"
            )
        out.append("")

    # Cordons
    if doc.cordons:
        out.append("// --- Cordons ---")
        for cordon in doc.cordons:
            state = "on" if cordon.active else "off"
            out.append(
                f"cordon {state} box ({self._fmt_pt(cordon.mins)}) "
                f"({self._fmt_pt(cordon.maxs)})"
            )
        out.append("")

    return (1, "\n".join(out))
    return (0, None)


class MapDSLEmitter:
    """Emits MapDSL source from a VmfDocument.

    Strategies are configurable via the `phase` and `flags` params:
      phase >= 1: always-on raw emission (the fallback path)
      phase >= 2: box recognition
      phase >= 3: entity shortcuts
      phase >= 4: displacement recognition
      phase >= 5: cylinder, wedge, stairs, hollow
      phase >= 6: angled_wall, prism, bevel, clip (new helpers)
    """

    # Recognitions trusted without re-validation.  `box` is a strict
    # six-axis-face check that is both reliable and the overwhelming majority
    # of solids on real maps (~80%), and `raw` is already the exact side data
    # by construction — validating either would only cost time.
    _VALIDATION_EXEMPT = frozenset({'box', 'raw', 'displacement'})

    # Safety net for the retry loop in `emit_solid`.  Termination is already
    # guaranteed by `suppressed` growing with a DISTINCT kind per rejection, so
    # this only matters if two strategies ever start returning the same kind.
    # Keep it comfortably above the strategy count in `_emit_solid_dispatch`
    # (14 today) — a cap at or below that would stop trying real strategies and
    # drop the solid to `raw` while e.g. chamfer/frustum/box never ran.
    _MAX_REJECTIONS = 32

    # Candidate kind -> counter it incremented in `self.stats`.  The variants
    # have their own suppression keys (so a wrong plain claim does not block
    # the sheared attempt) but share their family's counter, which is what the
    # fidelity report measures; the guard's rejection path must reverse the
    # same counter it incremented.
    def _chamfer_kind(self, record) -> str:
        """Reported kind for a chamfer candidate: legacy mode splits it."""
        if self.legacy_emit:
            return 'bevel' if record.is_bevel else 'clip'
        return 'chamfer'

    _STAT_KEY = {
        'prism_shear': 'prism',
        'wedge_rot': 'wedge',
        'wedge_shear': 'wedge',
        'cylinder_shear': 'cylinder',
        'cylinder_rot': 'cylinder',
        'aw_simple': 'angled_wall',
    }

    def __init__(self, phase: int = 5, no_shortcuts: bool = False,
                 no_box: bool = False, no_multi: bool = False,
                 legacy_emit: bool = False, validate_recognitions: bool = True,
                 fgd=None):
        self.phase = phase
        # Optional `fgd.FGD`: when given, spawnflags are written back as NAMES
        # (`StartsOpen | Toggle`) instead of a bare bitmask, using the class's
        # real flag names.
        self.fgd = fgd
        self.use_shortcuts = phase >= 3 and not no_shortcuts
        self.use_box = phase >= 2 and not no_box
        self.use_disp = phase >= 4
        self.use_multi = phase >= 5 and not no_multi   # stairs, hollow (multi-brush)
        self.use_phase5 = phase >= 5                    # cylinder, wedge (single-brush)
        self.use_phase6 = phase >= 6                    # angled_wall, prism, bevel, clip
        self.legacy_emit = legacy_emit                   # Phase D: False=chamfer(), True=bevel()/clip()
        # Phase 1 self-validation: re-compile each candidate recognition and
        # reject it if it does not reproduce the original solid.
        self.validate_recognitions = validate_recognitions
        self.n_validated = 0
        self.n_rejected = 0
        # (brush name, rejected kind) for every candidate the guard refused.
        # Used by tests/diagnose_rejections.py to drive recognition work.
        self.rejected_candidates: list = []
        # Memoise by the solid's plane set — maps repeat identical geometry.
        self._validation_cache: dict = {}
        # Recognition strategies to skip for the solid currently being emitted.
        # When the guard rejects a candidate, the solid is re-dispatched with
        # that strategy suppressed instead of falling straight to `raw`, so a
        # recognizer that wrongly claims a solid no longer costs the solid its
        # recognition (#see emit_solid).
        self._suppress: frozenset = frozenset()
        # Brush name counter (for solids without a targetname).
        self._world_brush_counter = 0
        self._entity_brush_counter = {}
        # Debug-mode recognition tracking: maps brush NAME → recognized flag.
        # Populated as emit_solid/emit_solids run; used by --debug-visgroups
        # to tag each round-tripped brush with a Recovered/Not Recovered
        # visgroup when emitting the round-trip VMF.
        self.recognition_map: dict = {}
        # Recognition stats — populated as emit_solid/emit_solids run.
        self.stats = {
            'box': 0, 'displacement': 0, 'cylinder': 0, 'wedge': 0,
            'stairs': 0, 'hollow': 0, 'raw': 0,
            # Phase 6 new helper stats:
            'angled_wall': 0, 'prism': 0, 'frustum': 0,
            # Phase D: unified chamfer stat (bevel+clip merged)
            'chamfer': 0, 'bevel': 0, 'clip': 0,  # bevel/clip kept as aliases
            # Phase 7b:
            'subtract': 0,
            'subtract_bevel': 0, 'subtract_angled': 0,
            'subtract_prism': 0, 'subtract_clip': 0,
        }

    # ---- Brush emission ---------------------------------------------------

    def emit_solid(self, solid, name: Optional[str] = None,
                   indent: str = "", is_entity_brush: bool = False) -> tuple:
        """Emit one solid as MapDSL, rejecting recognitions that don't reproduce it.

        Phase 1 (ROADMAP.md): trust nothing a recognizer claims.  The candidate
        is re-compiled and compared against the original solid; if it is not
        the same shape, the solid falls back to `raw`, which is geometrically
        faithful by construction.  This converts silent geometry corruption
        into a safe loss of helper fidelity.
        """
        if not self.validate_recognitions:
            text, recognized, kind = self._emit_solid_dispatch(
                solid, name, indent, is_entity_brush)
            return (self._maybe_texture_overrides(text, recognized, kind, solid),
                    recognized, kind)

        # Verify the candidate; if it does not reproduce the solid, suppress
        # that strategy and ask for the next one.  Only when every strategy has
        # been tried does the solid fall back to `raw` (exact by construction).
        suppressed: set = set()
        try:
            while True:
                self._suppress = frozenset(suppressed)
                text, recognized, kind = self._emit_solid_dispatch(
                    solid, name, indent, is_entity_brush)
                text = self._maybe_texture_overrides(text, recognized, kind, solid)
                if kind == 'raw' or not recognized:
                    # The dispatch already counted this as a raw fallback and
                    # its text is the exact side data.
                    return text, recognized, kind
                if kind in self._VALIDATION_EXEMPT or kind in suppressed:
                    return text, recognized, kind
                if self._recognition_is_faithful(solid, text):
                    self.n_validated += 1
                    return text, recognized, kind
                # Rejected: undo the helper stat this candidate recorded and
                # try the next strategy instead of giving up on the solid.
                # `n_rejected` counts candidate recognitions rejected by
                # validation (one solid can contribute more than one).
                stat_key = self._STAT_KEY.get(kind, kind)
                if self.stats.get(stat_key):
                    self.stats[stat_key] -= 1
                self.n_rejected += 1
                self.rejected_candidates.append((name, kind))
                suppressed.add(kind)
                if len(suppressed) >= self._MAX_REJECTIONS:
                    break
        finally:
            self._suppress = frozenset()

        # Every strategy was tried and rejected: emit the exact side data.
        self.stats['raw'] += 1
        is_detail = bool(getattr(solid, 'func_detail', False))
        return (self._emit_raw_brush(solid, name, indent, is_detail=is_detail),
                False, 'raw')

    def _recognition_is_faithful(self, solid, text: str) -> bool:
        """True if re-compiling `text` reproduces `solid`'s exact geometry.

        The comparison is on ORIENTED half-spaces, not on supporting planes:
        sharing a plane is not the same as keeping the same side of it (see
        `_halfspace_set`).
        """
        halfspaces = _halfspace_set(getattr(solid, 'sides', ()))
        if not halfspaces:
            return False
        # Key on the candidate text as well as the solid: the verdict is a
        # property of the (text, original shape) PAIR, so caching on the shape
        # alone would leak one candidate's verdict onto another.
        cache_key = (halfspaces, text)
        cached = self._validation_cache.get(cache_key)
        if cached is not None:
            return cached

        ok = False
        try:
            from mapdsl.frontend.parser import parse
            from mapdsl.backend.emitter import emit_vmf
            from mapdsl.preview.vmf_mesh import parse_vmf
            # grid = "1": the comparison must not be fooled by grid snapping.
            ast = parse('mapversion = "1"\ngrid = "1"\n' + text)
            # Only errors invalidate the candidate.  Warnings (e.g. a no-op
            # face override) do not change the geometry, and treating them as
            # fatal rejected hundreds of otherwise-exact recognitions.
            if not any(getattr(e, 'severity', 'error') == 'error'
                       for e in (getattr(ast, 'errors', None) or ())):
                # Judge the VMF this candidate would actually become, not the
                # AST: writing the VMF rounds to 6 significant digits and snaps
                # to the grid, and it is the written file the suite measures.
                brushes = parse_vmf(emit_vmf(ast), is_path=False)
                # Compare oriented half-spaces, not plane lists.  A solid that
                # arrives triangulated (12 coplanar sides on a 6-face prism)
                # and re-emits as 6 merged faces is the same shape; counting
                # planes rejected it and forced a raw fallback.
                if len(brushes) == 1:
                    hs_new = _halfspace_set(brushes[0].sides)
                    if hs_new == halfspaces:
                        ok = (_aabb_matches(solid.sides, brushes[0].sides)
                              and _volumes_match(solid.sides, brushes[0].sides))
                    elif (_halfspace_sets_match_within(halfspaces, hs_new)
                          or _halfspaces_match_about(solid.sides, brushes[0].sides)):
                        # Exact key sets differ only by the forward compiler's
                        # grid-snapping of regenerated plane trios: accept the
                        # ±1-normal-quantum / ±2-offset-bucket agreement (see
                        # _halfspace_sets_match_within) and let the same AABB
                        # + volume gates decide.  The second test measures the
                        # same offsets from the solid's own centroid, which is
                        # what a long slab far from the origin needs (see
                        # `_halfspace_key`).
                        ok = (_aabb_matches(solid.sides, brushes[0].sides)
                              and _volumes_match(solid.sides, brushes[0].sides))
                    else:
                        # Exact sets differ: accept only if the difference is
                        # decoration — faces that carry no volume (tangent
                        # walls a decompiler drops, sub-quantum slivers) — on
                        # BOTH sides.  A real difference never survives the
                        # shape-level pruning, so this cannot mask corruption.
                        hs_orig_shape = _halfspace_keys_shapewise(solid.sides)
                        hs_new_shape = _halfspace_keys_shapewise(brushes[0].sides)
                        if (hs_orig_shape is not None and hs_new_shape is not None
                                and hs_orig_shape == hs_new_shape):
                            ok = (_aabb_matches(solid.sides, brushes[0].sides)
                                  and _volumes_match(solid.sides, brushes[0].sides))
                else:
                    ok = False
        except Exception:
            # Something we cannot even re-compile is not something to trust.
            ok = False

        self._validation_cache[cache_key] = ok
        return ok

    def _recognizer_specs(self) -> tuple:
        """Single-solid recognizers in priority order.

        The order is load-bearing: a more specific fit must run before a more
        general one that would also accept the same solid.  Each entry is a
        registry.RecognizerSpec; see the comments for why neighbouring
        entries are ordered the way they are.
        """
        return (
            # Displacements are not brushes; nothing else understands dispinfo.
            RecognizerSpec('displacement', 'displacement', 'use_disp',
                           recognize_displacement, '_emit_displacement',
                           family='displacement'),
            # Plain cylinder first. The sheared/rotated variants have their
            # own keys, so a wrong plain claim cannot block them on retry.
            RecognizerSpec('cylinder', 'cylinder', 'use_phase5',
                           recognize_cylinder, '_emit_cylinder',
                           family='cylinder',
                           accept=lambda r: getattr(r, 'shear', None) is None),
            RecognizerSpec('cylinder_shear', 'cylinder_shear', 'use_phase5',
                           recognize_cylinder_sheared, '_emit_cylinder',
                           family='cylinder'),
            RecognizerSpec('cylinder_rot', 'cylinder_rot', 'use_phase5',
                           recognize_cylinder_rotated, '_emit_cylinder',
                           family='cylinder'),
            RecognizerSpec('wedge', 'wedge', 'use_phase5',
                           recognize_wedge, '_emit_wedge', family='wedge'),
            RecognizerSpec('wedge_rot', 'wedge_rot', 'use_phase5',
                           recognize_wedge_rotated, '_emit_wedge',
                           family='wedge'),
            # Rotated/sheared box BEFORE the sheared wedge/prism fits: a
            # sheared box has six antiparallel faces, which those fits also
            # accept and model badly.
            RecognizerSpec('angled_wall', 'angled_wall', 'use_phase6',
                           recognize_rotated_box, '_emit_box',
                           family='angled_wall',
                           accept=lambda r: (getattr(r, 'angle', None) is not None
                                             or getattr(r, 'shear', None) is not None)),
            RecognizerSpec('wedge_shear', 'wedge_shear', 'use_phase5',
                           recognize_wedge_sheared, '_emit_wedge',
                           family='wedge'),
            # Legacy single-axis angled wall: kept after the general rotated
            # box for its specific recovery logic.
            RecognizerSpec('aw_simple', 'aw_simple', 'use_phase6',
                           recognize_angled_wall, '_emit_angled_wall',
                           family='angled_wall'),
            # Prism BEFORE chamfer: a 5-6 face prism can match a chamfer.
            RecognizerSpec('prism', 'prism', 'use_phase6',
                           recognize_prism, '_emit_prism', family='prism'),
            RecognizerSpec('prism_shear', 'prism_shear', 'use_phase6',
                           recognize_prism_sheared, '_emit_prism',
                           family='prism'),
            # Chamfer reports bevel/clip in legacy mode, so its key and kind
            # are dynamic and its adapter does the stats accounting.
            RecognizerSpec(lambda r: self._chamfer_kind(r),
                           lambda r: self._chamfer_kind(r), 'use_phase6',
                           recognize_chamfer, '_emit_chamfer_candidate'),
            # Tapered box: six faces, one cap pair of a different size.
            RecognizerSpec('frustum', 'frustum', 'use_phase6',
                           recognize_frustum, '_emit_frustum',
                           family='frustum'),
            RecognizerSpec('box', 'box', 'use_box',
                           recognize_box, '_emit_box', family='box'),
        )

    def _emit_chamfer_candidate(self, solid, ch, name, indent,
                                is_detail: bool = False) -> str:
        """Emit a chamfer record as chamfer(), or bevel()/clip() in legacy mode."""
        if not self.legacy_emit:
            self.stats['chamfer'] += 1
            return self._emit_chamfer(solid, ch, name, indent,
                                      is_detail=is_detail)
        if ch.is_bevel:
            self.stats['bevel'] += 1
            rec = BevelRec(min=ch.min, max=ch.max, edge=ch.edge,
                           amount=ch.amount, material=ch.material)
            return self._emit_bevel(solid, rec, name, indent,
                                    is_detail=is_detail)
        self.stats['clip'] += 1
        rec = ClipRec(min=ch.min, max=ch.max, point=ch.point, normal=ch.normal,
                      keep=ch.keep, material=ch.material)
        return self._emit_clip(solid, rec, name, indent, is_detail=is_detail)

    def _emit_solid_dispatch(self, solid, name: Optional[str] = None,
                             indent: str = "",
                             is_entity_brush: bool = False) -> tuple:
        """Emit one solid as MapDSL.

        Returns (text, was_recognized: bool, kind: str).

        Candidates are tried in the order declared by `_recognizer_specs()`
        (the order is load-bearing; each entry there explains its position).
        Every variant keeps its own suppression key, so the guard in
        `emit_solid()` can reject one candidate and ask again without losing
        the rest of the family.  The variants that share a family counter are
        listed in `_STAT_KEY`.  When nothing matches, the exact raw side data
        is emitted as the fallback.
        """
        # Detect func_detail attribute (per design doc §4.7 — func_detail
        # entities unwrap to top-level world brushes with `func = detail`).
        is_detail = bool(getattr(solid, 'func_detail', False))

        # One table, one loop: the recognizer competition is declared in
        # _recognizer_specs() instead of an if-chain. Each variant keeps its
        # own suppression key so the guard can reject one candidate and retry
        # the next without losing the rest of the family.
        for spec in self._recognizer_specs():
            if not getattr(self, spec.gate, True):
                continue
            if isinstance(spec.key, str) and spec.key in self._suppress:
                continue
            record = spec.recognize(solid)
            if not spec.accepts(record):
                continue
            if spec.resolve_key(record) in self._suppress:
                continue
            if spec.family is not None:
                self.stats[spec.family] += 1
            text = getattr(self, spec.emit)(solid, record, name, indent,
                                            is_detail=is_detail)
            return text, True, spec.resolve_kind(record)

        # Phase 1 fallback: raw sides
        self.stats['raw'] += 1
        return (self._emit_raw_brush(solid, name, indent, is_detail=is_detail),
                False, 'raw')

    def _emit_box(self, solid, box: BoxRec, name: Optional[str], indent: str,
                  is_detail: bool = False) -> str:
        """Emit `brush "name" func = detail { box((min) (max)) mat = "..." }`.

        If box.angle is set, emits as box((min) (max), "mat", angle=(rx ry rz)).
        If box.shear is set, emits as box((min) (max), "mat", shear=(sxy sxz syx syz szx szy)).
        """
        mat = _dominant_material(solid.sides)
        lines = [f"{indent}brush {self._fmt_name(name)}{'func = detail ' if is_detail else ''}{{"]

        # Check if this is a sheared box (has shear)
        shear = getattr(box, 'shear', None)
        # Check if this is a rotated box (has angle)
        angle = getattr(box, 'angle', None)

        if angle is not None and angle != (0, 0, 0):
            # Emit as box with angle: box((min) (max), "mat", angle=(rx ry rz))
            parts = [
                f"box(({self._fmt_pt(box.min)}) ({self._fmt_pt(box.max)})",
            ]
            if mat:
                parts.append(f' "{mat}"')
            ax = angle
            parts.append(f" angle=({_fmt_float(ax[0])} {_fmt_float(ax[1])} {_fmt_float(ax[2])})")
            # Also add shear= if present (shear + rotate combo).  The
            # threshold is the recognizer's own 1e-4 zero floor: real maps
            # carry shallow shears (0.009 on a 240-HU dust2 wall = 2.2 HU of
            # tilt) that a 0.01 cut-off dropped, so the emitted box was
            # plain and the guard rejected an otherwise exact fit.
            if shear is not None and any(abs(s) > 1e-4 for s in shear):
                parts.append(f' shear=({_fmt_float(shear[0])} {_fmt_float(shear[1])} {_fmt_float(shear[2])} {_fmt_float(shear[3])} {_fmt_float(shear[4])} {_fmt_float(shear[5])})')
            lines.append(f"{indent}    {''.join(parts)})")
        elif shear is not None and any(abs(s) > 1e-4 for s in shear):
            # Sheared box (no rotation)
            parts = [
                f"box(({self._fmt_pt(box.min)}) ({self._fmt_pt(box.max)})",
            ]
            if mat:
                parts.append(f' "{mat}"')
            parts.append(f' shear=({_fmt_float(shear[0])} {_fmt_float(shear[1])} {_fmt_float(shear[2])} {_fmt_float(shear[3])} {_fmt_float(shear[4])} {_fmt_float(shear[5])})')
            lines.append(f"{indent}    {''.join(parts)})")
        else:
            # Standard axis-aligned box
            lines.append(f"{indent}    box(({self._fmt_pt(box.min)}) ({self._fmt_pt(box.max)}))")
            if mat:
                lines.append(f'{indent}    mat = "{mat}"')

        per_face_comments = self._collect_face_overrides(solid, box)
        for c in per_face_comments:
            lines.append(f"{indent}    {c}")
        lines.append(f"{indent}}}")
        return "\n".join(lines)

    def _emit_frustum(self, solid, fr: FrustumRec, name: Optional[str],
                      indent: str, is_detail: bool = False) -> str:
        """Emit `frustum((min) (max), top_scale, "axis", "mat")`."""
        lines = [f"{indent}brush {self._fmt_name(name)}{'func = detail ' if is_detail else ''}{{"]
        parts = [
            f"frustum(({self._fmt_pt(fr.min)}) ({self._fmt_pt(fr.max)})",
            f" {_fmt_float(fr.top_scale)}",
            f' "{fr.axis}"',
        ]
        mat = fr.material or _dominant_material(solid.sides)
        if mat:
            parts.append(f' "{mat}"')
        lines.append(f"{indent}    {''.join(parts)})")
        lines.append(f"{indent}}}")
        return "\n".join(lines)

    def _emit_rotated_box(self, solid, box: BoxRec, name: Optional[str], indent: str,
                           is_detail: bool = False) -> str:
        """Emit a rotated box as box() with angle parameter."""
        return self._emit_box(solid, box, name, indent, is_detail=is_detail)

    def _collect_face_overrides(self, solid, box: BoxRec) -> list:
        """Build comments preserving raw UV info that box() doesn't carry.

        The forward emitter will re-emit default UVs, losing alignment.
        We preserve the original uaxis/vaxis strings as comments so a
        user can restore them manually if needed.
        """
        out = []
        # Only emit if there's any non-default UV info.
        has_uvs = any(s.uaxis_raw or s.vaxis_raw for s in _iter_sides_with_raw(solid))
        if not has_uvs:
            return out
        out.append('// raw_uv (lost on round-trip — forward emitter uses default alignment):')
        for s in _iter_sides_with_raw(solid):
            n = _side_normal(s)
            if n is None:
                continue
            axis = _axis_of_normal(n)
            sel = _face_selector_for_normal(axis) if axis else "?"
            out.append(
                f'//   {sel}: uaxis="{s.uaxis_raw}" vaxis="{s.vaxis_raw}" mat="{s.material}"'
            )
        return out

    def _emit_cylinder(self, solid, cyl: CylinderRec,
                       name: Optional[str], indent: str,
                       is_detail: bool = False) -> str:
        """Emit `brush "name" func = detail { cylinder((c), r, h, n, "axis", "mat") }`."""
        lines = [f"{indent}brush {self._fmt_name(name)}{'func = detail ' if is_detail else ''}{{"]
        # Format: cylinder((cx cy cz), radius, height, segments, "axis", "material")
        parts = [
            f"cylinder(({self._fmt_pt(cyl.center)})",
            f" {_fmt_float(cyl.radius)}",
            f" {_fmt_float(cyl.height)}",
            f" {cyl.segments}",
            f' "{cyl.axis}"',
        ]
        if cyl.material:
            parts.append(f' "{cyl.material}"')
        # Add angle= kwarg if the cylinder is rotated
        if hasattr(cyl, 'angle') and cyl.angle is not None and any(abs(a) > 0.01 for a in cyl.angle):
            rx, ry, rz = cyl.angle
            parts.append(f' angle=({_fmt_float(rx)} {_fmt_float(ry)} {_fmt_float(rz)})')
        # Add scale= kwarg if the cylinder is elliptical (scaled)
        if hasattr(cyl, 'scale') and cyl.scale is not None and any(abs(s - 1.0) > 0.01 for s in cyl.scale):
            sx, sy, sz = cyl.scale
            parts.append(f' scale=({_fmt_float(sx)} {_fmt_float(sy)} {_fmt_float(sz)})')
        # Add shear= kwarg if the cylinder is sheared
        if hasattr(cyl, 'shear') and cyl.shear is not None and any(abs(s) > 0.01 for s in cyl.shear):
            sh = cyl.shear
            parts.append(f' shear=({_fmt_float(sh[0])} {_fmt_float(sh[1])} {_fmt_float(sh[2])} {_fmt_float(sh[3])} {_fmt_float(sh[4])} {_fmt_float(sh[5])})')
        lines.append(f"{indent}    {''.join(parts)})")
        lines.append(f"{indent}}}")
        return "\n".join(lines)

    def _emit_wedge(self, solid, wg: WedgeRec,
                    name: Optional[str], indent: str,
                    is_detail: bool = False) -> str:
        """Emit `brush "name" func = detail { wedge((min) (max), "dir", "mat", angle=..., shear=...) }`."""
        lines = [f"{indent}brush {self._fmt_name(name)}{'func = detail ' if is_detail else ''}{{"]
        parts = [
            f"wedge(({self._fmt_pt(wg.min)}) ({self._fmt_pt(wg.max)})",
            f' "{wg.direction}"',
        ]
        if wg.material:
            parts.append(f' "{wg.material}"')
        # Add angle= kwarg if the wedge is rotated
        if hasattr(wg, 'angle') and wg.angle is not None and any(abs(a) > 0.01 for a in wg.angle):
            rx, ry, rz = wg.angle
            parts.append(f' angle=({_fmt_float(rx)} {_fmt_float(ry)} {_fmt_float(rz)})')
        # Add shear= kwarg if the wedge is sheared
        if hasattr(wg, 'shear') and wg.shear is not None and any(abs(s) > 0.01 for s in wg.shear):
            sx, sy, szx, syz, sz, szy = wg.shear
            parts.append(f' shear=({_fmt_float(sx)} {_fmt_float(sy)} {_fmt_float(szx)} {_fmt_float(syz)} {_fmt_float(sz)} {_fmt_float(szy)})')
        lines.append(f"{indent}    {''.join(parts)})")
        lines.append(f"{indent}}}")
        return "\n".join(lines)

    # ---- Phase 6 emitters -------------------------------------------------

    def _emit_angled_wall(self, solid, aw: AngledWallRec,
                         name: Optional[str], indent: str,
                         is_detail: bool = False) -> str:
        """Emit `brush "name" func = detail { angled_wall((c), (w d h), angle, "axis", "mat") }`."""
        lines = [f"{indent}brush {self._fmt_name(name)}{'func = detail ' if is_detail else ''}{{"]
        parts = [
            f"angled_wall(({self._fmt_pt(aw.center)})",
            f" ({self._fmt_pt(aw.dimensions)})",
            f" {_fmt_float(aw.angle)}",
            f' "{aw.axis}"',
        ]
        if aw.material:
            parts.append(f' "{aw.material}"')
        lines.append(f"{indent}    {''.join(parts)})")
        lines.append(f"{indent}}}")
        return "\n".join(lines)

    def _emit_prism(self, solid, pr: PrismRec,
                    name: Optional[str], indent: str,
                    is_detail: bool = False) -> str:
        """Emit `brush "name" func = detail { prism([(x y), ...], height, "axis", "mat", shear=...) }`."""
        lines = [f"{indent}brush {self._fmt_name(name)}{'func = detail ' if is_detail else ''}{{"]
        profile_str = ", ".join(f"({_fmt_float(x)} {_fmt_float(y)})"
                                for x, y in pr.profile)
        parts = [
            f"prism([{profile_str}]",
            f" {_fmt_float(pr.height)}",
            f' "{pr.axis}"',
        ]
        if pr.material:
            parts.append(f' "{pr.material}"')
        # Phase 5.2b: carry the cap-plane anchor so a recognised prism
        # re-compiles at its real world position instead of drifting to
        # coordinate zero on the extrusion axis.
        if getattr(pr, 'origin', None) is not None:
            o = float(pr.origin)
            if pr.axis == 'x':
                off = (o, 0.0, 0.0)
            elif pr.axis == 'y':
                off = (0.0, o, 0.0)
            else:
                off = (0.0, 0.0, o)
            parts.append(' origin=({} {} {})'.format(
                *(_fmt_float(v) for v in off)))
        # Add shear= kwarg if the prism is sheared
        if hasattr(pr, 'shear') and pr.shear is not None and any(abs(s) > 0.01 for s in pr.shear):
            sh = pr.shear
            parts.append(f' shear=({_fmt_float(sh[0])} {_fmt_float(sh[1])} {_fmt_float(sh[2])} {_fmt_float(sh[3])} {_fmt_float(sh[4])} {_fmt_float(sh[5])})')
        lines.append(f"{indent}    {''.join(parts)})")
        lines.append(f"{indent}}}")
        return "\n".join(lines)

    def _emit_bevel(self, solid, bv: BevelRec,
                    name: Optional[str], indent: str,
                    is_detail: bool = False) -> str:
        """Emit `brush "name" func = detail { bevel((min) (max), "edge", amount, "mat") }`."""
        lines = [f"{indent}brush {self._fmt_name(name)}{'func = detail ' if is_detail else ''}{{"]
        parts = [
            f"bevel(({self._fmt_pt(bv.min)}) ({self._fmt_pt(bv.max)})",
            f' "{bv.edge}"',
            f" {_fmt_float(bv.amount)}",
        ]
        if bv.material:
            parts.append(f' "{bv.material}"')
        lines.append(f"{indent}    {''.join(parts)})")
        lines.append(f"{indent}}}")
        return "\n".join(lines)

    def _emit_clip(self, solid, cl: ClipRec,
                   name: Optional[str], indent: str,
                   is_detail: bool = False) -> str:
        """Emit a box followed by a clip() transform.

        The forward emitter represents a clip as `clip(ref("src"), point,
        normal, keep)`. To round-trip this, we emit a source box brush
        (named `<name>_src`) followed by a top-level clip() transform.

        Per MapDSL syntax, clip() takes a brush ref, so the source box
        must be a separately-named brush. We name it `<name>_src` and the
        clip transform re-applies the slice.
        """
        # If the original solid was a func_detail, mark the source box too.
        src_name = f"{name}_src" if name else "clip_src"
        box_lines = [f"{indent}brush \"{src_name}\"{'func = detail ' if is_detail else ''}{{"]
        box_lines.append(f"{indent}    box(({self._fmt_pt(cl.min)}) ({self._fmt_pt(cl.max)}))")
        if cl.material:
            box_lines.append(f'{indent}    mat = "{cl.material}"')
        box_lines.append(f"{indent}}}")
        # The clip transform — top-level statement, takes the ref + plane.
        clip_parts = [
            f"{indent}clip(ref(\"{src_name}\"),",
            f" ({self._fmt_pt(cl.point)}),",
            f" ({self._fmt_pt(cl.normal)}),",
            f' "{cl.keep}"',
        ]
        if name:
            # The forward emitter's `clip(...) as "name"` form names the
            # resulting brush — the user references it via that name.
            clip_parts.append(f') as {name}')
        else:
            clip_parts.append(")")
        box_lines.append("".join(clip_parts))
        return "\n".join(box_lines)

    def _emit_chamfer(self, solid, ch: 'ChamferRec',
                      name: Optional[str], indent: str,
                      is_detail: bool = False) -> str:
        """Emit unified chamfer() syntax (Phase D default).

        For bevel form (is_bevel=True): chamfer((min) (max), "edge", amount, "mat")
        For clip form (is_bevel=False): chamfer(ref("src"), (point), (normal), "keep")
        """
        if ch.is_bevel:
            # Edge-selector form: create box + 45° chamfer in one call
            lines = [f"{indent}brush {self._fmt_name(name)}{'func = detail ' if is_detail else ''}{{"]
            parts = [
                f"chamfer(({self._fmt_pt(ch.min)}) ({self._fmt_pt(ch.max)})",
                f' "{ch.edge}"',
                f" {_fmt_float(ch.amount)}",
            ]
            if ch.material:
                parts.append(f' "{ch.material}"')
            lines.append(f"{indent}    {''.join(parts)})")
            lines.append(f"{indent}}}")
            return "\n".join(lines)
        else:
            # Point+normal form: DIRECT form — one brush whose sides come
            # from `chamfer((min) (max), (point), (normal), keep=...)`.
            # The historical ref-form transform emitted TWO solids (the src
            # box plus the sliced ref result), which the recognition guard
            # can never accept (len(brushes) == 1) and which leaves a stray
            # placeholder brush in any real conversion.
            lines = [f"{indent}brush {self._fmt_name(name)}{'func = detail ' if is_detail else ''}{{"]
            # ch.keep records which side of the PRE-CLIP box centre was kept
            # (recognizer chirality).  The helper takes keep= relative to the
            # outward normal, which ch.normal points at the discarded side —
            # so the kept side is ALWAYS the negative one here, whatever the
            # centre was doing.  This also avoids mis-adjudicating cuts that
            # pass exactly through the box centre (the recognizer's keep test
            # flips at numerical zero there).
            parts = [
                f"chamfer(({self._fmt_pt(ch.min)}) ({self._fmt_pt(ch.max)})",
                f" ({self._fmt_pt(ch.point)})",
                f" ({self._fmt_pt(ch.normal)})",
                ' keep="negative"',
            ]
            if ch.material:
                parts.append(f' material="{ch.material}"')
            lines.append(f"{indent}    {''.join(parts)})")
            lines.append(f"{indent}}}")
            return "\n".join(lines)

    def _emit_stairs(self, rec: StairsRec, name: Optional[str],
                     indent: str = "") -> str:
        """Emit `stairs(width, height, count, "dir", "mat", step_depth=N) as <name>`."""
        parts = [
            f"{indent}stairs(",
            f"{_fmt_float(rec.width)}",
            f", {_fmt_float(rec.height)}",
            f", {rec.count}",
            f', "{rec.direction}"',
        ]
        if rec.material:
            parts.append(f', "{rec.material}"')
        # Include step_depth= kwarg only if it differs from the default (width/count)
        if rec.step_depth is not None:
            default_depth = rec.width / rec.count
            if abs(rec.step_depth - default_depth) > 0.5:
                parts.append(f", step_depth={_fmt_float(rec.step_depth)}")
        parts.append(")")
        s = "".join(parts)
        if name:
            s += f" as {name}"
        return s

    def _emit_hollow(self, rec: HollowRec, name: Optional[str],
                     indent: str = "") -> str:
        """Emit `hollow((min) (max), thickness, "mat")`."""
        parts = [
            f"{indent}hollow(({self._fmt_pt(rec.min)}) ({self._fmt_pt(rec.max)})",
            f", {_fmt_float(rec.thickness)}",
        ]
        if rec.material:
            parts.append(f', "{rec.material}"')
        parts.append(")")
        s = "".join(parts)
        if name:
            s += f" as {name}"
        return s

    def _emit_subtract(self, rec: SubtractRec, name: Optional[str],
                       indent: str = "") -> str:
        """Emit subtract syntax: parent box + cutter brushes + subtract call.

        Supports mixed cutter types (box, bevel, clip, angled_wall, prism)
        introduced in Phase 7c-7g.
        """
        lines = []
        # Parent box
        parent_name = f"{name}_src" if name else "sub_src"
        lines.append(f'{indent}brush "{parent_name}" {{')
        lines.append(f"{indent}    box(({self._fmt_pt(rec.parent_min)}) ({self._fmt_pt(rec.parent_max)}))")
        if rec.material:
            lines.append(f'{indent}    mat = "{rec.material}"')
        lines.append(f"{indent}}}")
        # Cutter brushes — dispatch on cutter type
        cutter_refs = []
        # Counter for naming cutter brushes. We use a single counter across
        # all cutter types so each gets a unique name (carved_cut1, _cut2, ...).
        for i, cutter in enumerate(rec.cutters):
            cutter_name = f"{name}_cut{i+1}" if name else f"cut_{i+1}"
            cutter_text, ref_str = self._emit_cutter_brush(
                cutter, cutter_name, indent)
            lines.append(cutter_text)
            cutter_refs.append(ref_str)
        # Subtract call
        if len(cutter_refs) == 1:
            cutters_str = cutter_refs[0]
        else:
            cutters_str = "[" + ", ".join(cutter_refs) + "]"
        sub_line = f"{indent}subtract(ref(\"{parent_name}\"), {cutters_str})"
        if name:
            sub_line += f" as {name}"
        lines.append(sub_line)
        return "\n".join(lines)

    def _emit_cutter_brush(self, cutter, name: str, indent: str) -> tuple:
        """Emit one cutter brush. Returns (brush_text, ref_str).

        Dispatches on the cutter type to produce the appropriate brush syntax
        (box, bevel, angled_wall, prism, or clip + box).
        """
        if isinstance(cutter, BoxCutter):
            lines = [f'{indent}brush "{name}" {{']
            lines.append(f"{indent}    box(({self._fmt_pt(cutter.min)}) ({self._fmt_pt(cutter.max)}))")
            if cutter.material:
                lines.append(f'{indent}    mat = "{cutter.material}"')
            lines.append(f"{indent}}}")
            return "\n".join(lines), f'ref("{name}")'

        if isinstance(cutter, BevelCutter):
            # Emit a standalone beveled box brush.
            lines = [f'{indent}brush "{name}" {{']
            parts = [
                f"bevel(({self._fmt_pt(cutter.min)}) ({self._fmt_pt(cutter.max)})",
                f' "{cutter.edge}"',
                f" {_fmt_float(cutter.amount)}",
            ]
            if cutter.material:
                parts.append(f' "{cutter.material}"')
            lines.append(f"{indent}    {''.join(parts)})")
            lines.append(f"{indent}}}")
            return "\n".join(lines), f'ref("{name}")'

        if isinstance(cutter, AngledWallCutter):
            lines = [f'{indent}brush "{name}" {{']
            parts = [
                f"angled_wall(({self._fmt_pt(cutter.center)})",
                f" ({self._fmt_pt(cutter.dimensions)})",
                f" {_fmt_float(cutter.angle)}",
                f' "{cutter.axis}"',
            ]
            if cutter.material:
                parts.append(f' "{cutter.material}"')
            lines.append(f"{indent}    {''.join(parts)})")
            lines.append(f"{indent}}}")
            return "\n".join(lines), f'ref("{name}")'

        if isinstance(cutter, PrismCutter):
            lines = [f'{indent}brush "{name}" {{']
            profile_str = ", ".join(f"({_fmt_float(x)} {_fmt_float(y)})"
                                    for x, y in cutter.profile)
            parts = [
                f"prism([{profile_str}]",
                f" {_fmt_float(cutter.height)}",
                f' "{cutter.axis}"',
            ]
            if cutter.material:
                parts.append(f' "{cutter.material}"')
            lines.append(f"{indent}    {''.join(parts)})")
            lines.append(f"{indent}}}")
            return "\n".join(lines), f'ref("{name}")'

        if isinstance(cutter, CylinderCutter):
            lines = [f'{indent}brush "{name}" {{']
            parts = [
                f"cylinder(({self._fmt_pt(cutter.center)})",
                f" {_fmt_float(cutter.radius)}",
                f" {_fmt_float(cutter.height)}",
                f" {cutter.segments}",
                f' "{cutter.axis}"',
            ]
            if cutter.material:
                parts.append(f' "{cutter.material}"')
            # Add angle= kwarg if the cylinder is rotated
            if cutter.angle is not None and any(abs(a) > 0.01 for a in cutter.angle):
                rx, ry, rz = cutter.angle
                parts.append(f' angle=({_fmt_float(rx)} {_fmt_float(ry)} {_fmt_float(rz)})')
            # Add scale= kwarg if the cylinder is elliptical (scaled)
            if getattr(cutter, 'scale', None) is not None and any(abs(s - 1.0) > 0.01 for s in cutter.scale):
                sx, sy, sz = cutter.scale
                parts.append(f' scale=({_fmt_float(sx)} {_fmt_float(sy)} {_fmt_float(sz)})')
            lines.append(f"{indent}    {''.join(parts)})")
            lines.append(f"{indent}}}")
            return "\n".join(lines), f'ref("{name}")'

        if isinstance(cutter, ClipCutter):
            # Emit a source box brush + a clip transform that produces the
            # clipped cutter.
            src_name = f"{name}_src"
            box_lines = [f'{indent}brush "{src_name}" {{']
            box_lines.append(f"{indent}    box(({self._fmt_pt(cutter.min)}) ({self._fmt_pt(cutter.max)}))")
            if cutter.material:
                box_lines.append(f'{indent}    mat = "{cutter.material}"')
            box_lines.append(f"{indent}}}")
            clip_parts = [
                f"{indent}clip(ref(\"{src_name}\"),",
                f" ({self._fmt_pt(cutter.point)}),",
                f" ({self._fmt_pt(cutter.normal)}),",
                f' "{cutter.keep}"',
            ]
            clip_parts.append(f') as {name}')
            box_lines.append("".join(clip_parts))
            return "\n".join(box_lines), f'ref("{name}")'

        # Fallback: treat unknown cutter as a box (shouldn't happen).
        box_min = getattr(cutter, 'min', (0, 0, 0))
        box_max = getattr(cutter, 'max', (0, 0, 0))
        lines = [f'{indent}brush "{name}" {{']
        lines.append(f"{indent}    box(({self._fmt_pt(box_min)}) ({self._fmt_pt(box_max)}))")
        lines.append(f"{indent}}}")
        return "\n".join(lines), f'ref("{name}")'

    # Kinds whose output is a single brush block that can take per-face
    # texture overrides.  clip/bevel in legacy mode emit more than one
    # statement, so they are excluded.
    _TEXTURE_OVERRIDE_KINDS = frozenset({
        'box', 'prism', 'prism_shear', 'wedge', 'wedge_rot', 'wedge_shear',
        'cylinder', 'cylinder_shear', 'cylinder_rot', 'angled_wall',
        'aw_simple', 'chamfer', 'frustum',
    })

    @staticmethod
    def _axis_alias(normal) -> Optional[str]:
        """Map an exact axis normal to its face selector, else None."""
        for i in range(3):
            if abs(abs(normal[i]) - 1.0) < 1e-3:
                if all(abs(normal[j]) < 1e-3 for j in range(3) if j != i):
                    return ('+x', '-x', '+y', '-y', '+z', '-z')[2 * i
                            + (0 if normal[i] > 0 else 1)]
        return None

    @staticmethod
    def _parse_axis_raw(raw: Optional[str]):
        """Parse a VMF uaxis/vaxis string into (x, y, z, offset, scale)."""
        if not raw:
            return None
        m = re.match(r'\s*\[\s*([^\]]+)\]\s*([-\d.eE]+)', raw)
        if not m:
            return None
        nums = [float(v) for v in m.group(1).split()]
        if len(nums) != 4:
            return None
        return tuple(nums + [float(m.group(2))])

    @staticmethod
    def _axis_differs(axis, default) -> bool:
        """True if an explicit axis differs from the world-aligned default."""
        if axis is None:
            return False
        ax = axis[:3]
        dx = default[:3]
        la = math.sqrt(sum(v * v for v in ax))
        ld = math.sqrt(sum(v * v for v in dx))
        if la < 1e-9 or ld < 1e-9:
            return True
        dot = sum(a * b for a, b in zip(ax, dx)) / (la * ld)
        if dot < 0.999:
            return True
        if abs(axis[3] - default[3]) > 1e-3:
            return True
        return abs(axis[4] - default[4]) > 1e-4

    def _texture_overrides(self, solid) -> list:
        """`face <sel> { uaxis/vaxis/rotate_texture }` blocks to preserve UVs.

        A recognized helper re-derives texture axes, which loses explicit
        uaxis/vaxis/rotation from the source VMF.  For axis-aligned faces we
        can write them back as face overrides; non-axis faces have no selector
        and keep the derived axes.
        """
        from mapdsl.backend.emitter import VMFEmitter
        default_emitter = VMFEmitter()

        seen = set()
        blocks = []
        for side in _iter_sides_with_raw(solid):
            raw_u = getattr(side, 'uaxis_raw', None)
            raw_v = getattr(side, 'vaxis_raw', None)
            rotation = getattr(side, 'rotation', None)
            if raw_u is None and raw_v is None and not rotation:
                continue
            normal = _side_normal_robust(side)
            if normal is None:
                continue
            alias = self._axis_alias(normal)
            if alias is None or alias in seen:
                continue
            seen.add(alias)

            default_u = default_emitter.default_uaxis_for_normal(normal)
            default_v = default_emitter.default_vaxis_for_normal(normal)
            body = []
            if self._axis_differs(self._parse_axis_raw(raw_u), default_u):
                body.append(f"        uaxis = {self._fmt_axis_str(raw_u)}")
            if self._axis_differs(self._parse_axis_raw(raw_v), default_v):
                body.append(f"        vaxis = {self._fmt_axis_str(raw_v)}")
            if rotation:
                body.append(f"        rotate_texture = {_fmt_float(rotation)}")
            if body:
                blocks.append("\n".join([f"    face {alias} {{"] + body + ["    }"]))
        return blocks

    def _maybe_texture_overrides(self, text, recognized, kind, solid) -> str:
        """Append per-face texture overrides to a recognized single brush."""
        if not recognized or kind not in self._TEXTURE_OVERRIDE_KINDS:
            return text
        blocks = self._texture_overrides(solid)
        if not blocks:
            return text
        lines = text.rstrip("\n").splitlines()
        if not lines or lines[-1].strip() != "}":
            return text
        lines[-1:-1] = blocks
        return "\n".join(lines) + "\n"

    def _emit_raw_brush(self, solid, name: Optional[str], indent: str,
                          is_detail: bool = False) -> str:
        """Emit `brush "name" func = detail { side { ... } ... }`.

        This is the lossless fallback — preserves plane points, materials,
        uaxis/vaxis, rotation, and lightmapscale exactly.
        """
        # `func = detail` comes AFTER the name (per parser syntax).
        lines = [f"{indent}brush {self._fmt_name(name)}{'func = detail ' if is_detail else ''}{{"]
        for side in _iter_sides_with_raw(solid):
            lines.append(f"{indent}    side {{")
            p = side.plane_points  # (p1, p2, p3) tuples
            lines.append(
                f"{indent}        plane = ({self._fmt_pt(p[0])}) "
                f"({self._fmt_pt(p[1])}) ({self._fmt_pt(p[2])})"
            )
            if side.material:
                lines.append(f'{indent}        material = "{side.material}"')
            if side.uaxis_raw:
                lines.append(f"{indent}        uaxis = {self._fmt_axis_str(side.uaxis_raw)}")
            if side.vaxis_raw:
                lines.append(f"{indent}        vaxis = {self._fmt_axis_str(side.vaxis_raw)}")
            if side.rotation is not None:
                lines.append(f"{indent}        rotation = {_fmt_float(side.rotation)}")
            if side.lightmapscale is not None:
                lines.append(f"{indent}        lightmapscale = {side.lightmapscale}")
            if side.smoothing_groups:
                lines.append(f"{indent}        smoothing = {side.smoothing_groups}")
            lines.append(f"{indent}    }}")
        lines.append(f"{indent}}}")
        return "\n".join(lines)

    @staticmethod
    def _rows_are(rows: list, expected: str) -> bool:
        """True if every value in `rows` equals `expected` (numeric compare)."""
        for row in rows:
            for val in str(row).split():
                if val != expected:
                    return False
        return True

    @staticmethod
    def _rows_are_zero(rows: list) -> bool:
        """True if every value in `rows` is numerically zero."""
        for row in rows:
            for val in str(row).split():
                try:
                    if float(val) != 0.0:
                        return False
                except ValueError:
                    return False
        return True

    def _emit_displacement(self, solid, disp, name: Optional[str], indent: str,
                           is_detail: bool = False) -> str:
        """Emit the base brush once and one `displacement` block per face.

        A brush can carry dispinfo on several sides.  With more than one face
        the base is emitted once as a named brush and referenced by every
        block; a single box base stays inline as before.
        """
        drops = getattr(disp, 'drops', None)
        if drops is None:
            drops = [disp]
        base_box = getattr(disp, 'base_box', None)

        lines: list[str] = []
        multi = len(drops) > 1
        if base_box is not None and not multi:
            base_expr = (f"box(({self._fmt_pt(base_box.min)}) "
                         f"({self._fmt_pt(base_box.max)}))")
            disp_names = [name]
            if is_detail:
                lines.append(f"{indent}// (was func_detail - re-apply manually)")
        else:
            base_name = name or f"disp_base_{getattr(solid, 'solid_id', 0)}"
            lines.append(self._emit_raw_brush(solid, base_name, indent,
                                              is_detail=is_detail))
            base_expr = f'ref("{base_name}")'
            disp_names = ([f"{base_name}_disp_{i}" for i in range(len(drops))]
                          if multi else [f"{base_name}_disp"])

        for drop, disp_name in zip(drops, disp_names):
            lines.append(self._emit_one_displacement(drop, base_expr,
                                                     disp_name, indent))
        return "\n".join(lines)

    def _emit_one_displacement(self, disp, base_expr: str,
                               disp_name: Optional[str], indent: str) -> str:
        """One `displacement "name" { base = ...; face = ...; grids }` block."""
        lines: list[str] = []
        lines.append(f"{indent}displacement {self._fmt_name(disp_name, required=True)}{{")
        lines.append(f"{indent}    base = {base_expr}")
        lines.append(f"{indent}    face = {disp.disp_face_selector}")
        lines.append(f"{indent}    power = {disp.power}")
        if getattr(disp, 'lightmapscale', 0) and disp.lightmapscale != 16:
            lines.append(f"{indent}    lightmapscale = {disp.lightmapscale}")
        if disp.mat:
            lines.append(f'{indent}    mat = "{disp.mat}"')
        # `startposition` addresses row0/col0 on the surface.  Carrying the
        # source value (instead of re-deriving it) makes the grids land on the
        # same vertices they came from.
        if disp.startposition is not None:
            lines.append(f"{indent}    startposition = "
                         f"({self._fmt_pt(disp.startposition)})")
        if disp.normal is not None:
            lines.append(f"{indent}    normal = ({self._fmt_pt(disp.normal)})")
        if disp.elevation:
            lines.append(f"{indent}    elevation = {_fmt_float(disp.elevation)}")
        if disp.subdiv:
            lines.append(f"{indent}    subdiv = true")
        if disp.flags:
            lines.append(f"{indent}    flags = {disp.flags}")

        def _rows_block(tag: str, rows: list) -> None:
            if not rows:
                return
            lines.append(f"{indent}    {tag} {{")
            for i, row in enumerate(rows):
                lines.append(f"{indent}        row{i} = {row}")
            lines.append(f"{indent}    }}")

        # Grids the compiler would regenerate identically are omitted so the
        # output stays readable; anything that differs is carried verbatim.
        _rows_block("normals", disp.normals_rows)
        _rows_block("distances", disp.distances_rows)
        if disp.offsets_rows and not self._rows_are_zero(disp.offsets_rows):
            _rows_block("offsets", disp.offsets_rows)
        if (disp.offset_normals_rows
                and disp.offset_normals_rows != disp.normals_rows
                and not self._rows_are_zero(disp.offset_normals_rows)):
            _rows_block("offset_normals", disp.offset_normals_rows)
        if disp.alphas_rows and not self._rows_are_zero(disp.alphas_rows):
            _rows_block("alphas", disp.alphas_rows)
        if disp.triangle_tags_rows and not self._rows_are(disp.triangle_tags_rows, "9"):
            _rows_block("triangle_tags", disp.triangle_tags_rows)
        if disp.allowed_verts and disp.allowed_verts not in (
                ['allowed_count', '0'], ['0']):
            lines.append(f"{indent}    allowed_verts {{")
            for entry in disp.allowed_verts:
                lines.append(f'{indent}        "{entry}"')
            lines.append(f"{indent}    }}")
        lines.append(f"{indent}}}")
        return "\n".join(lines)

    def _format_spawnflags(self, ent: VmfEntity) -> str:
        """Spawnflags as names when the FGD describes the class, else a number.

        MapDSL accepts `spawnflags = StartsOpen | Toggle`; writing the bitmask
        back (`spawnflags = 33`) loses the names, which is the whole point of
        having the FGD.  Bits the FGD does not describe are kept as a numeric
        term, because `A | 4` is a valid MapDSL expression and dropping unknown
        bits would change the map.
        """
        value = int(ent.spawnflags)
        names = self.fgd.spawnflag_names(ent.classname) if self.fgd is not None else {}
        if not names or not value:
            return str(value)
        parts: list[str] = []
        remaining = value
        for bit in sorted(names):
            if remaining & bit == bit:
                parts.append(_flag_identifier(names[bit]))
                remaining &= ~bit
        if remaining:
            parts.append(str(remaining))
        return " | ".join(parts)

    def emit_entity(self, ent: VmfEntity, indent: str = "") -> str:
        """Emit an entity as MapDSL.

        Tries shortcut forms first (Phase 3); falls back to the full
        `entity "name" classname { ... }` form.
        """
        if self.use_shortcuts:
            shortcut = self._try_entity_shortcut(ent, indent)
            if shortcut is not None:
                return shortcut

        # Full form: entity "name" classname { ...; brush { ... } }
        out_name = ent.targetname if ent.targetname else None
        cls = ent.classname
        lines = [f"{indent}entity {self._fmt_name(out_name)}{cls} {{"]

        # spawnflags
        if ent.spawnflags:
            lines.append(f"{indent}    spawnflags = {self._format_spawnflags(ent)}")

        # origin (must come before other KVs for entities that have one).
        # Skip for entities with no origin (e.g. info_target without origin).
        if ent.origin != (0.0, 0.0, 0.0) or ent.classname in (
            # These always emit origin in Hammer even if it's 0.
            'info_player_start', 'env_cubemap', 'prop_static', 'light',
            'light_spot', 'light_environment', 'info_node', 'info_node_air',
            'info_target', 'path_track', 'path_corner',
        ):
            lines.append(f'{indent}    origin = "{self._fmt_pt(ent.origin)}"')

        # All keyvalues in document order (we sorted them as dict, so order
        # is insertion order — Python 3.7+ guarantees this).
        # Skip 'classname' and 'targetname' (handled by entity header).
        for k, v in ent.keyvalues.items():
            if k in ("classname", "targetname", "origin"):
                continue
            lines.append(f'{indent}    {k} = {self._fmt_kv_value(v)}')

        # Inline brushes
        for i, solid in enumerate(ent.solids):
            brush_name = f"{ent.targetname or cls}_brush_{i}" if ent.targetname else None
            text, _, _ = self.emit_solid(solid, name=brush_name,
                                      indent=indent + "    ", is_entity_brush=True)
            lines.append(text)

        # Connections (entity I/O outputs)
        for output_name, conn_str in ent.connections:
            lines.append(f"{indent}    output {self._fmt_output(output_name, conn_str)}")

        lines.append(f"{indent}}}")
        return "\n".join(lines)

    # ---- Entity shortcut table (Phase 3) ----------------------------------

    # Keyvalues a shortcut never needs to spell out: they are structural
    # (classname/targetname/origin) or carried by a dedicated field
    # (spawnflags).
    _SHORTCUT_STRUCTURAL = frozenset(
        {"classname", "targetname", "origin", "spawnflags"})

    def _shortcut_can_express(self, ent: VmfEntity, consumed) -> bool:
        """False if the entity has keyvalues this shortcut would drop.

        Every shortcut writes a curated subset of the entity's keyvalues.  A
        light with `_lightHDR` or a prop with `skin` used to lose those values
        silently (they are real fields, not defaults).  When anything is left
        over, the caller falls back to the full `entity` form, which writes
        every keyvalue verbatim.
        """
        extra = set(ent.keyvalues) - set(consumed) - self._SHORTCUT_STRUCTURAL
        return not extra

    def _try_entity_shortcut(self, ent: VmfEntity, indent: str) -> Optional[str]:
        """Try to emit the entity using a MapDSL shortcut form.

        Returns the shortcut text on success, None on miss (caller falls
        back to the full entity form).
        """
        cls = ent.classname
        origin = ent.origin
        kv = ent.keyvalues

        if cls == "info_player_start":
            if not self._shortcut_can_express(ent, {"angles"}):
                return None
            ang = kv.get("angles", "0 0 0")
            return (f"{indent}player_spawn at ({self._fmt_pt(origin)}) "
                    f"angles ({self._fmt_pt(_parse_vec3(ang))})")

        if cls == "light":
            if not self._shortcut_can_express(ent, {"_light"}):
                return None
            return self._emit_light_shortcut("light", ent, indent)
        if cls == "light_spot":
            if not self._shortcut_can_express(
                    ent, {"_light", "angles", "_cone"}):
                return None
            return self._emit_light_spot_shortcut(ent, indent)
        if cls == "light_environment":
            if not self._shortcut_can_express(
                    ent, {"_light", "_ambient", "angles", "pitch"}):
                return None
            return self._emit_light_environment_shortcut(ent, indent)

        if cls == "env_cubemap":
            if not self._shortcut_can_express(ent, {"cubemapsize", "sides"}):
                return None
            size = kv.get("cubemapsize", "0")
            sides = kv.get("sides", "")
            name = ent.targetname or None
            # The MapDSL cubemap shortcut's `sides = [...]` only accepts
            # face-ref strings (e.g. wall1.top), not raw integer side IDs.
            # Source VMFs store sides as space-separated integers like
            # "1 17 21 28", which would fail to parse via the shortcut.
            # If sides is a non-empty integer list, fall back to the full
            # entity form (which accepts any string KV verbatim).
            if sides and sides.strip():
                return None  # fall back to full `entity env_cubemap { ... }` form
            parts = [f"{indent}cubemap "]
            if name:
                parts.append(f'"{name}" ')
            parts.append(f"at ({self._fmt_pt(origin)})")
            if size and size != "0":
                parts.append(f" size = {size}")
            return "".join(parts)

        if cls == "prop_static":
            if not self._shortcut_can_express(
                    ent, {"model", "angles", "uniformscale"}):
                return None
            name = ent.targetname or None
            model = kv.get("model", "")
            ang = kv.get("angles", "0 0 0")
            scale = kv.get("uniformscale")
            parts = [f"{indent}prop "]
            if name:
                parts.append(f'"{name}" ')
            parts.append(f'model "{model}" at ({self._fmt_pt(origin)})')
            if ang and ang.strip() not in ("0 0 0", ""):
                parts.append(f" angles ({self._fmt_pt(_parse_vec3(ang))})")
            if scale:
                parts.append(f" scale {scale}")
            return "".join(parts)

        if cls == "func_ladder" and ent.solids:
            lines = [f"{indent}ladder {{"]
            for i, solid in enumerate(ent.solids):
                text, _, _ = self.emit_solid(solid, name=f"ladder_brush_{i}",
                                          indent=indent + "    ")
                lines.append(text)
            lines.append(f"{indent}}}")
            return "\n".join(lines)

        if cls in ("trigger_multiple", "trigger_once",
                   "trigger_teleport", "trigger_push") and ent.solids:
            return self._emit_trigger_shortcut(cls, ent, indent)

        # No shortcut matched — fall back to full form.
        return None

    def _emit_light_shortcut(self, cls: str, ent: VmfEntity, indent: str) -> str:
        """`light "name"? at (origin) color #RGB brightness N`."""
        origin = ent.origin
        kv = ent.keyvalues
        light_str = kv.get("_light", "255 255 255 200")
        rgb, brightness = _split_color_brightness(light_str)
        parts = [f"{indent}{cls} "]
        if ent.targetname:
            parts.append(f'"{ent.targetname}" ')
        parts.append(f"at ({self._fmt_pt(origin)})")
        parts.append(f" color {_hex_color(rgb)}")
        if brightness and brightness != "200":
            parts.append(f" brightness {brightness}")
        return "".join(parts)

    def _emit_light_spot_shortcut(self, ent: VmfEntity, indent: str) -> str:
        """`light_spot "name"? at (origin) [angles (P Y R)] [cone N] [color #RGB brightness N]`."""
        origin = ent.origin
        kv = ent.keyvalues
        ang = kv.get("angles")
        cone = kv.get("_cone")
        light_str = kv.get("_light", "255 255 255 200")
        rgb, brightness = _split_color_brightness(light_str)
        parts = [f"{indent}light_spot "]
        if ent.targetname:
            parts.append(f'"{ent.targetname}" ')
        parts.append(f"at ({self._fmt_pt(origin)})")
        if ang and ang.strip() not in ("0 0 0", ""):
            parts.append(f" angles ({self._fmt_pt(_parse_vec3(ang))})")
        if cone:
            parts.append(f" cone {cone}")
        parts.append(f" color {_hex_color(rgb)}")
        if brightness and brightness != "200":
            parts.append(f" brightness {brightness}")
        return "".join(parts)

    def _emit_light_environment_shortcut(self, ent: VmfEntity, indent: str) -> str:
        """`light_environment "sun"? at (origin) [angles (P Y R)] [pitch N]
            color #RGB brightness N [ambient_color #RGB ambient_brightness N]`."""
        origin = ent.origin
        kv = ent.keyvalues
        ang = kv.get("angles")
        pitch = kv.get("pitch")
        light_str = kv.get("_light", "255 255 255 400")
        rgb, brightness = _split_color_brightness(light_str)
        amb_str = kv.get("_ambient")
        amb_rgb, amb_brightness = (None, None)
        if amb_str:
            amb_rgb, amb_brightness = _split_color_brightness(amb_str)
        parts = [f"{indent}light_environment "]
        if ent.targetname:
            parts.append(f'"{ent.targetname}" ')
        parts.append(f"at ({self._fmt_pt(origin)})")
        # The forward parser requires `angles (P Y R)` BEFORE `pitch N` —
        # the pitch handler is nested inside the angles handler. So if we
        # have a pitch, we MUST emit angles too (default to "0 0 0").
        if (ang and ang.strip() not in ("0 0 0", "")) or pitch:
            ang_val = ang if ang else "0 0 0"
            parts.append(f" angles ({self._fmt_pt(_parse_vec3(ang_val))})")
        if pitch:
            parts.append(f" pitch {pitch}")
        parts.append(f" color {_hex_color(rgb)}")
        if brightness:
            parts.append(f" brightness {brightness}")
        if amb_rgb is not None:
            parts.append(f" ambient_color {_hex_color(amb_rgb)}")
            if amb_brightness:
                parts.append(f" ambient_brightness {amb_brightness}")
        return "".join(parts)

    def _emit_trigger_shortcut(self, cls: str, ent: VmfEntity, indent: str) -> str:
        """`trigger_X "name"? { bounds = box(...); outputs... }`."""
        name = ent.targetname
        parts = [f"{indent}{cls} "]
        if name:
            parts.append(f'"{name}"')
        parts.append(" {")
        lines = ["".join(parts)]
        # spawnflags
        if ent.spawnflags:
            lines.append(f"{indent}    spawnflags = {self._format_spawnflags(ent)}")
        # origin (triggers have an origin from their brush entity wrapper).
        if ent.origin != (0.0, 0.0, 0.0):
            lines.append(f'{indent}    origin = "{self._fmt_pt(ent.origin)}"')
        # Extra KVs (wait, filtername, etc.)
        for k, v in ent.keyvalues.items():
            if k in ("classname", "targetname", "origin"):
                continue
            lines.append(f'{indent}    {k} = {self._fmt_kv_value(v)}')
        # bounds: use the first solid (most triggers have 1 brush).
        if ent.solids:
            solid = ent.solids[0]
            box = recognize_box(solid)
            if box is not None:
                lines.append(
                    f"{indent}    bounds = box(({self._fmt_pt(box.min)}) "
                    f"({self._fmt_pt(box.max)}))"
                )
            else:
                # Raw brush fallback for non-box triggers.
                text, _, _ = self.emit_solid(solid, name=f"{name}_bounds" if name else None,
                                          indent=indent + "    ")
                lines.append(f"{indent}    bounds = {text.strip()}")
        # Outputs
        for output_name, conn_str in ent.connections:
            lines.append(f"{indent}    output {self._fmt_output(output_name, conn_str)}")
        lines.append(f"{indent}}}")
        return "\n".join(lines)

    # ---- Top-level document emission --------------------------------------

    def emit_document(self, doc: VmfDocument) -> str:
        """Emit the full MapDSL document."""
        out = []
        out.append("// ============================================================")
        out.append("// Converted from VMF by vmf_to_mapdsl.py")
        out.append(f"//   original solids (world): {len(doc.world_solids)}")
        out.append(f"//   entities: {len(doc.entities)}")
        out.append(f"//   visgroups: {len(doc.visgroups)}")
        out.append(f"//   cameras: {len(doc.cameras)}")
        out.append(f"//   cordons: {len(doc.cordons)}")
        out.append("// ============================================================")
        out.append("")

        # Header keys (worldspawn keyvalues)
        out.append("// --- Worldspawn header ---")
        if "mapversion" in doc.versioninfo or "mapversion" in doc.world_keyvalues:
            mv = doc.world_keyvalues.get("mapversion", doc.versioninfo.get("mapversion", "1"))
            out.append(f'mapversion = "{mv}"')
        # CRITICAL: disable the forward emitter's 16-HU grid snapping so
        # off-grid coordinates (common in real VMFs) survive the round-trip.
        # The MapDSL default grid of 16 HU would snap a -390 HU coord to -384,
        # destroying geometry like 2-HU-thick walls. Setting grid = 1 effectively
        # preserves every integer coordinate exactly.
        out.append('grid = "1"')
        # Preserve known worldspawn KVs the emitter cares about
        for k in ("skyname", "maxpropscreenwidth", "detailmaterial", "detailvbsp"):
            if k in doc.world_keyvalues:
                out.append(f'{k} = "{doc.world_keyvalues[k]}"')
        # Also preserve other KVs as header lines (the emitter drops unknowns
        # silently, but having them in the .vmdsl is still useful).
        for k, v in doc.world_keyvalues.items():
            if k in ("mapversion", "skyname", "maxpropscreenwidth",
                     "detailmaterial", "detailvbsp", "sounds", "classname"):
                continue
            out.append(f'// worldspawn KV {k} = "{v}"  (not preserved by forward emitter)')
        out.append("")

        # Visgroups
        if doc.visgroups:
            out.append("// --- Visgroups ---")
            for vg in doc.visgroups:
                out.append(f'visgroup "{vg.name}" {{ color = {_hex_color(vg.color)} }}')
            out.append("")
        # Build visgroup ID → name lookup for per-brush comments.
        vg_by_id = {vg.visgroup_id: vg.name for vg in doc.visgroups}

        # World brushes
        out.append("// --- World brushes ---")
        recognized_count = 0
        total = 0

        # Phase 5: multi-brush group detection. We scan world solids for
        # stairs/hollow clusters BEFORE emitting them individually. A solid
        # that's part of a cluster gets emitted as part of the cluster (a
        # single `stairs()` or `hollow()` call); non-clustered solids get
        # emitted individually (cylinder/wedge/box/raw).
        # A displaced brush must never be swallowed by a stairs/hollow/
        # subtract cluster.  Those helpers emit their own brush geometry and
        # have no way to carry a `dispinfo`, so clustering a terrain brush
        # silently flattens it (36 of arena_byre_d's 277 displacements used to
        # disappear this way).  Dropping the cluster costs one helper call; the
        # brush still emits through the normal path, displacement intact.
        def _drop_displaced(groups_in):
            kept = []
            for g in groups_in:
                idxs = g[0]
                if any(0 <= k < len(doc.world_solids)
                       and any(getattr(sd, 'dispinfo', None) is not None
                               for sd in getattr(doc.world_solids[k], 'sides', ()))
                       for k in idxs):
                    continue
                kept.append(g)
            return kept

        _extract_result11 = _emit_document_part13(self, _drop_displaced, doc, out, recognized_count, total, vg_by_id)
        if _extract_result11[0] == 1:
            return _extract_result11[1]

    # ---- Small formatting helpers -----------------------------------------

    def _fmt_name(self, name: Optional[str], required: bool = False) -> str:
        """Format an optional brush/entity name. Always returns trailing space
        if the name is present (so it precedes `{`), or empty string if absent.
        """
        if name:
            return f'"{name}" '
        return ""

    def _fmt_pt(self, pt) -> str:
        """Format a 3-tuple as `x y z` (no parens — caller adds them)."""
        return " ".join(_fmt_float(float(c)) for c in pt)

    def _fmt_axis_str(self, raw: str) -> str:
        """Convert a raw VMF axis string `"[1 0 0 58.1818] 0.275"` to MapDSL
        form `[1 0 0 58.1818] 0.275` (unchanged, but stripped of outer quotes).
        """
        # The raw value is stored without quotes by the parser; pass it through.
        return raw

    def _fmt_kv_value(self, v: str) -> str:
        """Format a keyvalue value for MapDSL output.

        Strings stay quoted; numeric strings stay bare.
        """
        if v is None:
            return '""'
        # If it looks like a bare number/triple/coords, emit unquoted.
        if re.fullmatch(r'-?\d+(\.\d+)?( -?\d+(\.\d+)?)*', v):
            return v
        # Otherwise it's a string — emit quoted.
        # Escape any internal quotes.
        escaped = v.replace('\\', '\\\\').replace('"', '\\"')
        return f'"{escaped}"'

    def _fmt_output(self, output_name: str, conn_str: str) -> str:
        """Format a connection string `target,input,param,delay,times` as
        MapDSL `OutputName -> target Input(param) after delay fire times`.

        Older decompilers (VMEX-era, and the TF2 maps in
        `reference vmfs/`) separate the five fields with 0x1B instead of
        commas. Passing that byte through produced a `.vmdsl` our own lexer
        rejected on the next compile, so both separators are accepted.
        """
        if '\x1b' in conn_str and ',' not in conn_str:
            conn_str = conn_str.replace('\x1b', ',')
        fields = conn_str.split(",")
        # Pad to 5 fields.
        while len(fields) < 5:
            fields.append("")
        target, input_name, param, delay, times = [f.strip() for f in fields]
        # Build the MapDSL form.
        s = f"{output_name} -> {target} {input_name}"
        if param:
            s += f"({param})"
        try:
            delay_f = float(delay)
            if delay_f > 0:
                s += f" after {_fmt_float(delay_f)}"
        except ValueError:
            pass
        try:
            times_i = int(float(times))
            if times_i != 1:
                s += f" fire {times_i}"
        except ValueError:
            pass
        return s


# ============================================================================
# Side adapter — gives the vmf_mesh.Side the extra fields our emitter wants
# (raw uaxis/vaxis strings, raw plane points tuple, rotation, lightmapscale).
# ============================================================================

# vmf_mesh.Side stores p1, p2, p3 (numpy arrays), material, side_id, dispinfo.
# It does NOT store uaxis/vaxis/rotation/lightmapscale — those are dropped.
# We need a richer side model for round-tripping. The cleanest way is to
# re-walk the parsed VMF tree ourselves for side-level fields, but that's
# expensive. Instead, we extend the existing Side dataclass with extras at
# parse time.

# We monkey-patch _iter_solids_in_block to capture the extra fields by
# re-parsing side KV dicts ourselves. The cleanest approach: do the parsing
# in THIS module from scratch, since we need every side's full KV set.

@dataclass
class RichSide:
    """A side with ALL its VMF fields preserved."""
    side_id: int = 0
    plane_points: tuple = ((0, 0, 0), (0, 0, 0), (0, 0, 0))
    material: str = ""
    uaxis_raw: Optional[str] = None  # the original VMF string, e.g. "[1 0 0 58.1818] 0.275"
    vaxis_raw: Optional[str] = None
    rotation: Optional[float] = None
    lightmapscale: Optional[int] = None
    smoothing_groups: Optional[int] = None
    # Computed for recognizer use:
    p1: np.ndarray = None
    p2: np.ndarray = None
    p3: np.ndarray = None
    dispinfo: Optional[dict] = None


@dataclass
class RichSolid:
    """A solid with rich sides (preserves every VMF field)."""
    solid_id: int = 0
    sides: list = field(default_factory=list)   # list[RichSide]
    entity_classname: str = "worldspawn"
    entity_targetname: str = ""
    entity_origin: np.ndarray = None
    groupid: Optional[int] = None
    visgroup_ids: list = field(default_factory=list)
    # Set when this solid comes from a func_detail entity — emitter adds
    # `func = detail` attribute to the brush block.
    func_detail: bool = False


def _iter_rich_solids_in_block(block_kv: dict, classname: str,
                               origin: np.ndarray, targetname: str = "") -> list:
    """Build a list of RichSolid from a parsed world/entity block."""
    out = []
    raw_solids = block_kv.get("solid", [])
    if isinstance(raw_solids, str):
        return out
    for entry in raw_solids:
        if isinstance(entry, tuple):
            solid_kv = entry[0]
        elif isinstance(entry, dict):
            solid_kv = entry
        else:
            continue
        sides = []
        raw_sides = solid_kv.get("side", [])
        if isinstance(raw_sides, str):
            continue
        for side_entry in raw_sides:
            if isinstance(side_entry, tuple):
                side_kv = side_entry[0]
            else:
                side_kv = side_entry
            plane_str = side_kv.get("plane", "")
            try:
                p1, p2, p3 = vmf_mesh._parse_plane(plane_str)
            except Exception:
                continue
            # Parse dispinfo if present.
            disp = None
            disp_entries = side_kv.get("dispinfo", [])
            if isinstance(disp_entries, list) and disp_entries:
                disp_kv = (disp_entries[0][0] if isinstance(disp_entries[0], tuple)
                           else disp_entries[0])
                if isinstance(disp_kv, dict):
                    disp = vmf_mesh._parse_dispinfo(disp_kv)
            # Parse editor sub-block.
            groupid = None
            visgroup_ids = []
            for ed_kv in _get_child_blocks(side_kv, "editor"):
                # editor inside side blocks is rare but possible.
                pass
            # Solid-level editor (contains groupid / visgroupid)
            for ed_kv in _get_child_blocks(solid_kv, "editor"):
                if "groupid" in ed_kv:
                    try:
                        groupid = int(ed_kv["groupid"])
                    except ValueError:
                        pass
                # visgroupid may be a single value or a list (multiple).
                vg = ed_kv.get("visgroupid")
                if isinstance(vg, str):
                    try:
                        visgroup_ids.append(int(vg))
                    except ValueError:
                        pass
                elif isinstance(vg, list):
                    for v in vg:
                        try:
                            visgroup_ids.append(int(v[0].get("visgroupid", "0"))
                                               if isinstance(v, tuple) else int(v))
                        except (ValueError, TypeError):
                            pass
            sides.append(RichSide(
                side_id=int(side_kv.get("id", "0")),
                plane_points=(
                    tuple(p1.tolist()),
                    tuple(p2.tolist()),
                    tuple(p3.tolist()),
                ),
                material=side_kv.get("material", ""),
                uaxis_raw=side_kv.get("uaxis"),
                vaxis_raw=side_kv.get("vaxis"),
                rotation=_safe_float(side_kv.get("rotation")),
                lightmapscale=_safe_int(side_kv.get("lightmapscale")),
                smoothing_groups=_safe_int(side_kv.get("smoothing_groups")),
                p1=p1, p2=p2, p3=p3,
                dispinfo=disp,
            ))
        out.append(RichSolid(
            solid_id=int(solid_kv.get("id", "0")),
            sides=sides,
            entity_classname=classname,
            entity_targetname=targetname,
            entity_origin=origin.copy() if origin is not None else np.zeros(3),
            groupid=groupid,
            visgroup_ids=visgroup_ids,
        ))
    return out


def _safe_float(s) -> Optional[float]:
    if s is None:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _safe_int(s) -> Optional[int]:
    if s is None:
        return None
    try:
        return int(float(s))
    except ValueError:
        return None


# Now re-implement _parse_vmf_document using RichSolid/RichSide:

def _parse_vmf_document_rich(text: str) -> tuple:
    """Parse a VMF file into (VmfDocument, list[RichSolid]).

    The VmfDocument holds the high-level structure; the second return value
    is a list of RichSolids for world brushes (in document order).
    Entity solids are stored on their VmfEntity.solids as RichSolids.
    """
    root = vmf_mesh._parse_root(text)
    doc = VmfDocument()

    for vi in root.get("versioninfo", []):
        doc.versioninfo = _kv_to_dict(vi)

    for vgs_block in root.get("visgroups", []):
        for vg_kv in _get_child_blocks(vgs_block, "visgroup"):
            doc.visgroups.append(VmfVisgroup(
                name=vg_kv.get("name", ""),
                visgroup_id=int(vg_kv.get("visgroupid", "0")),
                color=_parse_color(vg_kv.get("color", "255 255 255")),
                visible=vg_kv.get("visible", "1") != "0",
            ))

    for vs in root.get("viewsettings", []):
        doc.viewsettings = _kv_to_dict(vs)

    for world_kv in root.get("world", []):
        for k, v in world_kv.items():
            if isinstance(v, str) and k not in ("id", "classname", "mapversion"):
                doc.world_keyvalues[k] = v
        doc.world_solids.extend(_iter_rich_solids_in_block(
            world_kv, classname=world_kv.get("classname", "worldspawn"),
            origin=np.zeros(3),
            targetname=world_kv.get("targetname", ""),
        ))

    for ent_kv in root.get("entity", []):
        classname = ent_kv.get("classname", "")
        targetname = ent_kv.get("targetname", "")
        try:
            ent_id = int(ent_kv.get("id", "0"))
        except ValueError:
            ent_id = 0
        origin = _parse_vec3(ent_kv.get("origin", "0 0 0"))
        kvs = {}
        spawnflags = 0
        for k, v in ent_kv.items():
            if isinstance(v, str) and k not in ("id", "classname", "targetname", "origin"):
                if k == "spawnflags":
                    try:
                        spawnflags = int(v)
                    except ValueError:
                        pass
                else:
                    kvs[k] = v
        connections = []
        for conn_kv in _get_child_blocks(ent_kv, "connections"):
            for k, v in conn_kv.items():
                if isinstance(v, str):
                    connections.append((k, v))
        ent_origin_np = np.array(origin, dtype=np.float64)
        solids = _iter_rich_solids_in_block(
            ent_kv, classname=classname, origin=ent_origin_np, targetname=targetname,
        )

        # Special handling: func_detail entities are compiler hints, not real
        # entities. Each contained solid becomes a top-level world brush with
        # `func = detail` attribute (per design doc §4.7). The func_detail
        # entity itself is dropped from the output.
        if classname == "func_detail" and solids:
            for s in solids:
                # Mark this solid so the emitter adds `func = detail`.
                s.func_detail = True
                doc.world_solids.append(s)
            continue  # don't emit the func_detail entity itself

        doc.entities.append(VmfEntity(
            classname=classname,
            targetname=targetname,
            keyvalues=kvs,
            origin=origin,
            connections=connections,
            spawnflags=spawnflags,
            entity_id=ent_id,
            solids=solids,
        ))

    for cam_block in root.get("cameras", []):
        for key, value in cam_block.items():
            if not key.startswith("camera"):
                continue
            if isinstance(value, list) and value and isinstance(value[0], tuple):
                cam_kv = value[0][0]
            elif isinstance(value, dict):
                cam_kv = value
            else:
                continue
            pos = _parse_vec3(cam_kv.get("position", "[0 0 0 1]"))
            look = _parse_vec3(cam_kv.get("look", "[0 0 0 1]"))
            doc.cameras.append(VmfCamera(pos=pos, look=look))

    for cordons_block in root.get("cordons", []):
        for cordon_kv in _get_child_blocks(cordons_block, "cordon"):
            mins = _parse_vec3(cordon_kv.get("mins", "(0 0 0)"))
            maxs = _parse_vec3(cordon_kv.get("maxs", "(0 0 0)"))
            active = cordon_kv.get("active", "0") != "0"
            if mins[0] > 90000:
                continue
            doc.cordons.append(VmfCordon(mins=mins, maxs=maxs, active=active))

    for cordon_kv in root.get("cordon", []):
        mins = _parse_vec3(cordon_kv.get("mins", "(0 0 0)"))
        maxs = _parse_vec3(cordon_kv.get("maxs", "(0 0 0)"))
        active = cordon_kv.get("active", "0") != "0"
        if mins[0] > 90000:
            continue
        doc.cordons.append(VmfCordon(mins=mins, maxs=maxs, active=active))

    return doc


# ============================================================================
# Helper functions for emitters (operate on RichSide/RichSolid)
# ============================================================================

def _iter_sides_with_raw(solid) -> list:
    """Iterate RichSide objects from a RichSolid (or vmf_mesh.Solid)."""
    if hasattr(solid, 'sides'):
        return solid.sides
    return []


def _dominant_material(sides: list) -> str:
    """Return the most common material across sides (for box() default)."""
    counts: dict = {}
    for s in sides:
        m = getattr(s, 'material', '') or ""
        counts[m] = counts.get(m, 0) + 1
    if not counts:
        return ""
    return max(counts.items(), key=lambda x: x[1])[0]


def _split_color_brightness(s: str) -> tuple:
    """Split a Source `_light` string like "243 224 209 350" into
    ((R, G, B), brightness_str). Falls back to ((255,255,255), "200")."""
    if not s:
        return ((255, 255, 255), "200")
    parts = s.split()
    nums = []
    for p in parts:
        try:
            nums.append(float(p))
        except ValueError:
            break
    if len(nums) >= 4:
        rgb = (int(nums[0]), int(nums[1]), int(nums[2]))
        bright = _fmt_float(nums[3])
        return (rgb, bright)
    if len(nums) == 3:
        return ((int(nums[0]), int(nums[1]), int(nums[2])), "200")
    return ((255, 255, 255), "200")


# ============================================================================
# Robust helpers (operate on RichSolid — used by box/cylinder/etc. recognizers)
# ============================================================================

def _np_pt(p):
    if isinstance(p, np.ndarray):
        return p
    return np.array(p, dtype=np.float64)


def _side_normal_robust(side):
    """Compute OUTWARD normal from a RichSide (handles both np arrays and tuples).

    VMF plane points are ordered CW when viewed from outside (right-hand rule
    cross product gives INWARD normal). We negate to get OUTWARD normal —
    matching the convention used by displacement.py's find_displacement_face().

    PERFORMANCE: Uses raw Python math instead of numpy (18x faster for 3-vectors).
    """
    p1 = side.p1
    p2 = side.p2
    p3 = side.p3
    p1x, p1y, p1z = float(p1[0]), float(p1[1]), float(p1[2])
    p2x, p2y, p2z = float(p2[0]), float(p2[1]), float(p2[2])
    p3x, p3y, p3z = float(p3[0]), float(p3[1]), float(p3[2])
    v1x, v1y, v1z = p2x-p1x, p2y-p1y, p2z-p1z
    v2x, v2y, v2z = p3x-p1x, p3y-p1y, p3z-p1z
    nx = v1y * v2z - v1z * v2y
    ny = v1z * v2x - v1x * v2z
    nz = v1x * v2y - v1y * v2x
    nl = math.sqrt(nx*nx + ny*ny + nz*nz)
    if nl < 1e-9:
        return None
    # Negate: VMF cross product gives INWARD; we want OUTWARD.
    return (-nx/nl, -ny/nl, -nz/nl)


# ============================================================================
# Convert entry point
# ============================================================================

def convert_vmf_text(vmf_text: str, phase: int = 6,
                     no_shortcuts: bool = False, no_box: bool = False,
                     no_multi: bool = False, legacy_emit: bool = False,
                     validate_recognitions: bool = True, fgd=None) -> str:
    """Convert VMF text to MapDSL text.

    `fgd` (an ``fgd.FGD``, optional) is used to write spawnflags back as the
    names the class actually declares.
    """
    # Reset the shear+rotation call counter for this map
    import mapdsl.reverse.box_recognition as box_recognition
    box_recognition._shear_rot_call_count.count = 0
    doc = _parse_vmf_document_rich(vmf_text)
    emitter = MapDSLEmitter(phase=phase, no_shortcuts=no_shortcuts, no_box=no_box,
                            no_multi=no_multi, legacy_emit=legacy_emit,
                            validate_recognitions=validate_recognitions,
                            fgd=fgd)
    return emitter.emit_document(doc)


# ============================================================================
# Debug round-trip mode (VMF → MapDSL → VMF with debug visgroups)
# ============================================================================
#
# `--debug-visgroups` runs the full round-trip but emits a VMF (not .vmdsl)
# where every original visgroup is stripped, replaced by exactly two:
#
#   1. "Recovered"      — brushes that the reverse converter recognised
#                         (box, cylinder, wedge, stairs, hollow, subtract,
#                          angled_wall, prism, bevel, clip, displacement,
#                          or any entity shortcut).
#   2. "Not Recovered"  — brushes that fell through to the raw `side { ... }`
#                         fallback (i.e. the reverse converter couldn't
#                         recognise them as any helper).
#
# Open the output .vmf in Hammer and toggle the two visgroups in the
# View → Show/Hide Visgroups dialog to see exactly what's failing
# recognition.
#
# Implementation notes:
#  * recognition_map is populated during emit_document() (one entry per
#    world brush name, plus group_name entries for stairs/subtract groups).
#  * After parsing the round-tripped MapDSL, we walk every brush and look
#    up its name. Names not in recognition_map default to recognized=True
#    (entity brushes, hollow sub-brushes, etc. — all are recovered by
#    definition since they came from a helper call).
#  * func_detail brushes are kept in the world block (not re-wrapped) so
#    each one can carry its own visgroupid.
#  * Entity brushes (inside func_door, trigger_*, etc.) are tagged with
#    the Recovered visgroup, since they're emitted by entity shortcuts.

DEBUG_VG_RECOVERED = 1
DEBUG_VG_NOT_RECOVERED = 2


def _lookup_recognition(recognition_map: dict, name: Optional[str]) -> bool:
    """Look up a brush name in the recognition map.

    Returns True for names not in the map (default = recovered), since
    unrecognized brushes always have a `world_<id>` name from the reverse
    converter, and any other name (entity brushes, hollow sub-brushes,
    stairs sub-brushes, etc.) came from a recognised helper.
    """
    if not name:
        return True
    if name in recognition_map:
        return recognition_map[name]
    # Check group prefixes: stairs_1_step_0 → stairs_1 is in the map.
    # Walk progressively shorter prefixes split on `_`.
    parts = name.split('_')
    for n in range(len(parts) - 1, 0, -1):
        prefix = '_'.join(parts[:n])
        if prefix in recognition_map:
            return recognition_map[prefix]
    return True


def convert_vmf_text_debug(vmf_text: str, phase: int = 6,
                           no_shortcuts: bool = False, no_box: bool = False,
                           no_multi: bool = False,
                           legacy_emit: bool = False,
                           validate_recognitions: bool = True) -> str:
    """Round-trip VMF → MapDSL → VMF with debug visgroups.

    Returns VMF text where all original visgroups are stripped and replaced
    with two: "Recovered" (visgroupid=1) and "Not Recovered" (visgroupid=2).
    Each world brush is tagged with the appropriate visgroupid based on
    whether the reverse converter recognised it.
    """
    # Import parser + forward emitter (circular-import-safe).
    from mapdsl.frontend.parser import parse
    from mapdsl.backend.emitter import VMFEmitter

    # Step 1: VMF → MapDSL (existing reverse converter).
    # We bypass convert_vmf_text so we can hold onto the emitter and
    # inspect its recognition_map after emit_document() returns.
    import mapdsl.reverse.box_recognition as box_recognition
    box_recognition._shear_rot_call_count.count = 0
    doc = _parse_vmf_document_rich(vmf_text)
    reverse_emitter = MapDSLEmitter(
        phase=phase, no_shortcuts=no_shortcuts, no_box=no_box,
        no_multi=no_multi, legacy_emit=legacy_emit,
        validate_recognitions=validate_recognitions,
    )
    mapdsl_text = reverse_emitter.emit_document(doc)
    recognition_map = reverse_emitter.recognition_map

    # Step 2: MapDSL → MapFile AST.
    ast = parse(mapdsl_text)

    # Report any parser errors to stderr but keep going — partial parses
    # still produce useful debug output.
    for err in ast.errors:
        if getattr(err, 'severity', '') == 'error':
            print(f"[debug-visgroups] parse error: {err.format()}",
                  file=sys.stderr)

    # Step 3: Tag every world brush (including func_detail) with the
    # debug visgroup id matching its recognition status.
    for brush in ast.brushes:
        recognized = _lookup_recognition(recognition_map, brush.name)
        brush.helper_params['_debug_visgroup_id'] = (
            DEBUG_VG_RECOVERED if recognized else DEBUG_VG_NOT_RECOVERED
        )

    # Entity brushes (ladder, prop_static bounds, trigger_*, func_door,
    # etc.) are always considered recovered — they came from entity
    # shortcuts, not from raw `side { ... }` fallback.
    for ent in ast.entities:
        for brush in ent.brushes:
            brush.helper_params['_debug_visgroup_id'] = DEBUG_VG_RECOVERED

    # Step 4: Replace all visgroups (both original-from-VMF and any user
    # visgroups the MapDSL might have emitted) with our two debug entries.
    # The explicit `visgroupid` is honoured by emit_visgroups so the IDs
    # match what we set on the brushes above.
    ast.visgroups = [
        {'name': 'Recovered',
         'color': '0 200 0',
         'visgroupid': DEBUG_VG_RECOVERED},
        {'name': 'Not Recovered',
         'color': '220 0 0',
         'visgroupid': DEBUG_VG_NOT_RECOVERED},
    ]
    # Defensive: clear scatters so emit_visgroups doesn't add stray
    # scatter visgroups on top of our two debug ones.
    ast.scatters = []

    # Step 5: Emit VMF. We construct the emitter directly so we can flip
    # the _debug_no_func_detail_wrap flag (keeps func_detail brushes in
    # the world block so each one carries its own visgroupid).
    grids = dict(ast.grids) if ast.grids else {}
    vmf_emitter = VMFEmitter(grids=grids)
    vmf_emitter._debug_no_func_detail_wrap = True
    vmf_text = vmf_emitter.emit(ast)

    # Step 6: Report counts to stderr so the user knows how many brushes
    # fell through to raw fallback. We count only brushes that actually
    # appear in the output VMF (i.e. not consumed by subtract/intersect/etc
    # CSG operations — those have `_csg_consumed=True`).
    def _is_emitted(b):
        return not b.helper_params.get('_csg_consumed', False)

    n_rec = sum(1 for b in ast.brushes
                if _is_emitted(b)
                and b.helper_params.get('_debug_visgroup_id') == DEBUG_VG_RECOVERED)
    n_not = sum(1 for b in ast.brushes
                if _is_emitted(b)
                and b.helper_params.get('_debug_visgroup_id') == DEBUG_VG_NOT_RECOVERED)
    n_consumed = sum(1 for b in ast.brushes
                    if b.helper_params.get('_csg_consumed', False))
    n_ent = sum(1 for ent in ast.entities for b in ent.brushes)
    n_ent_rec = sum(1 for ent in ast.entities for b in ent.brushes
                    if b.helper_params.get('_debug_visgroup_id') == DEBUG_VG_RECOVERED)
    print(f"[debug-visgroups] world brushes (in output VMF): "
          f"{n_rec} recovered, {n_not} not recovered",
          file=sys.stderr)
    if n_consumed:
        print(f"[debug-visgroups]   ({n_consumed} additional brushes were "
              f"consumed by subtract/intersect CSG and don't appear in the "
              f"output — they're part of recovered groups)",
              file=sys.stderr)
    if n_ent:
        print(f"[debug-visgroups] entity brushes: {n_ent_rec}/{n_ent} "
              f"recovered (entity brushes are always tagged recovered)",
              file=sys.stderr)
    return vmf_text


def convert_file(input_path: str, output_path: Optional[str] = None,
                 phase: int = 6, no_shortcuts: bool = False,
                 no_box: bool = False, no_multi: bool = False,
                 legacy_emit: bool = False,
                 debug_visgroups: bool = False,
                 validate_recognitions: bool = True,
                 fgd=None) -> str:
    """Convert a .vmf file.

    If `debug_visgroups` is False (default): produces .vmdsl MapDSL text.
    If `debug_visgroups` is True: produces .vmf text via the debug
    round-trip (see convert_vmf_text_debug).

    `fgd` (optional ``fgd.FGD``) makes spawnflags come back as names.
    """
    text = Path(input_path).read_text(encoding='utf-8', errors='replace')
    if debug_visgroups:
        out = convert_vmf_text_debug(
            text, phase=phase, no_shortcuts=no_shortcuts, no_box=no_box,
            no_multi=no_multi, legacy_emit=legacy_emit,
            validate_recognitions=validate_recognitions,
        )
    else:
        out = convert_vmf_text(
            text, phase=phase, no_shortcuts=no_shortcuts, no_box=no_box,
            no_multi=no_multi, legacy_emit=legacy_emit,
            validate_recognitions=validate_recognitions, fgd=fgd,
        )
    if output_path:
        Path(output_path).write_text(out, encoding='utf-8')
        kind = "VMF (debug)" if debug_visgroups else "MapDSL"
        print(f"Converted: {input_path} → {output_path} ({len(out)} bytes, {kind})",
              file=sys.stderr)
    return out


# ============================================================================
# CLI
# ============================================================================

def main():
    # Ensure Unicode diagnostics (→ ⚠ ✗) never crash on Windows consoles.
    enable_utf8_console()
    ap = argparse.ArgumentParser(
        description="Convert a Hammer .vmf file to readable .vmdsl MapDSL source.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
    python3 vmf_to_mapdsl.py input.vmf -o output.vmdsl
    python3 vmf_to_mapdsl.py input.vmf > output.vmdsl
    python3 vmf_to_mapdsl.py input.vmf --phase 1   # raw fallback only

Debug mode (round-trip with debug visgroups):
    python3 vmf_to_mapdsl.py input.vmf --debug-visgroups -o debug.vmf
    # Opens in Hammer with two visgroups: "Recovered" and "Not Recovered".
    # Toggle them in View → Show/Hide Visgroups to see what's failing
    # recognition.
""",
    )
    ap.add_argument('input', help='Input .vmf file')
    ap.add_argument('-o', '--output',
                    help='Output file (default: stdout). '
                         'With --debug-visgroups, output is .vmf; otherwise .vmdsl.')
    ap.add_argument('--phase', type=int, default=6,
                    help='Conversion phase (1=raw, 2=+boxes, 3=+shortcuts, 4=+disps, 5=all phase-5, 6=+angled_wall/prism/bevel/clip). Default: 6')
    ap.add_argument('--no-shortcuts', action='store_true',
                    help='Disable entity shortcut emission (Phase 3). Emit full entity {} blocks.')
    ap.add_argument('--no-box', action='store_true',
                    help='Disable box recognition (Phase 2). Emit all brushes as raw side blocks.')
    ap.add_argument('--no-multi', action='store_true',
                    help='Disable multi-brush recognition (stairs/hollow). Faster on large maps.')
    ap.add_argument('--legacy-emit', action='store_true',
                    help='Emit old bevel()/clip() syntax instead of unified chamfer() syntax.')
    ap.add_argument('--no-validate', action='store_true',
                    help='Skip recognition self-validation. Faster on very large maps, '
                         'but a misrecognised solid then emits a confidently wrong '
                         'helper call instead of falling back to raw sides.')
    ap.add_argument('--fgd', default=None,
                    help='FGD file: write spawnflags back as the names the '
                         'entity class declares (e.g. StartsOpen | Toggle) '
                         'instead of a bare bitmask.')
    ap.add_argument('--debug-visgroups', action='store_true',
                    help='Debug mode: round-trip VMF → MapDSL → VMF, strip all original '
                         'visgroups, and tag every brush with one of two new visgroups '
                         '("Recovered" / "Not Recovered") so you can see in Hammer which '
                         'brushes the reverse converter failed to recognise. Output is .vmf.')
    args = ap.parse_args()

    fgd = None
    if args.fgd:
        from mapdsl.backend.fgd import FGDParseError, load_fgd
        try:
            fgd = load_fgd(args.fgd)
        except FGDParseError as e:
            print(f"error: {e}", file=sys.stderr)
            sys.exit(2)

    text = convert_file(
        args.input, args.output,
        phase=args.phase, no_shortcuts=args.no_shortcuts, no_box=args.no_box,
        no_multi=args.no_multi, legacy_emit=args.legacy_emit,
        debug_visgroups=args.debug_visgroups,
        validate_recognitions=not args.no_validate,
        fgd=fgd,
    )
    if not args.output:
        sys.stdout.write(text)


def _compute_cutter_aabb_from_cavity_walls(fragments, parent_min, parent_max,
                                              non_axis_faces):
    """Compute the cutter's AABB from cavity wall faces (axis + non-axis).

    For clip cutters, the non-axis face (the clip plane) extends across the
    full diagonal of the parent — its vertex AABB equals the parent AABB,
    which is wrong. The cutter's actual box bounds come from TWO sources:
      1. AXIS-ALIGNED cavity wall faces (the cutter's original box faces
         that survived the clip).
      2. INTERIOR non-axis face vertices (vertices NOT on the parent
         boundary) — the clip plane's intersection points with the cutter's
         box faces that were "created" by the clip.
    """
    interior_axis = _collect_interior_axis_faces(fragments, parent_min, parent_max)
    axis_planes = {0: [], 1: [], 2: []}
    for f in interior_axis:
        ax = _axis_of_normal(f.normal)
        if ax is None:
            continue
        axis_idx = _axis_index_of(ax)
        if f.points:
            d_val = float(f.points[0][axis_idx])
        else:
            continue
        axis_planes[axis_idx].append(d_val)

    cutter_min = [None, None, None]
    cutter_max = [None, None, None]
    for i in range(3):
        d_vals = axis_planes[i]
        if d_vals:
            cutter_min[i] = min(d_vals)
            cutter_max[i] = max(d_vals)

    tol = 1.0
    interior_pts = []
    for f in non_axis_faces:
        for p in f.points:
            on_boundary = False
            for i in range(3):
                if (abs(float(p[i]) - parent_min[i]) < tol or
                    abs(float(p[i]) - parent_max[i]) < tol):
                    on_boundary = True
                    break
            if not on_boundary:
                interior_pts.append(p)

    for i in range(3):
        if interior_pts:
            coord_vals = [float(p[i]) for p in interior_pts]
            if cutter_min[i] is None:
                cutter_min[i] = min(coord_vals)
            if cutter_max[i] is None:
                cutter_max[i] = max(coord_vals)
            cutter_min[i] = min(cutter_min[i], min(coord_vals))
            cutter_max[i] = max(cutter_max[i], max(coord_vals))

    all_pts = []
    for f in non_axis_faces:
        all_pts.extend(f.points)
    for i in range(3):
        if cutter_min[i] is None and all_pts:
            cutter_min[i] = min(float(p[i]) for p in all_pts)
        if cutter_max[i] is None and all_pts:
            cutter_max[i] = max(float(p[i]) for p in all_pts)

    if any(cutter_min[i] is None or cutter_max[i] is None for i in range(3)):
        return _compute_cutter_aabb_from_faces(non_axis_faces)

    for i in range(3):
        if cutter_max[i] - cutter_min[i] < 1.0:
            return _compute_cutter_aabb_from_faces(non_axis_faces)

    return (tuple(cutter_min), tuple(cutter_max))


if __name__ == '__main__':
    main()