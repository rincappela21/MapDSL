#!/usr/bin/env python3
"""Run the VMF→MapDSL converter on real-world maps and report recognition stats.

Runs the converter over the bundled real-world sample maps and reports:
- Total solids
- Recognition breakdown (box, cylinder, wedge, stairs, hollow, angled_wall, prism, bevel, clip, subtract)
- Coverage percentage (recognized vs raw fallback)
- Time taken
- Any errors/crashes

Cross-platform: paths are derived from this file, and the map directory can
be pointed elsewhere with the MAPDSL_VMF_DIR environment variable. Missing
maps are skipped rather than crashing.
"""
import os
import sys
import time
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

# Where the sample .vmf files live. Override with MAPDSL_VMF_DIR=...
if os.environ.get("MAPDSL_VMF_DIR"):
    _VMF_DIRS = [Path(os.environ["MAPDSL_VMF_DIR"])]
else:
    _VMF_DIRS = [_REPO_ROOT, _REPO_ROOT / "proof_of_concept"]

_SAMPLE_NAMES = [
    "showcase.vmf",
    "ultimate_stress.vmf",
    "stress_test.vmf",
    "map.vmf",
    "project_frostpoint.vmf",
    "project_frostpoint2.vmf",
]


def _find_map(name: str) -> str:
    """Return the first existing path for *name* across the search dirs."""
    for d in _VMF_DIRS:
        candidate = d / name
        if candidate.exists():
            return str(candidate)
    return str(_VMF_DIRS[0] / name)   # reported as SKIP by main()


VMF_FILES = [_find_map(n) for n in _SAMPLE_NAMES]


def analyze_vmf(vmf_path: str):
    """Run the converter on a VMF and report stats."""
    name = Path(vmf_path).stem
    print(f"\n{'='*60}")
    print(f"  {name}.vmf")
    print(f"{'='*60}")

    # Read VMF text
    vmf_text = Path(vmf_path).read_text(encoding='utf-8', errors='replace')
    file_size = len(vmf_text)

    # Parse solids
    t0 = time.time()
    solids = vmf_mesh.parse_vmf(vmf_path)
    parse_time = time.time() - t0
    print(f"  File size: {file_size:,} bytes")
    print(f"  Solids: {len(solids)}")
    print(f"  Parse time: {parse_time:.2f}s")

    # Count entities
    root = vmf_mesh._parse_root(vmf_text)
    entities = root.get("entity", [])
    print(f"  Entities: {len(entities)}")

    # Run converter
    t0 = time.time()
    try:
        result = v.convert_vmf_text(vmf_text, phase=6)
        convert_time = time.time() - t0
        output_size = len(result)
        print(f"  Convert time: {convert_time:.2f}s")
        print(f"  Output size: {output_size:,} bytes")
    except Exception as e:
        print(f"  CONVERT ERROR: {e}")
        import traceback
        traceback.print_exc()
        return

    # Extract stats from the output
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

    # Calculate coverage
    total_recognized = sum(stats.values())
    raw_count = stats.get('raw', 0)
    recognized_count = total_recognized - raw_count
    coverage = 100 * recognized_count / total_recognized if total_recognized > 0 else 0

    print("\n  Recognition breakdown:")
    for k in sorted(stats.keys()):
        print(f"    {k:20s}: {stats[k]}")
    print(f"\n  Coverage: {recognized_count}/{total_recognized} ({coverage:.1f}%)")

    # Count lines in output
    output_lines = result.count('\n')
    print(f"  Output lines: {output_lines}")

    # Save the output
    out_dir = _TESTS_DIR / "out" / "realworld"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{name}_rev.vmdsl"
    Path(out_path).write_text(result, encoding='utf-8')
    print(f"  Saved: {out_path}")

    return {
        'name': name,
        'file_size': file_size,
        'solids': len(solids),
        'entities': len(entities),
        'stats': stats,
        'coverage': coverage,
        'convert_time': convert_time,
        'output_size': output_size,
    }


def main():
    print("VMF → MapDSL Converter — Real-World Map Recognition Report")
    print("=" * 60)

    all_results = []
    for vmf_path in VMF_FILES:
        if not Path(vmf_path).exists():
            print(f"\nSKIP (not found): {vmf_path}")
            continue
        result = analyze_vmf(vmf_path)
        if result:
            all_results.append(result)

    # Summary table
    print(f"\n\n{'='*60}")
    print("SUMMARY")
    print(f"{'='*60}")
    print(f"{'Map':<30s} {'Solids':>8s} {'Entities':>10s} {'Coverage':>10s} {'Time':>8s}")
    print("-" * 70)
    for r in all_results:
        print(f"{r['name']:<30s} {r['solids']:>8d} {r['entities']:>10d} {r['coverage']:>9.1f}% {r['convert_time']:>7.2f}s")

    # Aggregate stats
    total_solids = sum(r['solids'] for r in all_results)
    total_entities = sum(r['entities'] for r in all_results)
    avg_coverage = sum(r['coverage'] for r in all_results) / len(all_results) if all_results else 0
    total_time = sum(r['convert_time'] for r in all_results)

    print("-" * 70)
    print(f"{'TOTAL':<30s} {total_solids:>8d} {total_entities:>10d} {avg_coverage:>9.1f}% {total_time:>7.2f}s")

    # Helper usage across all maps
    all_stats = {}
    for r in all_results:
        for k, val in r['stats'].items():
            all_stats[k] = all_stats.get(k, 0) + val

    print("\nHelper usage across all maps:")
    for k in sorted(all_stats.keys()):
        print(f"  {k:20s}: {all_stats[k]}")


if __name__ == "__main__":
    main()
