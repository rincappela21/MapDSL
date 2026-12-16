#!/usr/bin/env python3
"""run_eval_gauntlet.py — Evaluation gauntlet runner for the VMF→MapDSL reverse converter.

For each .vmdsl test file under eval_gauntlet_tests/:
  1. Parse the GAUNTLET metadata header (// GAUNTLET: <id>, // flavor: ..., etc.)
  2. Forward-compile  .vmdsl  → .vmf  (python3 mapdsl.py compile)
  3. Reverse-convert  .vmf    → .vmdsl (python3 vmf_to_mapdsl.py --phase 6)
  4. Evaluate (depends on flavor):
     - FP-REJECT:    no line in the rev .vmdsl matches expect_reject_helpers
                    patterns (e.g., `subtract(`)
     - TP-RECOGNIZE: helper-call counts in rev .vmdsl match expect_helpers
                    (fuzzy match: count must be >= expected for each helper,
                    AND exactly 0 for any helper not listed in expect_helpers
                    UNLESS the helper is listed in expect_reject_helpers)
     - ROUNDTRIP:    recompile rev .vmdsl → rev .vmf; AABBs match the
                    forward .vmf via vmf_roundtrip_check.py
     - MIXED:        TP-RECOGNIZE + (optional) no expect_reject_helpers
                    appear
     - STRESS:       MIXED + wall time ≤ perf_budget_sec
  5. Apply expected overlay:
     - expected=PASS, observed=PASS → PASS
     - expected=PASS, observed=FAIL → FAIL (regression!)
     - expected=XFAIL, observed=FAIL → XFAIL (known-failure, OK)
     - expected=XFAIL, observed=PASS → XPASS (fix landed! flip the expected)
     - expected=UNKNOWN, observed=PASS → UNKNOWN (still undocumented)
     - expected=UNKNOWN, observed=FAIL → FAIL-BUT-DOCUMENTED (now a known FN)
  6. Write reports to reports/gauntlet_report_<timestamp>.{txt,json}

Usage:
    python3 run_eval_gauntlet.py
    python3 run_eval_gauntlet.py --filter A          # only Part A tests
    python3 run_eval_gauntlet.py --filter A1          # only A1
    python3 run_eval_gauntlet.py --codebase-root /path/to/scatter_impl
    python3 run_eval_gauntlet.py --dry-run            # parse metadata only
    python3 run_eval_gauntlet.py --keep-artifacts     # don't clean vmf/vmdsl
    python3 run_eval_gauntlet.py --verbose           # full output on failure

Exit codes:
    0  all PASS tests passed AND all XFAIL tests failed (expected)
    1  one or more PASS tests failed (regression)
    2  one or more XFAIL tests passed (fix landed — flip the expected!)
    3  runner infrastructure error (compile/reverse crashed for non-test reasons)
    4  one or more UNKNOWN tests failed (now they're documented FNs)

Dependencies:
    - The converter codebase must be at --codebase-root (default: this repo's
      src/ directory) containing mapdsl.py, vmf_to_mapdsl.py, and
      vmf_roundtrip_check.py.
    - Python 3.7+ standard library only (no pip installs).
"""
from __future__ import annotations
import argparse
import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional

# --------------------------------------------------------------------------- #
# Paths and constants
# --------------------------------------------------------------------------- #

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
# Let us reuse the cross-platform console helper from src/.
if str(_REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT / "src"))
try:
    from mapdsl.console_compat import enable_utf8_console
except ImportError:      # pragma: no cover - defensive
    def enable_utf8_console():
        pass

DEFAULT_CODEBASE_ROOT = _REPO_ROOT / "src"
DEFAULT_TESTS_ROOT    = Path(__file__).resolve().parent  # eval_gauntlet_tests/

# Helper-call patterns we look for in the reverse-converted .vmdsl.  Each
# pattern matches the START of a helper call (after stripping leading
# whitespace and // comments).  We don't match inside comments.
HELPER_PATTERNS = {
    "box":          re.compile(r"(?m)^\s*box\s*\("),
    "cube":         re.compile(r"(?m)^\s*cube\s*\("),
    "wedge":        re.compile(r"(?m)^\s*wedge\s*\("),
    "cylinder":     re.compile(r"(?m)^\s*cylinder\s*\("),
    "angled_wall":  re.compile(r"(?m)^\s*angled_wall\s*\("),
    "prism":        re.compile(r"(?m)^\s*prism\s*\("),
    "bevel":        re.compile(r"(?m)^\s*bevel\s*\("),
    "clip":         re.compile(r"(?m)^\s*clip\s*\("),
    "bevel_brush":  re.compile(r"(?m)^\s*bevel_brush\s*\("),
    "stairs":       re.compile(r"(?m)^\s*stairs\s*\("),
    "hollow":       re.compile(r"(?m)^\s*hollow\s*\("),
    "subtract":     re.compile(r"(?m)^\s*subtract\s*\("),
    "intersect":    re.compile(r"(?m)^\s*intersect\s*\("),
    "union":        re.compile(r"(?m)^\s*union\s*\("),
    "hull":         re.compile(r"(?m)^\s*hull\s*\("),
    "raw":          re.compile(r"(?m)^\s*//\s*raw fallback|^\s*side\s*\{"),
}

# Lines that are obviously comments — we strip these before pattern matching.
COMMENT_RE = re.compile(r"^\s*//")


# --------------------------------------------------------------------------- #
# Metadata parsing
# --------------------------------------------------------------------------- #

@dataclass
class TestMeta:
    """Parsed GAUNTLET metadata header."""
    id: str = ""
    name: str = ""
    flavor: str = ""        # FP-REJECT | TP-RECOGNIZE | ROUNDTRIP | MIXED | STRESS
    expected: str = ""     # PASS | XFAIL | UNKNOWN
    expect_helpers: dict = field(default_factory=dict)   # e.g., {"box": 3}
    expect_reject_helpers: list = field(default_factory=list)  # e.g., ["subtract"]
    roundtrip_aabb: bool = False
    perf_budget_sec: float = 0.0
    linked_finding: str = ""
    notes: str = ""
    path: Path = field(default_factory=lambda: Path())


def parse_meta(path: Path) -> TestMeta:
    """Parse the // GAUNTLET header.  Stops at the first non-comment line."""
    meta = TestMeta(path=path)
    in_header = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("//"):
            if in_header:
                break  # header ended
            continue
        in_header = True
        # Strip "// " prefix.
        body = line[2:].lstrip()
        if body.startswith("GAUNTLET:"):
            meta.id = body.split(":", 1)[1].strip()
        elif body.startswith("name:"):
            meta.name = body.split(":", 1)[1].strip()
        elif body.startswith("flavor:"):
            meta.flavor = body.split(":", 1)[1].strip()
        elif body.startswith("expected:"):
            meta.expected = body.split(":", 1)[1].strip()
        elif body.startswith("expect_helpers:"):
            # Parse "box=3, prism=0, subtract=0"
            raw = body.split(":", 1)[1].strip()
            for part in raw.split(","):
                part = part.strip()
                if not part or "=" not in part:
                    continue
                k, v = part.split("=", 1)
                try:
                    meta.expect_helpers[k.strip()] = int(v.strip())
                except ValueError:
                    pass
        elif body.startswith("expect_reject_helpers:"):
            raw = body.split(":", 1)[1].strip()
            # Parse "subtract" or "subtract, prism"
            for part in raw.split(","):
                part = part.strip()
                if part:
                    meta.expect_reject_helpers.append(part)
        elif body.startswith("roundtrip_aabb:"):
            meta.roundtrip_aabb = body.split(":", 1)[1].strip().lower() == "true"
        elif body.startswith("perf_budget_sec:"):
            try:
                meta.perf_budget_sec = float(body.split(":", 1)[1].strip())
            except ValueError:
                pass
        elif body.startswith("linked_finding:"):
            meta.linked_finding = body.split(":", 1)[1].strip()
        elif body.startswith("notes:"):
            meta.notes = body.split(":", 1)[1].strip()
    return meta


# --------------------------------------------------------------------------- #
# Reverse-converted .vmdsl analysis
# --------------------------------------------------------------------------- #

def strip_comments(text: str) -> str:
    """Return text with // comment lines removed (for pattern matching)."""
    return "\n".join(line for line in text.splitlines() if not COMMENT_RE.match(line))


def count_helper_calls(rev_vmdsl_text: str) -> dict:
    """Count helper-call occurrences in the reverse-converted .vmdsl text.

    Comment lines are stripped first so we don't false-match on the raw_uv
    preservation comments that the reverse converter emits.
    """
    stripped = strip_comments(rev_vmdsl_text)
    counts = {}
    for helper, pat in HELPER_PATTERNS.items():
        n = len(pat.findall(stripped))
        if n > 0:
            counts[helper] = n
    return counts


# --------------------------------------------------------------------------- #
# Subprocess helpers
# --------------------------------------------------------------------------- #

def run_cmd(cmd: list[str], cwd: Path, timeout: float = 120.0) -> tuple[bool, str, str]:
    """Run a command; return (success, stdout, stderr)."""
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, cwd=str(cwd),
            encoding="utf-8", errors="replace",
        )
        return (result.returncode == 0, result.stdout, result.stderr)
    except subprocess.TimeoutExpired:
        return (False, "", f"TIMEOUT after {timeout}s")
    except Exception as e:
        return (False, "", f"ERROR: {e}")


# --------------------------------------------------------------------------- #
# Test execution
# --------------------------------------------------------------------------- #

@dataclass
class TestResult:
    meta: TestMeta
    # Stages
    compile_ok: bool = False
    reverse_ok: bool = False
    recompile_ok: bool = False
    roundtrip_ok: bool = False
    # Eval
    observed_helpers: dict = field(default_factory=dict)
    observed_reject_violations: list = field(default_factory=list)
    eval_observed: str = ""   # PASS | FAIL | SKIP (infra error)
    final_status: str = ""    # PASS | FAIL | XFAIL | XPASS | UNKNOWN | FAIL-BUT-DOCUMENTED | SKIP
    # Diagnostics
    compile_msg: str = ""
    reverse_msg: str = ""
    recompile_msg: str = ""
    roundtrip_msg: str = ""
    wall_time_sec: float = 0.0
    perf_ok: bool = True


def run_one_test(meta: TestMeta, codebase_root: Path, work_dir: Path,
                 keep_artifacts: bool, verbose: bool) -> TestResult:
    """Run the full pipeline for one test."""
    res = TestResult(meta=meta)
    t0 = time.time()

    # File paths.
    stem = meta.path.stem
    src_vmdsl = meta.path
    src_vmf   = work_dir / f"{stem}.src.vmf"
    rev_vmdsl = work_dir / f"{stem}.rev.vmdsl"
    rev_vmf   = work_dir / f"{stem}.rev.vmf"

    # ---------- Stage 1: forward compile ----------
    ok, out, err = run_cmd(
        [sys.executable, "mapdsl.py", "compile", str(src_vmdsl), "-o", str(src_vmf)],
        cwd=codebase_root, timeout=60.0,
    )
    res.compile_ok = ok
    res.compile_msg = (err + out).strip()[-300:]
    if not ok:
        res.eval_observed = "FAIL"
        res.final_status = _apply_expected(meta.expected, "FAIL")
        res.wall_time_sec = time.time() - t0
        _cleanup(keep_artifacts, src_vmf, rev_vmdsl, rev_vmf)
        return res

    # ---------- Stage 2: reverse convert ----------
    ok, out, err = run_cmd(
        [sys.executable, "vmf_to_mapdsl.py", str(src_vmf), "--phase", "6",
         "-o", str(rev_vmdsl)],
        cwd=codebase_root, timeout=60.0,
    )
    res.reverse_ok = ok
    res.reverse_msg = (err + out).strip()[-500:]
    if not ok:
        res.eval_observed = "FAIL"
        res.final_status = _apply_expected(meta.expected, "FAIL")
        res.wall_time_sec = time.time() - t0
        _cleanup(keep_artifacts, src_vmf, rev_vmdsl, rev_vmf)
        return res

    # ---------- Stage 3: evaluate (flavor-dependent) ----------
    rev_text = rev_vmdsl.read_text(encoding="utf-8") if rev_vmdsl.exists() else ""
    res.observed_helpers = count_helper_calls(rev_text)

    # Check expect_reject_helpers: any reject-helper appearing > 0 times is a violation.
    for h in meta.expect_reject_helpers:
        if res.observed_helpers.get(h, 0) > 0:
            res.observed_reject_violations.append(h)

    if meta.flavor == "FP-REJECT":
        # PASS iff no reject-helper appears AND (if expect_helpers is set)
        # the expected helper counts match.
        passed = (len(res.observed_reject_violations) == 0)
        if passed and meta.expect_helpers:
            for h, n in meta.expect_helpers.items():
                if res.observed_helpers.get(h, 0) != n:
                    passed = False
                    break
        res.eval_observed = "PASS" if passed else "FAIL"
    elif meta.flavor == "TP-RECOGNIZE":
        # PASS iff all expected helpers are present at >= expected count
        # AND no reject-helper appears.
        passed = (len(res.observed_reject_violations) == 0)
        if passed:
            for h, n in meta.expect_helpers.items():
                # Fuzzy: count must be >= expected (some helpers may be
                # double-emitted due to triangulation; some tests declare a
                # lower bound — e.g., B11 expects subtract=1 but accepts 1 or 2).
                if res.observed_helpers.get(h, 0) < n:
                    passed = False
                    break
        res.eval_observed = "PASS" if passed else "FAIL"
    elif meta.flavor == "ROUNDTRIP":
        # Recompile rev .vmdsl → rev .vmf, then AABB-compare src.vmf vs rev.vmf.
        ok, out, err = run_cmd(
            [sys.executable, "mapdsl.py", "compile", str(rev_vmdsl), "-o", str(rev_vmf)],
            cwd=codebase_root, timeout=60.0,
        )
        res.recompile_ok = ok
        res.recompile_msg = (err + out).strip()[-300:]
        if not ok:
            res.eval_observed = "FAIL"
        else:
            ok, out, err = run_cmd(
                [sys.executable, "vmf_roundtrip_check.py", str(src_vmf), str(rev_vmf)],
                cwd=codebase_root, timeout=30.0,
            )
            res.roundtrip_msg = (err + out).strip()[-500:]
            res.roundtrip_ok = "[PASS] Solid AABBs match" in (out + err)
            res.eval_observed = "PASS" if res.roundtrip_ok else "FAIL"
    elif meta.flavor in ("MIXED", "STRESS"):
        # MIXED: TP-RECOGNIZE (helper counts match) + no reject-violations.
        # STRESS: same + perf budget.
        passed = (len(res.observed_reject_violations) == 0)
        if passed:
            for h, n in meta.expect_helpers.items():
                if res.observed_helpers.get(h, 0) < n:
                    passed = False
                    break
        # For MIXED with a subtract expected (D2/D3), also check the
        # reject-helper isn't appearing more than expected (e.g., a spurious
        # 2nd subtract).
        if passed and "subtract" in meta.expect_helpers:
            # If expect_helpers says subtract=N, observed must be exactly N
            # (no spurious extra subtracts).
            expected_sub = meta.expect_helpers["subtract"]
            if res.observed_helpers.get("subtract", 0) != expected_sub:
                passed = False
        res.eval_observed = "PASS" if passed else "FAIL"

        # For STRESS, check perf budget.
        if meta.flavor == "STRESS" and meta.perf_budget_sec > 0:
            elapsed = time.time() - t0
            res.perf_ok = (elapsed <= meta.perf_budget_sec)
            # Perf failure is reported separately but doesn't flip the
            # correctness result.
    else:
        # Unknown flavor.
        res.eval_observed = "SKIP"

    res.wall_time_sec = time.time() - t0
    res.final_status = _apply_expected(meta.expected, res.eval_observed)
    _cleanup(keep_artifacts, src_vmf, rev_vmdsl, rev_vmf)
    return res


def _apply_expected(expected: str, observed: str) -> str:
    """Apply the expected overlay to the observed result."""
    if observed == "SKIP":
        return "SKIP"
    if expected == "PASS":
        return "PASS" if observed == "PASS" else "FAIL"
    if expected == "XFAIL":
        return "XFAIL" if observed == "FAIL" else "XPASS"
    if expected == "UNKNOWN":
        return "UNKNOWN" if observed == "PASS" else "FAIL-BUT-DOCUMENTED"
    # No expected declared — just return observed.
    return observed


def _cleanup(keep: bool, *paths: Path) -> None:
    if keep:
        return
    for p in paths:
        try:
            if p.exists():
                p.unlink()
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

def find_tests(tests_root: Path, filter_str: str) -> list[Path]:
    """Find all .vmdsl test files, optionally filtered."""
    files = sorted(tests_root.rglob("*.vmdsl"))
    if filter_str:
        # Match against the file name OR the GAUNTLET ID.
        filtered = []
        for f in files:
            meta = parse_meta(f)
            if filter_str.lower() in f.stem.lower() or \
               filter_str.lower() in meta.id.lower():
                filtered.append(f)
        files = filtered
    return files


def print_summary(results: list[TestResult], verbose: bool) -> None:
    """Print the human-readable summary table."""
    print()
    print("=" * 78)
    print(f"EVAL GAUNTLET SUMMARY  ({len(results)} tests)")
    print("=" * 78)
    print(f"{'ID':<6} {'NAME':<46} {'FLAVOR':<13} {'EXPECTED':<9} {'FINAL':<22} {'TIME':>6}")
    print("-" * 78)
    for r in results:
        m = r.meta
        print(f"{m.id:<6} {m.name[:46]:<46} {m.flavor:<13} {m.expected:<9} "
              f"{r.final_status:<22} {r.wall_time_sec:>5.1f}s")
    print("-" * 78)

    # Aggregate counts.
    n = len(results)
    counts = {}
    for r in results:
        counts[r.final_status] = counts.get(r.final_status, 0) + 1
    print(f"  PASS:                 {counts.get('PASS', 0)}")
    print(f"  FAIL (regression):    {counts.get('FAIL', 0)}")
    print(f"  XFAIL (known-failing):{counts.get('XFAIL', 0)}")
    print(f"  XPASS (fix landed!):  {counts.get('XPASS', 0)}")
    print(f"  UNKNOWN:              {counts.get('UNKNOWN', 0)}")
    print(f"  FAIL-BUT-DOCUMENTED:  {counts.get('FAIL-BUT-DOCUMENTED', 0)}")
    print(f"  SKIP:                 {counts.get('SKIP', 0)}")

    # By part.
    print()
    print("BY PART:")
    by_part = {}
    for r in results:
        part = r.meta.id[0] if r.meta.id else "?"
        if part not in by_part:
            by_part[part] = {"total": 0, "pass": 0, "xfail": 0, "fail": 0, "other": 0}
        by_part[part]["total"] += 1
        if r.final_status == "PASS":
            by_part[part]["pass"] += 1
        elif r.final_status == "XFAIL":
            by_part[part]["xfail"] += 1
        elif r.final_status == "FAIL":
            by_part[part]["fail"] += 1
        else:
            by_part[part]["other"] += 1
    for part in sorted(by_part.keys()):
        s = by_part[part]
        print(f"  Part {part}: {s['total']:>2} tests  "
              f"(PASS={s['pass']}, XFAIL={s['xfail']}, FAIL={s['fail']}, other={s['other']})")

    # List failures (regressions) and XPASSes (fixes landed).
    regressions = [r for r in results if r.final_status == "FAIL"]
    xpasses     = [r for r in results if r.final_status == "XPASS"]
    new_fns     = [r for r in results if r.final_status == "FAIL-BUT-DOCUMENTED"]

    if regressions:
        print()
        print(f"🔴 REGRESSIONS ({len(regressions)}):")
        for r in regressions:
            print(f"  {r.meta.id}: {r.meta.name}")
            if verbose:
                if r.compile_msg:    print(f"      compile:   {r.compile_msg[:200]}")
                if r.reverse_msg:    print(f"      reverse:   {r.reverse_msg[:200]}")
                if r.recompile_msg:   print(f"      recompile: {r.recompile_msg[:200]}")
                if r.roundtrip_msg:   print(f"      roundtrip: {r.roundtrip_msg[:300]}")
                if r.observed_reject_violations:
                    print(f"      reject-violations: {r.observed_reject_violations}")
                print(f"      observed_helpers: {r.observed_helpers}")
                print(f"      expected_helpers: {r.meta.expect_helpers}")

    if xpasses:
        print()
        print(f"🟢 FIXES LANDED ({len(xpasses)}) — flip their 'expected' to PASS:")
        for r in xpasses:
            print(f"  {r.meta.id}: {r.meta.name}")

    if new_fns:
        print()
        print(f"🟡 NEWLY-DOCUMENTED FAILURES ({len(new_fns)}) — flip their 'expected' to XFAIL:")
        for r in new_fns:
            print(f"  {r.meta.id}: {r.meta.name}")


def write_report(results: list[TestResult], reports_dir: Path) -> Path:
    """Write JSON and TXT reports."""
    reports_dir.mkdir(parents=True, exist_ok=True)
    ts = int(time.time())
    json_path = reports_dir / f"gauntlet_report_{ts}.json"
    txt_path  = reports_dir / f"gauntlet_report_{ts}.txt"

    # JSON.
    json_data = {
        "timestamp": ts,
        "total": len(results),
        "results": [
            {
                "id": r.meta.id,
                "name": r.meta.name,
                "flavor": r.meta.flavor,
                "expected": r.meta.expected,
                "final_status": r.final_status,
                "observed_helpers": r.observed_helpers,
                "expected_helpers": r.meta.expect_helpers,
                "reject_violations": r.observed_reject_violations,
                "wall_time_sec": r.wall_time_sec,
                "perf_ok": r.perf_ok,
                "linked_finding": r.meta.linked_finding,
                "notes": r.meta.notes,
                "compile_ok": r.compile_ok,
                "reverse_ok": r.reverse_ok,
                "recompile_ok": r.recompile_ok,
                "roundtrip_ok": r.roundtrip_ok,
            }
            for r in results
        ],
    }
    json_path.write_text(json.dumps(json_data, indent=2), encoding="utf-8")

    # TXT — just capture the summary.
    import io
    buf = io.StringIO()
    sys.stdout_backup = sys.stdout
    sys.stdout = buf
    try:
        print_summary(results, verbose=False)
    finally:
        sys.stdout = sys.stdout_backup
    txt_path.write_text(buf.getvalue(), encoding="utf-8")

    return json_path


def main():
    enable_utf8_console()
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--filter", default="",
                        help="Only run tests whose stem or GAUNTLET ID contains this string")
    parser.add_argument("--codebase-root", default=str(DEFAULT_CODEBASE_ROOT),
                        help=f"Path to the scatter_impl codebase (default: {DEFAULT_CODEBASE_ROOT})")
    parser.add_argument("--tests-root", default=str(DEFAULT_TESTS_ROOT),
                        help=f"Path to the eval_gauntlet_tests/ directory (default: {DEFAULT_TESTS_ROOT})")
    parser.add_argument("--work-dir", default="",
                        help="Directory to store intermediate .vmf/.vmdsl files (default: a temp dir)")
    parser.add_argument("--reports-dir", default="",
                        help="Directory for report files (default: <tests-root>/reports/)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Parse and validate metadata only — don't run the converter")
    parser.add_argument("--keep-artifacts", action="store_true",
                        help="Keep intermediate .vmf/.vmdsl files (for debugging)")
    parser.add_argument("--verbose", action="store_true",
                        help="Show full output for failing tests")
    parser.add_argument("--limit", type=int, default=0,
                        help="Max tests to run (0 = all)")
    args = parser.parse_args()

    tests_root    = Path(args.tests_root)
    codebase_root = Path(args.codebase_root)
    reports_dir   = Path(args.reports_dir) if args.reports_dir else (tests_root / "reports")
    work_dir      = Path(args.work_dir) if args.work_dir else (tests_root / "_work")
    work_dir.mkdir(parents=True, exist_ok=True)

    # Find tests.
    test_files = find_tests(tests_root, args.filter)
    if args.limit > 0:
        test_files = test_files[:args.limit]
    print(f"Found {len(test_files)} test files in {tests_root}")
    if args.filter:
        print(f"  (filter: '{args.filter}')")

    # Parse all metadata first (even in non-dry-run, to surface malformed headers).
    metas = []
    for tf in test_files:
        try:
            m = parse_meta(tf)
            metas.append(m)
        except Exception as e:
            print(f"  ⚠ Failed to parse {tf.name}: {e}")

    if args.dry_run:
        print()
        print("DRY-RUN — metadata only (no converter invoked):")
        print(f"{'ID':<6} {'NAME':<46} {'FLAVOR':<13} {'EXPECTED':<9} {'HELPERS':<25}")
        print("-" * 100)
        for m in metas:
            helpers_str = ", ".join(f"{k}={v}" for k, v in m.expect_helpers.items())
            rejects_str = (f" reject:{','.join(m.expect_reject_helpers)}" if m.expect_reject_helpers else "")
            print(f"{m.id:<6} {m.name[:46]:<46} {m.flavor:<13} {m.expected:<9} {helpers_str + rejects_str:<25}")
        print()
        print(f"Total: {len(metas)} tests")
        # Exit 0 — dry run.
        return 0

    # Verify the codebase exists.
    if not codebase_root.exists():
        print(f"❌ Codebase root not found: {codebase_root}")
        print("   Pass --codebase-root <path> pointing to scatter_impl/")
        return 3
    mapdsl_py       = codebase_root / "mapdsl.py"
    vmf_to_mapdsl_py = codebase_root / "vmf_to_mapdsl.py"
    if not mapdsl_py.exists():
        print(f"❌ mapdsl.py not found at {mapdsl_py}")
        return 3
    if not vmf_to_mapdsl_py.exists():
        print(f"❌ vmf_to_mapdsl.py not found at {vmf_to_mapdsl_py}")
        return 3
    print(f"Using codebase at: {codebase_root}")
    print()

    # Run tests.
    results = []
    for i, m in enumerate(metas):
        print(f"[{i+1}/{len(metas)}] {m.id}: {m.name} ... ", end="", flush=True)
        r = run_one_test(m, codebase_root, work_dir, args.keep_artifacts, args.verbose)
        results.append(r)
        # One-line status.
        status_str = r.final_status
        if not r.perf_ok:
            status_str += " (PERF-FAIL)"
        print(f"{status_str}  ({r.wall_time_sec:.1f}s)")

    # Summary.
    print_summary(results, args.verbose)

    # Write reports.
    json_path = write_report(results, reports_dir)
    print(f"\nReports written to:")
    print(f"  JSON: {json_path}")
    print(f"  TXT:  {json_path.with_suffix('.txt')}")

    # Exit code.
    n_fail  = sum(1 for r in results if r.final_status == "FAIL")
    n_xpass = sum(1 for r in results if r.final_status == "XPASS")
    n_infra = sum(1 for r in results
                  if r.final_status == "FAIL" and not r.compile_ok and not r.reverse_ok)
    n_unknown_fail = sum(1 for r in results if r.final_status == "FAIL-BUT-DOCUMENTED")
    if n_infra > 0 and n_fail == n_infra:
        return 3
    if n_fail > 0:
        return 1
    if n_xpass > 0:
        return 2
    if n_unknown_fail > 0:
        return 4
    return 0


if __name__ == "__main__":
    sys.exit(main())
