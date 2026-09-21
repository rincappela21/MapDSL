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


@dataclass
class BoxRec:
    """Result of successful box recognition."""
    min: tuple   # (min_x, min_y, min_z) — unrotated min
    max: tuple   # (max_x, max_y, max_z) — unrotated max
    # For rotated boxes (angle != (0,0,0)):
    #   min/max are the UNROTATED box bounds (before angle rotation)
    #   The actual AABB of the rotated box is different from min/max.
    #   The forward compiler rotates the box around its center (min+max)/2.
    # For axis-aligned boxes, angle is None (or (0,0,0)).
    angle: tuple = None   # (rx, ry, rz) in degrees, or None if axis-aligned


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


def recognize_rotated_box(solid) -> Optional[BoxRec]:
    """Recognize a box that may be axis-aligned OR rotated (multi-axis).

    This is the unified recognizer for box() with optional angle.
    It handles:
      - Axis-aligned boxes (angle=(0,0,0)) — delegates to recognize_box
      - Single-axis rotated boxes (angled_wall output) — recovers angle+axis
      - Multi-axis rotated boxes (full Euler rotation) — recovers (rx,ry,rz)

    Algorithm:
      1. Group the solid's faces into 3 opposite pairs (n, -n)
      2. Check all 3 normals are mutually perpendicular (box property)
      3. The 3 normals form the columns of the rotation matrix R
      4. Decompose R into Euler angles (rx, ry, rz) using ZYX convention
      5. Inverse-rotate the corners to get the unrotated min/max

    Returns BoxRec with angle on success, None on miss.
    """
    faces = _group_sides_into_faces(solid.sides)
    if len(faces) != 6:
        return None

    # Compute normals for all faces
    normals = []
    for f in faces:
        n = f.normal
        # Normalize to unit length
        nl = math.sqrt(n[0]**2 + n[1]**2 + n[2]**2)
        if nl < 1e-9:
            return None
        normals.append((n[0]/nl, n[1]/nl, n[2]/nl))

    # Group into 3 opposite pairs: n_i ≈ -n_j
    paired = [False] * 6
    pairs = []
    for i in range(6):
        if paired[i]:
            continue
        for j in range(i + 1, 6):
            if paired[j]:
                continue
            # Check if normals are antiparallel (n_i ≈ -n_j)
            dot = normals[i][0]*normals[j][0] + normals[i][1]*normals[j][1] + normals[i][2]*normals[j][2]
            if dot < -0.99:  # antiparallel
                paired[i] = True
                paired[j] = True
                pairs.append((i, j))
                break
    if len(pairs) != 3:
        return None  # not 3 opposite pairs → not a box

    # Pick one normal from each pair → 3 mutually perpendicular unit vectors
    # These form the columns of the rotation matrix R
    n0 = normals[pairs[0][0]]
    n1 = normals[pairs[1][0]]
    n2 = normals[pairs[2][0]]

    # Check mutual perpendicularity (box property)
    dot01 = n0[0]*n1[0] + n0[1]*n1[1] + n0[2]*n1[2]
    dot02 = n0[0]*n2[0] + n0[1]*n2[1] + n0[2]*n2[2]
    dot12 = n1[0]*n2[0] + n1[1]*n2[1] + n1[2]*n2[2]
    if abs(dot01) > 0.02 or abs(dot02) > 0.02 or abs(dot12) > 0.02:
        return None  # not mutually perpendicular → not a box

    # Check if axis-aligned (all normals are ±X/±Y/±Z)
    is_axis_aligned = True
    for n in [n0, n1, n2]:
        if not any(abs(abs(c) - 1.0) < 0.02 for c in n):
            is_axis_aligned = False
            break
    if is_axis_aligned:
        # Delegate to the simpler axis-aligned recognizer
        return recognize_box(solid)

    # Check for single-axis rotation (exactly 1 axis-aligned pair).
    # Use simplified recovery: the axis-aligned pair gives the rotation axis,
    # and the angle can be computed directly from the non-axis normals.
    # This avoids the Euler angle ambiguity that the brute-force search produces.
    axis_aligned_pair_count = 0
    rot_axis_idx = None
    non_axis_pair_indices = []
    for pi, (i, j) in enumerate(pairs):
        ni = normals[i]
        nj = normals[j]
        ni_axis = any(abs(abs(c) - 1.0) < 0.02 for c in ni)
        nj_axis = any(abs(abs(c) - 1.0) < 0.02 for c in nj)
        if ni_axis or nj_axis:
            axis_aligned_pair_count += 1
            # Find which axis this pair is on
            for ax in range(3):
                if abs(abs(ni[ax]) - 1.0) < 0.02 or abs(abs(nj[ax]) - 1.0) < 0.02:
                    rot_axis_idx = ax
                    break
        else:
            non_axis_pair_indices.append(pi)

    if axis_aligned_pair_count == 1 and rot_axis_idx is not None:
        # Single-axis rotation — delegate to recognize_angled_wall which has
        # proven, unambiguous angle recovery (uses cap-axis detection + atan2).
        # We convert its AngledWallRec result to BoxRec with angle tuple so
        # the emitter outputs unified box() syntax.
        aw = recognize_angled_wall(solid)
        if aw is not None:
            # Convert center+dims to min+max (unrotated box bounds)
            w2 = aw.dimensions[0] / 2
            d2 = aw.dimensions[1] / 2
            h2 = aw.dimensions[2] / 2
            mn = (aw.center[0] - w2, aw.center[1] - d2, aw.center[2] - h2)
            mx = (aw.center[0] + w2, aw.center[1] + d2, aw.center[2] + h2)
            # Convert single axis+angle to angle tuple (rx, ry, rz)
            # Snap angle to 0.25° to avoid float noise
            def _snap_angle(v):
                return round(float(v) * 4.0) / 4.0
            snapped_angle = _snap_angle(aw.angle)
            if aw.axis == "x":
                angle_tuple = (snapped_angle, 0.0, 0.0)
            elif aw.axis == "y":
                angle_tuple = (0.0, snapped_angle, 0.0)
            else:  # "z"
                angle_tuple = (0.0, 0.0, snapped_angle)
            if angle_tuple == (0.0, 0.0, 0.0):
                return BoxRec(min=mn, max=mx)
            return BoxRec(min=mn, max=mx, angle=angle_tuple)
        # If angled_wall failed, fall through to multi-axis recovery

    # Build rotation matrix R from face normals.
    # The 3 face normals (one from each opposite pair) are the columns of R.
    # We don't know which pair corresponds to X, Y, or Z, and which sign
    # (+n or -n) to use for each. Try all 6 permutations × 4 sign combos
    # (each column can be +n or -n, but the relative signs must give det=+1).
    # Pick the one whose Euler decomposition best reconstructs R.
    import numpy as np
    import itertools

    pair_normals = [normals[p[0]] for p in pairs]
    pair_neg_normals = [normals[p[1]] for p in pairs]

    best_result = None
    best_error = float('inf')

    for perm in itertools.permutations(range(3)):
        for signs in itertools.product([1, -1], repeat=3):
            cols = []
            for pi, (s, pair_idx) in enumerate(zip(signs, perm)):
                n = pair_normals[pair_idx] if s > 0 else pair_neg_normals[pair_idx]
                cols.append(n)

            R = np.array(cols).T
            det = float(np.linalg.det(R))
            if abs(det - 1.0) > 0.1:
                continue

            # Decompose R into Euler angles (ZYX convention: R = Rz @ Ry @ Rx)
            sy = -R[2, 0]
            sy = max(-1.0, min(1.0, sy))
            ry = math.asin(sy)
            cy = math.cos(ry)
            if abs(cy) < 0.01:
                rz_val = 0.0
                rx_val = math.atan2(-R[1, 2], R[1, 1])
            else:
                rx_val = math.atan2(R[2, 1] / cy, R[2, 2] / cy)
                rz_val = math.atan2(R[1, 0] / cy, R[0, 0] / cy)

            rx_deg = math.degrees(rx_val)
            ry_deg = math.degrees(ry)
            rz_deg = math.degrees(rz_val)

            # Snap to 0 if very small
            if abs(rx_deg) < 0.1: rx_deg = 0.0
            if abs(ry_deg) < 0.1: ry_deg = 0.0
            if abs(rz_deg) < 0.1: rz_deg = 0.0

            # Canonicalize to (-180, 180]
            for var_name in ['rx_deg', 'ry_deg', 'rz_deg']:
                v = locals()[var_name]
                while v > 180: v -= 360
                while v <= -180: v += 360
                locals()[var_name] = v
            rx_deg = locals()['rx_deg']
            ry_deg = locals()['ry_deg']
            rz_deg = locals()['rz_deg']

            # Verify: reconstruct R from Euler angles and compare
            rx_r = math.radians(rx_deg)
            ry_r = math.radians(ry_deg)
            rz_r = math.radians(rz_deg)
            cx_r, sx_r = math.cos(rx_r), math.sin(rx_r)
            cy_r, sy_r = math.cos(ry_r), math.sin(ry_r)
            cz_r, sz_r = math.cos(rz_r), math.sin(rz_r)
            R_check = np.array([
                [cz_r*cy_r, cz_r*sy_r*sx_r - sz_r*cx_r, cz_r*sy_r*cx_r + sz_r*sx_r],
                [sz_r*cy_r, sz_r*sy_r*sx_r + cz_r*cx_r, sz_r*sy_r*cx_r - cz_r*sx_r],
                [-sy_r,      cy_r*sx_r,                   cy_r*cx_r],
            ])
            error = float(np.max(np.abs(R - R_check)))
            if error > 0.15:
                continue  # Euler decomposition doesn't match R at all
            # Among valid solutions, prefer the one with the simplest angles
            # (most zeros, smallest sum of |angle|). This picks the canonical
            # form when multiple Euler representations produce the same rotation.
            angle_complexity = abs(rx_deg) + abs(ry_deg) + abs(rz_deg)
            # Count zeros (each zero angle simplifies the representation)
            n_zeros = (rx_deg == 0.0) + (ry_deg == 0.0) + (rz_deg == 0.0)
            # Prefer more zeros, then smaller total angle
            score = (n_zeros, -angle_complexity)
            if best_result is None or score > best_result[0]:
                best_result = (score, rx_deg, ry_deg, rz_deg, R, perm, signs)

    if best_result is None:
        return None

    _, rx_deg, ry_deg, rz_deg, R, best_perm, best_signs = best_result[0], best_result[1], best_result[2], best_result[3], best_result[4], best_result[5], best_result[6]

    # CRITICAL: verify the reconstructed rotation produces the SAME face
    # normals as the original. The R matrix's columns are the +X/+Y/+Z face
    # normals; the -X/-Y/-Z are their negatives. All 6 must appear in the
    # original face normal set.
    all_face_normals_set = set()
    for n in normals:
        all_face_normals_set.add(tuple(round(c, 2) for c in n))

    for i in range(3):
        pos_n = tuple(round(float(R[j, i]), 2) for j in range(3))
        neg_n = tuple(round(-float(R[j, i]), 2) for j in range(3))
        if pos_n not in all_face_normals_set and neg_n not in all_face_normals_set:
            return None  # neither +n nor -n found → wrong rotation

    # Recover unrotated min/max by inverse-rotating the face plane equations.
    # Each face has normal n (world space) and passes through points p.
    # In the box's local frame, the face normal is ±X/±Y/±Z and the plane
    # equation is coord = ±dim/2 (where dim is the box's half-dimension).
    #
    # To recover the unrotated box:
    #   1. For each face, compute the plane equation n·p = d in world space
    #   2. Transform to local frame: n_local = R^T @ n_world, d stays same
    #   3. In local frame, the face is at ±dim_i/2 on axis i
    #   4. The unrotated min/max = center ∓ dim/2

    # Recover unrotated min/max from the R-inverse-rotated vertex AABB.
    # Transform all vertices to local frame (R^T @ (p - center)), then
    # the local AABB gives the unrotated box dimensions.
    #
    # We use the vertex AABB approach for ALL dimensions (not just as a
    # fallback) because the face-plane distance approach produces 0 for
    # coplanar faces (a common artifact of convex hull triangulation).
    #
    # The center is RECOMPUTED from the local AABB (not the face-point
    # average), because the face-point average is biased by triangulation
    # producing more points on some faces.
    all_pts = []
    for f in faces:
        all_pts.extend(f.points)
    center_approx = (
        sum(p[0] for p in all_pts) / len(all_pts),
        sum(p[1] for p in all_pts) / len(all_pts),
        sum(p[2] for p in all_pts) / len(all_pts),
    )

    # Transform vertices to local frame and compute AABB
    R_inv = R.T
    local_verts = []
    for p in all_pts:
        v = np.array([p[0] - center_approx[0], p[1] - center_approx[1], p[2] - center_approx[2]])
        lv = R_inv @ v
        local_verts.append(lv)
    local_verts = np.array(local_verts)
    local_mins = local_verts.min(axis=0)
    local_maxs = local_verts.max(axis=0)

    # The true center = center_approx + R @ ((local_mins + local_maxs) / 2)
    # This corrects for the bias in center_approx.
    local_center = (local_mins + local_maxs) / 2
    center_offset = R @ local_center  # transform back to world space
    center = (center_approx[0] + center_offset[0],
              center_approx[1] + center_offset[1],
              center_approx[2] + center_offset[2])

    # Dimensions = (local_maxs - local_mins) / 2 per axis
    dims_by_axis = [(local_maxs[i] - local_mins[i]) / 2 for i in range(3)]

    # Unrotated min/max (centered on the corrected center)
    # Snap to 0.25 HU to avoid float noise from convex hull
    def _snap(v):
        return round(float(v) * 4.0) / 4.0
    mn = tuple(_snap(center[i] - dims_by_axis[i]) for i in range(3))
    mx = tuple(_snap(center[i] + dims_by_axis[i]) for i in range(3))
    rx_deg = _snap(rx_deg)
    ry_deg = _snap(ry_deg)
    rz_deg = _snap(rz_deg)

    # If all angles are 0, this is actually axis-aligned
    if rx_deg == 0.0 and ry_deg == 0.0 and rz_deg == 0.0:
        return BoxRec(min=mn, max=mx)

    mat = _dominant_material(solid.sides)
    return BoxRec(min=mn, max=mx, angle=(rx_deg, ry_deg, rz_deg))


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

    # Reject angle ≈ ±45° with high aspect ratio — these are almost certainly
    # false positives from diagonal walls (common in decompiled maps) that
    # overlap with the bevel-chamfer signature (±0.707, ±0.707, 0).
    # Real angled_wall brushes typically have aspect ratio ≤ 2 (roughly square
    # cross-section), while false positives are thin diagonal slabs.
    # We check this after dimensions are computed below.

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

    # (P3 D heuristic removed: 45° + high aspect ratio rejection)
    # This was a false-positive heuristic for decompiled maps. With the
    # face_db A1 simulation validating subtracts, and recognize_rotated_box
    # providing unified box+angle output, this check is no longer needed.
    # 45° rotated walls with high aspect ratio are legitimate angled_wall
    # outputs (e.g., a 128×16 wall rotated 45° is a valid shape).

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
    # (P3 D heuristic removed: _NON_HELPER_MATERIALS check for angled_wall)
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
            # Phase C: reject bevel-like shapes. A beveled box has 6 axis
            # faces + 1 chamfer, which the prism recognizer might accept
            # as a prism (2 caps + 5 "walls"). But a real prism has ≥3
            # NON-axis-aligned walls (polygon sides). If fewer than 3 walls
            # are non-axis-aligned, it's a chamfered box, not a prism.
            non_axis_walls = [w for w in walls if _axis_of_normal(w.normal) is None]
            if len(non_axis_walls) < 3:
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

    # The convex hull already returns CCW-ordered points starting from the
    # lexicographically smallest (x, y) point. This is deterministic and
    # matches the forward compiler's processing order. The old _order_polygon_ccw
    # (atan2 sort from centroid) produced a different starting point, causing
    # the fragmenter to split differently on round-trip (pentagon vertex
    # ordering bug). Using the hull's output directly fixes this.
    profile = hull_pts  # already CCW from _convex_hull_2d

    # False-positive rejection: minimum size check.
    # On decompiled maps, tiny triangular clip brushes (e.g., 8×24×200 HU
    # player clips) match the prism pattern but are not real prisms.
    # Require: area >= 256 HU², min_side >= 16 HU, height >= 16 HU.
    # Also check aspect ratio (max_side/min_side <= 8) to reject elongated
    # slivers that pass the area check but are just thin walls.
    if len(profile) >= 3:
        # Compute profile area, minimum and maximum side lengths
        area = 0.0
        min_side = float('inf')
        max_side = 0.0
        n_pts = len(profile)
        for i in range(n_pts):
            x1, y1 = profile[i]
            x2, y2 = profile[(i + 1) % n_pts]
            area += (x2 - x1) * (y2 + y1)
            side_len = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
            if side_len < min_side:
                min_side = side_len
            if side_len > max_side:
                max_side = side_len
        area = abs(area) / 2
        if area < 256 or min_side < 16 or height < 16:
            return None
        # Aspect ratio check: reject elongated slivers
        if min_side > 0 and max_side / min_side > 8:
            return None

    mat = _dominant_material(solid.sides)
    # Phase 1 FP rejection: reject non-helper materials.
    # These materials (player clip, skip, trigger, etc.) are invisible
    # collision volumes that happen to have the right shape but aren't
    # real prism outputs.
    if mat in _NON_HELPER_MATERIALS:
        return None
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


# ----------------------------------------------------------------------------
# Unified chamfer recognizer (Phase C: replaces recognize_bevel + recognize_clip)
# ----------------------------------------------------------------------------

@dataclass
class ChamferRec:
    """Result of successful chamfer recognition.

    Unified result for both 45° bevels and arbitrary-angle clips.
    If is_bevel is True, the chamfer is at 45° and edge/amount are valid.
    If is_bevel is False, the chamfer is at an arbitrary angle and
    point/normal/keep are valid.
    """
    min: tuple
    max: tuple
    material: str
    # Bevel form (45° chamfer)
    is_bevel: bool = True
    edge: str = ""           # e.g. "top+north"
    amount: float = 0.0
    # Clip form (arbitrary angle)
    point: tuple = (0.0, 0.0, 0.0)
    normal: tuple = (0.0, 0.0, 0.0)
    keep: str = "negative"


def recognize_chamfer(solid) -> Optional[ChamferRec]:
    """Recognize a chamfered/clipped box (unified bevel + clip recognizer).

    Handles both:
    - 45° chamfer (bevel output): 7 faces, 6 axis + 1 at 45° → emit as bevel
    - Arbitrary-angle clip (clip_brush output): 7+ faces, 5-6 axis + 1 non-45° → emit as clip

    Fixes:
    - Finding #2: bevel amount recovered via plane equation (not vertex pairing)
    - Finding #7: clip keep-side recovered from original box center (not clipped center)

    Returns ChamferRec on success, None on miss.
    """
    faces = _group_sides_into_faces(solid.sides)
    if len(faces) < 5:  # 4 axis + 1 non-axis = 5 (corner clip removed 2 axis faces)
        return None

    # Split faces into axis-aligned vs non-axis-aligned.
    axis_faces = []
    non_axis_faces = []
    for f in faces:
        if _axis_of_normal(f.normal) is not None:
            axis_faces.append(f)
        else:
            non_axis_faces.append(f)

    # We need at least 4 axis-aligned faces (a box has 6; clip might remove 1-2
    # adjacent faces in a corner clip). Per M7 fix: corner clips are valid.
    if len(axis_faces) < 4:
        return None
    # Exactly 1 non-axis-aligned face (the chamfer/clip plane).
    if len(non_axis_faces) != 1:
        return None

    chamfer_face = non_axis_faces[0]
    cn = chamfer_face.normal

    # Check if it's a 45° bevel or an arbitrary-angle clip.
    nonzero = [abs(cn[i]) for i in range(3) if abs(cn[i]) > 0.05]
    is_bevel = (len(nonzero) == 2 and
                all(abs(abs(v) - 0.70710678) < 0.02 for v in nonzero))

    # For clip (non-45°): reject wedge-like diagonals.
    if not is_bevel and len(axis_faces) == 5:
        if 0.1 < abs(cn[2]) < 0.95:
            horiz = math.sqrt(cn[0]**2 + cn[1]**2)
            if horiz > 0.1:
                return None  # looks like a wedge diagonal

    # Extract the box AABB from the axis-aligned faces.
    axis_face_d = {0: [], 1: [], 2: []}
    for f in axis_faces:
        for i in range(3):
            if abs(f.normal[i]) > 1 - AXIS_EPSILON:
                sign = 1 if f.normal[i] > 0 else -1
                axis_face_d[i].append((sign, f.plane_d))
                break

    mn = [None, None, None]
    mx = [None, None, None]
    missing_axis = None  # track which axis face was removed by clip
    for i in range(3):
        pos = [d for (s, d) in axis_face_d[i] if s > 0]
        neg = [d for (s, d) in axis_face_d[i] if s < 0]
        if pos and neg:
            mx[i] = max(pos)
            mn[i] = -min(neg)
        elif pos:
            mx[i] = max(pos)
            coords_i = [float(p[i]) for p in chamfer_face.points]
            if coords_i:
                mn[i] = min(coords_i)
            missing_axis = i
        elif neg:
            mn[i] = -max(neg)
            coords_i = [float(p[i]) for p in chamfer_face.points]
            if coords_i:
                mx[i] = max(coords_i)
            missing_axis = i
        else:
            # Both +axis and -axis faces missing (corner clip).
            coords_i = [float(p[i]) for p in chamfer_face.points]
            if coords_i:
                mn[i] = min(coords_i)
                mx[i] = max(coords_i)
            else:
                return None

    for i in range(3):
        if mn[i] is None or mx[i] is None or mx[i] - mn[i] < 1.0:
            return None

    mat = _dominant_material(solid.sides)

    if is_bevel:
        # --- Bevel path (45° chamfer) ---
        # Recover edge spec from chamfer normal.
        n = chamfer_face.normal
        edge_axis_idx = None
        face_axes = []
        for i in range(3):
            if abs(n[i]) < 0.05:
                edge_axis_idx = i
            elif abs(n[i]) > 0.05:
                face_axes.append((i, n[i]))
        if edge_axis_idx is None or len(face_axes) != 2:
            return None

        # Determine matching/opposite axes per the cyclic-order rule.
        CYCLIC_NEXT = {0: 1, 1: 2, 2: 0}
        matching_axis = CYCLIC_NEXT[edge_axis_idx]
        matching_face = None
        opposite_face = None
        for axis_i, sign in face_axes:
            if axis_i == matching_axis:
                matching_face = (axis_i, sign)
            else:
                opposite_face = (axis_i, sign)
        if matching_face is None or opposite_face is None:
            return None

        FACE_NAMES = {(0, 1): "east", (0, -1): "west",
                      (1, 1): "north", (1, -1): "south",
                      (2, 1): "top", (2, -1): "bottom"}
        m_axis, m_sign = matching_face
        m_face_sign = 1 if m_sign > 0 else -1
        m_name = FACE_NAMES.get((m_axis, m_face_sign))
        o_axis, o_sign = opposite_face
        o_face_sign = -1 if o_sign > 0 else 1
        o_name = FACE_NAMES.get((o_axis, o_face_sign))
        if m_name is None or o_name is None:
            return None
        edge = f"{m_name}+{o_name}"

        # Finding #2 fix: recover amount via plane equation.
        # amount = (d_corner_pos - chamfer_face.plane_d) / (|n[i]| + |n[j]|)
        # where d_corner_pos = n · corner (the un-chamfered corner coord)
        n0_axis, n0_sign = face_axes[0]
        n1_axis, n1_sign = face_axes[1]
        coord_0 = mx[n0_axis] if n0_sign > 0 else mn[n0_axis]
        coord_1 = mx[n1_axis] if n1_sign > 0 else mn[n1_axis]
        d_corner = n[n0_axis] * coord_0 + n[n1_axis] * coord_1
        divisor = abs(n[n0_axis]) + abs(n[n1_axis])
        if divisor < 1e-9:
            return None
        amount = (d_corner - chamfer_face.plane_d) / divisor
        if amount < 0.5:
            return None
        min_dim = min(mx[i] - mn[i] for i in range(3))
        if amount > min_dim / 2 + 1.0:
            # Amount too large for a bevel — this is actually a 45° clip
            # that cuts through the full face. Treat as clip, not bevel.
            is_bevel = False  # Fall through to clip path
        else:
            return ChamferRec(
                min=tuple(float(c) for c in mn),
                max=tuple(float(c) for c in mx),
                material=mat,
                is_bevel=True,
                edge=edge,
                amount=float(amount),
            )

    if not is_bevel:
        # --- Clip path (arbitrary angle or 45° corner clip) ---
        # Finding #7 fix: compute keep from the ORIGINAL box center,
        # not the clipped center. The original box center is the midpoint
        # of (mn, mx) — this is the center BEFORE the clip was applied.
        # If the clip removed an axis face, mn[i] or mx[i] was recovered
        # from the chamfer face points, which gives the correct original bounds.
        clip_pts = chamfer_face.points
        if len(clip_pts) < 3:
            return None
        # Compute clip point as centroid of clip face points
        cx = sum(float(p[0]) for p in clip_pts) / len(clip_pts)
        cy = sum(float(p[1]) for p in clip_pts) / len(clip_pts)
        cz = sum(float(p[2]) for p in clip_pts) / len(clip_pts)
        clip_point = (cx, cy, cz)

        clip_normal = tuple(float(c) for c in cn)

        # Determine keep side using the ORIGINAL box center
        box_center = ((mn[0] + mx[0]) / 2.0,
                      (mn[1] + mx[1]) / 2.0,
                      (mn[2] + mx[2]) / 2.0)
        n_dot_center = (clip_normal[0] * box_center[0] +
                        clip_normal[1] * box_center[1] +
                        clip_normal[2] * box_center[2])
        keep = "negative" if n_dot_center < chamfer_face.plane_d else "positive"

        return ChamferRec(
            min=tuple(float(c) for c in mn),
            max=tuple(float(c) for c in mx),
            material=mat,
            is_bevel=False,
            point=clip_point,
            normal=clip_normal,
            keep=keep,
        )
# ============================================================================

@dataclass
class StairsRec:
    """Result of successful stairs recognition."""
    width: float
    height: float
    count: int
    direction: str   # "n", "s", "e", "w"
    material: str
    step_depth: float = None   # If set and != width/count, emit step_depth= kwarg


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

        # Check if width equals step_depth * count (backwards-compatible form)
        # or if step_depth is independent (new form with step_depth= kwarg).
        # Either way, we accept — the difference is only in how we emit.
        recovered_step_depth = abs_avg_depth
        width_matches_default = abs(avg_width - abs_avg_depth * n) <= max(1.0, 0.01 * avg_width)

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
            step_depth=None if width_matches_default else recovered_step_depth,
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

    # Pre-compute recognize_box results AND materials for all solids.
    # Caching materials is critical for performance: _dominant_material
    # iterates over all sides of a solid, and without caching it gets
    # called O(n²) times in the BFS (605K calls for 185 solids = 86%
    # of runtime). With caching, it's called exactly n times.
    boxes_cache = [recognize_box(s) for s in solids]
    materials_cache = [_dominant_material(s.sides) for s in solids]

    # Build a spatial grid for fast adjacency queries.
    # Only build the grid for large maps where O(n²) BFS is too slow.
    # For small maps (< 500 solids), the grid overhead isn't worth it.
    from collections import deque
    use_grid = n >= 500
    GRID_CELL_SIZE = 512.0  # HU
    grid = {}  # (cell_x, cell_y, cell_z) → list of solid indices
    if use_grid:
        for idx, b in enumerate(boxes_cache):
            if b is None:
                continue
            # Insert solid into all cells its AABB overlaps
            cx_min = int(b.min[0] // GRID_CELL_SIZE)
            cx_max = int(b.max[0] // GRID_CELL_SIZE)
            cy_min = int(b.min[1] // GRID_CELL_SIZE)
            cy_max = int(b.max[1] // GRID_CELL_SIZE)
            cz_min = int(b.min[2] // GRID_CELL_SIZE)
            cz_max = int(b.max[2] // GRID_CELL_SIZE)
            for cx in range(cx_min, cx_max + 1):
                for cy in range(cy_min, cy_max + 1):
                    for cz in range(cz_min, cz_max + 1):
                        key = (cx, cy, cz)
                        if key not in grid:
                            grid[key] = []
                        grid[key].append(idx)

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
        seed_mat = materials_cache[i]

        # For each candidate step axis (X=0, Y=1), BFS to collect the run.
        best_group = None   # (indices, rec)
        for step_axis_idx in (0, 1):
            run = [i]
            run_set = {i}
            queue = deque([i])
            while queue:
                cur_idx = queue.popleft()
                cur_box = boxes_cache[cur_idx]
                # Use spatial grid for large maps, scan all for small
                if use_grid:
                    cx_min = int(cur_box.min[0] // GRID_CELL_SIZE) - 1
                    cx_max = int(cur_box.max[0] // GRID_CELL_SIZE) + 1
                    cy_min = int(cur_box.min[1] // GRID_CELL_SIZE) - 1
                    cy_max = int(cur_box.max[1] // GRID_CELL_SIZE) + 1
                    cz_min = int(cur_box.min[2] // GRID_CELL_SIZE) - 1
                    cz_max = int(cur_box.max[2] // GRID_CELL_SIZE) + 1
                    nearby = set()
                    for cx in range(cx_min, cx_max + 1):
                        for cy in range(cy_min, cy_max + 1):
                            for cz in range(cz_min, cz_max + 1):
                                nearby.update(grid.get((cx, cy, cz), []))
                    candidates = nearby
                else:
                    candidates = range(n)
                for j in candidates:
                    if j in run_set or consumed[j]:
                        continue
                    b = boxes_cache[j]
                    if b is None:
                        continue
                    if materials_cache[j] != seed_mat:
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
                    run_set.add(j)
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
        seed_mat = materials_cache[i]

        # BFS to find the connected component of unconsumed same-material
        # boxes that includes i. Hollow walls overlap (walls span the full
        # Z range, intersecting the floor), so we use transitive closure
        # to include e.g. ceiling via wall_n.
        component = _connected_component(i, solids, boxes_cache, consumed, seed_mat,
                                           materials_cache,
                                           grid if use_grid else None,
                                           GRID_CELL_SIZE if use_grid else 512.0,
                                           max_size=8)  # hollow groups are 5-6 elements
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

    Inlined for performance: avoids 6 min/max builtin calls per check
    (was 84.6M calls at 14.4s on ctf_turbine_d).
    """
    # Direct comparison instead of min/max calls
    # ox = min(b1.max[0], b2.max[0]) - max(b1.min[0], b2.min[0])
    b1x1, b1y1, b1z1 = b1.min[0], b1.min[1], b1.min[2]
    b1x2, b1y2, b1z2 = b1.max[0], b1.max[1], b1.max[2]
    b2x1, b2y1, b2z1 = b2.min[0], b2.min[1], b2.min[2]
    b2x2, b2y2, b2z2 = b2.max[0], b2.max[1], b2.max[2]
    # X overlap
    ox_hi = b1x2 if b1x2 < b2x2 else b2x2
    ox_lo = b1x1 if b1x1 > b2x1 else b2x1
    if ox_hi - ox_lo < -tol:
        return False
    # Y overlap
    oy_hi = b1y2 if b1y2 < b2y2 else b2y2
    oy_lo = b1y1 if b1y1 > b2y1 else b2y1
    if oy_hi - oy_lo < -tol:
        return False
    # Z overlap
    oz_hi = b1z2 if b1z2 < b2z2 else b2z2
    oz_lo = b1z1 if b1z1 > b2z1 else b2z1
    return oz_hi - oz_lo >= -tol


def _connected_component(start_idx: int, solids: list, boxes: list,
                          consumed: list, material: str,
                          materials_cache: list = None,
                          grid: dict = None,
                          grid_cell_size: float = 512.0,
                          max_size: int = 0) -> list:
    """BFS to find the connected component of `start_idx` among unconsumed
    same-material boxes.

    Adjacency = `_boxes_are_adjacent` (touch OR overlap).
    If materials_cache is provided, uses it instead of calling _dominant_material.
    If grid is provided, uses spatial grid for O(k) candidate lookup instead
    of scanning all n solids.
    If max_size > 0, stops the BFS early when the component exceeds max_size
    (returns the partial component — caller can check len and skip).
    """
    from collections import deque
    n = len(solids)
    visited = [False] * n
    queue = deque([start_idx])
    visited[start_idx] = True
    component = [start_idx]
    while queue:
        i = queue.popleft()
        # Determine candidate set
        if grid is not None and boxes[i] is not None:
            # Use spatial grid
            b = boxes[i]
            cx_min = int(b.min[0] // grid_cell_size) - 1
            cx_max = int(b.max[0] // grid_cell_size) + 1
            cy_min = int(b.min[1] // grid_cell_size) - 1
            cy_max = int(b.max[1] // grid_cell_size) + 1
            cz_min = int(b.min[2] // grid_cell_size) - 1
            cz_max = int(b.max[2] // grid_cell_size) + 1
            candidates = set()
            for cx in range(cx_min, cx_max + 1):
                for cy in range(cy_min, cy_max + 1):
                    for cz in range(cz_min, cz_max + 1):
                        candidates.update(grid.get((cx, cy, cz), []))
        else:
            # Fallback: scan all solids
            candidates = range(n)

        for j in candidates:
            if visited[j] or consumed[j]:
                continue
            # Use cached material if available
            if materials_cache is not None:
                mat_j = materials_cache[j]
            else:
                mat_j = _dominant_material(solids[j].sides)
            if mat_j != material:
                continue
            if boxes[j] is None:
                continue
            if _boxes_are_adjacent(boxes[i], boxes[j]):
                visited[j] = True
                component.append(j)
                queue.append(j)
                # Early exit: if component exceeds max_size, stop BFS
                if max_size > 0 and len(component) > max_size:
                    return component
    return component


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

@dataclass
class BoxCutter:
    """Axis-aligned box cutter (Phase 7b)."""
    min: tuple
    max: tuple
    material: str = "tools/toolsnodraw"


@dataclass
class BevelCutter:
    """Bevel_brush cutter (Phase 7c).

    The cutter is a beveled box — emitted as `bevel((min) (max), "edge", amount, "mat")`.
    """
    min: tuple
    max: tuple
    edge: str           # e.g. "top+north"
    amount: float
    material: str = "tools/toolsnodraw"


@dataclass
class ClipCutter:
    """Clip_brush cutter (Phase 7g).

    The cutter is a clipped box — emitted as `clip(ref("src"), point, normal, keep)`.
    """
    min: tuple
    max: tuple
    point: tuple        # point on the clip plane
    normal: tuple       # clip plane outward normal (cutter's outward normal)
    keep: str = "negative"
    material: str = "tools/toolsnodraw"


@dataclass
class AngledWallCutter:
    """Angled_wall cutter (Phase 7d).

    The cutter is a rotated box — emitted as `angled_wall((c), (w d h), angle, "axis", "mat")`.
    """
    center: tuple
    dimensions: tuple
    angle: float
    axis: str
    material: str = "tools/toolsnodraw"


@dataclass
class PrismCutter:
    """Prism cutter (Phase 7e).

    The cutter is an extruded polygon — emitted as `prism([(x y), ...], height, "axis", "mat")`.
    """
    profile: list       # list of (x, y) tuples in 2D (perpendicular plane)
    height: float
    axis: str
    material: str = "tools/toolsnodraw"


@dataclass
class CylinderCutter:
    """Cylinder cutter — emitted as `cylinder((cx cy cz), r, h, n, "axis", "mat")`."""
    center: tuple
    radius: float
    height: float
    segments: int
    axis: str
    material: str = "tools/toolsnodraw"


def _boxes_face_touch(b1, b2, tol: float = 1.0) -> bool:
    """True if two AABBs share a FACE (touch on exactly one axis, overlap on the other two).

    This is stricter than _boxes_are_adjacent (which also accepts overlaps).
    CSG subtract fragments share faces, not overlaps.
    """
    # Check each axis for face-touching (one box's max ≈ other's min)
    # while the other two axes must overlap
    for axis in range(3):
        a_max = b1.max[axis]
        a_min = b1.min[axis]
        b_max = b2.max[axis]
        b_min = b2.min[axis]
        # Check if they touch on this axis
        touches_pos = abs(a_max - b_min) < tol
        touches_neg = abs(b_max - a_min) < tol
        if touches_pos or touches_neg:
            # Check overlap on the other two axes
            other1 = (axis + 1) % 3
            other2 = (axis + 2) % 3
            ov1 = min(b1.max[other1], b2.max[other1]) - max(b1.min[other1], b2.min[other1])
            ov2 = min(b1.max[other2], b2.max[other2]) - max(b1.min[other2], b2.min[other2])
            if ov1 >= -tol and ov2 >= -tol:
                return True
    return False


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
        return []

    # Early exit: if the grid is too large, this approach won't work well.
    # Cap the total cell count to prevent pathological cases.
    # On decompiled maps, large connected groups produce huge grids (100k+ cells)
    # that take 100+ seconds to sweep. Skip gap decomposition for these — the
    # face-based cutter AABB fallback will handle non-box cutters, and for box
    # cutters the individual fragments will be emitted as boxes (less concise
    # but still geometrically correct).
    total_cells = nx * ny * nz
    if total_cells > 10_000:
        return []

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


def _cluster_plane_d_values(d_values: list, tol: float = 5.0,
                            expected_count: int = 2) -> list:
    """Cluster plane_d values to find the cutter wall planes.

    The cutter walls appear on multiple fragments at the same plane_d value
    (within numerical precision). Diagonal or corrupted faces appear at
    different plane_d values.

    Returns up to `expected_count` cluster averages. Prefers clusters with
    2+ members, but if there aren't enough multi-member clusters, includes
    singletons (sorted by distance to the nearest multi-member cluster, then
    by size).

    This handles the case where one wall of the cutter appears on only 1
    fragment (e.g., when the cutter is at the edge of the parent, one wall
    only touches 1 fragment). Without this, the wall would be dropped.
    """
    if not d_values:
        return []
    sorted_d = sorted(d_values)
    clusters = []
    current_cluster = [sorted_d[0]]
    for d in sorted_d[1:]:
        if abs(d - current_cluster[-1]) <= tol:
            current_cluster.append(d)
        else:
            clusters.append(current_cluster)
            current_cluster = [d]
    clusters.append(current_cluster)
    cluster_averages = [sum(c) / len(c) for c in clusters]

    # If we have enough multi-member clusters, return those
    multi_member = [avg for c, avg in zip(clusters, cluster_averages) if len(c) >= 2]
    if len(multi_member) >= expected_count:
        return multi_member[:expected_count]

    # Not enough multi-member clusters — include singletons
    # Sort all clusters by size (descending), then take the top `expected_count`
    all_clusters = list(zip(clusters, cluster_averages))
    all_clusters.sort(key=lambda x: len(x[0]), reverse=True)
    return [avg for _, avg in all_clusters[:expected_count]]


# Face-name lookup for bevel edge recovery.
_FACE_NAMES_BY_AXIS = {
    0: {1: 'east',  -1: 'west'},
    1: {1: 'north', -1: 'south'},
    2: {1: 'top',   -1: 'bottom'},
}


def _try_bevel_cutter(faces: list, gap_min: tuple, gap_max: tuple,
                      parent_min: tuple, parent_max: tuple):
    """Phase 7c: Classify a gap as a bevel cutter (1 face at 45°).

    The bevel cutter is a box with one edge chamfered at 45°. The gap AABB
    from _decompose_gaps only captures the axis-aligned part of the gap —
    the chamfer cuts into the parent wall, so the gap doesn't extend to
    the full cutter bounds on the chamfered axes.

    We recover the full cutter AABB by extending the gap AABB to the parent
    boundary on the chamfered axes. The chamfer is on the side where the
    gap DOESN'T reach the parent boundary.
    """
    boundary = _faces_adjacent_to_gap(faces, gap_min, gap_max)
    # Deduplicate opposite faces
    seen = set()
    unique_boundary = []
    for f in boundary:
        key = tuple(round(c, 2) for c in f.normal)
        neg_key = tuple(round(-c, 2) for c in f.normal)
        if key in seen or neg_key in seen:
            continue
        seen.add(key)
        unique_boundary.append(f)
    if len(unique_boundary) != 1:
        return None
    face = unique_boundary[0]
    normal = face.normal
    # The face normal here is the FRAGMENT's outward normal at the cavity
    # wall, which points INTO the cavity (opposite of the cutter's outward
    # normal). Negate to get the cutter's outward normal for edge recovery.
    cutter_normal = tuple(-c for c in normal)
    abs_n = [abs(c) for c in cutter_normal]
    non_zero = [(i, c) for i, c in enumerate(abs_n) if c > 0.1]
    if len(non_zero) != 2:
        return None
    (i, v1), (j, v2) = non_zero
    if abs(v1 - v2) > 0.15:
        return None  # not 45°

    # Use the cutter's outward normal (not the fragment's) for edge detection
    normal = cutter_normal

    # Determine which side of the parent the chamfer is on.
    # The gap doesn't reach the parent boundary on the chamfered side.
    # We also use the chamfer face's vertices to recover the cutter's
    # full bounds (the gap only captures the axis-aligned part).
    cutter_min = list(gap_min)
    cutter_max = list(gap_max)

    # Get the chamfer face's AABB to find the cutter's full bounds
    if face.points:
        face_xs = [float(p[0]) for p in face.points]
        face_ys = [float(p[1]) for p in face.points]
        face_zs = [float(p[2]) for p in face.points]
        face_min = [min(face_xs), min(face_ys), min(face_zs)]
        face_max = [max(face_xs), max(face_ys), max(face_zs)]
    else:
        face_min = list(gap_min)
        face_max = list(gap_max)

    # Axis i: chamfered — the cutter extends to the chamfer face's bound
    # on the chamfered side, NOT to the parent boundary.
    # The chamfer is on the max side if the face extends beyond gap_max,
    # OR if the gap doesn't reach parent_max (the chamfer is between gap and parent).
    if face_max[i] > gap_max[i] + 0.5:
        # Chamfer extends beyond gap → cutter extends to face bound
        cutter_max[i] = face_max[i]
        cutter_ni = 1
    elif face_min[i] < gap_min[i] - 0.5:
        cutter_min[i] = face_min[i]
        cutter_ni = -1
    elif abs(gap_max[i] - parent_max[i]) > 1.0 and abs(gap_min[i] - parent_min[i]) > 1.0:
        # Gap doesn't reach either parent boundary on this axis.
        # The chamfer is on the side where the face normal points.
        cutter_ni = 1 if normal[i] > 0 else -1
        # Don't extend the cutter — the gap already has the right bound
    elif abs(gap_max[i] - parent_max[i]) > 1.0:
        cutter_max[i] = parent_max[i]
        cutter_ni = 1
    elif abs(gap_min[i] - parent_min[i]) > 1.0:
        cutter_min[i] = parent_min[i]
        cutter_ni = -1
    else:
        cutter_ni = 1 if normal[i] > 0 else -1
        if cutter_ni > 0:
            cutter_max[i] = parent_max[i]
        else:
            cutter_min[i] = parent_min[i]
    # Axis j: chamfered
    if face_max[j] > gap_max[j] + 0.5:
        cutter_max[j] = face_max[j]
        cutter_nj = 1
    elif face_min[j] < gap_min[j] - 0.5:
        cutter_min[j] = face_min[j]
        cutter_nj = -1
    elif abs(gap_max[j] - parent_max[j]) > 1.0 and abs(gap_min[j] - parent_min[j]) > 1.0:
        cutter_nj = 1 if normal[j] > 0 else -1
    elif abs(gap_max[j] - parent_max[j]) > 1.0:
        cutter_max[j] = parent_max[j]
        cutter_nj = 1
    elif abs(gap_min[j] - parent_min[j]) > 1.0:
        cutter_min[j] = parent_min[j]
        cutter_nj = -1
    else:
        cutter_nj = 1 if normal[j] > 0 else -1
        if cutter_nj > 0:
            cutter_max[j] = parent_max[j]
        else:
            cutter_min[j] = parent_min[j]

    # Edge name from the chamfer direction (cutter's outward normal)
    f1 = _FACE_NAMES_BY_AXIS[i].get(cutter_ni, 'top')
    f2 = _FACE_NAMES_BY_AXIS[j].get(cutter_nj, 'north')
    edge = f"{f1}+{f2}"

    # Amount = distance from the cutter's chamfered corner to the shifted corner.
    # The chamfer face has 4 vertices: 2 at the cutter's boundary (un-shifted)
    # and 2 at the shifted position (inset by `amount`).
    # The cutter's boundary on axis i is cutter_max[i] (if chamfer on max side)
    # or cutter_min[i] (if chamfer on min side).
    # Amount = boundary_val - shifted_val (the difference between the
    # un-shifted and shifted vertices on the chamfered axis).
    cutter_face_i = cutter_max[i] if cutter_ni > 0 else cutter_min[i]
    cutter_face_j = cutter_max[j] if cutter_nj > 0 else cutter_min[j]
    if face.points:
        # Recover amount from the plane equation, not face vertices.
        # The fragment's non-axis face may NOT be the cutter's chamfer face
        # (it could be a face created by CSG triangulation), so vertex-based
        # amount recovery gives wrong results.
        #
        # The chamfer plane equation: n[i]*y + n[j]*z = d
        # The un-chamfered corner is at (cutter_face_i, cutter_face_j).
        # The chamfer plane passes through the shifted corner:
        #   (cutter_face_i - sign_i*amount, cutter_face_j - sign_j*amount)
        # So: n[i]*(cutter_face_i - sign_i*amount) + n[j]*(cutter_face_j - sign_j*amount) = d
        # → n[i]*cutter_face_i + n[j]*cutter_face_j - amount*(n[i]*sign_i + n[j]*sign_j) = d
        # → amount = (n[i]*cutter_face_i + n[j]*cutter_face_j - d) / (n[i]*sign_i + n[j]*sign_j)
        #
        # For 45° chamfer: n[i] = ±0.707, n[j] = ±0.707
        # n[i]*sign_i + n[j]*sign_j = 0.707 + 0.707 = 1.414 (= √2)
        # So: amount = (n[i]*cutter_face_i + n[j]*cutter_face_j - d) / √2
        #
        # But the face here is the FRAGMENT's face (inward normal), so we
        # need to use the CUTTER's outward normal (negated).
        # Also, the face's plane_d may use a different sign convention.
        # Use the approach from recognize_bevel: compute from face plane.
        import math
        # The face normal is the FRAGMENT's outward normal (points INTO cavity).
        # The cutter's outward normal is the NEGATIVE.
        # But the sign doesn't matter for the amount formula because we take abs.
        n_i = normal[i]
        n_j = normal[j]
        # Get the face plane_d
        if face.points:
            p = face.points[0]
            face_d = n_i * float(p[i]) + n_j * float(p[j])
        else:
            face_d = 0.0
        # Expected d if no chamfer (corner at cutter_face_i, cutter_face_j)
        expected_d = n_i * cutter_face_i + n_j * cutter_face_j
        # Amount = |expected_d - face_d| / |n_i|
        # The chamfer plane passes through singly-shifted corners:
        #   (face_i, face_j - amount) and (face_i - amount, face_j)
        # Both give: d = n_i*face_i + n_j*face_j - n_j*amount
        # So: expected_d - d = n_j * amount → amount = (expected_d - d) / |n_j|
        # For 45°: n_i = n_j, so dividing by either gives the same result.
        divisor = abs(n_i)
        if divisor > 1e-6:
            amount = abs(expected_d - face_d) / divisor
        else:
            amount = 16.0
        # Sanity: amount should be positive and reasonable
        if amount < 0.5:
            amount = 16.0
    else:
        amount = 16.0

    # Note: the bevel sanity check (amount > min_dim/2) is NOT applied here
    # because the gap AABB only captures the axis-aligned part of the cutter.
    # The bevel face extends beyond the gap AABB, so min_dim is too small.
    # The sanity check is only useful in the face_db path where the cutter
    # AABB is computed from ALL wall faces (including non-axis).

    return BevelCutter(min=tuple(cutter_min), max=tuple(cutter_max),
                       edge=edge, amount=amount)


def _try_clip_cutter(faces: list, gap_min: tuple, gap_max: tuple):
    """Phase 7g: Classify a gap as a clip cutter (1 face at any angle ≠ 45°)."""
    boundary = _faces_adjacent_to_gap(faces, gap_min, gap_max)
    # Deduplicate opposite faces (a clip produces 2 opposite non-axis faces)
    seen = set()
    unique_boundary = []
    for f in boundary:
        key = tuple(round(c, 2) for c in f.normal)
        neg_key = tuple(round(-c, 2) for c in f.normal)
        if key in seen or neg_key in seen:
            continue
        seen.add(key)
        unique_boundary.append(f)
    if len(unique_boundary) != 1:
        return None
    face = unique_boundary[0]
    normal = face.normal
    abs_n = [abs(c) for c in normal]
    non_zero = [(i, c) for i, c in enumerate(abs_n) if c > 0.1]
    # Note: 45° faces ARE accepted here. The bevel recognizer (_try_bevel_cutter)
    # is tried first and has a sanity check that rejects 45° faces with too-large
    # amounts (which are actually clip planes, not real chamfers).
    if face.points:
        p = face.points[0]
        point = (float(p[0]), float(p[1]), float(p[2]))
    else:
        point = (0.0, 0.0, 0.0)
    return ClipCutter(min=gap_min, max=gap_max, point=point,
                      normal=tuple(float(c) for c in normal))


def _try_angled_wall_cutter(faces: list, gap_min: tuple, gap_max: tuple,
                             fragments: list = None,
                             parent_min: tuple = None,
                             parent_max: tuple = None):
    """Phase 7d: Classify a gap as an angled_wall cutter (rotated box).

    An angled_wall cutter is a box rotated around one axis. The fragments
    have 4 non-axis wall faces forming 2 opposite perpendicular pairs.
    Dimensions recovered from clustered plane_d values; center from 2D
    linear system; cap extent from interior axis-aligned faces.
    """
    boundary = _faces_adjacent_to_gap(faces, gap_min, gap_max)
    if len(boundary) < 2:
        return None

    # Group faces by normal direction (collapse opposite pairs).
    # Tight tolerance (0.04) to distinguish cutter walls from "diagonal"
    # faces created by the fragmenter.
    direction_groups = {}
    for f in boundary:
        n = f.normal
        key = tuple(round(c, 2) for c in n)
        neg_key = tuple(round(-c, 2) for c in n)
        if f.points:
            p = f.points[0]
            d_val = sum(n[i] * float(p[i]) for i in range(3))
        else:
            continue

        matched_key = None
        matched_is_opposite = False
        for existing_key in direction_groups:
            if (abs(existing_key[0] - key[0]) < 0.04 and
                abs(existing_key[1] - key[1]) < 0.04 and
                abs(existing_key[2] - key[2]) < 0.04):
                matched_key = existing_key
                matched_is_opposite = False
                break
            if (abs(existing_key[0] - neg_key[0]) < 0.04 and
                abs(existing_key[1] - neg_key[1]) < 0.04 and
                abs(existing_key[2] - neg_key[2]) < 0.04):
                matched_key = existing_key
                matched_is_opposite = True
                break

        if matched_key is None:
            direction_groups[key] = {
                'normal': n, 'd_values': [d_val], 'faces': [f]
            }
        else:
            entry = direction_groups[matched_key]
            effective_d = -d_val if matched_is_opposite else d_val
            entry['d_values'].append(effective_d)
            entry['faces'].append(f)

    if len(direction_groups) < 2:
        return None

    # Cluster d_values to find the 2 cutter walls per direction
    for entry in direction_groups.values():
        entry['wall_d_values'] = _cluster_plane_d_values(entry['d_values'])

    # Find a pair of perpendicular directions sharing a common zero-axis
    directions = list(direction_groups.values())
    chosen_pair = None
    for i in range(len(directions)):
        for j in range(i + 1, len(directions)):
            ni = directions[i]['normal']
            nj = directions[j]['normal']
            dot = sum(a * b for a, b in zip(ni, nj))
            if abs(dot) > 0.05:
                continue
            zero_axes_i = set(k for k, c in enumerate(ni) if abs(c) < 0.05)
            zero_axes_j = set(k for k, c in enumerate(nj) if abs(c) < 0.05)
            common_zero = zero_axes_i & zero_axes_j
            if len(common_zero) != 1:
                continue
            if len(directions[i]['wall_d_values']) < 2 or len(directions[j]['wall_d_values']) < 2:
                continue
            chosen_pair = (directions[i], directions[j], common_zero.pop())
            break
        if chosen_pair:
            break

    if chosen_pair is None:
        return None

    dir1, dir2, rot_axis_idx = chosen_pair
    rot_axis = 'xyz'[rot_axis_idx]

    # Pick +X wall direction (larger |x| component, positive sign)
    if rot_axis_idx == 0:
        ref_axis = 1
    else:
        ref_axis = 0

    if abs(dir1['normal'][ref_axis]) < abs(dir2['normal'][ref_axis]):
        dir1, dir2 = dir2, dir1

    n1 = dir1['normal']
    n2 = dir2['normal']
    d1_values = sorted(dir1['wall_d_values'])
    d2_values = sorted(dir2['wall_d_values'])
    d1_min, d1_max = d1_values[0], d1_values[-1]
    d2_min, d2_max = d2_values[0], d2_values[-1]

    # Ensure n1 has positive component along ref_axis
    if n1[ref_axis] < 0:
        n1 = tuple(-c for c in n1)
        d1_min, d1_max = -d1_max, -d1_min

    # Compute n2 canonically from n1 (perpendicular, rotated +90°)
    if rot_axis_idx == 2:
        n2_canonical = (-n1[1], n1[0], 0)
    elif rot_axis_idx == 0:
        n2_canonical = (0, -n1[2], n1[1])
    else:
        n2_canonical = (n1[2], 0, -n1[0])

    dot_n2 = sum(a * b for a, b in zip(n2, n2_canonical))
    if dot_n2 < 0:
        d2_min, d2_max = -d2_max, -d2_min
    n2 = n2_canonical

    # Recover angle from n1
    if rot_axis_idx == 2:
        angle = math.degrees(math.atan2(n1[1], n1[0]))
    elif rot_axis_idx == 0:
        angle = math.degrees(math.atan2(n1[2], n1[1]))
    else:
        angle = math.degrees(math.atan2(-n1[2], n1[0]))

    while angle <= -90.0:
        angle += 180.0
    while angle > 90.0:
        angle -= 180.0

    if abs(angle) < 0.5:
        return None  # axis-aligned → just a box

    w_along_n1 = d1_max - d1_min
    d_along_n2 = d2_max - d2_min

    # Recover cap planes (interior axis-aligned faces along rot_axis)
    cap_planes = []
    if fragments is not None:
        for frag in fragments:
            if not hasattr(frag, 'sides') or not frag.sides:
                continue
            frag_faces = _group_sides_into_faces(frag.sides)
            for f in frag_faces:
                ax = _axis_of_normal(f.normal)
                if ax is None:
                    continue
                axis_idx = _axis_index_of(ax)
                if axis_idx != rot_axis_idx:
                    continue
                if not f.points:
                    continue
                p = f.points[0]
                d_val = float(p[axis_idx])
                if parent_min is not None and parent_max is not None:
                    if (abs(d_val - parent_min[axis_idx]) < 1.0 or
                        abs(d_val - parent_max[axis_idx]) < 1.0):
                        continue
                cap_planes.append(d_val)

    if not cap_planes:
        return None

    cap_min_d = min(cap_planes)
    cap_max_d = max(cap_planes)
    cap_extent = cap_max_d - cap_min_d

    # Recover center by solving 2D linear system
    c1 = (d1_min + d1_max) / 2
    c2 = (d2_min + d2_max) / 2
    c_axis = (cap_min_d + cap_max_d) / 2

    other_axes = [i for i in range(3) if i != rot_axis_idx]
    a_idx, b_idx = other_axes[0], other_axes[1]
    det = n1[a_idx] * n2[b_idx] - n1[b_idx] * n2[a_idx]
    if abs(det) < 1e-6:
        return None
    center_a = (c1 * n2[b_idx] - n1[b_idx] * c2) / det
    center_b = (n1[a_idx] * c2 - c1 * n2[a_idx]) / det

    center = [0.0, 0.0, 0.0]
    center[a_idx] = center_a
    center[b_idx] = center_b
    center[rot_axis_idx] = c_axis

    if rot_axis_idx == 2:
        w, d, h = w_along_n1, d_along_n2, cap_extent
    elif rot_axis_idx == 0:
        w, d, h = cap_extent, w_along_n1, d_along_n2
    else:
        w, d, h = w_along_n1, cap_extent, d_along_n2

    dimensions = (w, d, h)
    if min(dimensions) < 1.0:
        return None

    return AngledWallCutter(
        center=tuple(center),
        dimensions=dimensions,
        angle=angle,
        axis=rot_axis,
    )


CYL_MIN_SEGMENTS = 8
CYL_MAX_SEGMENTS = 32
CYL_ANGLE_TOL_DEG = 12.0
CYL_CHORD_TOL_FRAC = 0.04
CYL_CHORD_TOL_ABS = 1.0


def _cylinder_axis_candidates(non_axis_faces):
    """Group non-axis faces by their common zero-axis (cylinder axis candidate).

    Returns a dict: axis_idx -> list of faces that share that zero-axis.
    A face is included if its normal has near-zero component on that axis
    (i.e., the face is perpendicular to that axis direction, as cylinder
    side faces are).
    """
    by_axis = {0: [], 1: [], 2: []}
    for f in non_axis_faces:
        n = f.normal
        for axis_idx in range(3):
            if abs(n[axis_idx]) < 0.05:
                by_axis[axis_idx].append(f)
    return by_axis


def _cylinder_cluster_dedup(boundary, parent_min, parent_max, est_center=None):
    """Deduplicate boundary faces and return (outward_normal, plane_d) tuples
    for the cylinder side faces.

    Uses sign-canonical dedup, then for each canonical direction, picks the
    LARGEST d as "direct" (at angle θ) and the SMALLEST d as "flipped"
    (at angle θ+180°). Extra entries (3rd, 4th, etc.) are skipped — they're
    duplicates from multi-cylinder scenarios (handled separately).

    For multi-cylinder scenarios, each canonical direction may have more
    than 2 entries (2 per cylinder). This function picks only the top 2,
    which works for single-cylinder cases and the "first cylinder" of a
    multi-cylinder scenario. The multi-cluster function handles the rest.
    """
    # Step 1: Sign-canonical dedup (keep ALL unique planes)
    canonical = {}
    for f in boundary:
        n = f.normal
        if not f.points:
            continue
        p = f.points[0]
        d = sum(n[i] * float(p[i]) for i in range(3))
        sign = 1.0
        for c in n:
            if abs(c) > 1e-6:
                sign = 1.0 if c > 0 else -1.0
                break
        cn = tuple(round(c * sign, 1) for c in n)
        cd_val = round(d * sign, 1)
        key = (cn, cd_val)
        if key not in canonical:
            canonical[key] = (tuple(c * sign for c in n), d * sign)

    # Step 2: Group by canonical direction
    by_direction = {}
    for (cn, cd_val), (canon_n, canon_d) in canonical.items():
        if cn not in by_direction:
            by_direction[cn] = []
        by_direction[cn].append((canon_d, canon_n))

    # Step 3: For each canonical direction, sort entries by d (descending).
    # Pick the LARGEST d as "direct" and the SMALLEST d as "flipped".
    # This is robust to uneven entry counts (e.g., after RANSAC inlier removal).
    result = []
    for cn, entries in by_direction.items():
        entries.sort(key=lambda x: -x[0])  # sort by d descending
        if len(entries) >= 1:
            # Direct entry (largest d): emit at angle θ
            canon_d, canon_n = entries[0]
            result.append((canon_n, canon_d))
        if len(entries) >= 2:
            # Flipped entry (smallest d): emit at angle θ+180°
            canon_d, canon_n = entries[-1]
            result.append((tuple(-c for c in canon_n), -canon_d))

    return result


def _cylinder_fit_subset(items, perp_axes, N, math, np):
    """Try to fit a cylinder model to a subset of (normal, plane_d) items.

    Returns (cx, cy, s_chord, residual_max, r_tol) if the fit succeeds,
    or None if it fails.
    """
    if len(items) < N:
        return None
    A = np.zeros((N, 3))
    b = np.zeros(N)
    for i, (n, d) in enumerate(items[:N]):
        A[i, 0] = n[perp_axes[0]]
        A[i, 1] = n[perp_axes[1]]
        A[i, 2] = 1.0
        b[i] = d
    sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    cx, cy, s_chord = sol
    r_chord = abs(s_chord)
    if r_chord < 1.0:
        return None
    predicted = A @ sol
    residual_errs = np.abs(predicted - b)
    r_tol = max(CYL_CHORD_TOL_ABS, CYL_CHORD_TOL_FRAC * r_chord)
    residual_max = float(np.max(residual_errs))
    if residual_max > r_tol:
        return None
    return (float(cx), float(cy), float(r_chord), residual_max, r_tol)


def _try_cylinder_multi_cluster(axis_faces, axis_idx, perp_axes, axis_name,
                                  parent_min, parent_max,
                                  cutter_min, cutter_max, interior_axis_faces,
                                  math, np):
    """Try to fit a cylinder by clustering d values per angle.

    Works at the sign-canonical face level: groups faces by canonical
    direction, then for each direction tries each unique d value.
    Builds a subset by picking one d value per direction, checking
    angular spacing and LS fit.
    """
    # Sign-canonical dedup (keep ALL unique planes)
    canonical = {}
    for f in axis_faces:
        n = f.normal
        if not f.points:
            continue
        p = f.points[0]
        d = sum(n[i] * float(p[i]) for i in range(3))
        sign = 1.0
        for c in n:
            if abs(c) > 1e-6:
                sign = 1.0 if c > 0 else -1.0
                break
        cn = tuple(round(c * sign, 1) for c in n)
        cd_val = round(d * sign, 1)
        key = (cn, cd_val)
        if key not in canonical:
            canonical[key] = (tuple(c * sign for c in n), d * sign)

    # Group by canonical direction
    by_direction = {}
    for (cn, cd_val), (canon_n, canon_d) in canonical.items():
        if cn not in by_direction:
            by_direction[cn] = []
        by_direction[cn].append((canon_d, canon_n))

    if len(by_direction) < CYL_MIN_SEGMENTS // 2:
        return None  # need at least 4 canonical directions (for N=8)

    # For each direction, sort entries by d (descending)
    for cn in by_direction:
        by_direction[cn].sort(key=lambda x: -x[0])

    # Pair entries: for each direction, pair the largest d (direct) with the
    # smallest d (flipped) from the SAME cylinder. The key invariant:
    # d_direct - d_flipped = 2*s (constant across all directions for the same cylinder).
    # We try different pairings and pick the one with the most consistent d_diff.

    # For 2 cylinders, there are 4 entries per direction. We pair them as:
    # (largest, smallest) and (second, third) — the "extreme" pairing.
    # The d_diff for pair (i, j) is d[i] - d[j].
    # For the correct pairing, d_diff should be the same (~2*s) for all directions.

    # Strategy: compute d_diff for the "extreme" pairing (largest+smallest) per direction.
    # If d_diff is consistent (within tolerance), use this pairing.
    # Otherwise, try other pairings.

    # For now, try ALL possible pairings (brute force for small number of entries).
    # For k entries per direction, there are k//2 pairs. We try each combination.
    # But this is exponential. Instead, use a greedy approach:
    # 1. Pick the first direction's pairing
    # 2. For subsequent directions, find the pairing with the closest d_diff

    max_entries = max(len(entries) for entries in by_direction.values())

    # Try each possible d_diff (2*s) value
    # Collect all possible d_diff values from the first direction
    first_cn = sorted(by_direction.keys())[0]
    first_entries = by_direction[first_cn]
    possible_pairings = []
    for i in range(len(first_entries)):
        for j in range(i + 1, len(first_entries)):
            d_diff = first_entries[i][0] - first_entries[j][0]
            if d_diff > 1.0:  # s must be positive and non-trivial
                possible_pairings.append((d_diff, i, j))

    best_result = None

    # For each d_diff, try both "largest |d| sum" and "smallest |d| sum" assignments
    for d_diff, _, _ in sorted(possible_pairings, key=lambda x: abs(x[0])):
        s_estimate = d_diff / 2
        if s_estimate < 1.0:
            continue

        # For each direction, find all valid pairs with d_diff close to target
        direction_list = sorted(by_direction.keys())
        valid_pairs_per_dir = []
        for cn in direction_list:
            entries = by_direction[cn]
            valid = []
            for i in range(len(entries)):
                for j in range(i + 1, len(entries)):
                    dd = entries[i][0] - entries[j][0]
                    if abs(dd - d_diff) < max(d_diff * 0.2, 5.0):
                        d_sum = abs(entries[i][0]) + abs(entries[j][0])
                        valid.append((i, j, d_sum))
            valid_pairs_per_dir.append(valid)

        # Try both "largest d_sum" and "smallest d_sum" per direction
        for prefer_large in [True, False]:
            subset = []
            for cn, valid in zip(direction_list, valid_pairs_per_dir):
                if not valid:
                    continue
                if prefer_large:
                    best = max(valid, key=lambda x: x[2])
                else:
                    best = min(valid, key=lambda x: x[2])
                i, j, _ = best
                entries = by_direction[cn]
                d_direct, n_direct = entries[i]
                d_flipped, n_flipped = entries[j]
                subset.append((n_direct, d_direct))
                subset.append((tuple(-c for c in n_flipped), -d_flipped))

            if len(subset) < CYL_MIN_SEGMENTS:
                continue

            # Check angular spacing
            normals = [it[0] for it in subset]
            ok, angles, N = _cylinder_try_spacing(normals, perp_axes)
            if not ok:
                chosen, N = _cylinder_remove_outliers(subset, perp_axes)
                if chosen is None:
                    continue
                subset = chosen
                normals = [it[0] for it in subset]

            # LS fit
            fit = _cylinder_fit_subset(subset, perp_axes, N, math, np)
            if fit is None:
                continue

            cx, cy, r_chord, residual_max, r_tol = fit
            R = r_chord / math.cos(math.pi / N)
            if R < 1.0:
                continue

            # Height
            cap_axis_vals = []
            if interior_axis_faces is not None:
                gap_axis = _faces_adjacent_to_gap(interior_axis_faces, cutter_min, cutter_max)
                for f in gap_axis:
                    ax = _axis_of_normal(f.normal)
                    if ax is None:
                        continue
                    if _axis_index_of(ax) != axis_idx:
                        continue
                    if not f.points:
                        continue
                    cap_axis_vals.append(float(f.points[0][axis_idx]))
            if len(cap_axis_vals) >= 2:
                z_lo, z_hi = min(cap_axis_vals), max(cap_axis_vals)
                height = z_hi - z_lo
            else:
                height = cutter_max[axis_idx] - cutter_min[axis_idx]
                z_lo = cutter_min[axis_idx]
            if height < 1.0:
                continue

            emit_center = [0.0, 0.0, 0.0]
            emit_center[perp_axes[0]] = cx
            emit_center[perp_axes[1]] = cy
            emit_center[axis_idx] = z_lo
            emit_center = [0.0 if abs(c) < 1e-9 else c for c in emit_center]

            result = {
                'cx': float(cx),
                'cy': float(cy),
                'r_chord': float(r_chord),
                'R': float(R),
                'N': N,
                'residual_max': residual_max,
                'cutter': CylinderCutter(
                    center=tuple(emit_center),
                    radius=float(R),
                    height=float(height),
                    segments=N,
                    axis=axis_name,
                ),
            }
            if best_result is None or result['residual_max'] < best_result['residual_max']:
                best_result = result

    return best_result


def _cylinder_try_spacing(normals, perp_axes, N=None):
    """Check if `normals` are evenly spaced around their perpendicular plane.

    Returns (True, sorted_angles, N) if spacing matches 2π/N for some N.
    If N is None, tries all valid N values from CYL_MIN_SEGMENTS to
    CYL_MAX_SEGMENTS (clamped to len(normals)) and returns the first
    that matches.
    """
    import math
    n_count = len(normals)
    if N is None:
        # Try all valid N values, largest first (more specific = better fit)
        candidate_Ns = range(min(n_count, CYL_MAX_SEGMENTS),
                            CYL_MIN_SEGMENTS - 1, -1)
    else:
        candidate_Ns = [N]

    angles = [math.atan2(n[perp_axes[1]], n[perp_axes[0]]) for n in normals]
    angles_norm = sorted(a % (2 * math.pi) for a in angles)
    angle_tol = math.radians(CYL_ANGLE_TOL_DEG)

    for try_N in candidate_Ns:
        if try_N < CYL_MIN_SEGMENTS or try_N > CYL_MAX_SEGMENTS:
            continue
        if try_N > n_count:
            continue
        expected_spacing = 2 * math.pi / try_N
        # Check if the angles can form a regular N-gon.
        # We need to find N angles out of n_count that are evenly spaced.
        # For try_N == n_count, just check consecutive differences.
        if try_N == n_count:
            ok = True
            for i in range(try_N):
                a1 = angles_norm[i]
                a2 = angles_norm[(i + 1) % try_N]
                diff = (a2 - a1) % (2 * math.pi)
                if abs(diff - expected_spacing) > angle_tol:
                    ok = False
                    break
            if ok:
                return (True, angles_norm, try_N)
        else:
            # For try_N < n_count, we need to find a subset. This is handled
            # by _cylinder_remove_outliers. Skip here.
            continue
    return (False, angles_norm, N if N else n_count)


def _cylinder_remove_outliers(boundary_items, perp_axes, target_N=None,
                               est_center_3d=None, parent_min=None, parent_max=None):
    """Greedy outlier removal: try to find a subset of boundary items that
    form a regular angular spacing pattern AND have a consistent LS fit.

    `boundary_items` is a list of (normal, plane_d) tuples.

    Returns (subset, N) if a valid subset is found, else (None, 0).

    Tries largest N first (more specific). For each candidate N, tries
    multiple starting points and validates each subset with an LS fit
    (residual must be within tolerance).
    """
    import math
    import numpy as np
    if len(boundary_items) < CYL_MIN_SEGMENTS:
        return None, 0

    # Sort by angle to make outlier removal easier
    items_with_angle = []
    for n, d in boundary_items:
        ang = math.atan2(n[perp_axes[1]], n[perp_axes[0]]) % (2 * math.pi)
        items_with_angle.append((ang, n, d))
    items_with_angle.sort()

    # Try each candidate N, LARGEST first (more specific = better fit)
    max_N = min(len(boundary_items), CYL_MAX_SEGMENTS)
    if target_N is None:
        candidate_Ns = range(max_N, CYL_MIN_SEGMENTS - 1, -1)
    else:
        candidate_Ns = [target_N]

    best_subset = None
    best_N = 0
    best_residual = float('inf')

    for N in candidate_Ns:
        if N < CYL_MIN_SEGMENTS or N > CYL_MAX_SEGMENTS:
            continue
        if N > len(boundary_items):
            continue
        expected_spacing = 2 * math.pi / N
        angle_tol = math.radians(CYL_ANGLE_TOL_DEG)

        # For each starting face, greedily pick N faces with angles matching
        # the expected spacing pattern.
        for start_idx in range(len(items_with_angle)):
            picked = [(items_with_angle[start_idx][1], items_with_angle[start_idx][2])]
            picked_angles = [items_with_angle[start_idx][0]]
            for k in range(1, N):
                expected_ang = (picked_angles[0] + k * expected_spacing) % (2 * math.pi)
                best = None
                best_diff = float('inf')
                for j in range(len(items_with_angle)):
                    if j == start_idx:
                        continue
                    ang = items_with_angle[j][0]
                    diff = abs((ang - expected_ang + math.pi) % (2 * math.pi) - math.pi)
                    if diff < angle_tol and diff < best_diff:
                        if any(abs(ang - pa) < 1e-6 for pa in picked_angles):
                            continue
                        best = j
                        best_diff = diff
                if best is None:
                    break
                picked.append((items_with_angle[best][1], items_with_angle[best][2]))
                picked_angles.append(items_with_angle[best][0])
            if len(picked) == N:
                # Validate with LS fit
                A = np.zeros((N, 3))
                b = np.zeros(N)
                for i, (n, d) in enumerate(picked):
                    A[i, 0] = n[perp_axes[0]]
                    A[i, 1] = n[perp_axes[1]]
                    A[i, 2] = 1.0
                    b[i] = d
                sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
                r_chord = abs(sol[2])
                if r_chord < 1.0:
                    continue
                predicted = A @ sol
                residual_errs = np.abs(predicted - b)
                r_tol = max(CYL_CHORD_TOL_ABS, CYL_CHORD_TOL_FRAC * r_chord)
                residual_max = float(np.max(residual_errs))
                if residual_max > r_tol:
                    continue
                # This subset is valid — prefer larger N and lower residual
                if best_subset is None or N > best_N or (N == best_N and residual_max < best_residual):
                    best_subset = picked
                    best_N = N
                    best_residual = residual_max

    if best_subset is not None:
        return best_subset, best_N
    return None, 0


def _try_cylinder_cutter(non_axis_faces, gap_min, gap_max,
                          fragments=None, parent_min=None, parent_max=None,
                          interior_axis_faces=None):
    """Try to classify the gap as one or more cylinder cutters.

    A cylinder cutter produces N radial chord planes on the fragments
    (N = segments, typically 8/12/16), evenly spaced around a common axis.
    Each plane is shared by multiple fragments, so dedup is required.

    Multi-cylinder support: uses RANSAC-style iterative extraction.
    Fits one cylinder, identifies inlier faces (low residual), removes
    them, and repeats. Returns a list of CylinderCutter instances.

    Returns:
        list[CylinderCutter] — possibly empty if no cylinder fits.
    """
    import math
    import numpy as np

    if len(non_axis_faces) < CYL_MIN_SEGMENTS:
        return []

    # Compute the cutter AABB. Use the cavity-walls approach first (filters
    # out parent wall vertices that would make the AABB too large), then
    # fall back to the simple vertex-AABB approach.
    if fragments is not None and parent_min is not None and parent_max is not None:
        cutter_aabb = _compute_cutter_aabb_from_cavity_walls(
            fragments, parent_min, parent_max, non_axis_faces)
    else:
        cutter_aabb = _compute_cutter_aabb_from_faces(non_axis_faces)
    if cutter_aabb is None:
        return []
    cutter_min, cutter_max = cutter_aabb

    # Use ALL non-axis faces (no gap filter). The dedup + angular check
    # will reject non-cylinder configurations.
    boundary = list(non_axis_faces)

    # Group by axis candidate
    by_axis = _cylinder_axis_candidates(boundary)

    # Parent center (used as initial est_center for the first cylinder)
    parent_center_3d = ((parent_min[0] + parent_max[0]) / 2,
                        (parent_min[1] + parent_max[1]) / 2,
                        (parent_min[2] + parent_max[2]) / 2) if parent_min else (0, 0, 0)
    # Cutter AABB midpoint (alternative est_center)
    cutter_center_3d = ((cutter_min[0] + cutter_max[0]) / 2,
                        (cutter_min[1] + cutter_max[1]) / 2,
                        (cutter_min[2] + cutter_max[2]) / 2) if cutter_aabb else None

    all_cutters = []

    # Try each candidate axis (the one with most faces first)
    tried_axes = sorted(by_axis.keys(), key=lambda a: -len(by_axis[a]))
    for axis_idx in tried_axes:
        axis_faces = by_axis[axis_idx]
        if len(axis_faces) < CYL_MIN_SEGMENTS:
            continue
        axis_name = 'xyz'[axis_idx]
        perp_axes = [i for i in range(3) if i != axis_idx]

        # RANSAC: iteratively extract cylinders from the remaining faces
        remaining = list(axis_faces)
        while len(remaining) >= CYL_MIN_SEGMENTS:
            # Try fitting with parent center first, then cutter AABB center
            best_result = None
            candidate_centers = [parent_center_3d]
            if cutter_center_3d is not None and any(
                abs(cutter_center_3d[i] - parent_center_3d[i]) > 1.0 for i in range(3)
            ):
                candidate_centers.append(cutter_center_3d)

            # If we already found a cylinder, add the reflected center as a
            # candidate — for symmetric layouts, the second cylinder is at
            # 2*parent_center - first_cylinder_center.
            if all_cutters:
                last_cutter = all_cutters[-1]
                reflected_center = tuple(
                    2 * parent_center_3d[i] - last_cutter.center[i]
                    for i in range(3)
                )
                candidate_centers.append(reflected_center)

            for est_center_3d in candidate_centers:
                result = _try_cylinder_with_center(
                    remaining, axis_idx, perp_axes, axis_name,
                    est_center_3d, parent_min, parent_max,
                    cutter_min, cutter_max, interior_axis_faces,
                    math, np)

                # If direct fit failed, try multi-cylinder clustering:
                # group deduped entries by angle and try fitting each cluster
                if result is None:
                    result = _try_cylinder_multi_cluster(
                        remaining, axis_idx, perp_axes, axis_name,
                        parent_min, parent_max,
                        cutter_min, cutter_max, interior_axis_faces,
                        math, np)

                if result is not None:
                    # Refine: use the fit's estimated center, re-dedup, re-fit
                    fit_cx = result['cx']
                    fit_cy = result['cy']
                    refined_center = [0.0, 0.0, 0.0]
                    refined_center[perp_axes[0]] = fit_cx
                    refined_center[perp_axes[1]] = fit_cy
                    refined_center[axis_idx] = est_center_3d[axis_idx]
                    refined_center = tuple(refined_center)
                    if (abs(refined_center[0] - est_center_3d[0]) > 1.0 or
                        abs(refined_center[1] - est_center_3d[1]) > 1.0 or
                        abs(refined_center[2] - est_center_3d[2]) > 1.0):
                        refined_result = _try_cylinder_with_center(
                            remaining, axis_idx, perp_axes, axis_name,
                            refined_center, parent_min, parent_max,
                            cutter_min, cutter_max, interior_axis_faces,
                            math, np)
                        if refined_result is not None and (
                            best_result is None or
                            refined_result['residual_max'] < best_result['residual_max']
                        ):
                            best_result = refined_result
                    if best_result is None:
                        best_result = result
                    elif result['residual_max'] < best_result['residual_max']:
                        best_result = result

            if best_result is None:
                # Can't fit a cylinder to the remaining faces — stop
                break


            # Identify inliers: faces whose plane_d matches the fitted model
            # AND whose spatial location is near the fitted cylinder.
            # The spatial check is needed because at certain angles, two
            # cylinders at different centers can produce the same plane_d
            # (when n·(c2-c1) = 0, i.e., n is perpendicular to c2-c1).
            # In that case, we use the face's vertex centroid to determine
            # which cylinder it belongs to.
            cx = best_result['cx']
            cy = best_result['cy']
            s_chord = best_result['r_chord']
            N = best_result['N']
            R = best_result['R']
            r_tol = max(CYL_CHORD_TOL_ABS, CYL_CHORD_TOL_FRAC * s_chord)
            # Spatial tolerance: 2*R (faces within 2 radii of center are inliers)
            spatial_tol = max(R * 2.0, 32.0)

            inliers = []
            outliers = []
            for f in remaining:
                n = f.normal
                if not f.points:
                    outliers.append(f)
                    continue
                p = f.points[0]
                d = sum(n[i] * float(p[i]) for i in range(3))

                # Sign-canonicalize: flip so first non-zero component is positive
                sign = 1.0
                for c in n:
                    if abs(c) > 1e-6:
                        sign = 1.0 if c > 0 else -1.0
                        break
                n_canon = tuple(c * sign for c in n)
                d_canon = d * sign

                # Check if plane_d matches the fitted model (either sign)
                predicted_pos = n_canon[perp_axes[0]] * cx + n_canon[perp_axes[1]] * cy + s_chord
                predicted_neg = n_canon[perp_axes[0]] * cx + n_canon[perp_axes[1]] * cy - s_chord
                resid_pos = abs(predicted_pos - d_canon)
                resid_neg = abs(predicted_neg - d_canon)
                resid = min(resid_pos, resid_neg)

                if resid <= r_tol:
                    # Plane_d matches — but check if the face is SPATIALLY
                    # near this cylinder. Two cylinders at different centers
                    # can produce the same plane_d at certain angles (when
                    # n is perpendicular to c2-c1). Use the face's vertex
                    # centroid to disambiguate.
                    if f.points:
                        # Compute centroid of face vertices in the perp plane
                        pts = f.points
                        cent_x = sum(float(p[perp_axes[0]]) for p in pts) / len(pts)
                        cent_y = sum(float(p[perp_axes[1]]) for p in pts) / len(pts)
                        dist = math.sqrt((cent_x - cx)**2 + (cent_y - cy)**2)
                        if dist > spatial_tol:
                            # Face is too far from this cylinder — it belongs
                            # to a different cylinder
                            outliers.append(f)
                            continue
                    inliers.append(f)
                else:
                    outliers.append(f)

            if len(inliers) < CYL_MIN_SEGMENTS:
                # Not enough inliers — stop
                break

            all_cutters.append(best_result['cutter'])
            remaining = outliers

    return all_cutters


def _try_cylinder_with_center(axis_faces, axis_idx, perp_axes, axis_name,
                                est_center_3d, parent_min, parent_max,
                                cutter_min, cutter_max, interior_axis_faces,
                                math, np):
    """Try to fit a cylinder using the given est_center for dedup.

    Returns a dict with the fit results, or None if the fit fails.
    """
    # Dedup by normal direction (using est_center to detect storage direction)
    deduped = _cylinder_cluster_dedup(axis_faces, parent_min, parent_max,
                                        est_center=est_center_3d)
    if len(deduped) < CYL_MIN_SEGMENTS:
        return None

    normals = [it[0] for it in deduped]
    plane_ds = [it[1] for it in deduped]

    # Try direct angular spacing check first
    ok, angles, N = _cylinder_try_spacing(normals, perp_axes)
    if ok:
        chosen_items = list(zip(normals, plane_ds))
    else:
        chosen_items, N = _cylinder_remove_outliers(deduped, perp_axes)
        if chosen_items is None:
            return None
        normals = [it[0] for it in chosen_items]
        plane_ds = [it[1] for it in chosen_items]

    # Least-squares: n_i · c_perp + s_chord = d_i
    A = np.zeros((N, 3))
    b = np.zeros(N)
    for i, (n, d) in enumerate(zip(normals, plane_ds)):
        A[i, 0] = n[perp_axes[0]]
        A[i, 1] = n[perp_axes[1]]
        A[i, 2] = 1.0
        b[i] = d
    sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    cx, cy, s_chord = sol
    r_chord = abs(s_chord)
    if r_chord < 1.0:
        return None

    # Residual consistency check
    predicted = A @ sol
    residual_errs = np.abs(predicted - b)
    r_tol = max(CYL_CHORD_TOL_ABS, CYL_CHORD_TOL_FRAC * r_chord)
    residual_max = float(np.max(residual_errs))
    if residual_max > r_tol:
        # Multi-cylinder case: the chosen items might mix cylinders.
        # Try grouping items by their d value at each angle and fitting
        # each group separately.
        return None

    # Cylinder radius: R = r_chord / cos(π/N)
    R = r_chord / math.cos(math.pi / N)
    if R < 1.0:
        return None

    # Height from cap planes or cutter AABB fallback
    cap_axis_vals = []
    if interior_axis_faces is not None:
        gap_axis = _faces_adjacent_to_gap(interior_axis_faces, cutter_min, cutter_max)
        for f in gap_axis:
            ax = _axis_of_normal(f.normal)
            if ax is None:
                continue
            if _axis_index_of(ax) != axis_idx:
                continue
            if not f.points:
                continue
            cap_axis_vals.append(float(f.points[0][axis_idx]))
    if len(cap_axis_vals) >= 2:
        z_lo, z_hi = min(cap_axis_vals), max(cap_axis_vals)
        height = z_hi - z_lo
    else:
        height = cutter_max[axis_idx] - cutter_min[axis_idx]
        z_lo = cutter_min[axis_idx]
    if height < 1.0:
        return None

    # Emit center: (cx, cy, z_lo)
    emit_center = [0.0, 0.0, 0.0]
    emit_center[perp_axes[0]] = cx
    emit_center[perp_axes[1]] = cy
    emit_center[axis_idx] = z_lo
    emit_center = [0.0 if abs(c) < 1e-9 else c for c in emit_center]

    return {
        'cx': float(cx),
        'cy': float(cy),
        'r_chord': float(r_chord),
        'R': float(R),
        'N': N,
        'residual_max': residual_max,
        'cutter': CylinderCutter(
            center=tuple(emit_center),
            radius=float(R),
            height=float(height),
            segments=N,
            axis=axis_name,
        ),
    }


def _try_prism_cutter(faces: list, gap_min: tuple, gap_max: tuple,
                      fragments: list = None,
                      parent_min: tuple = None,
                      parent_max: tuple = None,
                      interior_axis_faces: list = None):
    """Phase 7e: Classify a gap as a prism cutter (extruded polygon).

    Part A fix: also uses interior_axis_faces to recover axis-aligned walls
    that _collect_non_axis_faces would have dropped. This allows recognition
    of prisms with axis-aligned sides (e.g., triangular prisms with one side
    aligned to X or Y).

    The polygon profile is recovered by half-plane intersection of all
    wall faces (both non-axis and interior axis-aligned).
    """
    # Step 1: Determine the extrusion axis from the NON-AXIS faces only.
    # All non-axis wall faces share a common zero-axis (the extrusion axis).
    non_axis_boundary = _faces_adjacent_to_gap(faces, gap_min, gap_max)
    if len(non_axis_boundary) < 2:
        return None  # need at least 2 non-axis faces to determine extrusion axis

    zero_axes_per_face = []
    for f in non_axis_boundary:
        za = set(i for i, c in enumerate(f.normal) if abs(c) < 0.05)
        zero_axes_per_face.append(za)
    common_zero = set.intersection(*zero_axes_per_face) if zero_axes_per_face else set()
    if len(common_zero) != 1:
        return None

    extrude_axis_idx = common_zero.pop()
    extrude_axis = 'xyz'[extrude_axis_idx]

    # Step 2: Filter interior axis faces to only include WALL faces (not caps).
    # A wall face's normal is perpendicular to the extrusion axis, meaning
    # the normal's component on the extrusion axis is ~0.
    # Cap faces (normal parallel to extrusion axis) are NOT walls — they're
    # the top/bottom of the prism.
    wall_axis_faces = []
    if interior_axis_faces is not None:
        gap_boundary_axis = _faces_adjacent_to_gap(interior_axis_faces, gap_min, gap_max)
        for f in gap_boundary_axis:
            # Only include faces whose normal has ~0 component on the extrusion axis
            if abs(f.normal[extrude_axis_idx]) < 0.05:
                wall_axis_faces.append(f)

    # Step 3: Combine non-axis and filtered axis wall faces.
    boundary = list(non_axis_boundary) + wall_axis_faces
    if len(boundary) < 3:
        return None

    # Do NOT deduplicate by normal direction here. Each wall face is a
    # separate half-plane constraint, even if two faces are opposite pairs
    # (they constrain opposite sides of the polygon). Deduplicating would
    # lose half the constraints and produce a degenerate polygon.
    # However, we DO need to deduplicate faces that are on the EXACT SAME
    # plane (same normal + same plane_d), since the forward emitter
    # triangulates faces and the grouping may produce duplicate logical
    # faces from multiple fragments sharing the same wall.
    # We deduplicate AFTER computing the half-plane lines (with sign
    # normalization), since the same wall may appear with slightly different
    # normals due to floating-point but the same line equation.
    # This is done in the lines loop below.
    unique_faces = boundary

    # 2D plane (a, b) perpendicular to extrude_axis
    if extrude_axis_idx == 2:
        a_idx, b_idx = 0, 1
    elif extrude_axis_idx == 0:
        a_idx, b_idx = 1, 2
    else:
        a_idx, b_idx = 0, 2

    # Recover cap planes from interior axis-aligned faces
    cap_planes = []
    if fragments is not None:
        for frag in fragments:
            if not hasattr(frag, 'sides') or not frag.sides:
                continue
            frag_faces = _group_sides_into_faces(frag.sides)
            for f in frag_faces:
                ax = _axis_of_normal(f.normal)
                if ax is None:
                    continue
                axis_idx = _axis_index_of(ax)
                if axis_idx != extrude_axis_idx:
                    continue
                if not f.points:
                    continue
                p = f.points[0]
                d_val = float(p[axis_idx])
                if parent_min is not None and parent_max is not None:
                    if (abs(d_val - parent_min[axis_idx]) < 1.0 or
                        abs(d_val - parent_max[axis_idx]) < 1.0):
                        continue
                cap_planes.append(d_val)

    if not cap_planes:
        height = gap_max[extrude_axis_idx] - gap_min[extrude_axis_idx]
    else:
        cap_min_d = min(cap_planes)
        cap_max_d = max(cap_planes)
        height = cap_max_d - cap_min_d
        # If height is 0 (only 1 cap plane found, the other is on the parent
        # boundary and was excluded), fall back to the gap AABB extent.
        if height < 1.0:
            height = gap_max[extrude_axis_idx] - gap_min[extrude_axis_idx]

    if height < 1.0:
        return None

    # Each face defines a 2D half-plane. The normals point outward from the
    # FRAGMENT (toward the cutter), so the cutter's interior is on the SAME
    # side as the gap center. The Sutherland-Hodgman algorithm below keeps
    # points on the NEGATIVE side (d1 = n·p - d ≤ 0). So we need to flip
    # the sign when the gap center is on the POSITIVE side.
    gap_center_a = (gap_min[a_idx] + gap_max[a_idx]) / 2
    gap_center_b = (gap_min[b_idx] + gap_max[b_idx]) / 2

    lines = []
    seen_lines = set()  # deduplicate by normalized line equation
    for f in unique_faces:
        n_a = f.normal[a_idx]
        n_b = f.normal[b_idx]
        if abs(n_a) < 0.05 and abs(n_b) < 0.05:
            continue
        if f.points:
            p = f.points[0]
            d = n_a * float(p[a_idx]) + n_b * float(p[b_idx])
            # Check which side the gap center is on
            center_side = n_a * gap_center_a + n_b * gap_center_b - d
            # Sutherland-Hodgman keeps the negative side (d1 ≤ 0).
            # If center is on the positive side, flip so center goes to negative.
            if center_side > 0:
                n_a, n_b, d = -n_a, -n_b, -d
            # Deduplicate by the normalized line equation.
            # Round to avoid floating-point noise in the key.
            line_key = (round(n_a, 2), round(n_b, 2), round(d, 1))
            if line_key in seen_lines:
                continue
            seen_lines.add(line_key)
            lines.append((n_a, n_b, d))

    if len(lines) < 3:
        return None

    # Half-plane intersection (Sutherland-Hodgman)
    # Start with a LARGE initial polygon (the parent AABB projected onto
    # the 2D plane), NOT the gap AABB. The gap AABB is the intersection
    # RESULT (the cutter's bounding box), not the starting region.
    # If we start with the gap AABB, the diagonal clip lines have nothing
    # to clip (the gap is already inside all half-planes).
    if parent_min is not None and parent_max is not None:
        a_min, a_max = parent_min[a_idx], parent_max[a_idx]
        b_min, b_max = parent_min[b_idx], parent_max[b_idx]
    else:
        a_min, a_max = gap_min[a_idx], gap_max[a_idx]
        b_min, b_max = gap_min[b_idx], gap_max[b_idx]
    polygon = [(a_min, b_min), (a_max, b_min),
               (a_max, b_max), (a_min, b_max)]

    for n_a, n_b, d in lines:
        new_polygon = []
        n = len(polygon)
        for i in range(n):
            p1 = polygon[i]
            p2 = polygon[(i + 1) % n]
            d1 = n_a * p1[0] + n_b * p1[1] - d
            d2 = n_a * p2[0] + n_b * p2[1] - d
            tol = 0.5
            if d1 <= tol:
                new_polygon.append(p1)
            if (d1 > tol) != (d2 > tol):
                if abs(d1 - d2) < 1e-9:
                    continue
                t = d1 / (d1 - d2)
                ip = (p1[0] + t * (p2[0] - p1[0]),
                      p1[1] + t * (p2[1] - p1[1]))
                new_polygon.append(ip)
        polygon = new_polygon
        if len(polygon) < 3:
            return None

    if len(polygon) < 3:
        return None

    # Ensure CCW winding
    area = 0.0
    n = len(polygon)
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        area += (x2 - x1) * (y2 + y1)
    if area > 0:
        polygon.reverse()

    # Remove duplicate consecutive vertices (Sutherland-Hodgman can produce
    # duplicates when a clip line passes exactly through a vertex)
    deduped = []
    for p in polygon:
        if not deduped or (abs(p[0] - deduped[-1][0]) > 0.01 or
                           abs(p[1] - deduped[-1][1]) > 0.01):
            deduped.append(p)
    # Also check if first and last are duplicates
    if len(deduped) > 1 and (abs(deduped[0][0] - deduped[-1][0]) < 0.01 and
                              abs(deduped[0][1] - deduped[-1][1]) < 0.01):
        deduped.pop()
    polygon = deduped if len(deduped) >= 3 else polygon

    return PrismCutter(
        profile=[(float(p[0]), float(p[1])) for p in polygon],
        height=float(height),
        axis=extrude_axis,
    )


def _classify_gap_cutters(fragments: list, valid_gaps: list,
                          parent_min: tuple, parent_max: tuple) -> list:
    """Classify each gap as an advanced cutter or fall back to box cutter.

    Tries each cutter type per gap in order of decreasing specificity:
      1. Bevel (1 face, 45°)
      2. Clip (1 face, any angle ≠ 45°)
      3. Angled_wall (2 perpendicular opposite pairs)
      4. Prism (3+ faces, common zero-axis)
    Falls back to BoxCutter if none match.
    """
    non_axis = _collect_non_axis_faces(fragments)
    # Part A fix: collect interior axis-aligned faces for prism cutter
    interior_axis = _collect_interior_axis_faces(fragments, parent_min, parent_max)

    cutters = []
    for gmin, gmax in valid_gaps:
        cutter = None
        cutter = _try_bevel_cutter(non_axis, gmin, gmax, parent_min, parent_max)
        if cutter is None:
            cutter = _try_clip_cutter(non_axis, gmin, gmax)
        if cutter is None:
            cyl_cutters = _try_cylinder_cutter(non_axis, gmin, gmax,
                                            fragments=fragments,
                                            parent_min=parent_min, parent_max=parent_max,
                                            interior_axis_faces=interior_axis)
            if cyl_cutters:
                # Multi-cylinder: extend with all found cylinders
                cutters.extend(cyl_cutters)
                continue  # skip the rest of the cutter types for this gap
        if cutter is None:
            cutter = _try_angled_wall_cutter(
                non_axis, gmin, gmax,
                fragments=fragments,
                parent_min=parent_min, parent_max=parent_max)
        if cutter is None:
            cutter = _try_prism_cutter(
                non_axis, gmin, gmax,
                fragments=fragments,
                parent_min=parent_min, parent_max=parent_max,
                interior_axis_faces=interior_axis)
        if cutter is None:
            cutter = BoxCutter(min=gmin, max=gmax)
        cutters.append(cutter)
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
    """Phase 3: cluster candidate planes by shared fragments (intersection ≥1).

    Uses Union-Find. Two cutter wall planes belong to the same cutter if they
    share at least 1 common fragment solid.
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

    # Union all candidates sharing a common solid
    for solid_id, cand_ids in solid_to_candidates.items():
        for j in range(1, len(cand_ids)):
            union(cand_ids[0], cand_ids[j])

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
    import numpy as np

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


def _simulate_and_verify(parent_min, parent_max,
                         oriented_walls, cutter_min, cutter_max,
                         fragment_indices, frag_aabbs):
    """A1 core: simulate subtract_brushes(parent, cutter) and verify fragment
    AABBs match observed. Returns 'match' or mismatch reason."""
    import numpy as np
    from ast_nodes import Coord, Brush
    import brush_helpers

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
            from brush_helpers import _halfspaces_to_brush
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
    if len(simulated_fragments) != len(frag_aabbs):
        # Fragment count mismatch — for axis-aligned, this is a hard fail.
        # For non-axis-aligned, the side order difference may produce a
        # different number of fragments. Fall through to volume check.
        all_axis = all(_is_axis_aligned_normal(n) for n, _ in oriented_walls)
        if all_axis:
            return 'mismatch_fragment_count'

    all_axis = all(_is_axis_aligned_normal(n) for n, _ in oriented_walls)
    if all_axis:
        # Strict AABB matching for axis-aligned cutters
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
    else:
        # Decomposition-insensitive comparison for non-axis-aligned cutters.
        # Compare total volume (sum of fragment volumes) and union AABB.
        # This allows different fragment decompositions (which happen when
        # _halfspaces_to_brush produces different side order than the
        # forward compiler's helper functions).
        from vmf_roundtrip_check import _solid_volume as _compute_vol
        sim_total_vol = sum(_compute_vol(f.sides) for f in simulated_fragments)
        obs_total_vol = sum(a[3]*a[4]*a[5] - a[3]*a[1]*a[5] - a[0]*a[4]*a[5] +
                            a[0]*a[1]*a[5] - a[3]*a[4]*a[2] + a[3]*a[1]*a[2] +
                            a[0]*a[4]*a[2] - a[0]*a[1]*a[2]
                            for a in frag_aabbs) if frag_aabbs else 0
        # Actually, just use AABB-based volume for observed fragments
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
            return 'mismatch_volume_or_union'

    return 'match'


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
        return None

    # 4f. Cutter must fit inside parent
    tol = 1.0
    for i in range(3):
        if cutter_min[i] < parent_min[i] - tol or cutter_max[i] > parent_max[i] + tol:
            return None

    # 4g. Cutter volume < 85% of parent
    p_vol = (parent_max[0]-parent_min[0]) * (parent_max[1]-parent_min[1]) * (parent_max[2]-parent_min[2])
    c_vol = (cutter_max[0]-cutter_min[0]) * (cutter_max[1]-cutter_min[1]) * (cutter_max[2]-cutter_min[2])
    if p_vol < 1.0:
        return None
    if c_vol / p_vol > 0.85:
        return None

    # 4h. Cutter must be strictly smaller on at least one axis
    strict = any(
        (cutter_max[i] - cutter_min[i]) < (parent_max[i] - parent_min[i]) - 0.5
        for i in range(3)
    )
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
    sim_result = _simulate_and_verify(
        parent_min, parent_max,
        oriented_walls, cutter_min, cutter_max,
        fragment_indices, frag_aabbs,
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

def classify_cutter(cluster, group, db, solids, cutter_min=None, cutter_max=None):
    """Phase 5: classify the validated cutter cluster into a cutter type.

    Returns a list of Cutter instances (BoxCutter, BevelCutter, etc.)
    or None if classification fails.
    """
    non_axis = [c for c in cluster if not c.is_axis_aligned]
    axis = [c for c in cluster if c.is_axis_aligned]

    if len(non_axis) == 0:
        # Box cutter: use the AABB from validate_subtract_group (plane equations)
        if cutter_min and cutter_max:
            return [BoxCutter(min=cutter_min, max=cutter_max)]
        wall_faces = [f for c in cluster for f in c.faces]
        cutter_aabb = _cutter_aabb_from_wall_faces(wall_faces)
        if cutter_aabb is None:
            return None
        return [BoxCutter(min=cutter_aabb[:3], max=cutter_aabb[3:])]

    if len(non_axis) == 1:
        # Single non-axis face → chamfer/bevel/clip cutter
        f = non_axis[0]
        cutter_aabb = _cutter_aabb_from_wall_faces(f.faces)
        if cutter_aabb is None:
            return None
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
            return [BevelCutter(min=cutter_aabb[:3], max=cutter_aabb[3:],
                                edge=f"{f1}+{f2}", amount=amount)]
        else:
            # Arbitrary-angle clip
            if f.faces:
                p = f.faces[0].points[0]
                point = (float(p[0]), float(p[1]), float(p[2]))
            else:
                point = (0.0, 0.0, 0.0)
            return [ClipCutter(min=cutter_aabb[:3], max=cutter_aabb[3:],
                                point=point, normal=tuple(float(c) for c in f.normal))]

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

    cyl_result = _try_cylinder_cutter(non_axis_faces,
                                        group.parent_min, group.parent_max,
                                        fragments=frag_solids_list,
                                        parent_min=group.parent_min,
                                        parent_max=group.parent_max,
                                        interior_axis_faces=interior_axis_faces)
    if cyl_result:
        return cyl_result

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


def _find_box_cutters_from_walls(interior_cluster, parent_min, parent_max):
    """Find individual box cutters from interior wall planes.

    For multi-cutter subtracts, the interior walls include walls from ALL
    cutters. Find each individual cutter box by trying all combinations of
    (min_x, max_x) x (min_y, max_y) x (min_z, max_z) from unique plane positions.
    """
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
        axis_planes[i].add(round(float(parent_min[i]) * 2) / 2)
        axis_planes[i].add(round(float(parent_max[i]) * 2) / 2)

    axis_sorted = {i: sorted(axis_planes[i]) for i in range(3)}

    cutters = []
    tol = 1.0
    for xi in range(len(axis_sorted[0])):
        for xj in range(xi + 1, len(axis_sorted[0])):
            xmin = axis_sorted[0][xi]
            xmax = axis_sorted[0][xj]
            if xmax - xmin < 2.0:
                continue
            for yi in range(len(axis_sorted[1])):
                for yj in range(yi + 1, len(axis_sorted[1])):
                    ymin = axis_sorted[1][yi]
                    ymax = axis_sorted[1][yj]
                    if ymax - ymin < 2.0:
                        continue
                    for zi in range(len(axis_sorted[2])):
                        for zj in range(zi + 1, len(axis_sorted[2])):
                            zmin = axis_sorted[2][zi]
                            zmax = axis_sorted[2][zj]
                            if zmax - zmin < 2.0:
                                continue
                            interior_count = 0
                            for val, pmin, pmax in [
                                (xmin, parent_min[0], parent_max[0]),
                                (xmax, parent_min[0], parent_max[0]),
                                (ymin, parent_min[1], parent_max[1]),
                                (ymax, parent_min[1], parent_max[1]),
                                (zmin, parent_min[2], parent_max[2]),
                                (zmax, parent_min[2], parent_max[2]),
                            ]:
                                if abs(val - pmin) > tol and abs(val - pmax) > tol:
                                    interior_count += 1
                            if interior_count < 2:
                                continue
                            if (xmin < float(parent_min[0]) - tol or
                                xmax > float(parent_max[0]) + tol or
                                ymin < float(parent_min[1]) - tol or
                                ymax > float(parent_max[1]) + tol or
                                zmin < float(parent_min[2]) - tol or
                                zmax > float(parent_max[2]) + tol):
                                continue
                            p_vol = (float(parent_max[0]) - float(parent_min[0])) * \
                                    (float(parent_max[1]) - float(parent_min[1])) * \
                                    (float(parent_max[2]) - float(parent_min[2]))
                            c_vol = (xmax - xmin) * (ymax - ymin) * (zmax - zmin)
                            if p_vol < 1.0 or c_vol / p_vol > 0.85:
                                continue
                            cutters.append(((xmin, ymin, zmin), (xmax, ymax, zmax)))
    return cutters


def _simulate_and_verify_multi(parent_min, parent_max, cutter_boxes,
                                fragment_indices, frag_aabbs):
    """A1 multi-cutter: simulate subtract(parent, [c1, c2, ...]) and verify."""
    from ast_nodes import Coord, Brush
    import brush_helpers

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
    clusters = group_cutters(candidates)

    # Phase 4 + 5: validate + classify
    results = []
    for cluster in clusters:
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

    # Fallback: if face_db produced no results OR all results have non-box
    # cutters (which the face_db A1 may misclassify), use legacy path.
    # The legacy path has better bevel/clip/angled_wall/prism cutter recovery
    # via _try_bevel_cutter, _try_clip_cutter, etc.
    if not results:
        return recognize_subtract_groups(solids, consumed)

    # Check if face_db results have cutters that might be misclassified.
    # Trigger legacy fallback for:
    # - ClipCutter (often a misclassified bevel)
    # - PrismCutter when there are 8+ non-axis CutterCandidates
    #   (could be a cylinder that wasn't recognized by face_db's classify_cutter)
    has_misclassified = False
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
        # Try legacy path for better cutter classification
        legacy_consumed = list(consumed) if consumed else [False] * len(solids)
        legacy_results = recognize_subtract_groups(solids, legacy_consumed)
        if legacy_results and len(legacy_results) >= len(results):
            # Legacy produced at least as many results — use it
            if consumed:
                consumed[:] = legacy_consumed
            return legacy_results

    return results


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
        if local_consumed[i] or not is_fragment[i]:
            continue

        material = cached_materials[i]
        if not material:
            continue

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
            continue

        # Phase 1 FP rejection: reject non-CSG materials entirely.
        # These materials are used for collision/visibility/trigger volumes,
        # not for visible geometry. Real CSG subtracts use wall materials
        # (concrete, brick, etc.) for the parent and tools/toolsnodraw for
        # the cutter. Player clip / skip / trigger groups are just adjacent
        # collision brushes, not CSG fragments.
        if material in _NON_CSG_MATERIALS:
            continue

        # Phase 1 FP rejection: reject huge groups.
        # Real CSG subtracts rarely produce > 20 fragments (a typical box
        # cutter produces 4-6). Groups of 30+ same-material AABB-touching
        # solids are almost always adjacent brushes on decompiled maps.
        if len(component) > 30:
            continue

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
            continue

        # Check the parent AABB dimensions are reasonable (not too thin)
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

    return groups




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
                 no_box: bool = False, no_multi: bool = False,
                 legacy_emit: bool = False):
        self.phase = phase
        self.use_shortcuts = phase >= 3 and not no_shortcuts
        self.use_box = phase >= 2 and not no_box
        self.use_disp = phase >= 4
        self.use_multi = phase >= 5 and not no_multi   # stairs, hollow (multi-brush)
        self.use_phase5 = phase >= 5                    # cylinder, wedge (single-brush)
        self.use_phase6 = phase >= 6                    # angled_wall, prism, bevel, clip
        self.legacy_emit = legacy_emit                   # Phase D: False=chamfer(), True=bevel()/clip()
        # Brush name counter (for solids without a targetname).
        self._world_brush_counter = 0
        self._entity_brush_counter = {}
        # Recognition stats — populated as emit_solid/emit_solids run.
        self.stats = {
            'box': 0, 'displacement': 0, 'cylinder': 0, 'wedge': 0,
            'stairs': 0, 'hollow': 0, 'raw': 0,
            # Phase 6 new helper stats:
            'angled_wall': 0, 'prism': 0,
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

        # Phase 6: rotated box (unified box with angle). Tries
        # recognize_rotated_box which handles both single-axis rotation
        # (angled_wall output) and multi-axis rotation. If recognized,
        # emits as box() with angle parameter.
        if self.use_phase6:
            rb = recognize_rotated_box(solid)
            if rb is not None and rb.angle is not None:
                self.stats['angled_wall'] += 1
                return (self._emit_rotated_box(solid, rb, name, indent,
                                                is_detail=is_detail),
                        True, 'angled_wall')

            # Phase 6: angled_wall (single-axis rotated box). Kept for
            # backward compatibility — recognize_rotated_box handles the
            # general case, but angled_wall has specific recovery logic
            # that may work when the general recognizer doesn't.
            aw = recognize_angled_wall(solid)
            if aw is not None:
                self.stats['angled_wall'] += 1
                return (self._emit_angled_wall(solid, aw, name, indent,
                                                is_detail=is_detail),
                        True, 'angled_wall')

            # Phase 6: prism (extruded convex polygon). Must come BEFORE
            # chamfer (a prism with axis-aligned sides could match chamfer
            # if it has 5-6 axis faces + non-axis walls).
            pr = recognize_prism(solid)
            if pr is not None:
                self.stats['prism'] += 1
                return (self._emit_prism(solid, pr, name, indent,
                                          is_detail=is_detail),
                        True, 'prism')

            # Phase C/D: unified chamfer recognizer.
            # Emits chamfer() syntax by default (Phase D), or bevel()/clip()
            # when legacy_emit=True (for backward-compatible round-trips).
            ch = recognize_chamfer(solid)
            if ch is not None:
                self.stats['chamfer'] += 1
                if ch.is_bevel:
                    self.stats['bevel'] += 1  # alias stat
                else:
                    self.stats['clip'] += 1   # alias stat

                if self.legacy_emit:
                    # Legacy mode: emit old bevel()/clip() syntax
                    if ch.is_bevel:
                        bevel_rec = BevelRec(
                            min=ch.min, max=ch.max, edge=ch.edge,
                            amount=ch.amount, material=ch.material)
                        return (self._emit_bevel(solid, bevel_rec, name, indent,
                                                  is_detail=is_detail),
                                True, 'bevel')
                    else:
                        clip_rec = ClipRec(
                            min=ch.min, max=ch.max, point=ch.point,
                            normal=ch.normal, keep=ch.keep, material=ch.material)
                        return (self._emit_clip(solid, clip_rec, name, indent,
                                                is_detail=is_detail),
                                True, 'clip')
                else:
                    # Unified mode: emit chamfer() syntax
                    return (self._emit_chamfer(solid, ch, name, indent,
                                               is_detail=is_detail),
                            True, 'chamfer')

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
        """Emit `brush "name" func = detail { box((min) (max)) mat = "..." }`.

        If box.angle is set, emits as box((min) (max), "mat", angle=(rx ry rz)).
        """
        mat = _dominant_material(solid.sides)
        lines = [f"{indent}brush {self._fmt_name(name)}{'func = detail ' if is_detail else ''}{{"]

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
            # Point+normal form: create box + clip in a transform
            src_name = f"{name}_src" if name else "chamfer_src"
            box_lines = [f"{indent}brush \"{src_name}\"{'func = detail ' if is_detail else ''}{{"]
            box_lines.append(f"{indent}    box(({self._fmt_pt(ch.min)}) ({self._fmt_pt(ch.max)}))")
            if ch.material:
                box_lines.append(f'{indent}    mat = "{ch.material}"')
            box_lines.append(f"{indent}}}")
            chamfer_parts = [
                f"{indent}chamfer(ref(\"{src_name}\"),",
                f" ({self._fmt_pt(ch.point)}),",
                f" ({self._fmt_pt(ch.normal)}),",
                f' "{ch.keep}"',
            ]
            if name:
                chamfer_parts.append(f') as {name}')
            else:
                chamfer_parts.append(")")
            box_lines.append("".join(chamfer_parts))
            return "\n".join(box_lines)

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

        # Phase 7b: subtract recognition. Run AFTER stairs/hollow grouping
        # so we only look at remaining (non-consumed) box-shaped solids.
        subtract_consumed = [False] * len(doc.world_solids)
        for idxs, _, _ in groups:
            for k in idxs:
                if k < len(subtract_consumed):
                    subtract_consumed[k] = True
        subtract_groups = recognize_subtract_groups_via_face_db(doc.world_solids, subtract_consumed)
        groups.extend(subtract_groups)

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
                    elif kind == 'subtract':
                        multi_brush_counter += 1
                        group_name = f"subtract_{multi_brush_counter}"
                        out.append(self._emit_subtract(rec, group_name))
                        self.stats['subtract'] += 1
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
                     no_multi: bool = False, legacy_emit: bool = False) -> str:
    """Convert VMF text to MapDSL text."""
    doc = _parse_vmf_document_rich(vmf_text)
    emitter = MapDSLEmitter(phase=phase, no_shortcuts=no_shortcuts, no_box=no_box,
                            no_multi=no_multi, legacy_emit=legacy_emit)
    return emitter.emit_document(doc)


def convert_file(input_path: str, output_path: Optional[str] = None,
                 phase: int = 6, no_shortcuts: bool = False,
                 no_box: bool = False, no_multi: bool = False,
                 legacy_emit: bool = False) -> str:
    """Convert a .vmf file to .vmdsl. Returns the MapDSL text."""
    text = Path(input_path).read_text(encoding='utf-8', errors='replace')
    out = convert_vmf_text(text, phase=phase, no_shortcuts=no_shortcuts,
                           no_box=no_box, no_multi=no_multi,
                           legacy_emit=legacy_emit)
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
    ap.add_argument('--legacy-emit', action='store_true',
                    help='Emit old bevel()/clip() syntax instead of unified chamfer() syntax.')
    args = ap.parse_args()

    text = convert_file(
        args.input, args.output,
        phase=args.phase, no_shortcuts=args.no_shortcuts, no_box=args.no_box,
        no_multi=args.no_multi, legacy_emit=args.legacy_emit,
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