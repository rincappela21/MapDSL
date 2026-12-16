#!/usr/bin/env python3
"""Diagnose false-positive cutter recognition on real TF2 decompiled maps.

Three categories of false positives are investigated:
  1. STANDALONE prism recognitions on small triangular clip brushes
     (pl_goldrush_d: many 5-face solids misclassified as prism cutters)
  2. STANDALONE angled_wall recognitions on 45° diagonal walls
     (koth_king_d: many ±45° thin slabs misclassified as angled_wall)
  3. SUBTRACT groups on adjacent same-material brushes
     (cp_snakewater_final1_d: 2 subtracts on a decompiled map)

The script:
  - Parses each map, takes the first N world solids
  - Runs the same recognizers as MapDSLEmitter.emit_solid (in order)
  - For each recognized solid, dumps geometry details (AABB, profile, dims)
  - For each subtract group, dumps cutter types, AABBs, fragment count, material
  - Evaluates 6+ proposed validation heuristics per recognition,
    counting FP eliminated vs. TP (synthetic test VMFs) lost.

Usage:
    python3 falsepos_diagnosis.py                # default: all TF2 maps at n=200
    python3 falsepos_diagnosis.py --map goldrush --n 200
    python3 falsepos_diagnosis.py --synthetic    # also run on synthetic test VMFs
    python3 falsepos_diagnosis.py --json out.json
"""
from __future__ import annotations
import argparse
import copy
import json
import math
import sys
import time
from pathlib import Path
from collections import defaultdict

# --- Repo-relative module discovery (works on any OS and cwd) ---
_REPO_ROOT = Path(__file__).resolve().parent.parent
for _p in (str(_REPO_ROOT / "src"), str(_REPO_ROOT / "src" / "preview")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import mapdsl.reverse.converter as v   # noqa: E402
from mapdsl.console_compat import enable_utf8_console   # noqa: E402


# ============================================================================
# Test inputs
# ============================================================================

import os
import tempfile
# Decompiled TF2 maps are not bundled; point MAPDSL_TF2_DIR at a folder of them.
_TF2_DIR = Path(os.environ.get("MAPDSL_TF2_DIR", str(Path(tempfile.gettempdir()) / "tf2maps")))
TF2_MAPS = {
    'goldrush':    str(_TF2_DIR / 'pl_goldrush_d.vmf'),
    'koth_king':   str(_TF2_DIR / 'koth_king_d.vmf'),
    'snakewater':  str(_TF2_DIR / 'cp_snakewater_final1_d.vmf'),
}

# Default subset size — small enough to keep snakewater under ~2 minutes
DEFAULT_N = 200
# For snakewater use a smaller subset (super-quadratic BFS at n=200 = 176s)
SNAKEWATER_N = 80

# Synthetic test VMFs (known TRUE positives) — used to measure false-negative
# rate of proposed heuristics.
SYNTH_DIR = _REPO_ROOT / 'tests' / 'out' / 'vmf'


# ============================================================================
# Geometry helpers
# ============================================================================

def solid_aabb(solid):
    """Return (xmin, ymin, zmin, xmax, ymax, zmax) for a solid."""
    xs, ys, zs = [], [], []
    for s in solid.sides:
        for p in (s.p1, s.p2, s.p3):
            xs.append(float(p[0])); ys.append(float(p[1])); zs.append(float(p[2]))
    if not xs:
        return None
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


def profile_metrics(profile):
    """Return (min_side, max_side, area, aspect_ratio) for a 2D polygon."""
    if len(profile) < 3:
        return (0.0, 0.0, 0.0, 0.0)
    # Side lengths
    n = len(profile)
    sides = []
    for i in range(n):
        x1, y1 = profile[i]
        x2, y2 = profile[(i + 1) % n]
        sides.append(math.hypot(x2 - x1, y2 - y1))
    min_side = min(sides)
    max_side = max(sides)
    # Shoelace area
    area = 0.0
    for i in range(n):
        x1, y1 = profile[i]
        x2, y2 = profile[(i + 1) % n]
        area += (x2 - x1) * (y2 + y1)
    area = abs(area) / 2.0
    aspect = max_side / min_side if min_side > 1e-6 else float('inf')
    return (min_side, max_side, area, aspect)


def aabb_dims(aabb):
    return (aabb[3] - aabb[0], aabb[4] - aabb[1], aabb[5] - aabb[2])


def aabb_volume(aabb):
    dx, dy, dz = aabb_dims(aabb)
    return dx * dy * dz


# ============================================================================
# Proposed validation heuristics
# Each returns (passes: bool, reason: str). passes=True means KEEP recognition.
# ============================================================================

# --- Prism heuristics ---
# A real prism cutter is a thick extruded polygon (e.g., a pillar, a ramp endcap).
# A false positive is usually a thin triangular clip brush (<32 HU profile).

def H_PR_min_dim(rec, min_threshold=32.0):
    """Profile minimum side length must be >= threshold HU."""
    min_side, _, _, _ = profile_metrics(rec.profile)
    if min_side < min_threshold:
        return False, f"profile min side {min_side:.1f} < {min_threshold}"
    return True, ""


def H_PR_area(rec, min_area=1024.0):
    """Profile area must be >= min_area HU² (default 32×32)."""
    _, _, area, _ = profile_metrics(rec.profile)
    if area < min_area:
        return False, f"profile area {area:.0f} < {min_area}"
    return True, ""


def H_PR_height_min(rec, min_height=32.0):
    """Height (extrusion axis length) must be >= threshold."""
    if rec.height < min_height:
        return False, f"height {rec.height:.1f} < {min_height}"
    return True, ""


def H_PR_aspect(rec, max_aspect=8.0):
    """Profile longest/shortest side ratio must be bounded."""
    _, _, _, aspect = profile_metrics(rec.profile)
    if aspect > max_aspect:
        return False, f"profile aspect {aspect:.2f} > {max_aspect}"
    return True, ""


def H_PR_n_walls(rec, min_walls=3):
    """Number of profile vertices (= wall count) must be >= min_walls."""
    if len(rec.profile) < min_walls:
        return False, f"profile has {len(rec.profile)} walls < {min_walls}"
    return True, ""


def H_PR_not_axis_aligned(rec):
    """Reject prisms whose profile is a pure axis-aligned rectangle (it'd be a box).

    Actually recognize_box already rejects 4-wall prisms, but a 5-wall prism with
    4 axis-aligned walls + 1 non-axis wall is a bevel, not a prism.
    """
    # Skip — recognize_box/bevel already handle 4-wall case. Keep as placeholder.
    return True, ""


# --- Angled_wall heuristics ---

def H_AW_not_45(rec, tol=1.5):
    """Reject angle near ±45° — those should be classified as bevels.

    A 45° angled_wall produces wall normals (±cos45, ±sin45, 0) which is the
    signature of a bevel chamfer. Real angled_walls use angles like 15°, 30°,
    60° — not the magic 45° value.
    """
    a = rec.angle
    if abs(abs(a) - 45.0) < tol:
        return False, f"angle {a:.1f}° ≈ ±45° (bevel territory)"
    return True, ""


def H_AW_not_near_0_90(rec, tol=2.0):
    """Reject angle very close to 0° or ±90° — degenerate (just a box)."""
    a = rec.angle
    if abs(a) < tol:
        return False, f"angle {a:.1f}° ≈ 0° (just a box)"
    if abs(abs(a) - 90.0) < tol:
        return False, f"angle {a:.1f}° ≈ ±90° (degenerate)"
    return True, ""


def H_AW_min_dim(rec, min_threshold=8.0):
    """Minimum dimension must be >= threshold HU (reject thin slabs)."""
    d = rec.dimensions
    if min(d) < min_threshold:
        return False, f"min dim {min(d):.1f} < {min_threshold}"
    return True, ""


def H_AW_aspect(rec, max_aspect=20.0):
    """Longest/shortest dimension ratio bounded (reject extreme slabs)."""
    d = rec.dimensions
    mn, mx = min(d), max(d)
    if mn <= 0:
        return False, "non-positive dimension"
    if mx / mn > max_aspect:
        return False, f"aspect {mx/mn:.1f} > {max_aspect}"
    return True, ""


# --- Subtract group heuristics ---

def H_S_cutter_lt_parent(rec, axis_idx):
    """On the given axis, the cutter AABB must be STRICTLY smaller than the parent
    (not equal). If cutter fills parent on all axes → degenerate."""
    pmin, pmax = rec.parent_min, rec.parent_max
    for c in rec.cutters:
        if hasattr(c, 'min') and c.min is not None and hasattr(c, 'max'):
            cmin, cmax = c.min, c.max
            # require strict inequality on at least one axis
            strict = any(
                (cmax[a] - cmin[a]) < (pmax[a] - pmin[a]) - 0.5
                for a in range(3)
            )
            if not strict:
                return False, f"cutter fills parent AABB"
    return True, ""


def H_S_frag_count(rec, lo=3, hi=20):
    """Fragment count must be in [lo, hi]. Real CSG cuts rarely have 50+ frags."""
    # We need the fragment count, but SubtractRec doesn't store it directly.
    # We re-derive from cutter+parent AABB volume ratio (approximation).
    # Actually we just pass it in externally via rec._frag_count (monkey-patched).
    fc = getattr(rec, '_frag_count', None)
    if fc is None:
        return True, ""  # no info — pass
    if fc < lo:
        return False, f"only {fc} fragments (< {lo})"
    if fc > hi:
        return False, f"{fc} fragments (> {hi}) — likely adjacent brushes"
    return True, ""


def H_S_cutter_material_nodraw(rec):
    """Cutter material should be tools/toolsnodraw (real CSG convention).

    NOTE: the parent material field is what we have access to. Real CSG cutters
    use tools/toolsnodraw. If parent material is a visible material (concrete,
    wood, etc.), the cutters might still be nodraw — but if parent material is
    tools/toolsplayerclip or tools/toolsskip, the group is almost certainly
    a false positive (these are non-CSG helper brushes).

    We test: parent material must NOT be a known non-CSG clip material.
    """
    NON_CSG_MATERIALS = {
        'tools/toolsplayerclip',
        'tools/toolsskip',
        'tools/toolstrigger',
        'tools/toolsblocklof',
        'tools/toolsinvisible',
        'tools/toolsinvisibleladder',
    }
    if rec.material in NON_CSG_MATERIALS:
        return False, f"material {rec.material!r} is non-CSG clip"
    return True, ""


def H_S_parent_dim_min(rec, min_threshold=32.0):
    """Parent AABB must have all dimensions >= threshold (reject tiny groups)."""
    dims = aabb_dims((rec.parent_min[0], rec.parent_min[1], rec.parent_min[2],
                       rec.parent_max[0], rec.parent_max[1], rec.parent_max[2]))
    if min(dims) < min_threshold:
        return False, f"parent min dim {min(dims):.1f} < {min_threshold}"
    return True, ""


def H_S_cutter_volume_ratio(rec, max_ratio=0.85):
    """Sum of cutter volumes must be < max_ratio * parent volume.

    If the cutters fill almost the entire parent, the "fragments" are likely
    just adjacent brushes with a thin shared face, not real CSG fragments.
    """
    parent_vol = aabb_volume((rec.parent_min[0], rec.parent_min[1], rec.parent_min[2],
                               rec.parent_max[0], rec.parent_max[1], rec.parent_max[2]))
    if parent_vol < 1.0:
        return False, "parent volume < 1"
    cutter_vol = 0.0
    for c in rec.cutters:
        if hasattr(c, 'min') and c.min is not None and hasattr(c, 'max'):
            cutter_vol += aabb_volume((c.min[0], c.min[1], c.min[2],
                                        c.max[0], c.max[1], c.max[2]))
        # For prism/angled_wall/clip cutters, AABB is harder to compute exactly.
        # We approximate by using the cutter's recovered profile/height.
        elif hasattr(c, 'profile') and hasattr(c, 'height'):
            # Convex hull area of the profile
            _, _, area, _ = profile_metrics(c.profile)
            cutter_vol += area * c.height
        elif hasattr(c, 'center') and hasattr(c, 'dimensions'):
            cutter_vol += c.dimensions[0] * c.dimensions[1] * c.dimensions[2]
    ratio = cutter_vol / parent_vol if parent_vol > 0 else 1.0
    if ratio > max_ratio:
        return False, f"cutter volume ratio {ratio:.2f} > {max_ratio}"
    return True, ""


# All heuristic sets
PRISM_HEURISTICS = [
    ('H_PR_min_dim(16)',    lambda r: H_PR_min_dim(r, 16.0)),
    ('H_PR_min_dim(32)',    lambda r: H_PR_min_dim(r, 32.0)),
    ('H_PR_area(256)',      lambda r: H_PR_area(r, 256.0)),
    ('H_PR_area(1024)',     lambda r: H_PR_area(r, 1024.0)),
    ('H_PR_height_min(16)', lambda r: H_PR_height_min(r, 16.0)),
    ('H_PR_height_min(32)', lambda r: H_PR_height_min(r, 32.0)),
    ('H_PR_aspect(8)',      lambda r: H_PR_aspect(r, 8.0)),
    ('H_PR_n_walls(3)',     lambda r: H_PR_n_walls(r, 3)),
    # Combined: loose thresholds — eliminates tiny slivers, keeps real prisms
    ('COMBO_loose(area256+min16+h16)', lambda r: (
        H_PR_area(r, 256.0)[0] and H_PR_min_dim(r, 16.0)[0]
        and H_PR_height_min(r, 16.0)[0],
        'loose combo'
    )),
    # Combined: medium — recommended
    ('COMBO_med(area1024+min32+h32)', lambda r: (
        H_PR_area(r, 1024.0)[0] and H_PR_min_dim(r, 32.0)[0]
        and H_PR_height_min(r, 32.0)[0],
        'med combo'
    )),
    # Combined: just area+min (height usually fine on real prisms)
    ('COMBO_area256+min16', lambda r: (
        H_PR_area(r, 256.0)[0] and H_PR_min_dim(r, 16.0)[0],
        'area256+min16 combined'
    )),
]

ANGLED_WALL_HEURISTICS = [
    ('H_AW_not_45',           lambda r: H_AW_not_45(r, 1.5)),
    ('H_AW_not_near_0_90',    lambda r: H_AW_not_near_0_90(r, 2.0)),
    ('H_AW_min_dim(8)',       lambda r: H_AW_min_dim(r, 8.0)),
    ('H_AW_min_dim(32)',      lambda r: H_AW_min_dim(r, 32.0)),
    ('H_AW_min_dim(48)',      lambda r: H_AW_min_dim(r, 48.0)),
    ('H_AW_aspect(20)',       lambda r: H_AW_aspect(r, 20.0)),
    ('H_AW_aspect(4)',        lambda r: H_AW_aspect(r, 4.0)),
    # Targeted: reject 45° ONLY if the angled_wall is also a thin slab.
    # Pass if (angle NOT near 45°) OR (min_dim >= threshold).
    # Synthetic 45° angled_walls have blocky dims; FP ones on koth_king are thin slabs.
    ('COMBO_45_or_min32', lambda r: (
        H_AW_not_45(r, 1.5)[0] or H_AW_min_dim(r, 32.0)[0],
        'pass if (not 45°) OR (min_dim>=32)'
    )),
    ('COMBO_45_or_min48', lambda r: (
        H_AW_not_45(r, 1.5)[0] or H_AW_min_dim(r, 48.0)[0],
        'pass if (not 45°) OR (min_dim>=48)'
    )),
    ('COMBO_45_or_aspect4', lambda r: (
        H_AW_not_45(r, 1.5)[0] or H_AW_aspect(r, 4.0)[0],
        'pass if (not 45°) OR (aspect<=4)'
    )),
    ('COMBO_45_or_aspect3', lambda r: (
        H_AW_not_45(r, 1.5)[0] or H_AW_aspect(r, 3.0)[0],
        'pass if (not 45°) OR (aspect<=3)'
    )),
    ('COMBO_45_or_aspect2', lambda r: (
        H_AW_not_45(r, 1.5)[0] or H_AW_aspect(r, 2.0)[0],
        'pass if (not 45°) OR (aspect<=2)'
    )),
    # Reject 45° always AND require reasonable dims (more aggressive)
    ('COMBO_not_45+aspect4', lambda r: (
        H_AW_not_45(r, 1.5)[0] and H_AW_aspect(r, 4.0)[0],
        'reject 45° always; require aspect<=4'
    )),
]

SUBTRACT_HEURISTICS = [
    ('H_S_cutter_lt_parent',  lambda r: H_S_cutter_lt_parent(r, 0)),
    ('H_S_frag_count[3,20]',  lambda r: H_S_frag_count(r, 3, 20)),
    ('H_S_material_not_clip', lambda r: H_S_cutter_material_nodraw(r)),
    ('H_S_parent_dim_min(8)',  lambda r: H_S_parent_dim_min(r, 8.0)),
    ('H_S_parent_dim_min(32)', lambda r: H_S_parent_dim_min(r, 32.0)),
    ('H_S_cutter_vol<0.85',   lambda r: H_S_cutter_volume_ratio(r, 0.85)),
    ('H_S_cutter_vol<0.95',   lambda r: H_S_cutter_volume_ratio(r, 0.95)),
    ('COMBO_not_clip+lt_parent+frag', lambda r: (
        H_S_cutter_material_nodraw(r)[0]
        and H_S_cutter_lt_parent(r, 0)[0]
        and H_S_frag_count(r, 3, 20)[0],
        'not_clip+lt_parent+frag_count combined'
    )),
    ('COMBO_not_clip+vol_ratio', lambda r: (
        H_S_cutter_material_nodraw(r)[0]
        and H_S_cutter_volume_ratio(r, 0.85)[0],
        'not_clip+vol_ratio combined'
    )),
    # Recommended: reject clip materials OR thin parent OR huge frag count
    ('COMBO_recommended', lambda r: (
        H_S_cutter_material_nodraw(r)[0]
        and H_S_parent_dim_min(r, 8.0)[0]
        and H_S_frag_count(r, 3, 30)[0],
        'recommended: not_clip + parent_min>=8 + frag[3,30]'
    )),
]


# ============================================================================
# Main analysis
# ============================================================================

def analyze_solid_recognitions(solids):
    """For each solid, run all recognizers in emit_solid order. Return list of
    recognition dicts (one per solid that matched a Phase 6+ helper)."""
    results = []
    for i, s in enumerate(solids):
        faces = v._group_sides_into_faces(s.sides)
        aabb = solid_aabb(s)
        mat = v._dominant_material(s.sides)
        n_axis = sum(1 for f in faces if v._axis_of_normal(f.normal) is not None)
        n_non_axis = len(faces) - n_axis
        common = {
            'solid_idx': i,
            'n_sides': len(s.sides),
            'n_faces': len(faces),
            'n_axis_faces': n_axis,
            'n_non_axis_faces': n_non_axis,
            'aabb': aabb,
            'material': mat,
        }
        # Try angled_wall
        aw = v.recognize_angled_wall(s)
        if aw is not None:
            results.append({'kind': 'angled_wall', 'rec': aw, **common})
            continue
        # Try bevel
        bv = v.recognize_bevel(s)
        if bv is not None:
            results.append({'kind': 'bevel', 'rec': bv, **common})
            continue
        # Try clip
        cl = v.recognize_clip(s)
        if cl is not None:
            results.append({'kind': 'clip', 'rec': cl, **common})
            continue
        # Try prism
        pr = v.recognize_prism(s)
        if pr is not None:
            results.append({'kind': 'prism', 'rec': pr, **common})
            continue
    return results


def analyze_subtract_groups(solids):
    """Run recognize_subtract_groups. Attach _frag_count to each rec for heuristics."""
    groups = v.recognize_subtract_groups(solids, [False] * len(solids))
    results = []
    for idxs, kind, rec in groups:
        rec._frag_count = len(idxs)
        results.append({
            'frag_indices': list(idxs),
            'frag_count': len(idxs),
            'rec': rec,
        })
    return results


def evaluate_heuristics(recogs, heuristics):
    """For each heuristic, count how many recognitions it would REJECT.

    Returns list of (heuristic_name, n_total, n_rejected, sample_reject).
    """
    out = []
    for name, fn in heuristics:
        n_rej = 0
        samples = []
        for r in recogs:
            try:
                passes, reason = fn(r['rec'])
            except Exception as e:
                passes, reason = True, f"err: {e}"
            if not passes:
                n_rej += 1
                if len(samples) < 3:
                    samples.append({
                        'solid_idx': r.get('solid_idx'),
                        'reason': reason,
                        'aabb': r.get('aabb'),
                    })
        out.append({
            'heuristic': name,
            'n_total': len(recogs),
            'n_rejected': n_rej,
            'reject_rate': n_rej / len(recogs) if recogs else 0.0,
            'sample_rejects': samples,
        })
    return out


def serialize_recog(r):
    """Convert a recognition dict to JSON-serializable form (drop the solid ref)."""
    aabb = r.get('aabb')
    out = {
        'solid_idx': r['solid_idx'],
        'kind': r['kind'],
        'n_sides': r['n_sides'],
        'n_faces': r['n_faces'],
        'n_non_axis_faces': r['n_non_axis_faces'],
        'aabb': list(aabb) if aabb else None,
        'material': r['material'],
    }
    rec = r['rec']
    if r['kind'] == 'prism':
        out['axis'] = rec.axis
        out['height'] = float(rec.height)
        out['profile_n'] = len(rec.profile)
        out['profile'] = [(float(x), float(y)) for x, y in rec.profile]
        ms, Ms, area, asp = profile_metrics(rec.profile)
        out['profile_min_side'] = round(ms, 2)
        out['profile_max_side'] = round(Ms, 2)
        out['profile_area'] = round(area, 1)
        out['profile_aspect'] = round(asp, 2)
    elif r['kind'] == 'angled_wall':
        out['axis'] = rec.axis
        out['angle'] = round(float(rec.angle), 2)
        out['dimensions'] = tuple(float(d) for d in rec.dimensions)
    elif r['kind'] == 'bevel':
        out['edge'] = rec.edge
        out['amount'] = float(rec.amount)
        out['min'] = tuple(float(c) for c in rec.min)
        out['max'] = tuple(float(c) for c in rec.max)
    elif r['kind'] == 'clip':
        out['normal'] = tuple(float(c) for c in rec.normal)
        out['point'] = tuple(float(c) for c in rec.point)
    return out


def serialize_subtract(s):
    """Convert a subtract group dict to JSON-serializable form."""
    rec = s['rec']
    cutters = []
    for c in rec.cutters:
        if hasattr(c, 'min') and c.min is not None:
            cutters.append({
                'type': type(c).__name__,
                'min': tuple(float(x) for x in c.min),
                'max': tuple(float(x) for x in c.max),
            })
        elif hasattr(c, 'profile'):
            cutters.append({
                'type': type(c).__name__,
                'axis': c.axis,
                'height': float(c.height),
                'profile_n': len(c.profile),
                'profile': [(float(x), float(y)) for x, y in c.profile],
            })
        elif hasattr(c, 'center'):
            cutters.append({
                'type': type(c).__name__,
                'center': tuple(float(x) for x in c.center),
                'dimensions': tuple(float(d) for d in c.dimensions),
                'angle': float(c.angle),
                'axis': c.axis,
            })
    return {
        'frag_count': s['frag_count'],
        'parent_min': tuple(float(c) for c in rec.parent_min),
        'parent_max': tuple(float(c) for c in rec.parent_max),
        'material': rec.material,
        'cutters': cutters,
    }


def analyze_map(path, n_solids, label):
    """Full analysis of one map. Returns a result dict."""
    text = Path(path).read_text(encoding='utf-8', errors='replace')
    doc = v._parse_vmf_document_rich(text)
    n_total = len(doc.world_solids)
    n = min(n_solids, n_total)
    sub = copy.copy(doc)
    sub.world_solids = doc.world_solids[:n]
    print(f"\n[{label}] {path}")
    print(f"  full map: {n_total} solids, testing first {n}")

    t0 = time.time()
    recogs = analyze_solid_recognitions(sub.world_solids)
    sub_t = time.time() - t0
    print(f"  solid recognition: {sub_t:.2f}s, {len(recogs)} Phase-6 matches")

    t0 = time.time()
    subtract_groups = analyze_subtract_groups(sub.world_solids)
    sub_t = time.time() - t0
    print(f"  subtract groups: {sub_t:.2f}s, {len(subtract_groups)} groups")

    # Group recognitions by kind
    by_kind = defaultdict(list)
    for r in recogs:
        by_kind[r['kind']].append(r)

    # Heuristic evaluation
    h_prism = evaluate_heuristics(by_kind.get('prism', []), PRISM_HEURISTICS)
    h_aw = evaluate_heuristics(by_kind.get('angled_wall', []), ANGLED_WALL_HEURISTICS)
    h_sub = evaluate_heuristics(
        [{'rec': s['rec'], 'solid_idx': s['frag_indices'][0]} for s in subtract_groups],
        SUBTRACT_HEURISTICS,
    )

    return {
        'label': label,
        'path': path,
        'n_solids_tested': n,
        'n_solids_full': n_total,
        'recognitions': {
            'prism':       [serialize_recog(r) for r in by_kind.get('prism', [])],
            'angled_wall': [serialize_recog(r) for r in by_kind.get('angled_wall', [])],
            'bevel':       [serialize_recog(r) for r in by_kind.get('bevel', [])],
            'clip':        [serialize_recog(r) for r in by_kind.get('clip', [])],
        },
        'subtract_groups': [serialize_subtract(s) for s in subtract_groups],
        'heuristic_eval': {
            'prism':       h_prism,
            'angled_wall': h_aw,
            'subtract':    h_sub,
        },
        'time_seconds': sub_t,
    }


def analyze_synthetic():
    """Run recognizers on synthetic test VMFs (known TRUE positives).

    These are .vmf files generated by the FORWARD converter from .vmdsl helpers,
    so they're guaranteed to BE the helper output. Any recognition here is a
    true positive; any heuristic that rejects these is causing a false negative.
    """
    synth_results = []
    for kind, prefix, heuristics in [
        ('prism', 'prism_', PRISM_HEURISTICS),
        ('angled_wall', 'angled_wall_', ANGLED_WALL_HEURISTICS),
    ]:
        for vmf_path in sorted(SYNTH_DIR.glob(f'{prefix}*.vmf')):
            text = vmf_path.read_text(encoding='utf-8', errors='replace')
            doc = v._parse_vmf_document_rich(text)
            solids = doc.world_solids
            if not solids:
                continue
            recogs = analyze_solid_recognitions(solids)
            matched = [r for r in recogs if r['kind'] == kind]
            # Heuristic false negatives + detailed reject reasons
            fn_details = {}
            for name, fn in heuristics:
                rej = 0
                reject_samples = []
                for r in matched:
                    try:
                        passes, reason = fn(r['rec'])
                    except Exception as e:
                        passes, reason = True, f"err: {e}"
                    if not passes:
                        rej += 1
                        if len(reject_samples) < 3:
                            sid = r.get('solid_idx', 0)
                            try:
                                sample_aabb = solid_aabb(solids[sid]) if sid < len(solids) else None
                            except Exception:
                                sample_aabb = None
                            reject_samples.append({
                                'reason': reason,
                                'aabb': sample_aabb,
                            })
                fn_details[name] = {'rejected': rej, 'total': len(matched),
                                     'samples': reject_samples}
            # Also store recognition details for the matched kind
            matched_details = []
            for r in matched:
                d = serialize_recog(r)
                matched_details.append(d)
            synth_results.append({
                'kind': kind,
                'vmf': vmf_path.name,
                'n_solids': len(solids),
                'n_matched': len(matched),
                'false_negatives': fn_details,
                'matched_details': matched_details,
            })

    # Subtract synthetics
    for vmf_path in sorted(SYNTH_DIR.glob('subtract_*.vmf')):
        text = vmf_path.read_text(encoding='utf-8', errors='replace')
        doc = v._parse_vmf_document_rich(text)
        solids = doc.world_solids
        if not solids:
            continue
        # Run recognize_subtract_groups on synthetic. These VMFs may have >3 fragments.
        groups = v.recognize_subtract_groups(solids, [False] * len(solids))
        matched = groups  # subtract groups found
        fn_count = {}
        for name, fn in SUBTRACT_HEURISTICS:
            rej = 0
            for idxs, kind_str, rec in matched:
                rec._frag_count = len(idxs)
                try:
                    passes, _ = fn(rec)
                except Exception:
                    passes = True
                if not passes:
                    rej += 1
            fn_count[name] = {'rejected': rej, 'total': len(matched)}
        synth_results.append({
            'kind': 'subtract',
            'vmf': vmf_path.name,
            'n_solids': len(solids),
            'n_matched': len(matched),
            'false_negatives': fn_count,
        })

    return synth_results


# ============================================================================
# CLI
# ============================================================================

def main():
    enable_utf8_console()
    ap = argparse.ArgumentParser()
    ap.add_argument('--map', choices=list(TF2_MAPS.keys()) + ['all'],
                    default='all')
    ap.add_argument('--n', type=int, default=DEFAULT_N,
                    help='Subset size for TF2 maps (snakewater is force-reduced)')
    ap.add_argument('--synthetic', action='store_true',
                    help='Also run heuristics on synthetic test VMFs (TPs)')
    ap.add_argument('--json', default=None,
                    help='Write JSON results to this path')
    args = ap.parse_args()

    # Pick maps to run
    if args.map == 'all':
        maps_to_run = list(TF2_MAPS.keys())
    else:
        maps_to_run = [args.map]

    results = {}
    for name in maps_to_run:
        path = TF2_MAPS[name]
        n = SNAKEWATER_N if name == 'snakewater' else args.n
        try:
            results[name] = analyze_map(path, n, name)
        except Exception as e:
            import traceback
            traceback.print_exc()
            results[name] = {'error': str(e), 'label': name, 'path': path}

    # Optional synthetic test
    if args.synthetic:
        print("\n[SYNTHETIC] running on known true-positive VMFs...")
        results['__synthetic__'] = analyze_synthetic()

    # Print summary
    print("\n" + "=" * 72)
    print("SUMMARY")
    print("=" * 72)
    for name, r in results.items():
        if 'error' in r:
            print(f"\n[{name}] ERROR: {r['error']}")
            continue
        if name == '__synthetic__':
            print("\n--- SYNTHETIC (true positives) ---")
            for s in r:
                fn = s['false_negatives']
                fn_str = ', '.join(f"{k}:{v['rejected']}/{v['total']}" for k, v in fn.items())
                print(f"  {s['vmf']:<45s} {s['kind']:<12s} matched={s['n_matched']}  FN: {fn_str}")
            continue
        print(f"\n[{name}] n={r['n_solids_tested']}")
        recs = r['recognitions']
        for k in ('prism', 'angled_wall', 'bevel', 'clip'):
            n = len(recs[k])
            if n > 0:
                print(f"  {k}: {n} matches")
        print(f"  subtract groups: {len(r['subtract_groups'])}")
        # Heuristic summary
        for kind in ('prism', 'angled_wall', 'subtract'):
            h = r['heuristic_eval'][kind]
            n_total = h[0]['n_total'] if h else 0
            if n_total == 0:
                continue
            print(f"  [{kind}] heuristic rejection rates (n={n_total}):")
            for he in h:
                pct = 100 * he['reject_rate']
                print(f"    {he['heuristic']:<35s} {he['n_rejected']:>3d}/{he['n_total']} ({pct:.0f}%)")

    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=2, default=str),
                                   encoding='utf-8')
        print(f"\nJSON written: {args.json}")


if __name__ == '__main__':
    main()
