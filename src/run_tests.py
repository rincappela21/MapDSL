#!/usr/bin/env python3
"""Run all MapDSL .vmdsl test files through the compiler and report
errors/warnings per file. Used to verify Phase 1 fixes don't regress.

Cross-platform: locates the repository relative to this file, invokes the
compiler with ``sys.executable`` (so the active interpreter is reused on
Windows where ``python3`` may not exist), and decodes child output as UTF-8.

Usage:
    python src/run_tests.py
"""
import os
import sys
import subprocess
from pathlib import Path

_HERE = Path(__file__).resolve().parent
REPO_ROOT = _HERE.parent
MAPDSL_PY = _HERE / "mapdsl.py"

# Compile into a scratch directory so the runner never rewrites the checked-in
# .vmf files next to the .vmdsl sources.
_OUT_DIR = REPO_ROOT / "tests" / "out" / "src_run_tests"

# Directories that may contain the test fixtures (checked in order).
_SEARCH_DIRS = [REPO_ROOT, REPO_ROOT / "examples",
                REPO_ROOT / "proof_of_concept", REPO_ROOT / "tests"]

TEST_FILES = [
    "broken_test.vmdsl",
    "courtyard_showcase.vmdsl",
    "csg_test.vmdsl",
    "displacement_test.vmdsl",
    "face_ref_test.vmdsl",
    "helpers_test.vmdsl",
    "prefab_test.vmdsl",
    "scatter_test.vmdsl",
    "shortcuts_test.vmdsl",
    "skybox_test.vmdsl",
    "spawnflag_test.vmdsl",
    "spec_syntax_test.vmdsl",
]


def _find_test(fname: str):
    """Return the first existing path for *fname* across the search dirs."""
    for d in _SEARCH_DIRS:
        candidate = d / fname
        if candidate.exists():
            return candidate
    return None


def main():
    _OUT_DIR.mkdir(parents=True, exist_ok=True)
    summary = []
    for fname in TEST_FILES:
        fpath = _find_test(fname)
        if fpath is None:
            summary.append((fname, "MISSING", "", ""))
            continue
        out_vmf = _OUT_DIR / (Path(fname).stem + ".vmf")
        # Run the compiler with a 15s timeout (guards against infinite-loop regressions).
        try:
            result = subprocess.run(
                [sys.executable, str(MAPDSL_PY), "compile", str(fpath),
                 "-o", str(out_vmf)],
                capture_output=True, text=True, timeout=15,
                encoding="utf-8", errors="replace",
                cwd=str(REPO_ROOT),
            )
            # Count errors/warnings by scanning stdout+stderr
            output = result.stdout + result.stderr
            errors = output.count("error:")
            warns = output.count("warning:")
            summary.append((fname,
                            "OK" if result.returncode == 0 else f"EXIT={result.returncode}",
                            f"{errors} err", f"{warns} warn"))
            # Show the error/traceback lines when something went wrong.
            if errors > 0 or "Traceback" in output:
                print(f"\n=== {fname} ===")
                for line in output.splitlines():
                    if ("error" in line.lower() or "traceback" in line.lower()
                            or "Error" in line):
                        print(f"  {line}")
        except subprocess.TimeoutExpired:
            summary.append((fname, "TIMEOUT", "", ""))
        except Exception as e:
            summary.append((fname, f"EXC: {e}", "", ""))

    print("\n\n=== SUMMARY ===")
    print(f"{'File':<35} {'Status':<15} {'Errors':<10} {'Warns':<10}")
    print("-" * 75)
    for fname, status, errs, warns in summary:
        print(f"{fname:<35} {status:<15} {errs:<10} {warns:<10}")

    # Non-zero exit if any test file failed to compile.
    failed = sum(1 for _, status, _, _ in summary
                 if status not in ("OK",))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
