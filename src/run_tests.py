#!/usr/bin/env python3
"""Run all MapDSL .vmdsl test files through the compiler and report
errors/warnings per file. Used to verify Phase 1 fixes don't regress.

Usage: python3 /home/z/scatter_impl/run_tests.py
"""
import os
import sys
import subprocess

TEST_DIR = "/home/z/scatter_impl"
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

def main():
    os.chdir(TEST_DIR)
    summary = []
    for fname in TEST_FILES:
        fpath = os.path.join(TEST_DIR, fname)
        if not os.path.exists(fpath):
            summary.append((fname, "MISSING", "", ""))
            continue
        # Run mapdsl.py compile with a 15s timeout (in case of infinite loop regression)
        try:
            result = subprocess.run(
                ["python3", "mapdsl.py", "compile", fpath],
                capture_output=True, text=True, timeout=15,
            )
            # Count errors/warnings by scanning stdout+stderr
            output = result.stdout + result.stderr
            errors = output.count("error:")
            warns = output.count("warning:")
            # Also count CompileError objects in output
            # (the compile pipeline prints "[error] xxx" lines)
            summary.append((fname, "OK" if result.returncode == 0 else f"EXIT={result.returncode}",
                           f"{errors} err", f"{warns} warn"))
            # Show last few lines of stderr if any errors
            if errors > 0 or "Traceback" in output:
                print(f"\n=== {fname} ===")
                # Print just the error/traceback lines
                for line in output.splitlines():
                    if "error" in line.lower() or "traceback" in line.lower() or "Error" in line:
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

if __name__ == "__main__":
    main()
