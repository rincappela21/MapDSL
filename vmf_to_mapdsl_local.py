#!/usr/bin/env python3
"""VMF → MapDSL reverse converter.

Converts Hammer .vmf files into readable .vmdsl MapDSL source.

Usage:
    python3 vmf_to_mapdsl.py input.vmf [-o output.vmdsl]
    python3 vmf_to_mapdsl.py input.vmf   # print to stdout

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
from typing import Optional, Union

# Add scatter_impl dir to path so we can reuse preview/vmf_mesh.py
_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE / "preview"))

# Reuse the existing VMF tokenizer + parser from the preview package.
# It returns Solid/Side dataclasses with plane points + material + dispinfo.
import vmf_mesh  # noqa: E402
import numpy as np  # noqa: E402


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


def _parse_vmf_document(text: str) -> VmfDocument:
    """Parse a full VMF file into a VmfDocument."""
    root = vmf_mesh._parse_root(text)
    doc = VmfDocument()

    # versioninfo
    for vi in root.get("versioninfo", []):
        doc.versioninfo = _kv_to_dict(vi)

    # visgroups
    for vgs_block in root.get("visgroups", []):
        for vg_kv in _get_child_blocks(vgs_block, "visgroup"):
            doc.visgroups.append(VmfVisgroup(
                name=vg_kv.get("name", ""),
                visgroup_id=int(vg_kv.get("visgroupid", "0")),
                color=_parse_color(vg_kv.get("color", "255 255 255")),
                visible=vg_kv.get("visible", "1") != "0",
            ))

    # viewsettings
    for vs in root.get("viewsettings", []):
        doc.viewsettings = _kv_to_dict(vs)

    # world block
    for world_kv in root.get("world", []):
        # All non-block entries are worldspawn keyvalues (skyname, MaxRange, ...)
        for k, v in world_kv.items():
            if isinstance(v, str) and k not in ("id", "classname", "mapversion"):
                doc.world_keyvalues[k] = v
        # World solids (in document order)
        solids_iter = vmf_mesh._iter_solids_in_block(
            world_kv, classname=world_kv.get("classname", "worldspawn"),
            origin=np.zeros(3),
            targetname=world_kv.get("targetname", ""),
        )
        for solid in solids_iter:
            doc.world_solids.append(solid)

    # entities
    for ent_kv in root.get("entity", []):
        classname = ent_kv.get("classname", "")
        targetname = ent_kv.get("targetname", "")
        try:
            ent_id = int(ent_kv.get("id", "0"))
        except ValueError:
            ent_id = 0
        origin = _parse_vec3(ent_kv.get("origin", "0 0 0"))

        # Keyvalues (everything that's a string, excluding things we
        # handle separately).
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

        # Connections block (entity I/O)
        connections = []
        for conn_kv in _get_child_blocks(ent_kv, "connections"):
            for k, v in conn_kv.items():
                if isinstance(v, str):
                    connections.append((k, v))

        # Inline solids (brush entities)
        ent_origin_np = np.array(origin, dtype=np.float64)
        solids = list(vmf_mesh._iter_solids_in_block(
            ent_kv, classname=classname, origin=ent_origin_np, targetname=targetname,
        ))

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

    # cameras (Hammer writes camera1, camera2, ... children)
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

    # cordons — modern plural `cordons { }` block with multiple `cordon` children
    for cordons_block in root.get("cordons", []):
        for cordon_kv in _get_child_blocks(cordons_block, "cordon"):
            mins = _parse_vec3(cordon_kv.get("mins", "(0 0 0)"))
            maxs = _parse_vec3(cordon_kv.get("maxs", "(0 0 0)"))
            active = cordon_kv.get("active", "0") != "0"
            # Skip the "no cordon" sentinel (mins all > 90000).
            if mins[0] > 90000:
                continue
            doc.cordons.append(VmfCordon(mins=mins, maxs=maxs, active=active))

    # Legacy: singular `cordon { }` top-level block
    for cordon_kv in root.get("cordon", []):
        mins = _parse_vec3(cordon_kv.get("mins", "(0 0 0)"))
        maxs = _parse_vec3(cordon_kv.get("maxs", "(0 0 0)"))
        active = cordon_kv.get("active", "0") != "0"
        if mins[0] > 90000:
            continue
        doc.cordons.append(VmfCordon(mins=mins, maxs=maxs, active=active))

    return doc


# ============================================================================
# Pattern recognizers (Phase 2+)
# ============================================================================

AXIS_EPSILON = 1e-3     # tolerance for "is this axis-aligned?"
CUBE_EPSILON = 0.5      # tolerance for "is this a cube?"


@dataclass
class BoxRec:
    """Result of successful box recognition."""
    min: tuple   # (min_x, min_y, min_z)
    max: tuple   # (max_x, max_y, max_z)


def _side_normal(side) -> Optional[tuple]:
    """Compute the outward normal of a side's plane, or None if degenerate."""
    n = np.cross(side.p2 - side.p1, side.p3 - side.p1)
    nl = float(np.linalg.norm(n))
    if nl < 1e-9:
        return None
    return tuple(n / nl)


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


def recognize_box(solid) -> Optional[BoxRec]:
    """Recognize an axis-aligned box solid.

    Heuristics:
      1. Exactly 6 sides.
      2. All 6 plane normals are axis-aligned (±X/±Y/±Z).
      3. The 6 normals cover all 6 directions exactly once.
      4. All plane points share two values per axis (min/max).

    Returns BoxRec on success, None on miss.
    """
    if len(solid.sides) != 6:
        return None

    normals = []
    for side in solid.sides:
        n = _side_normal(side)
        if n is None:
            return None
        axis = _axis_of_normal(n)
        if axis is None:
            return None  # not axis-aligned
        normals.append(axis)

    # All 6 axis directions must appear exactly once.
    expected = {(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)}
    if set(normals) != expected:
        return None

    # Collect all plane points and extract min/max per axis.
    all_pts = []
    for side in solid.sides:
        all_pts.extend([side.p1, side.p2, side.p3])
    pts = np.array(all_pts)
    mn = tuple(pts.min(axis=0))
    mx = tuple(pts.max(axis=0))
    # Sanity check: each axis must have exactly two distinct values (min/max).
    for i in range(3):
        distinct = set(pts[:, i].tolist())
        distinct_rounded = {round(v, 3) for v in distinct}
        if len(distinct_rounded) > 2:
            return None  # plane at an interior Z (like the cubemap.vmf appendix A case)
    return BoxRec(min=mn, max=mx)


# ============================================================================
# Displacement recognizer (Phase 4)
# ============================================================================

@dataclass
class DispRec:
    """Recognized displacement on a solid."""
    base_box: BoxRec           # the AABB of the base brush
    disp_side_index: int       # which side of the solid carries dispinfo
    disp_face_selector: str    # "top" / "bottom" / "+x" / "-x" / "+y" / "-y"
    power: int                 # 2, 3, or 4
    mat: str                   # displacement face material
    normals_rows: list         # raw dispinfo normals rows (verbatim strings)
    distances_rows: list       # raw dispinfo distances rows
    alphas_rows: list


def _face_selector_for_normal(axis: tuple) -> str:
    """Map a signed axis tuple to a MapDSL face selector."""
    return {
        (0, 0, 1): "top",
        (0, 0, -1): "bottom",
        (1, 0, 0): "+x",
        (-1, 0, 0): "-x",
        (0, 1, 0): "+y",
        (0, -1, 0): "-y",
    }.get(axis, "top")


def recognize_displacement(solid) -> Optional[DispRec]:
    """Recognize a box-with-displacement solid.

    The displacement is on one side; the other 5 sides should form a
    recognizable box (which we extract as the base).

    Returns DispRec on success, None on miss.
    """
    # Find the side with dispinfo.
    disp_idx = None
    for i, side in enumerate(solid.sides):
        if side.dispinfo is not None:
            if disp_idx is not None:
                return None  # multiple displacement faces — not supported
            disp_idx = i
    if disp_idx is None:
        return None

    disp_side = solid.sides[disp_idx]
    disp_normal = _side_normal(disp_side)
    if disp_normal is None:
        return None
    disp_axis = _axis_of_normal(disp_normal)
    if disp_axis is None:
        return None  # displacement on non-axis-aligned face — unsupported

    # The other sides should form a box (recognition passes if we just
    # check all 6 — the box recognizer requires exactly 6 axis-aligned
    # sides with no interior planes, which works even when one is the
    # displacement face).
    box = recognize_box(solid)
    if box is None:
        return None

    info = disp_side.dispinfo
    return DispRec(
        base_box=box,
        disp_side_index=disp_idx,
        disp_face_selector=_face_selector_for_normal(disp_axis),
        power=int(info.get("power", 3)),
        mat=disp_side.material,
        normals_rows=_extract_disp_rows(info, "normals"),
        distances_rows=_extract_disp_rows(info, "distances"),
        alphas_rows=_extract_disp_rows(info, "alphas"),
    )


def _extract_disp_rows(disp_info: dict, key: str) -> list:
    """Extract row0..rowN strings from a dispinfo sub-block."""
    if key not in disp_info:
        return []
    sub = disp_info[key]
    # vmf_mesh._parse_dispinfo stores these as list-of-lists for normals/distances
    # and we need to re-serialize them back to VMF-style "x y z ..." strings.
    if key == "normals":
        out = []
        for row in sub:
            # row is list of [nx, ny, nz] triples.
            parts = []
            for v in row:
                parts.extend([float(v[0]), float(v[1]), float(v[2])])
            out.append(" ".join(_fmt_float(p) for p in parts))
        return out
    if key == "distances":
        out = []
        for row in sub:
            out.append(" ".join(_fmt_float(float(v)) for v in row))
        return out
    if key == "alphas":
        # Stored as raw rows in dispinfo — but vmf_mesh doesn't parse alphas.
        # Try to get them from the raw block if available.
        if isinstance(sub, list):
            return sub
        return []
    return []


def _fmt_float(v: float) -> str:
    """Format a float for VMF/MapDSL: trim trailing zeros, but keep at least 0."""
    if v == int(v):
        return str(int(v))
    return f"{v:.6g}"


# ============================================================================
# Cylinder recognizer (Phase 5)
# ============================================================================

@dataclass
class CylinderRec:
    """Result of successful cylinder recognition."""
    center: tuple   # (cx, cy, cz)
    radius: float
    height: float
    segments: int
    axis: str        # "x", "y", "z"
    material: str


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


# Tolerance for "is this radial distance / angle consistent?"
CYL_RADIUS_TOL_FRAC = 0.02     # 2% of radius (Hammer round-trips clean)
CYL_RADIUS_TOL_ABS = 0.5        # HU
CYL_ANGLE_TOL_DEG = 12.0        # spacing can drift due to cos/sin roundoff


def recognize_cylinder(solid) -> Optional[CylinderRec]:
    """Recognize an N-sided cylinder (N+2 sides: N curved + 2 caps).

    Heuristics:
      1. Side count in [10, 18] (8..16 curved sides + 2 caps).
      2. Exactly 2 sides are axis-aligned (the caps) and their normals are
         ±axis on the same axis.
      3. The remaining N sides have radial normals (perpendicular to axis).
      4. All radial normals are evenly spaced (360°/N apart) up to tolerance.
      5. All curved sides have the same distance from the central axis (radius).

    Returns CylinderRec on success, None on miss.
    """
    n_sides = len(solid.sides)
    if n_sides < 10 or n_sides > 18:
        return None

    cap_sides = []        # list of (side, signed_axis_tuple)
    curve_sides = []      # list of (side, normal_tuple)
    for side in solid.sides:
        n = _side_normal_robust(side)
        if n is None:
            return None
        ax = _axis_of_normal(n)
        if ax is not None:
            cap_sides.append((side, ax, n))
        else:
            curve_sides.append((side, n))

    if len(cap_sides) != 2:
        return None
    if len(curve_sides) < 8 or len(curve_sides) > 16:
        return None
    if len(cap_sides) + len(curve_sides) != n_sides:
        return None

    # The two cap normals must be opposite along the same axis.
    ax1 = cap_sides[0][1]
    ax2 = cap_sides[1][1]
    sum_ax = tuple(a + b for a, b in zip(ax1, ax2))
    if any(abs(s) > AXIS_EPSILON for s in sum_ax):
        return None
    # Determine axis index.
    axis_idx = None
    for i in range(3):
        if abs(ax1[i]) > 1 - AXIS_EPSILON:
            axis_idx = i
            break
    if axis_idx is None:
        return None
    axis_name = "xyz"[axis_idx]

    # Cap centers: average of each cap's 3 plane points. The two cap centers'
    # average = cylinder center. Cap centers' axis-component difference = height.
    cap_axis_vals = []
    for entry in cap_sides:
        side = entry[0]
        c = (_np_pt(side.p1) + _np_pt(side.p2) + _np_pt(side.p3)) / 3.0
        cap_axis_vals.append(float(c[axis_idx]))
    z_lo, z_hi = min(cap_axis_vals), max(cap_axis_vals)
    height = z_hi - z_lo
    if height < 1.0:
        return None  # degenerate cylinder

    # Cylinder center: average ALL curved side plane points. These points lie
    # on the cylinder surface at evenly-spaced angles around the axis, so
    # their average is the axis position (cx, cy) — even when each cap's 3
    # plane points form an off-axis triangle (the cap's centroid is NOT at
    # the axis center). We then override the axis-component with the
    # midpoint of the cap Z values (the average of curved-side Z coords
    # may be biased if cap vs. body points have different Z distributions).
    pts_sum = np.zeros(3)
    pts_count = 0
    for side, _n in curve_sides:
        for p in (side.p1, side.p2, side.p3):
            pts_sum += _np_pt(p)
            pts_count += 1
    if pts_count == 0:
        return None
    center_pt = pts_sum / pts_count
    # Override axis component with midpoint of the two cap positions.
    # (This is the cylinder's midpoint, used internally for radius calc.)
    center_pt[axis_idx] = (z_lo + z_hi) / 2.0
    # Snap tiny floating-point noise to zero (cos(π/2) ≈ 6e-17 etc.).
    center_pt = np.where(np.abs(center_pt) < 1e-9, 0.0, center_pt)

    # The MapDSL `cylinder(center, r, h, n, axis, mat)` helper places the
    # cylinder such that it extends from `center[axis]` to
    # `center[axis] + height` (the helper's `center` is actually the START
    # cap's center, not the midpoint). So we emit `center[axis] = z_lo`
    # (the bottom/first cap) so the round-trip reproduces the exact Z range.
    emit_center = np.array(center_pt, dtype=np.float64)
    emit_center[axis_idx] = z_lo

    # For each curved side: compute radial distance (radius) and angle.
    # Use the plane points on the perpendicular plane.
    perp_axes = [i for i in range(3) if i != axis_idx]   # e.g., [0, 1] for z-axis
    perp_coords = [[], []]   # one list per perpendicular axis
    radii = []
    angles = []
    for side, n in curve_sides:
        # Use one plane point — they're all on the cylinder surface.
        p1 = _np_pt(side.p1)
        radial_vec = p1 - center_pt
        radial_vec[axis_idx] = 0.0   # zero out the axis component
        radius = float(np.linalg.norm(radial_vec))
        if radius < 1.0:
            return None
        radii.append(radius)
        # Collect perpendicular-plane coordinates for the bounding-box
        # radius computation (used below — gives a cleaner integer radius
        # for grid-snapped maps).
        for p in (side.p1, side.p2, side.p3):
            perp_coords[0].append(float(p[perp_axes[0]]))
            perp_coords[1].append(float(p[perp_axes[1]]))
        # Project the side's outward normal onto the perpendicular plane.
        n_perp = np.array([n[0], n[1], n[2]], dtype=np.float64)
        n_perp[axis_idx] = 0.0
        norm = float(np.linalg.norm(n_perp))
        if norm < 1e-6:
            return None  # normal parallel to axis — not radial
        n_perp = n_perp / norm
        # Angle in the perpendicular plane.
        # For axis z: angle = atan2(y, x). For axis x: atan2(z, y). For axis y: atan2(z, x).
        if axis_idx == 2:
            angle = math.atan2(n_perp[1], n_perp[0])
        elif axis_idx == 0:
            angle = math.atan2(n_perp[2], n_perp[1])
        else:
            angle = math.atan2(n_perp[2], n_perp[0])
        angles.append(angle)

    n_curve = len(curve_sides)
    # Compute radius from the perpendicular-plane bounding box. For an
    # N-segment cylinder (N even), the corners include (cx±r, cy) and
    # (cx, cy±r), so the bounding box on each perpendicular axis has
    # span = 2*r exactly. Averaging the two axes' half-spans gives a
    # cleaner value than averaging per-corner radii (which is biased by
    # the cos(θ) rounding of non-axis-aligned corners).
    span_0 = max(perp_coords[0]) - min(perp_coords[0])
    span_1 = max(perp_coords[1]) - min(perp_coords[1])
    bbox_radius = (span_0 + span_1) / 4.0   # = (2r + 2r) / 4 = r
    if bbox_radius < 1.0:
        return None
    # Sanity: the bbox radius should be close to the per-corner average.
    avg_radius = sum(radii) / n_curve
    if abs(bbox_radius - avg_radius) > max(2.0, 0.05 * avg_radius):
        return None  # bounding-box radius disagrees with per-corner radius — not a clean cylinder
    # Prefer the bbox radius (cleaner integer for grid-snapped maps).
    final_radius = bbox_radius
    # Radius consistency check (per-corner).
    r_tol = max(CYL_RADIUS_TOL_ABS, CYL_RADIUS_TOL_FRAC * avg_radius)
    if any(abs(r - avg_radius) > r_tol for r in radii):
        return None

    # Angle spacing check: angles should be 2π/N apart.
    expected_spacing = 2 * math.pi / n_curve
    angle_tol = math.radians(CYL_ANGLE_TOL_DEG)
    # Normalize to [0, 2π) and sort.
    angles_norm = sorted(a % (2 * math.pi) for a in angles)
    for i in range(n_curve):
        a1 = angles_norm[i]
        a2 = angles_norm[(i + 1) % n_curve]
        diff = (a2 - a1) % (2 * math.pi)
        if abs(diff - expected_spacing) > angle_tol:
            return None

    # Material: dominant material across all sides.
    mat = _dominant_material(solid.sides)

    return CylinderRec(
        center=tuple(float(c) for c in emit_center.tolist()),
        radius=final_radius,
        height=height,
        segments=n_curve,
        axis=axis_name,
        material=mat,
    )


# ============================================================================
# Wedge recognizer (Phase 5)
# ============================================================================

@dataclass
class WedgeRec:
    """Result of successful wedge recognition."""
    min: tuple
    max: tuple
    direction: str   # "n", "s", "e", "w"
    material: str


def recognize_wedge(solid) -> Optional[WedgeRec]:
    """Recognize a 6-sided wedge (ramp) — 5 axis-aligned sides + 1 diagonal slope.

    The MapDSL `wedge(min, max, dir)` helper produces 6 sides: 5 axis-aligned
    (bottom, back-tall-wall, front-short-wall, left, right) + 1 diagonal slope
    face. The slope rises from a low edge to a high edge; its outward normal
    has +Z component and a horizontal component indicating direction:
      +Y horizontal → direction "n"
      -Y horizontal → direction "s"
      +X horizontal → direction "e"
      -X horizontal → direction "w"

    Returns WedgeRec on success, None on miss.
    """
    if len(solid.sides) != 6:
        return None

    axis_sides = []
    diag_side = None
    diag_normal = None
    for side in solid.sides:
        n = _side_normal_robust(side)
        if n is None:
            return None
        ax = _axis_of_normal(n)
        if ax is not None:
            axis_sides.append((side, ax))
        else:
            if diag_side is not None:
                return None  # multiple diagonal sides — not a wedge
            diag_side = side
            diag_normal = n

    if len(axis_sides) != 5 or diag_side is None:
        return None

    # Diagonal normal must have +Z component (slope faces up).
    if diag_normal[2] < AXIS_EPSILON:
        return None
    # The slope normal must have a non-trivial Z component (so it's actually
    # a slope, not a vertical wall that happened to be slightly off-axis).
    if diag_normal[2] < 0.1:
        return None

    # Determine direction from the horizontal component of the diagonal normal.
    h_x = diag_normal[0]
    h_y = diag_normal[1]
    if abs(h_y) > abs(h_x):
        direction = "n" if h_y > 0 else "s"
    else:
        direction = "e" if h_x > 0 else "w"

    # Bounding box.
    bounds = _brush_bounds(solid)
    if bounds is None:
        return None
    mn, mx = bounds
    # Sanity: the bounding box must have a non-degenerate height (z span > 0).
    if mx[2] - mn[2] < 1.0:
        return None

    mat = _dominant_material(solid.sides)
    return WedgeRec(
        min=tuple(float(c) for c in mn),
        max=tuple(float(c) for c in mx),
        direction=direction,
        material=mat,
    )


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
    """
    # Compute brush centroid (mean of all plane points).
    all_pts = []
    for side in sides:
        all_pts.append(_np_pt(side.p1))
        all_pts.append(_np_pt(side.p2))
        all_pts.append(_np_pt(side.p3))
    if not all_pts:
        return []
    centroid = sum(all_pts) / len(all_pts)

    faces: list = []
    for side in sides:
        n = _outward_normal_wrt_centroid(side, centroid)
        if n is None:
            continue
        p1 = _np_pt(side.p1)
        d = float(np.dot(n, p1))
        matched = None
        for f in faces:
            if (abs(f.normal[0] - n[0]) < normal_tol and
                abs(f.normal[1] - n[1]) < normal_tol and
                abs(f.normal[2] - n[2]) < normal_tol and
                abs(f.plane_d - d) < plane_tol):
                matched = f
                break
        if matched is None:
            matched = LogicalFace(normal=tuple(float(c) for c in n),
                                  plane_d=d)
            faces.append(matched)
        matched.sides.append(side)
        matched.points.append(_np_pt(side.p1))
        matched.points.append(_np_pt(side.p2))
        matched.points.append(_np_pt(side.p3))
    return faces


def _outward_normal_wrt_centroid(side, centroid) -> Optional[tuple]:
    """Compute outward normal of a side, using the brush centroid to
    disambiguate winding direction.

    The cross product (p2-p1) × (p3-p1) gives a normal perpendicular to
    the face, but the SIGN depends on the winding order (CW vs CCW from
    outside). We pick the sign that points AWAY from the brush's centroid
    (which is interior to a convex brush).

    For axis-aligned faces, only one sign gives a positive dot product
    (centroid is directly "behind" the face). For diagonal faces at box
    corners (e.g., chamfer faces), BOTH signs can give positive dots —
    in that case, pick the larger one (the more outward direction).
    """
    p1 = _np_pt(side.p1)
    p2 = _np_pt(side.p2)
    p3 = _np_pt(side.p3)
    n = np.cross(p2 - p1, p3 - p1)
    nl = float(np.linalg.norm(n))
    if nl < 1e-9:
        return None
    n = n / nl
    # Pick the sign with the LARGER positive dot product (more outward).
    to_face = p1 - centroid
    dot_pos = float(np.dot(n, to_face))
    dot_neg = -dot_pos
    if dot_pos >= dot_neg:
        return tuple(float(c) for c in n)
    else:
        return tuple(float(c) for c in -n)


# ----------------------------------------------------------------------------
# Angled-wall recognizer
# ----------------------------------------------------------------------------

@dataclass
class AngledWallRec:
    """Result of successful angled_wall recognition."""
    center: tuple           # (cx, cy, cz)
    dimensions: tuple       # (w, d, h) full sizes (x, y, z) in local frame
    angle: float            # degrees, in (-90, 90]
    axis: str               # "x" | "y" | "z"
    material: str


def recognize_angled_wall(solid) -> Optional[AngledWallRec]:
    """Recognize a rotated box (angled_wall helper output).

    Forward helper: angled_wall(center, (w d h), angle, axis, mat) rotates
    a box of full dimensions (w, d, h) by `angle` degrees around `axis`.
    After rotation:
      - 2 cap faces stay perpendicular to `axis` (axis-aligned, opposite)
      - 4 wall faces rotate together (non-axis-aligned unless angle==0)
    The forward emitter triangulates all 6 faces → 12 sides. We merge
    them into 6 logical faces, then verify the angled-wall pattern.

    Returns AngledWallRec on success, None on miss.
    """
    faces = _group_sides_into_faces(solid.sides)
    if len(faces) != 6:
        return None

    # 6 faces must form 3 opposite pairs (n1 + n2 ≈ 0).
    pairs = _pair_opposite_faces(faces)
    if pairs is None or len(pairs) != 3:
        return None

    # Determine which pair (if any) is the axis-aligned cap pair.
    # For an angled_wall, exactly ONE pair is axis-aligned (the caps);
    # the other 2 pairs are rotated walls. A "cap pair" means both faces
    # are axis-aligned on the SAME axis (e.g., (0,0,+1) and (0,0,-1) —
    # opposite signs, same axis index).
    cap_pair = None
    wall_pairs = []
    for p in pairs:
        ax_a = _axis_of_normal(p[0].normal)
        ax_b = _axis_of_normal(p[1].normal)
        if (ax_a is not None and ax_b is not None and
                _axis_index_of(ax_a) == _axis_index_of(ax_b)):
            # cap candidate: both faces axis-aligned on the same axis
            if cap_pair is not None:
                return None  # two axis-aligned pairs → it's just a box
            cap_pair = p
        else:
            wall_pairs.append(p)
    if cap_pair is None:
        return None  # no axis-aligned cap pair → not an angled_wall
    if len(wall_pairs) != 2:
        return None

    # Cap axis = the axis index of the cap normal.
    cap_axis_idx = None
    for i in range(3):
        if abs(cap_pair[0].normal[i]) > 1 - AXIS_EPSILON:
            cap_axis_idx = i
            break
    if cap_axis_idx is None:
        return None
    cap_axis_name = "xyz"[cap_axis_idx]

    # Verify all 4 wall normals have ~0 component on the cap axis
    # (i.e., walls are perpendicular to the cap axis).
    for pair in wall_pairs:
        for f in pair:
            if abs(f.normal[cap_axis_idx]) > 0.05:
                return None

    # The 2 wall pairs must be perpendicular to each other (90° apart)
    # — a rotated box has orthogonal wall pairs.
    n_a = wall_pairs[0][0].normal
    n_b = wall_pairs[1][0].normal
    dot = sum(a * b for a, b in zip(n_a, n_b))
    if abs(abs(dot) - 0.0) > 0.15:  # |dot| should be ≈ 0 (perpendicular)
        return None

    # Pick the "reference wall" — the wall with the largest +X component
    # for axis z/y, or largest +Y for axis x. This convention recovers a
    # canonical angle in (-90, 90] regardless of which physical wall the
    # original angled_wall() applied the rotation to.
    if cap_axis_idx == 0:   # axis="x", walls in YZ plane
        ref_axis_idx = 1   # +Y
    else:                   # axis="z" or "y", walls include X
        ref_axis_idx = 0   # +X
    ref_wall = None
    best_dot = -2.0
    for pair in wall_pairs:
        # Pick the side of the pair with positive component along ref_axis_idx.
        for f in pair:
            d = f.normal[ref_axis_idx]
            if d > best_dot:
                best_dot = d
                ref_wall = f
    if ref_wall is None or best_dot < 0.0:
        return None  # no wall with positive +X/+Y component — degenerate

    # Compute the rotation angle from the reference wall normal.
    rn = ref_wall.normal
    if cap_axis_idx == 2:    # axis="z", walls in XY plane → angle = atan2(ny, nx)
        angle_rad = math.atan2(rn[1], rn[0])
    elif cap_axis_idx == 0:  # axis="x", walls in YZ plane → angle = atan2(nz, ny)
        angle_rad = math.atan2(rn[2], rn[1])
    else:                    # axis="y", walls in XZ plane → angle = -atan2(nz, nx)
        # +X face originally had normal (1,0,0); after rotation around Y by θ:
        # (cos θ, 0, -sin θ). So θ = atan2(-nz, nx).
        angle_rad = math.atan2(-rn[2], rn[0])
    angle_deg = math.degrees(angle_rad)
    # Snap to (-90, 90]
    while angle_deg <= -90.0:
        angle_deg += 180.0
    while angle_deg > 90.0:
        angle_deg -= 180.0

    # Reject angle ≈ 0 — that's just a regular box (recognize_box handles it).
    if abs(angle_deg) < 0.5:
        return None

    # Compute dimensions. The cap-axis dim = distance between cap planes.
    cap_distance = _opposite_pair_separation(cap_pair)

    # For wall pairs: separation = distance between the two opposite planes.
    wall_pair_seps = [_opposite_pair_separation(pair) for pair in wall_pairs]

    # Map wall pairs to dimensions based on the cap axis:
    #   axis="z": walls in XY plane. The wall whose normal is parallel to
    #     ref_wall's normal direction (within the pair) has separation = w
    #     (x-dim). The other pair has separation = d (y-dim). Cap = h.
    #   axis="x": walls in YZ plane. Wall parallel to +Y direction →
    #     separation = d (y-dim). Other pair → h (z-dim). Cap = w.
    #   axis="y": walls in XZ plane. Wall parallel to +X → separation = w.
    #     Other pair → h. Cap = d.
    # ref_wall is the wall with the largest +X (axis z/y) or +Y (axis x)
    # component, so its pair corresponds to:
    #   axis="z": w (x-dim)
    #   axis="x": d (y-dim)
    #   axis="y": w (x-dim)
    ref_pair_sep = None
    other_pair_sep = None
    for pair, sep in zip(wall_pairs, wall_pair_seps):
        if ref_wall in pair:
            ref_pair_sep = sep
        else:
            other_pair_sep = sep
    if ref_pair_sep is None or other_pair_sep is None:
        return None

    if cap_axis_idx == 2:   # axis="z": ref pair = w, other = d, cap = h
        w, d, h = ref_pair_sep, other_pair_sep, cap_distance
    elif cap_axis_idx == 0:  # axis="x": ref pair = d, other = h, cap = w
        w, d, h = cap_distance, ref_pair_sep, other_pair_sep
    else:                    # axis="y": ref pair = w, other = h, cap = d
        w, d, h = ref_pair_sep, cap_distance, other_pair_sep

    # Sanity: all dimensions must be positive.
    if min(w, d, h) < 1.0:
        return None

    # Center = midpoint of AABB (for a box rotated about its own center,
    # the AABB center = rotation center = original `center`).
    bounds = _brush_bounds(solid)
    if bounds is None:
        return None
    mn, mx = bounds
    center = ((mn[0] + mx[0]) / 2.0,
              (mn[1] + mx[1]) / 2.0,
              (mn[2] + mx[2]) / 2.0)

    mat = _dominant_material(solid.sides)
    return AngledWallRec(
        center=tuple(float(c) for c in center),
        dimensions=(float(w), float(d), float(h)),
        angle=float(angle_deg),
        axis=cap_axis_name,
        material=mat,
    )


def _pair_opposite_faces(faces: list) -> Optional[list]:
    """Group logical faces into opposite pairs (n1 ≈ -n2).

    Returns a list of (face_a, face_b) tuples, or None if the faces can't
    be paired up cleanly (e.g., a face has no opposite).
    """
    remaining = list(faces)
    pairs = []
    while remaining:
        f = remaining.pop(0)
        opp = None
        for j, g in enumerate(remaining):
            if (abs(f.normal[0] + g.normal[0]) < FACE_NORMAL_TOL and
                abs(f.normal[1] + g.normal[1]) < FACE_NORMAL_TOL and
                abs(f.normal[2] + g.normal[2]) < FACE_NORMAL_TOL):
                opp = j
                break
        if opp is None:
            return None
        pairs.append((f, remaining.pop(opp)))
    return pairs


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


# ----------------------------------------------------------------------------
# Prism recognizer (convex extruded polygon)
# ----------------------------------------------------------------------------

@dataclass
class PrismRec:
    """Result of successful prism recognition."""
    profile: list            # list of (x, y) tuples in 2D (perpendicular plane)
    height: float
    axis: str                # "x" | "y" | "z"
    material: str


def recognize_prism(solid) -> Optional[PrismRec]:
    """Recognize a convex prism (extruded polygon).

    Forward helper: prism([(x y), ...], height, axis, mat) extrudes a 2D
    polygon along `axis` by `height`. The brush has N+2 logical faces:
    2 caps (axis-aligned along `axis`) + N side walls (perpendicular to
    cap axis). Caps may be triangulated (multiple triangles per cap if
    N>3 — fan triangulation gives N-2 triangles per cap).

    This recognizer handles convex profiles only. Concave profiles are
    split into multiple sub-brushes by the forward helper, so they appear
    as separate solids in the VMF — each sub-brush is convex.

    Returns PrismRec on success, None on miss.
    """
    faces = _group_sides_into_faces(solid.sides)
    # Need at least 5 logical faces (triangular prism = 3 walls + 2 caps).
    # Reject >32 (avoid pathological inputs).
    if len(faces) < 5 or len(faces) > 32:
        return None

    # Find the cap axis by trying each candidate (x, y, z). For a prism,
    # exactly 2 faces have normals along ±cap_axis. Other faces are walls.
    cap_pair = None
    wall_faces = None
    cap_axis_idx = None
    for trial_axis in range(3):
        caps = []
        walls = []
        for f in faces:
            ax = _axis_of_normal(f.normal)
            if ax is not None and _axis_index_of(ax) == trial_axis:
                caps.append(f)
            else:
                walls.append(f)
        if len(caps) == 2:
            # Check they're opposite (one +axis, one -axis).
            ax_a = _axis_of_normal(caps[0].normal)
            ax_b = _axis_of_normal(caps[1].normal)
            if ax_a is None or ax_b is None:
                continue
            if ax_a == ax_b:
                continue  # both same sign — not opposite; not a prism
            # Verify walls are perpendicular to cap axis.
            ok = True
            for w in walls:
                if abs(w.normal[trial_axis]) > 0.05:
                    ok = False
                    break
            if not ok:
                continue
            if len(walls) < 3:
                continue
            cap_pair = caps
            wall_faces = walls
            cap_axis_idx = trial_axis
            break
    if cap_pair is None or cap_axis_idx is None:
        return None
    cap_axis_name = "xyz"[cap_axis_idx]

    # If the prism has exactly 4 walls (rectangular profile), it's a box —
    # skip (recognize_box should catch it).
    if len(wall_faces) == 4:
        return None

    # The 2 cap planes' separation = height (using opposite-pair formula
    # d1 + d2 to handle boxes offset from the origin correctly).
    height = _opposite_pair_separation(cap_pair)
    if height < 1.0:
        return None

    # Build the 2D profile. Each wall face has a plane that intersects the
    # cap plane in a line. The profile vertices are the intersections of
    # adjacent wall planes (with each other AND with the cap plane).
    #
    # Simpler approach: collect ALL plane points from the wall faces, drop
    # the cap-axis component (project onto the perpendicular plane), and
    # compute the convex hull of those 2D points. That hull = the profile.
    perp_axes = [i for i in range(3) if i != cap_axis_idx]
    pts_2d = []
    for w in wall_faces:
        for p in w.points:
            pts_2d.append((float(p[perp_axes[0]]), float(p[perp_axes[1]])))
    if len(pts_2d) < 3:
        return None
    # Round to avoid float noise creating duplicate "unique" points.
    pts_2d_unique = list({(round(x, 3), round(y, 3)) for x, y in pts_2d})
    if len(pts_2d_unique) < 3:
        return None

    # Compute convex hull of the 2D points. For a clean prism the points
    # all lie on the boundary, so the hull = the profile polygon.
    try:
        hull_pts = _convex_hull_2d(pts_2d_unique)
    except Exception:
        return None
    if hull_pts is None or len(hull_pts) < 3:
        return None
    # Convexity: _convex_hull_2d returns only the hull, so by construction
    # it's convex. But verify all original points are on/inside the hull
    # (a sanity check that this is actually a convex prism, not a
    # non-convex shape that happened to merge into too few faces).
    if len(hull_pts) != len(pts_2d_unique):
        # Some points are interior — the profile is non-convex or the
        # walls don't all live on the hull boundary. Skip.
        return None

    # Order the hull points CCW (for emitter to consume them consistently).
    profile = _order_polygon_ccw(hull_pts)

    mat = _dominant_material(solid.sides)
    return PrismRec(
        profile=[(float(x), float(y)) for x, y in profile],
        height=float(height),
        axis=cap_axis_name,
        material=mat,
    )


def _convex_hull_2d(points: list) -> Optional[list]:
    """Andrew's monotone-chain 2D convex hull. Returns hull vertices in
    CCW order, or None if degenerate."""
    pts = sorted(set((round(x, 6), round(y, 6)) for x, y in points))
    if len(pts) < 3:
        return None

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    # Concatenate, dropping the last point of each (it's the first of the other).
    hull = lower[:-1] + upper[:-1]
    if len(hull) < 3:
        return None
    return hull


def _order_polygon_ccw(points: list) -> list:
    """Order 2D polygon points CCW starting from the lowest-x point."""
    pts = list(points)
    cx = sum(p[0] for p in pts) / len(pts)
    cy = sum(p[1] for p in pts) / len(pts)
    return sorted(pts, key=lambda p: math.atan2(p[1] - cy, p[0] - cx))


# ----------------------------------------------------------------------------
# Bevel recognizer (45° chamfered box)
# ----------------------------------------------------------------------------

@dataclass
class BevelRec:
    """Result of successful bevel recognition."""
    min: tuple
    max: tuple
    edge: str          # e.g. "top+north"
    amount: float
    material: str


def recognize_bevel(solid) -> Optional[BevelRec]:
    """Recognize a chamfered box (bevel helper output).

    Forward helper: bevel((min) (max), "edge", amount, mat) produces 7
    logical faces: 6 box faces + 1 chamfer face at 45°. The chamfer face's
    normal has exactly 2 non-zero components, each ≈ ±0.7071.

    Returns BevelRec on success, None on miss.
    """
    faces = _group_sides_into_faces(solid.sides)
    if len(faces) != 7:
        return None

    # Find the chamfer face: normal with exactly 2 non-zero components
    # (each ≈ ±0.7071) and one zero component.
    chamfer = None
    box_faces = []
    for f in faces:
        n = f.normal
        zero_axes = [i for i in range(3) if abs(n[i]) < 0.05]
        nonzero_axes = [i for i in range(3) if abs(n[i]) > 0.95 - 0.05]
        # 45° face: exactly 1 zero axis, 2 nonzero axes (each ≈ ±0.707).
        if len(zero_axes) == 1 and len(nonzero_axes) == 0:
            # Check the 2 nonzero components are ≈ ±1/√2
            nz = [n[i] for i in range(3) if abs(n[i]) >= 0.05]
            if len(nz) == 2 and all(abs(abs(v) - 0.70710678) < 0.02 for v in nz):
                if chamfer is None:
                    chamfer = f
                    continue
                else:
                    return None  # multiple 45° faces — not a single-bevel
        box_faces.append(f)

    if chamfer is None:
        return None
    if len(box_faces) != 6:
        return None

    # All 6 box_faces must be axis-aligned.
    for f in box_faces:
        if _axis_of_normal(f.normal) is None:
            return None

    # The 6 box faces' plane_d values define the AABB.
    # For each axis, find min and max plane_d among the axis-aligned faces
    # along that axis.
    axis_face_d = {0: [], 1: [], 2: []}  # axis_idx → list of (sign, d)
    for f in box_faces:
        for i in range(3):
            if abs(f.normal[i]) > 1 - AXIS_EPSILON:
                sign = 1 if f.normal[i] > 0 else -1
                axis_face_d[i].append((sign, f.plane_d, f))
                break

    mn = [0.0, 0.0, 0.0]
    mx = [0.0, 0.0, 0.0]
    for i in range(3):
        if len(axis_face_d[i]) != 2:
            return None  # both ±axis faces must be present
        ds = sorted(axis_face_d[i], key=lambda t: t[1])
        # min face has normal -1 (plane_d = -min_coord), max face has +1 (plane_d = +max_coord)
        # Actually: for face at x=x1 with outward normal (-1,0,0): n·p = -x1, so plane_d = -x1.
        # For face at x=x2 with outward normal (+1,0,0): plane_d = x2.
        # So sorted by plane_d: lower = -x1, upper = x2.
        lower_sign, lower_d, _ = ds[0]
        upper_sign, upper_d, _ = ds[1]
        if lower_sign != -1 or upper_sign != +1:
            return None
        mn[i] = -lower_d
        mx[i] = upper_d

    # Determine the edge spec from the chamfer normal. The chamfer normal
    # has 2 nonzero components on axes (i, j); the edge_axis is the third.
    # The chamfer normal direction follows a specific sign convention
    # based on which axis is the edge_axis (right-hand rule of the cross
    # product of edge_axis_dir × diagonal_dir):
    #   - One trimmed axis ("matching" axis) has its outward sign MATCHED
    #     in the chamfer normal.
    #   - The other trimmed axis has its outward sign OPPOSITE in the chamfer
    #     normal.
    # The "matching" axis depends on edge_axis (cyclic order x→y→z→x):
    #   edge_axis = x → matching axis is y, opposite is z
    #   edge_axis = y → matching axis is z, opposite is x
    #   edge_axis = z → matching axis is x, opposite is y
    n = chamfer.normal
    edge_axis_idx = None
    face_axes = []   # list of (axis_idx, normal_sign)
    for i in range(3):
        if abs(n[i]) < 0.05:
            edge_axis_idx = i
        elif abs(n[i]) > 0.05:
            face_axes.append((i, n[i]))
    if edge_axis_idx is None or len(face_axes) != 2:
        return None

    # Determine matching/opposite axes per the cyclic-order rule.
    CYCLIC_NEXT = {0: 1, 1: 2, 2: 0}  # x→y, y→z, z→x
    matching_axis = CYCLIC_NEXT[edge_axis_idx]
    # face_axes[0] and [1] are the two nonzero axes; figure out which is matching.
    matching_face = None
    opposite_face = None
    for axis_i, sign in face_axes:
        if axis_i == matching_axis:
            matching_face = (axis_i, sign)
        else:
            opposite_face = (axis_i, sign)
    if matching_face is None or opposite_face is None:
        return None

    # For the matching face: chamfer normal sign = trimmed face's outward sign.
    # For the opposite face: chamfer normal sign = OPPOSITE of trimmed face's outward sign.
    # Face names per the bevel() FACE_MAP:
    FACE_NAMES = {(0, 1): "east", (0, -1): "west",
                  (1, 1): "north", (1, -1): "south",
                  (2, 1): "top", (2, -1): "bottom"}
    # Matching face: outward sign = chamfer normal sign.
    m_axis, m_sign = matching_face
    m_face_sign = 1 if m_sign > 0 else -1
    m_name = FACE_NAMES.get((m_axis, m_face_sign))
    # Opposite face: outward sign = -(chamfer normal sign).
    o_axis, o_sign = opposite_face
    o_face_sign = -1 if o_sign > 0 else 1
    o_name = FACE_NAMES.get((o_axis, o_face_sign))
    if m_name is None or o_name is None:
        return None
    # Canonical order: matching face first, opposite face second.
    edge = f"{m_name}+{o_name}"

    # Compute the chamfer amount. The chamfer face passes through the
    # point where face_axes[0] is at (mx_or_mn - sign*amount) and face_axes[1]
    # is at (mx_or_mn - sign*amount). The original box face at axis i with
    # sign s has plane at coord = mx[i] if s=+1 else mn[i]. The shifted
    # coord = that - s*amount. So the chamfer plane_d should equal:
    #   n[0]*shifted_x + n[1]*shifted_y + n[2]*shifted_z
    # Solve for `amount` from the chamfer's plane_d:
    # For face_axes = [(i, s_i), (j, s_j)], with chamfer normal n:
    #   n[i] = s_i * 0.707, n[j] = s_j * 0.707, n[k] = 0 (k=edge_axis)
    #   plane_d = n[i]*(coord_i - s_i*amount) + n[j]*(coord_j - s_j*amount)
    #          = n[i]*coord_i + n[j]*coord_j - (n[i]*s_i + n[j]*s_j)*amount
    #          = n[i]*coord_i + n[j]*coord_j - (0.707 + 0.707)*amount
    #          = n[i]*coord_i + n[j]*coord_j - 1.41421*amount
    # So: amount = (n[i]*coord_i + n[j]*coord_j - plane_d) / 1.41421
    # where coord_i = mx[i] if s_i=+1 else mn[i].
    n0_axis, n0_sign = face_axes[0]
    n1_axis, n1_sign = face_axes[1]
    coord_0 = mx[n0_axis] if n0_sign > 0 else mn[n0_axis]
    coord_1 = mx[n1_axis] if n1_sign > 0 else mn[n1_axis]
    expected_d_no_chamfer = (n[n0_axis] * coord_0 + n[n1_axis] * coord_1)
    chamfer_d = chamfer.plane_d
    amount = (expected_d_no_chamfer - chamfer_d) / math.sqrt(2.0)
    if amount < 0.5:
        return None
    # Cap amount to half the smallest box dim (sanity: can't chamfer more
    # than half the box without inverting the geometry).
    min_dim = min(mx[i] - mn[i] for i in range(3))
    if amount > min_dim / 2 + 1.0:
        return None

    mat = _dominant_material(solid.sides)
    return BevelRec(
        min=tuple(float(c) for c in mn),
        max=tuple(float(c) for c in mx),
        edge=edge,
        amount=float(amount),
        material=mat,
    )


# ----------------------------------------------------------------------------
# Clip recognizer (sliced box, best-effort)
# ----------------------------------------------------------------------------

@dataclass
class ClipRec:
    """Result of successful clip recognition."""
    min: tuple
    max: tuple
    point: tuple        # point on the clip plane
    normal: tuple       # clip plane outward normal
    keep: str           # "negative" or "positive"
    material: str


def recognize_clip(solid) -> Optional[ClipRec]:
    """Recognize a clipped box (clip_brush helper output).

    Forward helper: clip_brush(brush, point, normal, keep, mat) slices a
    box along an arbitrary plane, keeping one side. The result has 7+
    logical faces: 5-6 original box faces + 1 new clip-plane face. Unlike
    a bevel, the clip plane can be at any angle (NOT necessarily 45°).

    To avoid colliding with bevel, we require the clip face to NOT be at
    45° (within tolerance). To avoid colliding with wedge, we require
    more than 1 non-axis-aligned face OR exactly 1 non-axis-aligned face
    that isn't a 45° chamfer.

    Returns ClipRec on success, None on miss.
    """
    faces = _group_sides_into_faces(solid.sides)
    if len(faces) < 7:
        return None

    # Split faces into axis-aligned vs non-axis-aligned.
    axis_faces = []
    non_axis_faces = []
    for f in faces:
        if _axis_of_normal(f.normal) is not None:
            axis_faces.append(f)
        else:
            non_axis_faces.append(f)

    # We need at least 5 axis-aligned faces (a box has 6; one might be
    # entirely removed by the clip plane).
    if len(axis_faces) < 5:
        return None
    # Exactly 1 non-axis-aligned face (the clip plane).
    if len(non_axis_faces) != 1:
        return None

    clip_face = non_axis_faces[0]
    cn = clip_face.normal

    # Reject 45° chamfer faces (those are bevels, not clips).
    nonzero = [abs(cn[i]) for i in range(3) if abs(cn[i]) > 0.05]
    if len(nonzero) == 2 and all(abs(abs(v) - 0.70710678) < 0.02 for v in nonzero):
        return None  # it's a bevel, not a clip

    # Reject wedge diagonals: a wedge's diagonal face has +Z component
    # > 0.1 AND a horizontal component. We require either the clip face
    # to be near-vertical (|nz| < 0.1) OR near-horizontal (|nz| > 0.9).
    # Actually that's too restrictive. Let's just check that this isn't
    # a wedge by ensuring we have 6+ axis-aligned faces (a wedge has only 5).
    # Already enforced (>= 5 axis faces), so if it's exactly 5, it could
    # be a wedge. Disambiguate by checking the clip normal isn't a "ramp"
    # (rising in Z with a horizontal component — that's a wedge diagonal).
    if len(axis_faces) == 5:
        # Check for wedge-like diagonal: nz > 0.1 AND a horizontal component.
        if 0.1 < abs(cn[2]) < 0.95:
            horiz = math.sqrt(cn[0]**2 + cn[1]**2)
            if horiz > 0.1:
                return None  # looks like a wedge diagonal

    # Extract the box AABB from the axis-aligned faces.
    # Group axis faces by axis index, find min/max plane_d per axis.
    axis_face_d = {0: [], 1: [], 2: []}
    for f in axis_faces:
        for i in range(3):
            if abs(f.normal[i]) > 1 - AXIS_EPSILON:
                sign = 1 if f.normal[i] > 0 else -1
                axis_face_d[i].append((sign, f.plane_d))
                break

    mn = [None, None, None]
    mx = [None, None, None]
    for i in range(3):
        # We need at least one face on each side of each axis (or a face
        # parallel to the clip plane). If both ±axis faces are present,
        # use them. If only one is present, the clip plane must be parallel
        # to the missing axis face — recover from the clip face points.
        pos = [d for (s, d) in axis_face_d[i] if s > 0]
        neg = [d for (s, d) in axis_face_d[i] if s < 0]
        if pos and neg:
            mx[i] = max(pos)
            mn[i] = -min(neg)  # negative face has plane_d = -coord
        elif pos:  # only +axis face present; clip cut off the -axis face
            mx[i] = max(pos)
            # Recover mn[i] from the clip face's points along axis i.
            coords_i = [float(p[i]) for p in clip_face.points]
            if not coords_i:
                return None
            mn[i] = min(coords_i)
        elif neg:  # only -axis face present
            mn[i] = -max(neg)  # max plane_d corresponds to most-positive coord
            coords_i = [float(p[i]) for p in clip_face.points]
            if not coords_i:
                return None
            mx[i] = max(coords_i)
        else:
            return None

    # Sanity check.
    for i in range(3):
        if mn[i] is None or mx[i] is None or mx[i] - mn[i] < 1.0:
            return None

    # Compute clip point: any point on the clip plane. Use the centroid
    # of the clip face's plane points (these are on the clip plane).
    clip_pts = [np.array([float(p[0]), float(p[1]), float(p[2])])
                for p in clip_face.points]
    if len(clip_pts) < 3:
        return None
    centroid = sum(clip_pts) / len(clip_pts)
    clip_point = tuple(float(c) for c in centroid)

    # The clip normal: clip_brush's `normal` arg points "away from kept
    # side when keep='negative'". The VMF stores the outward normal of
    # the new face — which points AWAY from the brush interior (toward
    # the discarded side). So VMF outward normal == clip_brush `normal`.
    # keep="negative" is the default.
    clip_normal = tuple(float(c) for c in cn)

    # Determine keep side: if the original box center (before clip) was
    # on the negative side of the clip plane (n·p - d < 0), the kept
    # portion is the "negative" side. The clip_face's plane_d = n·p for
    # any p on the plane. Box center = midpoint of (mn, mx). If
    # n·center < plane_d, the center is on the negative side, kept.
    box_center = np.array([(mn[i] + mx[i]) / 2.0 for i in range(3)])
    n_dot_center = float(np.array(clip_normal).dot(box_center))
    keep = "negative" if n_dot_center < clip_face.plane_d else "positive"

    mat = _dominant_material(solid.sides)
    return ClipRec(
        min=tuple(float(c) for c in mn),
        max=tuple(float(c) for c in mx),
        point=clip_point,
        normal=clip_normal,
        keep=keep,
        material=mat,
    )


# ============================================================================
# Multi-brush recognizers (Phase 5) — stairs, hollow
# ============================================================================

@dataclass
class StairsRec:
    """Result of successful stairs recognition."""
    width: float
    height: float
    count: int
    direction: str   # "n", "s", "e", "w"
    material: str


@dataclass
class HollowRec:
    """Result of successful hollow recognition."""
    min: tuple
    max: tuple
    thickness: float
    material: str


# Tolerance for "are these two boxes touching / part of the same group?"
GROUP_TOUCH_TOL = 1.0   # HU


def _box_dim(box, axis_idx: int) -> float:
    """Return the size of a box along the given axis index (0,1,2)."""
    return float(box.max[axis_idx] - box.min[axis_idx])


def recognize_stairs(solids: list) -> Optional[StairsRec]:
    """Recognize a staircase — a group of N boxes ascending in one direction.

    The MapDSL `stairs(width, height, count, dir, mat)` helper produces `count`
    boxes, each rising by `height/count`. For direction "n" (slopes up toward
    +Y), each step has:
      - x ∈ [-width/2, width/2]   (width axis, constant)
      - y ∈ [i*step_depth, (i+1)*step_depth]   (step axis, advances)
      - z ∈ [i*step_height, (i+1)*step_height]   (rise axis, ascends)
    where step_depth = width/count and step_height = height/count.

    Strict matching: each step's step-axis dimension MUST equal step_depth
    (i.e., steps are end-to-end, not overlapping). This guarantees the
    round-trip reproduces the original geometry exactly.

    Returns StairsRec on success, None on miss.
    """
    n = len(solids)
    if n < 3 or n > 64:
        return None

    # All solids must be boxes.
    boxes = []
    for s in solids:
        b = recognize_box(s)
        if b is None:
            return None
        boxes.append(b)

    # Try step axes: 1 (Y) for n/s, 0 (X) for e/w. Rise axis is always 2 (Z).
    for step_axis_idx, width_axis_idx in [(1, 0), (0, 1)]:
        rise_axis_idx = 2

        # Sort by Z (rise axis) ascending so step 0 (lowest Z) is first.
        # For "n"/"e" direction, the step axis also increases monotonically;
        # for "s"/"w", the step axis DEcreases monotonically — both are valid
        # (a staircase ascends in +Z while moving in either + or -horizontal).
        sorted_boxes = sorted(boxes, key=lambda b: b.min[rise_axis_idx])

        # Check Z rises by a constant amount (step_height) — must be POSITIVE
        # since we sorted ascending.
        step_heights = []
        for i in range(1, n):
            d = sorted_boxes[i].min[rise_axis_idx] - sorted_boxes[i - 1].min[rise_axis_idx]
            step_heights.append(d)
        if not step_heights:
            continue
        avg_step_height = sum(step_heights) / len(step_heights)
        if avg_step_height < 0.5:
            continue  # not ascending
        if any(abs(d - avg_step_height) > max(0.5, 0.01 * avg_step_height)
               for d in step_heights):
            continue

        # Strict check: each box's Z dimension == step_height.
        box_heights = [_box_dim(b, rise_axis_idx) for b in sorted_boxes]
        if any(abs(h - avg_step_height) > max(0.5, 0.01 * avg_step_height)
               for h in box_heights):
            continue

        # Check that step positions advance by a constant amount on the
        # step axis. The advance can be positive ("n"/"e") or negative
        # ("s"/"w") — the sign tells us the direction.
        step_depths = []
        for i in range(1, n):
            d = sorted_boxes[i].min[step_axis_idx] - sorted_boxes[i - 1].min[step_axis_idx]
            step_depths.append(d)
        if not step_depths:
            continue
        avg_step_depth = sum(step_depths) / len(step_depths)
        if abs(avg_step_depth) < 0.5:
            continue  # no real advance on this axis
        direction_sign = 1 if avg_step_depth > 0 else -1
        abs_avg_depth = abs(avg_step_depth)
        if any(abs(abs(d) - abs_avg_depth) > max(0.5, 0.01 * abs_avg_depth)
               for d in step_depths):
            continue

        # Strict check: each box's step-axis dimension == step_depth (no overlap).
        box_depths = [_box_dim(b, step_axis_idx) for b in sorted_boxes]
        if any(abs(d - abs_avg_depth) > max(0.5, 0.01 * abs_avg_depth)
               for d in box_depths):
            continue   # not a clean helper-generated staircase

        # All boxes must have the same width (perpendicular dim).
        widths = [_box_dim(b, width_axis_idx) for b in sorted_boxes]
        avg_width = sum(widths) / len(widths)
        if avg_width < 0.5:
            continue
        if any(abs(w - avg_width) > max(0.5, 0.01 * avg_width) for w in widths):
            continue

        # Strict round-trip fidelity: width must equal (step_depth * count).
        # This is how the helper generates the geometry: x spans ±width/2,
        # y advances by step_depth = width/count over `count` steps, so
        # total Y span = width.
        if abs(avg_width - abs_avg_depth * n) > max(1.0, 0.01 * avg_width):
            continue

        # Determine direction string.
        if step_axis_idx == 1:   # Y axis
            direction = "n" if direction_sign > 0 else "s"
        else:                    # X axis
            direction = "e" if direction_sign > 0 else "w"

        # Total height = step_height * count.
        total_height = avg_step_height * n

        # Material: dominant across all sides of all solids.
        all_sides = []
        for s in solids:
            all_sides.extend(s.sides)
        mat = _dominant_material(all_sides)

        return StairsRec(
            width=avg_width,
            height=total_height,
            count=n,
            direction=direction,
            material=mat,
        )

    return None


def recognize_hollow(solids: list) -> Optional[HollowRec]:
    """Recognize a hollow shell — 6 boxes (floor, ceiling, 4 walls) forming a room.

    The MapDSL `hollow(min, max, thickness, mat)` helper produces 6 boxes:
      - floor: (x1,y1,z1)-(x2,y2,z1+t)         thickness on +Z
      - ceiling: (x1,y1,z2-t)-(x2,y2,z2)       thickness on -Z
      - wall_n (+Y): (x1,y2-t,z1)-(x2,y2,z2)
      - wall_s (-Y): (x1,y1,z1)-(x2,y1+t,z2)
      - wall_e (+X): (x2-t,y1,z1)-(x2,y2,z2)
      - wall_w (-X): (x1,y1,z1)-(x1+t,y2,z2)

    The outer AABB of all 6 boxes = hollow's (min, max). Each box's "thickness"
    is the dimension perpendicular to its outer face — all should equal `t`.

    Returns HollowRec on success, None on miss.
    """
    n = len(solids)
    # Strict: hollow() produces exactly 6 boxes. Allow 5 (no floor case).
    if n != 6 and n != 5:
        return None

    # All solids must be boxes.
    boxes = []
    for s in solids:
        b = recognize_box(s)
        if b is None:
            return None
        boxes.append(b)

    # Compute the outer AABB (union of all boxes).
    all_mins_x = [b.min[0] for b in boxes]
    all_mins_y = [b.min[1] for b in boxes]
    all_mins_z = [b.min[2] for b in boxes]
    all_maxs_x = [b.max[0] for b in boxes]
    all_maxs_y = [b.max[1] for b in boxes]
    all_maxs_z = [b.max[2] for b in boxes]
    outer_min = (min(all_mins_x), min(all_mins_y), min(all_mins_z))
    outer_max = (max(all_maxs_x), max(all_maxs_y), max(all_maxs_z))

    # Total span on each axis (must be > 0 — non-degenerate).
    span_x = outer_max[0] - outer_min[0]
    span_y = outer_max[1] - outer_min[1]
    span_z = outer_max[2] - outer_min[2]
    if min(span_x, span_y, span_z) < 1.0:
        return None

    # For each box, determine which outer face it touches (the face where
    # the box's min or max == the outer min/max on that axis). The box's
    # thickness is its dimension on THAT axis.
    # We expect: each box touches exactly one outer face (the floor touches
    # outer_min_z, ceiling touches outer_max_z, wall_n touches outer_max_y, etc.).
    # Each box should span the FULL outer range on the other two axes.
    thicknesses = []
    faces_present = set()   # set of (axis_idx, sign) tuples: (0,-1) = -X face, etc.
    for b in boxes:
        # Find which axes the box touches the outer AABB.
        touches = []
        for axis_idx in range(3):
            tol = max(0.5, 0.001 * (outer_max[axis_idx] - outer_min[axis_idx]))
            if abs(b.min[axis_idx] - outer_min[axis_idx]) < tol:
                touches.append((axis_idx, -1))
            if abs(b.max[axis_idx] - outer_max[axis_idx]) < tol:
                touches.append((axis_idx, +1))

        # The box should be "thin" on exactly one axis (the thickness axis).
        # Determine which axis is the thin one.
        dims = [_box_dim(b, i) for i in range(3)]
        # Sort axes by dimension; the thinnest is the thickness axis.
        sorted_axes = sorted(range(3), key=lambda i: dims[i])
        thin_axis = sorted_axes[0]
        thickness = dims[thin_axis]

        # Verify the box spans the FULL outer range on the other 2 axes.
        for other_axis in [sorted_axes[1], sorted_axes[2]]:
            if abs(dims[other_axis] - (outer_max[other_axis] - outer_min[other_axis])) > \
                    max(1.0, 0.01 * dims[other_axis]):
                return None   # doesn't span full outer range — not a hollow wall

        # The thin axis tells us which face this is.
        tol = max(0.5, 0.001 * (outer_max[thin_axis] - outer_min[thin_axis]))
        if abs(b.min[thin_axis] - outer_min[thin_axis]) < tol:
            face = (thin_axis, -1)
        elif abs(b.max[thin_axis] - outer_max[thin_axis]) < tol:
            face = (thin_axis, +1)
        else:
            return None   # box doesn't touch either outer face on its thin axis

        thicknesses.append(thickness)
        faces_present.add(face)

    # All thicknesses must be equal (constant thickness).
    avg_thickness = sum(thicknesses) / len(thicknesses)
    if avg_thickness < 0.5:
        return None
    if any(abs(t - avg_thickness) > max(0.5, 0.01 * avg_thickness) for t in thicknesses):
        return None

    # Thickness must be less than half of every axis span (otherwise the
    # walls overlap and it's not really a hollow shell).
    if avg_thickness > span_x / 2 or avg_thickness > span_y / 2 or avg_thickness > span_z / 2:
        return None

    # For a complete shell, all 6 faces should be present. We allow 5 (missing
    # floor case) for the "no floor" pattern.
    if len(faces_present) < 5:
        return None
    # The 5-or-6 faces must include both ±X, both ±Y, and at least one of ±Z
    # (so we have a recognizable shell, not a random collection of boxes).
    x_faces = {f for f in faces_present if f[0] == 0}
    y_faces = {f for f in faces_present if f[0] == 1}
    z_faces = {f for f in faces_present if f[0] == 2}
    if len(x_faces) < 2 or len(y_faces) < 2 or len(z_faces) < 1:
        return None

    # Material: dominant across all sides of all solids.
    all_sides = []
    for s in solids:
        all_sides.extend(s.sides)
    mat = _dominant_material(all_sides)

    return HollowRec(
        min=tuple(float(c) for c in outer_min),
        max=tuple(float(c) for c in outer_max),
        thickness=avg_thickness,
        material=mat,
    )


def recognize_multi_brush_groups(solids: list) -> list:
    """Scan a list of solids for stairs/hollow groups.

    Returns a list of (sorted_indices_tuple, rec_kind, rec_object) where:
      - sorted_indices_tuple: the indices (into the input list) of the solids
        in this group, in ascending order.
      - rec_kind: 'stairs' or 'hollow'
      - rec_object: StairsRec or HollowRec

    Each solid appears in at most one group. Groups are detected greedily —
    we try stairs first (look for adjacent boxes ascending in Z), then hollow
    (look for shells of 5-6 adjacent boxes with the same material).
    """
    n = len(solids)
    consumed = [False] * n
    groups = []   # list of (indices_tuple, kind, rec)

    # Pre-compute recognize_box results for all solids (used by both passes).
    boxes_cache = [recognize_box(s) for s in solids]

    # First pass: stairs detection. We scan for runs of adjacent boxes that
    # share the same material and ascend in Z while advancing in X or Y.
    #
    # Strategy: for each unconsumed solid that's a box, BFS to find all
    # connected same-material boxes that touch on either +face or -face of
    # a candidate step axis (X or Y), with Z always rising/falling by
    # one step_height between adjacent boxes.
    for i in range(n):
        if consumed[i]:
            continue
        # Material of seed box.
        seed_box = boxes_cache[i]
        if seed_box is None:
            continue
        seed_mat = _dominant_material(solids[i].sides)

        # For each candidate step axis (X=0, Y=1), BFS to collect the run.
        best_group = None   # (indices, rec)
        for step_axis_idx in (0, 1):
            run = [i]
            queue = [i]
            while queue:
                cur_idx = queue.pop(0)
                cur_box = boxes_cache[cur_idx]
                for j in range(n):
                    if j in run or consumed[j]:
                        continue
                    b = boxes_cache[j]
                    if b is None:
                        continue
                    if _dominant_material(solids[j].sides) != seed_mat:
                        continue
                    # Check if b touches cur on the step-axis face (+ or -).
                    tol = GROUP_TOUCH_TOL
                    touches_plus = abs(cur_box.max[step_axis_idx] - b.min[step_axis_idx]) < tol
                    touches_minus = abs(cur_box.min[step_axis_idx] - b.max[step_axis_idx]) < tol
                    if not (touches_plus or touches_minus):
                        continue
                    # Z must differ by approximately one step_height (the box's Z dim).
                    # Each step is a single box, so |b.z_min - cur.z_min| should be ≈ cur's z_dim.
                    cur_z_dim = cur_box.max[2] - cur_box.min[2]
                    z_diff = b.min[2] - cur_box.min[2]
                    if abs(abs(z_diff) - cur_z_dim) > tol:
                        continue
                    # Width axis (perpendicular to step and rise) must match.
                    width_axis_idx = 1 - step_axis_idx
                    if abs((cur_box.max[width_axis_idx] - cur_box.min[width_axis_idx]) -
                           (b.max[width_axis_idx] - b.min[width_axis_idx])) > tol:
                        continue
                    # Looks like an adjacent step — add to the run.
                    run.append(j)
                    queue.append(j)

            if len(run) < 3:
                continue
            # Try to recognize the run as a staircase. The recognizer will
            # sort the boxes by their step-axis position to determine direction.
            run_solids = [solids[k] for k in run]
            rec = recognize_stairs(run_solids)
            if rec is not None:
                # Prefer the largest group.
                if best_group is None or len(run) > len(best_group[0]):
                    best_group = (run, rec)

        if best_group is not None:
            for k in best_group[0]:
                consumed[k] = True
            groups.append((tuple(sorted(best_group[0])), 'stairs', best_group[1]))

    # Second pass: hollow detection. For each unconsumed box, find its
    # connected component (transitive closure of "adjacent or overlapping")
    # of same-material boxes, then try recognize_hollow() on 5- and 6-element
    # subsets of that component.
    from itertools import combinations
    for i in range(n):
        if consumed[i]:
            continue
        if boxes_cache[i] is None:
            continue
        seed_mat = _dominant_material(solids[i].sides)

        # BFS to find the connected component of unconsumed same-material
        # boxes that includes i. Hollow walls overlap (walls span the full
        # Z range, intersecting the floor), so we use transitive closure
        # to include e.g. ceiling via wall_n.
        component = _connected_component(i, solids, boxes_cache, consumed, seed_mat)
        if len(component) < 5:
            continue

        # Try the full component first if it's exactly 5 or 6.
        if 5 <= len(component) <= 6:
            comp_solids = [solids[k] for k in component]
            rec = recognize_hollow(comp_solids)
            if rec is not None:
                for k in component:
                    consumed[k] = True
                groups.append((tuple(sorted(component)), 'hollow', rec))
                continue

        # Otherwise, try all 6-subsets and 5-subsets of the component.
        # Cap at 8 to avoid combinatorial explosion on large maps
        # (C(8,5)=56, C(8,6)=28 — manageable. C(10,5)=252 — too slow.)
        if len(component) > 8:
            continue
        found = False
        for size in (6, 5):
            if found:
                break
            for combo in combinations(component, size):
                combo_solids = [solids[k] for k in combo]
                rec = recognize_hollow(combo_solids)
                if rec is not None:
                    for k in combo:
                        consumed[k] = True
                    groups.append((tuple(sorted(combo)), 'hollow', rec))
                    found = True
                    break

    return groups


def _boxes_are_adjacent(b1, b2, tol: float = 1.0) -> bool:
    """True if two AABBs touch OR overlap (intersect).

    For hollow detection we need a generous notion of "in the same group":
    hollow wall+floor pairs OVERLAP (the walls span the full Z range which
    includes the floor's Z range), so we accept both intersection and
    face-touching.
    """
    # AABB overlap test (with tolerance): they must overlap (or touch within
    # `tol`) on ALL 3 axes for them to be in the same connected component.
    ox = min(b1.max[0], b2.max[0]) - max(b1.min[0], b2.min[0])
    oy = min(b1.max[1], b2.max[1]) - max(b1.min[1], b2.min[1])
    oz = min(b1.max[2], b2.max[2]) - max(b1.min[2], b2.min[2])
    return ox >= -tol and oy >= -tol and oz >= -tol


def _connected_component(start_idx: int, solids: list, boxes: list,
                          consumed: list, material: str) -> list:
    """BFS to find the connected component of `start_idx` among unconsumed
    same-material boxes.

    Adjacency = `_boxes_are_adjacent` (touch OR overlap).
    """
    n = len(solids)
    visited = [False] * n
    queue = [start_idx]
    visited[start_idx] = True
    component = [start_idx]
    while queue:
        i = queue.pop(0)
        for j in range(n):
            if visited[j] or consumed[j]:
                continue
            if _dominant_material(solids[j].sides) != material:
                continue
            if boxes[j] is None:
                continue
            if _boxes_are_adjacent(boxes[i], boxes[j]):
                visited[j] = True
                component.append(j)
                queue.append(j)
    return component


# ============================================================================
# MapDSL emitter
# ============================================================================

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

    def __init__(self, phase: int = 5, no_shortcuts: bool = False,
                 no_box: bool = False, no_multi: bool = False):
        self.phase = phase
        self.use_shortcuts = phase >= 3 and not no_shortcuts
        self.use_box = phase >= 2 and not no_box
        self.use_disp = phase >= 4
        self.use_multi = phase >= 5 and not no_multi   # stairs, hollow (multi-brush)
        self.use_phase5 = phase >= 5                    # cylinder, wedge (single-brush)
        self.use_phase6 = phase >= 6                    # angled_wall, prism, bevel, clip
        # Brush name counter (for solids without a targetname).
        self._world_brush_counter = 0
        self._entity_brush_counter = {}
        # Recognition stats — populated as emit_solid/emit_solids run.
        self.stats = {
            'box': 0, 'displacement': 0, 'cylinder': 0, 'wedge': 0,
            'stairs': 0, 'hollow': 0, 'raw': 0,
            # Phase 6 new helper stats:
            'angled_wall': 0, 'prism': 0, 'bevel': 0, 'clip': 0,
        }

    # ---- Brush emission ---------------------------------------------------

    def emit_solid(self, solid, name: Optional[str] = None,
                   indent: str = "", is_entity_brush: bool = False) -> tuple:
        """Emit one solid as MapDSL.

        Returns (text, was_recognized: bool, kind: str).

        Tries (in order):
          1. displacement recognizer (Phase 4)
          2. cylinder recognizer (Phase 5)
          3. wedge recognizer (Phase 5)
          4. angled_wall recognizer (Phase 6 — rotated box, 6 faces)
          5. bevel recognizer (Phase 6 — 7-face chamfered box)
          6. clip recognizer (Phase 6 — best-effort sliced box)
          7. prism recognizer (Phase 6 — extruded convex polygon)
          8. box recognizer (Phase 2)
          9. raw `side { ... }` fallback
        """
        # Detect func_detail attribute (per design doc §4.7 — func_detail
        # entities unwrap to top-level world brushes with `func = detail`).
        is_detail = bool(getattr(solid, 'func_detail', False))

        # Phase 4: try displacement first
        if self.use_disp:
            disp = recognize_displacement(solid)
            if disp is not None:
                self.stats['displacement'] += 1
                return (self._emit_displacement(solid, disp, name, indent,
                                                is_detail=is_detail),
                        True, 'displacement')

        # Phase 5: try cylinder (before box — cylinders have axis-aligned caps
        # but their curved sides are non-axis-aligned, so they'd fail the box
        # recognizer's axis-aligned-normal check anyway. But we try cylinder
        # first to be safe.)
        if self.use_phase5:
            cyl = recognize_cylinder(solid)
            if cyl is not None:
                self.stats['cylinder'] += 1
                return (self._emit_cylinder(solid, cyl, name, indent,
                                            is_detail=is_detail),
                        True, 'cylinder')
            # Phase 5: try wedge (a wedge has 6 sides, 5 of which look
            # axis-aligned — the box recognizer would fail because one of the
            # 6 normals isn't axis-aligned, so this is safe to try after
            # the cylinder and before the box).
            wg = recognize_wedge(solid)
            if wg is not None:
                self.stats['wedge'] += 1
                return (self._emit_wedge(solid, wg, name, indent,
                                         is_detail=is_detail),
                        True, 'wedge')

        # Phase 6: angled_wall (rotated box). Must come BEFORE box —
        # angled_wall has 6 logical faces like a box, but the wall normals
        # are non-axis-aligned, so recognize_box would reject it anyway.
        # Putting it here also keeps the dispatch cheap (a quick 6-face
        # check) before falling through to prism/bevel/clip.
        if self.use_phase6:
            aw = recognize_angled_wall(solid)
            if aw is not None:
                self.stats['angled_wall'] += 1
                return (self._emit_angled_wall(solid, aw, name, indent,
                                                is_detail=is_detail),
                        True, 'angled_wall')

            # Phase 6: bevel (7-face chamfered box). Distinctive: 6 axis
            # faces + 1 face at exactly 45°.
            bv = recognize_bevel(solid)
            if bv is not None:
                self.stats['bevel'] += 1
                return (self._emit_bevel(solid, bv, name, indent,
                                          is_detail=is_detail),
                        True, 'bevel')

            # Phase 6: clip (sliced box). 7+ faces with exactly 1
            # non-axis-aligned face. Best-effort — high false-positive risk
            # on weird shapes, so we keep the recognition strict.
            cl = recognize_clip(solid)
            if cl is not None:
                self.stats['clip'] += 1
                return (self._emit_clip(solid, cl, name, indent,
                                          is_detail=is_detail),
                        True, 'clip')

            # Phase 6: prism (extruded convex polygon). Must come AFTER
            # cylinder (regular polygon prism would otherwise be matched
            # as a cylinder).
            pr = recognize_prism(solid)
            if pr is not None:
                self.stats['prism'] += 1
                return (self._emit_prism(solid, pr, name, indent,
                                          is_detail=is_detail),
                        True, 'prism')

        # Phase 2: try box
        if self.use_box:
            box = recognize_box(solid)
            if box is not None:
                self.stats['box'] += 1
                return (self._emit_box(solid, box, name, indent,
                                       is_detail=is_detail),
                        True, 'box')

        # Phase 1 fallback: raw sides
        self.stats['raw'] += 1
        return (self._emit_raw_brush(solid, name, indent, is_detail=is_detail),
                False, 'raw')

    def _emit_box(self, solid, box: BoxRec, name: Optional[str], indent: str,
                  is_detail: bool = False) -> str:
        """Emit `brush "name" func = detail { box((min) (max)) mat = "..." }`."""
        # Use the dominant material (most common among the 6 sides).
        mat = _dominant_material(solid.sides)
        # `func = detail` comes AFTER the name (per parser syntax).
        lines = [f"{indent}brush {self._fmt_name(name)}{'func = detail ' if is_detail else ''}{{"]
        lines.append(f"{indent}    box(({self._fmt_pt(box.min)}) ({self._fmt_pt(box.max)}))")
        if mat:
            lines.append(f'{indent}    mat = "{mat}"')
        # Preserve per-face materials if they differ from the dominant one.
        # We emit a face override comment with the raw UV info.
        per_face_comments = self._collect_face_overrides(solid, box)
        for c in per_face_comments:
            lines.append(f"{indent}    {c}")
        lines.append(f"{indent}}}")
        return "\n".join(lines)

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
        lines.append(f"{indent}    {''.join(parts)})")
        lines.append(f"{indent}}}")
        return "\n".join(lines)

    def _emit_wedge(self, solid, wg: WedgeRec,
                    name: Optional[str], indent: str,
                    is_detail: bool = False) -> str:
        """Emit `brush "name" func = detail { wedge((min) (max), "dir", "mat") }`."""
        lines = [f"{indent}brush {self._fmt_name(name)}{'func = detail ' if is_detail else ''}{{"]
        parts = [
            f"wedge(({self._fmt_pt(wg.min)}) ({self._fmt_pt(wg.max)})",
            f' "{wg.direction}"',
        ]
        if wg.material:
            parts.append(f' "{wg.material}"')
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
        """Emit `brush "name" func = detail { prism([(x y), ...], height, "axis", "mat") }`."""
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
            clip_parts.append(f') as "{name}"')
        else:
            clip_parts.append(")")
        box_lines.append("".join(clip_parts))
        return "\n".join(box_lines)

    def _emit_stairs(self, rec: StairsRec, name: Optional[str],
                     indent: str = "") -> str:
        """Emit `stairs(width, height, count, "dir", "mat") as <name>`."""
        parts = [
            f"{indent}stairs(",
            f"{_fmt_float(rec.width)}",
            f", {_fmt_float(rec.height)}",
            f", {rec.count}",
            f', "{rec.direction}"',
        ]
        if rec.material:
            parts.append(f', "{rec.material}"')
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

    def _emit_displacement(self, solid, disp: DispRec,
                           name: Optional[str], indent: str,
                           is_detail: bool = False) -> str:
        """Emit a `displacement "name" { base = box(...); face = ...; ... }` block."""
        # Displacements don't support `func = detail` (the displacement block
        # is its own top-level decl, not a brush). If the source was a
        # func_detail-wrapped displacement, we emit a comment to preserve the
        # intent — the user will need to manually mark the underlying brush.
        detail_note = "// (was func_detail — re-apply manually)\n" if is_detail else ""
        lines = [f"{detail_note}{indent}displacement {self._fmt_name(name, required=True)}{{"]
        lines.append(
            f"{indent}    base = box(({self._fmt_pt(disp.base_box.min)}) "
            f"({self._fmt_pt(disp.base_box.max)}))"
        )
        lines.append(f"{indent}    face = {disp.disp_face_selector}")
        lines.append(f"{indent}    power = {disp.power}")
        if disp.mat:
            lines.append(f'{indent}    mat = "{disp.mat}"')
        # Emit raw row data as comments (the forward emitter doesn't currently
        # consume them via the MapDSL displacement block, but we preserve
        # them for manual recovery).
        if disp.distances_rows:
            lines.append(f"{indent}    // raw distances (preserved verbatim):")
            for i, row in enumerate(disp.distances_rows):
                lines.append(f"{indent}    //   row{i} = {row}")
        if disp.normals_rows:
            lines.append(f"{indent}    // raw normals (preserved verbatim):")
            for i, row in enumerate(disp.normals_rows):
                lines.append(f"{indent}    //   row{i} = {row}")
        lines.append(f"{indent}}}")
        return "\n".join(lines)

    # ---- Entity emission --------------------------------------------------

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
            lines.append(f"{indent}    spawnflags = {ent.spawnflags}")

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

    def _try_entity_shortcut(self, ent: VmfEntity, indent: str) -> Optional[str]:
        """Try to emit the entity using a MapDSL shortcut form.

        Returns the shortcut text on success, None on miss (caller falls
        back to the full entity form).
        """
        cls = ent.classname
        origin = ent.origin
        kv = ent.keyvalues

        if cls == "info_player_start":
            ang = kv.get("angles", "0 0 0")
            return (f"{indent}player_spawn at ({self._fmt_pt(origin)}) "
                    f"angles ({self._fmt_pt(_parse_vec3(ang))})")

        if cls == "light":
            return self._emit_light_shortcut("light", ent, indent)
        if cls == "light_spot":
            return self._emit_light_spot_shortcut(ent, indent)
        if cls == "light_environment":
            return self._emit_light_environment_shortcut(ent, indent)

        if cls == "env_cubemap":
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
            # Preserve extra KVs (fademindist, skin, etc.) as a comment.
            extra = {k: v for k, v in kv.items()
                     if k not in ("model", "angles", "uniformscale", "origin",
                                  "targetname", "classname")}
            if extra:
                parts.append(f" // extra: {extra}")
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
            lines.append(f"{indent}    spawnflags = {ent.spawnflags}")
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
        groups = []
        if self.use_multi:
            groups = recognize_multi_brush_groups(doc.world_solids)

        # Map: solid_index → (group_indices_tuple, kind, rec)
        group_by_first_idx = {}
        consumed_indices = set()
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
                    elif kind == 'hollow':
                        # hollow's sub-brushes have descriptive names already
                        # (floor, ceiling, wall_n, ...) — emit without `as`.
                        out.append(self._emit_hollow(rec, None))
                        self.stats['hollow'] += 1
                        recognized_count += len(idxs)
                        total += len(idxs)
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

        return "\n".join(out)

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
        MapDSL `OutputName -> target Input(param) after delay fire times`."""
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
# Patch up recognizers to operate on RichSolid
# ============================================================================

# The recognize_box() function above works on any object with .sides where
# each side has p1/p2/p3 (numpy arrays). RichSide has these too — good.
# But we want recognize_box to also accept the case where p1/p2/p3 are tuples
# (in case we use a non-numpy code path). Let's make it robust:

def _np_pt(p):
    if isinstance(p, np.ndarray):
        return p
    return np.array(p, dtype=np.float64)


def _side_normal_robust(side):
    """Compute OUTWARD normal from a RichSide (handles both np arrays and tuples).

    VMF plane points are ordered CW when viewed from outside (right-hand rule
    cross product gives INWARD normal). We negate to get OUTWARD normal —
    matching the convention used by displacement.py's find_displacement_face().
    """
    p1 = _np_pt(side.p1)
    p2 = _np_pt(side.p2)
    p3 = _np_pt(side.p3)
    n = np.cross(p2 - p1, p3 - p1)
    nl = float(np.linalg.norm(n))
    if nl < 1e-9:
        return None
    # Negate: VMF cross product gives INWARD; we want OUTWARD.
    return tuple(-n / nl)


# Override the recognizers to use the robust normal function.
def recognize_box(solid) -> Optional[BoxRec]:
    """Recognize an axis-aligned box.

    Accepts either:
      - A non-triangulated box with exactly 6 sides (Hammer-style), OR
      - A triangulated box with 12+ sides that merge into exactly 6
        logical faces (one per axis direction ±X/±Y/±Z). This handles
        the forward emitter's ConvexHull output, which triangulates
        every brush.
    """
    n_sides = len(solid.sides)

    # Fast path: 6 sides = non-triangulated box.
    if n_sides == 6:
        sides_to_check = solid.sides
    else:
        # Slow path: try merging coplanar triangles into logical faces.
        # If we get exactly 6 axis-aligned logical faces, accept.
        if n_sides < 12 or n_sides > 24:
            return None  # not a triangulated box
        faces = _group_sides_into_faces(solid.sides)
        if len(faces) != 6:
            return None
        # Verify all 6 are axis-aligned and cover all 6 directions exactly once.
        axes = []
        for f in faces:
            ax = _axis_of_normal(f.normal)
            if ax is None:
                return None
            axes.append(ax)
        expected = {(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)}
        if set(axes) != expected:
            return None
        sides_to_check = None  # use faces instead

    if sides_to_check is not None:
        normals = []
        for side in sides_to_check:
            n = _side_normal_robust(side)
            if n is None:
                return None
            axis = _axis_of_normal(n)
            if axis is None:
                return None
            normals.append(axis)
        expected = {(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)}
        if set(normals) != expected:
            return None

    # Collect all plane points and extract min/max per axis.
    pts = []
    for side in solid.sides:
        pts.append(_np_pt(side.p1))
        pts.append(_np_pt(side.p2))
        pts.append(_np_pt(side.p3))
    pts = np.array(pts)
    mn = tuple(pts.min(axis=0))
    mx = tuple(pts.max(axis=0))
    # Each axis should have at most 2 distinct values (a clean box).
    # EXCEPTION: when called via the slow path (triangulated box), the
    # forward emitter may have introduced extra vertices on box faces
    # (e.g., from concave-prism splitting). These show up as 3+ distinct
    # values on an axis but don't change the AABB. Allow up to 4 distinct
    # values per axis as long as the AABB itself is well-defined (the
    # slow path's 6-axis-aligned-faces check already guarantees box-shape).
    max_distinct = 4 if sides_to_check is None else 2
    for i in range(3):
        distinct = {round(v, 3) for v in pts[:, i].tolist()}
        if len(distinct) > max_distinct:
            return None
    return BoxRec(min=mn, max=mx)


def recognize_displacement(solid) -> Optional[DispRec]:
    disp_idx = None
    for i, side in enumerate(solid.sides):
        if getattr(side, 'dispinfo', None) is not None:
            if disp_idx is not None:
                return None
            disp_idx = i
    if disp_idx is None:
        return None

    disp_side = solid.sides[disp_idx]
    disp_normal = _side_normal_robust(disp_side)
    if disp_normal is None:
        return None
    disp_axis = _axis_of_normal(disp_normal)
    if disp_axis is None:
        return None

    box = recognize_box(solid)
    if box is None:
        return None

    info = disp_side.dispinfo
    return DispRec(
        base_box=box,
        disp_side_index=disp_idx,
        disp_face_selector=_face_selector_for_normal(disp_axis),
        power=int(info.get("power", 3)),
        mat=disp_side.material,
        normals_rows=_extract_disp_rows(info, "normals"),
        distances_rows=_extract_disp_rows(info, "distances"),
        alphas_rows=_extract_disp_rows(info, "alphas"),
    )


# ============================================================================
# Convert entry point
# ============================================================================

def convert_vmf_text(vmf_text: str, phase: int = 6,
                     no_shortcuts: bool = False, no_box: bool = False,
                     no_multi: bool = False) -> str:
    """Convert VMF text to MapDSL text."""
    doc = _parse_vmf_document_rich(vmf_text)
    emitter = MapDSLEmitter(phase=phase, no_shortcuts=no_shortcuts, no_box=no_box,
                            no_multi=no_multi)
    return emitter.emit_document(doc)


def convert_file(input_path: str, output_path: Optional[str] = None,
                 phase: int = 6, no_shortcuts: bool = False,
                 no_box: bool = False, no_multi: bool = False) -> str:
    """Convert a .vmf file to .vmdsl. Returns the MapDSL text."""
    text = Path(input_path).read_text(encoding='utf-8', errors='replace')
    out = convert_vmf_text(text, phase=phase, no_shortcuts=no_shortcuts,
                           no_box=no_box, no_multi=no_multi)
    if output_path:
        Path(output_path).write_text(out, encoding='utf-8')
        print(f"Converted: {input_path} → {output_path} ({len(out)} bytes)",
              file=sys.stderr)
    return out


# ============================================================================
# CLI
# ============================================================================

def main():
    ap = argparse.ArgumentParser(
        description="Convert a Hammer .vmf file to readable .vmdsl MapDSL source.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
    python3 vmf_to_mapdsl.py input.vmf -o output.vmdsl
    python3 vmf_to_mapdsl.py input.vmf > output.vmdsl
    python3 vmf_to_mapdsl.py input.vmf --phase 1   # raw fallback only
""",
    )
    ap.add_argument('input', help='Input .vmf file')
    ap.add_argument('-o', '--output', help='Output .vmdsl file (default: stdout)')
    ap.add_argument('--phase', type=int, default=6,
                    help='Conversion phase (1=raw, 2=+boxes, 3=+shortcuts, 4=+disps, 5=all phase-5, 6=+angled_wall/prism/bevel/clip). Default: 6')
    ap.add_argument('--no-shortcuts', action='store_true',
                    help='Disable entity shortcut emission (Phase 3). Emit full entity {} blocks.')
    ap.add_argument('--no-box', action='store_true',
                    help='Disable box recognition (Phase 2). Emit all brushes as raw side blocks.')
    ap.add_argument('--no-multi', action='store_true',
                    help='Disable multi-brush recognition (stairs/hollow). Faster on large maps.')
    args = ap.parse_args()

    text = convert_file(
        args.input, args.output,
        phase=args.phase, no_shortcuts=args.no_shortcuts, no_box=args.no_box,
        no_multi=args.no_multi,
    )
    if not args.output:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
