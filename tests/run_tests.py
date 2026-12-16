#!/usr/bin/env python3
"""Run all MapDSL tests: compile → reverse-convert → recompile → compare.

For each .vmdsl test file:
  1. Compile to .vmf using mapdsl.py
  2. Reverse-convert .vmf back to .vmdsl using vmf_to_mapdsl.py
  3. Recompile the reversed .vmdsl to .vmf
  4. Compare the original and reversed VMFs (AABB-based)

Cross-platform: every path is derived from this file's location, child
processes are launched with ``sys.executable`` (Windows has no ``python3``),
and captured output is decoded as UTF-8.

Usage:
    python tests/run_tests.py [--filter <pattern>]
    python tests/run_tests.py --filter subtract     # only run subtract tests
    python tests/run_tests.py --filter angled_wall  # only run angled_wall tests
"""
from __future__ import annotations
import argparse
import subprocess
import sys
import time
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
SRC_DIR = REPO_ROOT

# Shared console helper (keeps Unicode output working on Windows).
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))
from mapdsl.console_compat import enable_utf8_console  # noqa: E402

enable_utf8_console()

VMDSL_DIR = TESTS_DIR / "vmdsl"
_OUT = TESTS_DIR / "out"
VMF_DIR = _OUT / "vmf"
REV_DIR = _OUT / "rev"
REV_VMF_DIR = _OUT / "rev_vmf"
REPORTS_DIR = _OUT / "reports"

MAPDSL_MODULE = "mapdsl"
REVERSE_MODULE = "mapdsl.reverse.converter"
ROUNDTRIP_CHECK_MODULE = "mapdsl.reverse.roundtrip_check"

for d in [VMF_DIR, REV_DIR, REV_VMF_DIR, REPORTS_DIR]:
    d.mkdir(parents=True, exist_ok=True)


def run_cmd(cmd: list[str], timeout: float = 30.0) -> tuple[bool, str]:
    """Run a command, return (success, output)."""
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace", cwd=REPO_ROOT,
        )
        return result.returncode == 0, result.stderr + result.stdout
    except subprocess.TimeoutExpired:
        return False, f"TIMEOUT after {timeout}s"
    except Exception as e:
        return False, f"ERROR: {e}"


def compile_vmdsl(vmdsl_path: Path, vmf_path: Path) -> tuple[bool, str]:
    """Compile .vmdsl to .vmf."""
    cmd = [sys.executable, "-m", MAPDSL_MODULE, "compile",
           str(vmdsl_path), "-o", str(vmf_path)]
    return run_cmd(cmd, timeout=60.0)


def reverse_vmf(vmf_path: Path, rev_vmdsl_path: Path) -> tuple[bool, str]:
    """Reverse-convert .vmf to .vmdsl."""
    cmd = [sys.executable, "-m", REVERSE_MODULE, str(vmf_path), "--phase", "6",
           "-o", str(rev_vmdsl_path)]
    return run_cmd(cmd, timeout=60.0)


def recompile_vmdsl(vmdsl_path: Path, vmf_path: Path) -> tuple[bool, str]:
    """Recompile the reversed .vmdsl to .vmf."""
    cmd = [sys.executable, "-m", MAPDSL_MODULE, "compile",
           str(vmdsl_path), "-o", str(vmf_path)]
    return run_cmd(cmd, timeout=60.0)


def compare_vmfs(vmf_a: Path, vmf_b: Path) -> tuple[bool, str]:
    """Compare two VMFs using the roundtrip checker."""
    cmd = [sys.executable, "-m", ROUNDTRIP_CHECK_MODULE, str(vmf_a), str(vmf_b)]
    success, output = run_cmd(cmd, timeout=30.0)
    # The roundtrip checker prints [PASS] or [FAIL]
    aabb_pass = "[PASS] Solid AABBs match" in output
    ent_pass = "[PASS] Entity count" in output
    overall_pass = aabb_pass and ent_pass
    return overall_pass, output


def run_one_test(vmdsl_path: Path) -> dict:
    """Run the full test pipeline for one .vmdsl file."""
    name = vmdsl_path.stem
    result = {
        'name': name,
        'path': str(vmdsl_path),
        'compile_ok': False,
        'reverse_ok': False,
        'recompile_ok': False,
        'roundtrip_ok': False,
        'compile_msg': '',
        'reverse_msg': '',
        'recompile_msg': '',
        'roundtrip_msg': '',
        'time_sec': 0.0,
    }

    t0 = time.time()
    vmf_path = VMF_DIR / f"{name}.vmf"
    rev_vmdsl_path = REV_DIR / f"{name}.vmdsl"
    rev_vmf_path = REV_VMF_DIR / f"{name}.vmf"

    # Step 1: compile .vmdsl → .vmf
    ok, msg = compile_vmdsl(vmdsl_path, vmf_path)
    result['compile_ok'] = ok
    result['compile_msg'] = msg.strip()[-200:] if msg else ''
    if not ok:
        result['time_sec'] = time.time() - t0
        return result

    # Step 2: reverse .vmf → .vmdsl
    ok, msg = reverse_vmf(vmf_path, rev_vmdsl_path)
    result['reverse_ok'] = ok
    result['reverse_msg'] = msg.strip()[-200:] if msg else ''
    if not ok:
        result['time_sec'] = time.time() - t0
        return result

    # Step 3: recompile reversed .vmdsl → .vmf
    ok, msg = recompile_vmdsl(rev_vmdsl_path, rev_vmf_path)
    result['recompile_ok'] = ok
    result['recompile_msg'] = msg.strip()[-200:] if msg else ''
    if not ok:
        result['time_sec'] = time.time() - t0
        return result

    # Step 4: compare original .vmf and recompiled .vmf
    ok, msg = compare_vmfs(vmf_path, rev_vmf_path)
    result['roundtrip_ok'] = ok
    result['roundtrip_msg'] = msg.strip()[-500:] if msg else ''
    result['time_sec'] = time.time() - t0
    return result


def extract_helper_stats(reverse_msg: str) -> dict:
    """Extract helper stats from the reverse conversion output."""
    stats = {}
    for line in reverse_msg.split('\n'):
        if 'Helper stats:' in line:
            # e.g. "Helper stats: subtract=1, box=2, bevel=1"
            parts = line.split('Helper stats:')[1].strip().split(',')
            for part in parts:
                part = part.strip()
                if '=' in part:
                    k, v = part.split('=', 1)
                    try:
                        stats[k.strip()] = int(v.strip())
                    except ValueError:
                        pass
    return stats


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--filter', default='', help='Only run tests matching this pattern')
    parser.add_argument('--limit', type=int, default=0, help='Max tests to run (0 = all)')
    parser.add_argument('--verbose', action='store_true', help='Show full output')
    args = parser.parse_args()

    # Find all .vmdsl test files
    test_files = sorted(VMDSL_DIR.rglob("*.vmdsl"))
    if args.filter:
        test_files = [f for f in test_files if args.filter in f.stem]
    if args.limit > 0:
        test_files = test_files[:args.limit]

    print(f"Found {len(test_files)} test files to run")
    print()

    results = []
    for i, vmdsl_path in enumerate(test_files):
        rel_path = vmdsl_path.relative_to(VMDSL_DIR)
        print(f"[{i+1}/{len(test_files)}] {rel_path} ... ", end='', flush=True)
        result = run_one_test(vmdsl_path)
        results.append(result)

        # Print status
        status = []
        if result['compile_ok']:
            status.append("compile:OK")
        else:
            status.append("compile:FAIL")
        if result['reverse_ok']:
            stats = extract_helper_stats(result['reverse_msg'])
            if stats:
                status.append(f"rev:OK({stats})")
            else:
                status.append("rev:OK")
        else:
            status.append("rev:FAIL")
        if result['recompile_ok']:
            status.append("recomp:OK")
        else:
            status.append("recomp:FAIL")
        if result['roundtrip_ok']:
            status.append("roundtrip:PASS")
        else:
            status.append("roundtrip:FAIL")
        status.append(f"{result['time_sec']:.1f}s")
        print(' '.join(status))

        if args.verbose and not result['roundtrip_ok']:
            if result['compile_msg']:
                print(f"    compile: {result['compile_msg'][:100]}")
            if result['reverse_msg']:
                print(f"    reverse: {result['reverse_msg'][:200]}")
            if result['recompile_msg']:
                print(f"    recomp:  {result['recompile_msg'][:100]}")
            if result['roundtrip_msg']:
                print(f"    roundtrip: {result['roundtrip_msg'][:300]}")

    # Summary
    print()
    print("=" * 60)
    print("SUMMARY")
    print("=" * 60)
    n = len(results)
    n_compile = sum(1 for r in results if r['compile_ok'])
    n_reverse = sum(1 for r in results if r['reverse_ok'])
    n_recompile = sum(1 for r in results if r['recompile_ok'])
    n_roundtrip = sum(1 for r in results if r['roundtrip_ok'])
    print(f"  Total tests:       {n}")
    if n > 0:
        print(f"  Compile OK:        {n_compile}/{n} ({100*n_compile/n:.0f}%)")
        print(f"  Reverse OK:        {n_reverse}/{n} ({100*n_reverse/n:.0f}%)")
        print(f"  Recompile OK:      {n_recompile}/{n} ({100*n_recompile/n:.0f}%)")
        print(f"  Round-trip PASS:   {n_roundtrip}/{n} ({100*n_roundtrip/n:.0f}%)")
    else:
        print("  (no tests matched the filter)")
    print()

    # Break down by category
    categories = {}
    for r in results:
        cat = r['name'].split('_')[0]
        if cat not in categories:
            categories[cat] = {'total': 0, 'pass': 0, 'fail': 0}
        categories[cat]['total'] += 1
        if r['roundtrip_ok']:
            categories[cat]['pass'] += 1
        else:
            categories[cat]['fail'] += 1
    print("BY CATEGORY:")
    for cat in sorted(categories.keys()):
        s = categories[cat]
        pct = 100 * s['pass'] / s['total'] if s['total'] > 0 else 0
        print(f"  {cat:20s} {s['pass']}/{s['total']} ({pct:.0f}%)")

    # List failures
    failures = [r for r in results if not r['roundtrip_ok']]
    if failures:
        print()
        print(f"FAILURES ({len(failures)}):")
        for r in failures:
            stage = 'compile' if not r['compile_ok'] else \
                    'reverse' if not r['reverse_ok'] else \
                    'recompile' if not r['recompile_ok'] else \
                    'roundtrip'
            print(f"  {r['name']:40s} [{stage}]")

    # Write report
    report_path = REPORTS_DIR / f"test_report_{int(time.time())}.txt"
    with open(report_path, 'w', encoding='utf-8') as f:
        f.write(f"Test Report ({len(results)} tests)\n")
        f.write(f"Filter: {args.filter or '(none)'}\n\n")
        for r in results:
            f.write(f"{r['name']}: ")
            f.write(f"compile={'Y' if r['compile_ok'] else 'N'} ")
            f.write(f"reverse={'Y' if r['reverse_ok'] else 'N'} ")
            f.write(f"recompile={'Y' if r['recompile_ok'] else 'N'} ")
            f.write(f"roundtrip={'PASS' if r['roundtrip_ok'] else 'FAIL'} ")
            f.write(f"({r['time_sec']:.1f}s)\n")
    print(f"\nReport written to {report_path}")

    # Non-zero exit when any round-trip failed (useful for CI).
    return 1 if failures or n == 0 else 0


if __name__ == "__main__":
    sys.exit(main())
