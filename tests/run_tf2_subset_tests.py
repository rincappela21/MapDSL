#!/usr/bin/env python3
"""Run the converter on TF2 map subsets — first N solids only.

The full maps have 6,000-10,000 solids; the O(n²) BFS would take hours.
We extract the first 500 solids from each map for a representative sample.

The maps are not bundled with the repo; point MAPDSL_TF2_DIR at a folder of
decompiled .vmf files to use them (missing maps are skipped, not fatal).
"""
import os
import sys
import time
import tempfile
from pathlib import Path

# Repo-relative module discovery (works on any OS and cwd).
_TESTS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _TESTS_DIR.parent
_SRC_DIR = _REPO_ROOT
for _p in (str(_SRC_DIR), str(_SRC_DIR / "preview")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import mapdsl.reverse.converter as v
from mapdsl.preview import vmf_mesh
from mapdsl.console_compat import enable_utf8_console

enable_utf8_console()

_TF2_DIR = Path(os.environ.get("MAPDSL_TF2_DIR", str(Path(tempfile.gettempdir()) / "tf2maps")))
TF2_MAPS = [str(_TF2_DIR / n) for n in (
    "pl_frostcliff_d.vmf",
    "koth_king_d.vmf",
    "cp_coldfront_d.vmf",
    "ctf_doublecross_event_d.vmf",
    "cp_sunshine_d.vmf",
    "cp_snakewater_final1_d.vmf",
    "pl_goldrush_d.vmf",
    "koth_slasher_d.vmf",
)]

OUT_DIR = _TESTS_DIR / "out" / "tf2_rev"
OUT_DIR.mkdir(parents=True, exist_ok=True)

SUBSET_SIZE = 500


def write_subset_vmf(solids, entities, out_path):
    """Write a subset VMF with the given solids and entities."""
    lines = ['versioninfo', '{', '\t"editorversion" "400"', '\t"editorbuild" "8814"',
             '\t"mapversion" "1"', '}', 'visgroups', '{', '}', 'world',
             '{', '\t"classname" "worldspawn"']
    
    for s in solids:
        lines.append('\tsolid')
        lines.append('\t{')
        lines.append(f'\t\t"id" "{s.solid_id}"')
        for side in s.sides:
            lines.append('\t\tside')
            lines.append('\t\t{')
            lines.append(f'\t\t\t"id" "{side.side_id}"')
            p1, p2, p3 = side.p1, side.p2, side.p3
            lines.append(f'\t\t\t"plane" "({p1[0]:.6g} {p1[1]:.6g} {p1[2]:.6g}) ({p2[0]:.6g} {p2[1]:.6g} {p2[2]:.6g}) ({p3[0]:.6g} {p3[1]:.6g} {p3[2]:.6g})"')
            lines.append(f'\t\t\t"material" "{side.material}"')
            lines.append('\t\t\t"uaxis" "[1 0 0 0] 0.25"')
            lines.append('\t\t\t"vaxis" "[0 1 0 0] 0.25"')
            lines.append('\t\t\t"rotation" "0"')
            lines.append('\t\t\t"lightmapscale" "16"')
            lines.append('\t\t\t"smoothing_groups" "0"')
            lines.append('\t\t}')
        lines.append('\t}')
    
    lines.append('}')
    
    # Add a few entities (just the first 10 to keep it small)
    for ent in entities[:10]:
        lines.append('entity')
        lines.append('{')
        for k, val in ent.items():
            if isinstance(val, str):
                lines.append(f'\t"{k}" "{val}"')
        lines.append('}')
    
    lines.append('cameras')
    lines.append('{')
    lines.append('\t"activecamera" "-1"')
    lines.append('}')
    lines.append('cordons')
    lines.append('{')
    lines.append('}')
    
    Path(out_path).write_text('\n'.join(lines), encoding='utf-8')


def analyze_vmf(vmf_path: str):
    """Run the converter on a VMF subset and report stats."""
    name = Path(vmf_path).stem
    print(f"\n{'='*70}")
    print(f"  {name}")
    print(f"{'='*70}")

    vmf_text = Path(vmf_path).read_text(encoding='utf-8', errors='replace')
    file_size = len(vmf_text)

    # Parse full map
    t0 = time.time()
    solids = vmf_mesh.parse_vmf(vmf_path)
    parse_time = time.time() - t0
    root = vmf_mesh._parse_root(vmf_text)
    entities = root.get("entity", [])
    print(f"  Full map: {file_size:,} bytes ({file_size/1024/1024:.1f} MB)")
    print(f"  Full solids: {len(solids):,}, Entities: {len(entities):,}")

    # Take subset
    subset_solids = solids[:SUBSET_SIZE]
    print(f"  Subset: {len(subset_solids)} solids (first {SUBSET_SIZE})")
    
    # Write subset VMF (cross-platform temp location)
    tmp_path = str(Path(tempfile.gettempdir()) / f"tf2_{name}_subset.vmf")
    write_subset_vmf(subset_solids, entities, tmp_path)
    
    # Parse subset to verify
    subset_text = Path(tmp_path).read_text(encoding='utf-8')
    
    # Convert subset
    t0 = time.time()
    result = v.convert_vmf_text(subset_text, phase=6)
    convert_time = time.time() - t0
    output_size = len(result)
    print(f"  Convert time: {convert_time:.2f}s")
    print(f"  Output size: {output_size:,} bytes ({output_size/1024:.1f} KB)")

    # Extract stats
    stats = {}
    for line in result.split('\n'):
        if 'Helper stats:' in line:
            parts = line.split('Helper stats:')[1].strip().split(',')
            for part in parts:
                part = part.strip()
                if '=' in part:
                    k, val = part.split('=', 1)
                    try:
                        stats[k.strip()] = int(val.strip())
                    except ValueError:
                        pass
        if 'Recognized' in line:
            print(f"  {line.strip()}")

    total_recognized = sum(stats.values())
    raw_count = stats.get('raw', 0)
    recognized_count = total_recognized - raw_count
    coverage = 100 * recognized_count / total_recognized if total_recognized > 0 else 0

    print(f"\n  Recognition breakdown:")
    for k in sorted(stats.keys()):
        print(f"    {k:20s}: {stats[k]:,}")
    print(f"\n  Coverage: {recognized_count:,}/{total_recognized:,} ({coverage:.1f}%)")

    # Save output
    out_path = OUT_DIR / f"{name}_subset.vmdsl"
    out_path.write_text(result, encoding='utf-8')
    print(f"  Saved: {out_path}")
    
    # Clean up temp
    Path(tmp_path).unlink()

    return {
        'name': name,
        'file_size': file_size,
        'full_solids': len(solids),
        'full_entities': len(entities),
        'subset_solids': len(subset_solids),
        'stats': stats,
        'coverage': coverage,
        'convert_time': convert_time,
        'output_size': output_size,
    }


def main():
    print("TF2 Decompiled Maps — Subset Recognition Report")
    print(f"(Testing first {SUBSET_SIZE} solids of each map)")
    print("=" * 70)

    all_results = []
    for vmf_path in TF2_MAPS:
        if not Path(vmf_path).exists():
            print(f"\nSKIP: {vmf_path}")
            continue
        result = analyze_vmf(vmf_path)
        if result:
            all_results.append(result)

    # Summary
    print(f"\n\n{'='*70}")
    print("SUMMARY")
    print(f"{'='*70}")
    print(f"{'Map':<35s} {'Full':>6s} {'Sub':>5s} {'Coverage':>10s} {'Time':>8s}")
    print("-" * 70)
    for r in all_results:
        print(f"{r['name']:<35s} {r['full_solids']:>6,} {r['subset_solids']:>5,} {r['coverage']:>9.1f}% {r['convert_time']:>7.2f}s")

    avg_coverage = sum(r['coverage'] for r in all_results) / len(all_results) if all_results else 0
    total_time = sum(r['convert_time'] for r in all_results)
    print("-" * 70)
    print(f"{'AVERAGE':<35s} {'':>6s} {'':>5s} {avg_coverage:>9.1f}% {total_time:>7.2f}s")

    # Aggregate helper usage
    all_stats = {}
    for r in all_results:
        for k, val in r['stats'].items():
            all_stats[k] = all_stats.get(k, 0) + val

    print(f"\nHelper usage across all subsets:")
    for k in sorted(all_stats.keys()):
        print(f"  {k:20s}: {all_stats[k]:,}")


if __name__ == "__main__":
    main()
