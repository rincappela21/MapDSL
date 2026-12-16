#!/usr/bin/env python3
"""Profile the VMF→MapDSL converter on subsets of cp_snakewater_final1_d.

GOAL: pinpoint the O(n²) performance bottleneck(s) responsible for the
176-second conversion time on a 200-solid subset (vs 2-20s on other maps),
and measure the potential impact of several proposed optimizations
(spatial indexing, material pre-grouping, AABB pre-sorting, face caching).

Usage:
    python3 profile_converter.py
    python3 profile_converter.py --map /path/to/pl_goldrush_d.vmf
    python3 profile_converter.py --sizes 50 100 150 200 --profile

Output: prints to stdout; writes a markdown summary to perf_findings.md.
"""
import os
import sys
import time
import cProfile
import pstats
import io
import argparse
import tempfile
from pathlib import Path
from collections import defaultdict, Counter

# Repo-relative module discovery (works on any OS and cwd).
_REPO_ROOT = Path(__file__).resolve().parent.parent
for _p in (str(_REPO_ROOT / "src"), str(_REPO_ROOT / "src" / "preview")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import mapdsl.reverse.converter as v
import vmf_mesh
from mapdsl.console_compat import enable_utf8_console

# Decompiled TF2 maps are not bundled; point MAPDSL_TF2_DIR at them.
_TF2_DIR = Path(os.environ.get("MAPDSL_TF2_DIR", str(Path(tempfile.gettempdir()) / "tf2maps")))
DEFAULT_MAP = str(_TF2_DIR / "cp_snakewater_final1_d.vmf")


# ---------------------------------------------------------------------------
# Helpers: parse once, build subset docs in-memory
# ---------------------------------------------------------------------------

def _parse_full(vmf_path):
    """Parse the full VMF once; return (text, VmfDocument, n_solids_full)."""
    text = Path(vmf_path).read_text(encoding='utf-8', errors='replace')
    doc = v._parse_vmf_document_rich(text)
    return text, doc, len(doc.world_solids)


def _subset_doc(doc, n):
    """Return a shallow-cloned VmfDocument with only the first n world solids.

    Cloning is necessary because recognize_subtract_groups mutates
    `consumed` lists tied to doc.world_solids length, and the emitter
    walks the whole doc. We only swap out world_solids.
    """
    import copy
    sub = copy.copy(doc)  # shallow copy — keep other attrs shared
    sub.world_solids = doc.world_solids[:n]
    return sub


# ---------------------------------------------------------------------------
# Phase timing: break the conversion into parse + emit (which internally
# runs recognize_multi_brush_groups + recognize_subtract_groups)
# ---------------------------------------------------------------------------

def time_emit(doc, repeat=1):
    """Time emit_document on the given doc; return mean seconds."""
    emitter = v.MapDSLEmitter(phase=6)
    # warm once if repeat > 1
    times = []
    for _ in range(repeat):
        t0 = time.perf_counter()
        _ = emitter.emit_document(doc)
        times.append(time.perf_counter() - t0)
    return sum(times) / len(times)


# ---------------------------------------------------------------------------
# Per-subsystem timing: monkey-patch recognize_subtract_groups and
# recognize_multi_brush_groups to measure their isolated cost.
# ---------------------------------------------------------------------------

_ORIG_MULTI = v.recognize_multi_brush_groups
_ORIG_SUB = v.recognize_subtract_groups
_TIMINGS = {'multi': 0.0, 'sub': 0.0, 'multi_calls': 0, 'sub_calls': 0}


def _timed_multi(solids, *a, **kw):
    t0 = time.perf_counter()
    r = _ORIG_MULTI(solids, *a, **kw)
    _TIMINGS['multi'] += time.perf_counter() - t0
    _TIMINGS['multi_calls'] += 1
    return r


def _timed_sub(solids, *a, **kw):
    t0 = time.perf_counter()
    r = _ORIG_SUB(solids, *a, **kw)
    _TIMINGS['sub'] += time.perf_counter() - t0
    _TIMINGS['sub_calls'] += 1
    return r


def install_timers():
    v.recognize_multi_brush_groups = _timed_multi
    v.recognize_subtract_groups = _timed_sub
    # The emitter references these by module attribute, so the patch
    # takes effect for emit_document's internal calls.


def reset_timers():
    _TIMINGS['multi'] = 0.0
    _TIMINGS['sub'] = 0.0
    _TIMINGS['multi_calls'] = 0
    _TIMINGS['sub_calls'] = 0


# ---------------------------------------------------------------------------
# Spatial + material characterization of a solids list (used to estimate
# the impact of spatial indexing and material pre-grouping).
# ---------------------------------------------------------------------------

def solid_aabb(solid):
    """Return (xmin, ymin, zmin, xmax, ymax, zmax) for a solid."""
    xs, ys, zs = [], [], []
    for s in solid.sides:
        for p in (s.p1, s.p2, s.p3):
            xs.append(p[0]); ys.append(p[1]); zs.append(p[2])
    if not xs:
        return None
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


def aabb_overlap_count(aabbs, radius_factor=2.0, sample=None):
    """For each AABB, count how many other AABBs are within radius_factor
    times its own max dimension on each axis (a "2x AABB radius" test).

    Returns (mean, median, p95, max, total_pairs_examined, total_within).
    """
    import statistics
    n = len(aabbs)
    if n == 0:
        return (0, 0, 0, 0, 0, 0)
    sample_idx = sample if sample is not None else list(range(n))
    per_solid_counts = []
    total_within = 0
    total_pairs_examined = 0
    for i in sample_idx:
        ai = aabbs[i]
        if ai is None:
            per_solid_counts.append(0)
            continue
        # Diagonal-ish radius: use max side length of this solid * factor
        dx = ai[3] - ai[0]
        dy = ai[4] - ai[1]
        dz = ai[5] - ai[2]
        rad = radius_factor * max(dx, dy, dz)
        cnt = 0
        for j in range(n):
            if j == i:
                continue
            aj = aabbs[j]
            if aj is None:
                continue
            total_pairs_examined += 1
            # Quick reject: is j's center within `rad` of i's center on each axis?
            ci = ((ai[0] + ai[3]) * 0.5, (ai[1] + ai[4]) * 0.5, (ai[2] + ai[5]) * 0.5)
            cj = ((aj[0] + aj[3]) * 0.5, (aj[1] + aj[4]) * 0.5, (aj[2] + aj[5]) * 0.5)
            if (abs(ci[0] - cj[0]) <= rad and
                abs(ci[1] - cj[1]) <= rad and
                abs(ci[2] - cj[2]) <= rad):
                cnt += 1
                total_within += 1
        per_solid_counts.append(cnt)
    mean = sum(per_solid_counts) / len(per_solid_counts) if per_solid_counts else 0
    sorted_c = sorted(per_solid_counts)
    median = sorted_c[len(sorted_c) // 2] if sorted_c else 0
    p95 = sorted_c[int(len(sorted_c) * 0.95)] if sorted_c else 0
    mx = max(per_solid_counts) if per_solid_counts else 0
    return (mean, median, p95, mx, total_pairs_examined, total_within)


def material_group_stats(solids):
    """Return (n_distinct, group_sizes) for dominant materials."""
    mats = [v._dominant_material(s.sides) for s in solids]
    counter = Counter(mats)
    sizes = sorted(counter.values(), reverse=True)
    return (len(counter), sizes)


def strict_aabb_overlap_count(aabbs, solids, sample=None, tol=1.0):
    """Count how many OTHER solids strictly overlap (or touch within `tol`)
    each sampled solid. This is the EXACT test the BFS does at line 3187-3190
    of recognize_subtract_groups, so it gives the true candidate-set size that
    a spatial index would deliver.

    Returns (mean, median, p95, max, total_pairs_within, total_pairs_examined).
    """
    n = len(aabbs)
    if n == 0:
        return (0, 0, 0, 0, 0, 0)
    sample_idx = sample if sample is not None else list(range(n))
    mats = [v._dominant_material(s.sides) for s in solids]
    per_solid = []
    total_within = 0
    total_pairs = 0
    for i in sample_idx:
        ai = aabbs[i]
        if ai is None:
            per_solid.append(0)
            continue
        cnt = 0
        for j in range(n):
            if j == i:
                continue
            aj = aabbs[j]
            if aj is None:
                continue
            total_pairs += 1
            # The EXACT test from vmf_to_mapdsl.py line 3187-3190
            ox = min(ai[3], aj[3]) - max(ai[0], aj[0])
            oy = min(ai[4], aj[4]) - max(ai[1], aj[1])
            oz = min(ai[5], aj[5]) - max(ai[2], aj[2])
            if ox >= -tol and oy >= -tol and oz >= -tol:
                cnt += 1
                total_within += 1
        per_solid.append(cnt)
    sc = sorted(per_solid)
    return (
        sum(per_solid) / len(per_solid),
        sc[len(sc) // 2],
        sc[int(len(sc) * 0.95)] if sc else 0,
        max(per_solid),
        total_within,
        total_pairs,
    )


def strict_aabb_overlap_with_material(aabbs, solids, sample=None, tol=1.0):
    """Strict AABB overlap, but only same-material candidates (counts what
    a spatial index + material pre-grouping would deliver)."""
    n = len(aabbs)
    if n == 0:
        return (0, 0, 0, 0, 0)
    mats = [v._dominant_material(s.sides) for s in solids]
    by_mat = defaultdict(list)
    for i, m in enumerate(mats):
        by_mat[m].append(i)
    sample_idx = sample if sample is not None else list(range(n))
    per_solid = []
    total_within = 0
    for i in sample_idx:
        ai = aabbs[i]
        if ai is None:
            per_solid.append(0)
            continue
        m = mats[i]
        cnt = 0
        for j in by_mat.get(m, []):
            if j == i:
                continue
            aj = aabbs[j]
            if aj is None:
                continue
            ox = min(ai[3], aj[3]) - max(ai[0], aj[0])
            oy = min(ai[4], aj[4]) - max(ai[1], aj[1])
            oz = min(ai[5], aj[5]) - max(ai[2], aj[2])
            if ox >= -tol and oy >= -tol and oz >= -tol:
                cnt += 1
                total_within += 1
        per_solid.append(cnt)
    sc = sorted(per_solid)
    return (
        sum(per_solid) / len(per_solid),
        sc[len(sc) // 2],
        sc[int(len(sc) * 0.95)] if sc else 0,
        max(per_solid),
        total_within,
    )


def aabb_overlap_with_material(aabbs, solids, radius_factor=2.0, sample=None):
    """Like aabb_overlap_count, but restricts candidates to the SAME material
    (simulates the impact of material pre-grouping BEFORE spatial check).
    """
    mats = [v._dominant_material(s.sides) for s in solids]
    by_mat = defaultdict(list)
    for i, m in enumerate(mats):
        by_mat[m].append(i)
    sample_idx = sample if sample is not None else list(range(len(solids)))
    per_solid = []
    total_within = 0
    for i in sample_idx:
        ai = aabbs[i]
        if ai is None:
            per_solid.append(0)
            continue
        dx = ai[3] - ai[0]; dy = ai[4] - ai[1]; dz = ai[5] - ai[2]
        rad = radius_factor * max(dx, dy, dz)
        m = mats[i]
        cnt = 0
        for j in by_mat.get(m, []):
            if j == i:
                continue
            aj = aabbs[j]
            if aj is None:
                continue
            ci = ((ai[0] + ai[3]) * 0.5, (ai[1] + ai[4]) * 0.5, (ai[2] + ai[5]) * 0.5)
            cj = ((aj[0] + aj[3]) * 0.5, (aj[1] + aj[4]) * 0.5, (aj[2] + aj[5]) * 0.5)
            if (abs(ci[0] - cj[0]) <= rad and
                abs(ci[1] - cj[1]) <= rad and
                abs(ci[2] - cj[2]) <= rad):
                cnt += 1
                total_within += 1
        per_solid.append(cnt)
    if not per_solid:
        return (0, 0, 0, 0, 0)
    mean = sum(per_solid) / len(per_solid)
    sc = sorted(per_solid)
    return (mean, sc[len(sc) // 2], sc[int(len(sc) * 0.95)], max(per_solid), total_within)


# ---------------------------------------------------------------------------
# Scaling sweep — run convert on subsets of size N and record time.
# ---------------------------------------------------------------------------

def scaling_sweep(vmf_path, sizes, do_profile=False):
    print(f"\n{'='*70}\n  SCALING SWEEP: {Path(vmf_path).name}\n{'='*70}")
    text, doc_full, n_full = _parse_full(vmf_path)
    print(f"  Full map: {n_full:,} solids")

    results = []
    for n in sizes:
        n = min(n, n_full)
        sub = _subset_doc(doc_full, n)
        reset_timers()
        install_timers()
        t_emit = time_emit(sub, repeat=1)
        results.append({
            'n': n,
            'emit_s': t_emit,
            'multi_s': _TIMINGS['multi'],
            'sub_s': _TIMINGS['sub'],
            'multi_calls': _TIMINGS['multi_calls'],
            'sub_calls': _TIMINGS['sub_calls'],
        })
        r = results[-1]
        print(f"  n={n:>5}  emit={r['emit_s']:7.2f}s  "
              f"multi={r['multi_s']:7.2f}s({r['multi_calls']}c)  "
              f"sub={r['sub_s']:7.2f}s({r['sub_calls']}c)")

    # Scaling fit: if time ∝ n^k, log-log slope
    print("\n  Scaling analysis (emit time vs n):")
    if len(results) >= 2:
        import math
        for i in range(1, len(results)):
            n0, t0 = results[i - 1]['n'], results[i - 1]['emit_s']
            n1, t1 = results[i]['n'], results[i]['emit_s']
            if t0 > 0 and t1 > 0 and n1 > n0:
                slope = math.log(t1 / t0) / math.log(n1 / n0)
                print(f"    n={n0:>5}→{n1:>5}: t={t0:.2f}→{t1:.2f}s  "
                      f"→ slope={slope:.2f} (1=linear, 2=quadratic)")

    if do_profile and results:
        n_profile = min(200, n_full)
        print(f"\n{'='*70}\n  cProfile on n={n_profile} (top 30 by cumtime)\n{'='*70}")
        sub = _subset_doc(doc_full, n_profile)
        emitter = v.MapDSLEmitter(phase=6)
        pr = cProfile.Profile()
        pr.enable()
        _ = emitter.emit_document(sub)
        pr.disable()
        s = io.StringIO()
        ps = pstats.Stats(pr, stream=s).sort_stats('cumulative')
        ps.print_stats(30)
        print(s.getvalue())

        # Also dump top 30 by tottime (where time is actually spent, not incl. callees)
        s2 = io.StringIO()
        ps2 = pstats.Stats(pr, stream=s2).sort_stats('tottime')
        ps2.print_stats(30)
        print("\n--- top 30 by tottime ---")
        print(s2.getvalue())

    return results


# ---------------------------------------------------------------------------
# Spatial + material characterization of the FULL snakewater map
# ---------------------------------------------------------------------------

def characterize_map(vmf_path, sample_n=200):
    print(f"\n{'='*70}\n  SPATIAL/MATERIAL CHARACTERIZATION: {Path(vmf_path).name}\n{'='*70}")
    text, doc, n_full = _parse_full(vmf_path)
    solids = doc.world_solids
    aabbs = [solid_aabb(s) for s in solids]
    print(f"  Solids: {n_full:,}")

    # Material grouping (over the FULL map)
    n_mats, sizes = material_group_stats(solids)
    print(f"\n  Distinct dominant materials: {n_mats:,}")
    print(f"  Largest 10 group sizes: {sizes[:10]}")
    print(f"  Mean group size: {sum(sizes)/len(sizes):.1f}  "
          f"Median: {sizes[len(sizes)//2]}")

    # Spatial overlap — sample first 200 solids (matches the failing test)
    sample = list(range(min(sample_n, n_full)))
    print(f"\n  Spatial overlap (sample of {len(sample)} solids vs full map):")
    mean, med, p95, mx, pairs, within = aabb_overlap_count(
        aabbs, radius_factor=2.0, sample=sample)
    print(f"    2x-AABB-radius neighbors per solid (vs ALL {n_full:,}):")
    print(f"      mean={mean:.1f}  median={med}  p95={p95}  max={mx}")
    print(f"      brute-force pairs examined: {pairs:,}  within: {within:,}")
    if n_full > 0:
        print(f"      → reduction factor vs O(n²): "
              f"{n_full / (mean if mean else 1):.1f}x "
              f"(spatial index would scan {mean:.0f} candidates instead of {n_full})")

    # With material pre-grouping
    mean2, med2, p952, mx2, within2 = aabb_overlap_with_material(
        aabbs, solids, radius_factor=2.0, sample=sample)
    print(f"\n    With material pre-grouping (same-material, 2x radius):")
    print(f"      mean={mean2:.1f}  median={med2}  p95={p952}  max={mx2}")
    print(f"      → reduction factor vs O(n²) per-material: "
          f"{n_full / (mean2 if mean2 else 1):.1f}x")

    # STRICT AABB overlap (the actual BFS test) — true spatial-index benefit
    print(f"\n    STRICT AABB overlap (the actual BFS test, tol=1 HU):")
    smean, smed, sp95, smx, swithin, spairs = strict_aabb_overlap_count(
        aabbs, solids, sample=sample)
    print(f"      mean={smean:.1f}  median={smed}  p95={sp95}  max={smx}")
    print(f"      total pairs within tolerance: {swithin:,} / {spairs:,} examined")
    print(f"      → spatial index scans {smean:.0f} candidates vs {n_full:,} "
          f"→ {n_full / (smean if smean else 1):.1f}x fewer comparisons")

    # STRICT AABB + material pre-grouping — combined optimization
    print(f"\n    STRICT AABB overlap + material pre-grouping (combined):")
    cmean, cmed, cp95, cmx, cwithin = strict_aabb_overlap_with_material(
        aabbs, solids, sample=sample)
    print(f"      mean={cmean:.1f}  median={cmed}  p95={cp95}  max={cmx}")
    print(f"      → combined reduction vs O(n²): "
          f"{n_full / (cmean if cmean else 1):.1f}x")

    return {
        'n_solids': n_full,
        'n_materials': n_mats,
        'largest_groups': sizes[:10],
        'mean_neighbors_2x': mean,
        'mean_neighbors_2x_same_material': mean2,
        'mean_neighbors_strict_aabb': smean,
        'mean_neighbors_strict_aabb_same_material': cmean,
        'p95_neighbors_strict_aabb': sp95,
        'max_neighbors_strict_aabb': smx,
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    enable_utf8_console()
    ap = argparse.ArgumentParser()
    ap.add_argument('--map', default=DEFAULT_MAP)
    ap.add_argument('--sizes', type=int, nargs='+', default=[50, 100, 150, 200, 300])
    ap.add_argument('--profile', action='store_true',
                    help='Run cProfile on n=200 and dump top-30 stats')
    ap.add_argument('--characterize-only', action='store_true',
                    help='Skip scaling sweep, just characterize the map')
    args = ap.parse_args()

    if not args.characterize_only:
        scaling_sweep(args.map, args.sizes, do_profile=args.profile)

    characterize_map(args.map, sample_n=200)


if __name__ == '__main__':
    main()
