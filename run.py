#!/usr/bin/env python3
"""MapDSL — cross-platform launcher.

This is the portable replacement for ``run.sh``: it works identically on
Windows (cmd.exe / PowerShell), Linux, and macOS because it is plain Python.

It runs the requested command with the project's virtual environment when that
environment is present *and* usable, otherwise with the interpreter running
this script. Use ``python run.py setup`` to create/refresh ``.venv``.

Usage:
    python run.py compile mymap.vmdsl
    python run.py check   mymap.vmdsl
    python run.py preview mymap.vmf -o preview.png
    python run.py vmf_to_mapdsl input.vmf -o output.vmdsl
    python run.py setup                 # create/refresh .venv + install deps
"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
TESTS = ROOT / "tests"
VENV = ROOT / ".venv"
REQUIREMENTS = ROOT / "requirements.txt"

# The round-trip suite is expected to have failures while the recognition work
# in ROADMAP.md is in progress, so `run.py test` asserts it has not REGRESSED
# rather than that it is fully green. CI fails if the pass count drops below
# this number; raise it whenever a phase improves the number.
BASELINE_FILE = TESTS / "roundtrip_baseline.txt"

# Fixtures that are expected to fail to compile (intentionally malformed).
EXPECTED_COMPILE_FAILURES = {"broken_test.vmdsl"}

# Make the src/ modules (including console_compat) importable.
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
from console_compat import enable_utf8_console  # noqa: E402

# Commands the launcher knows how to run.
#   name -> (script under src/, drop the command word before passing args)
_COMMANDS = {
    "compile": ("mapdsl.py", False),
    "check": ("mapdsl.py", False),
    "preview": ("mapdsl.py", False),
    "vmf_to_mapdsl": ("vmf_to_mapdsl.py", True),
    "convert": ("vmf_to_mapdsl.py", True),
}

# Modules the compiler/previewer need. Used to decide the venv is usable.
_REQUIRED_MODULES = ("numpy", "scipy", "PIL")


def _venv_python() -> Path | None:
    """Return the venv's interpreter path, or None if there is no usable venv.

    Handles both the POSIX layout (``.venv/bin/python3``) and the Windows
    layout (``.venv/Scripts/python.exe``).
    """
    for rel in ("Scripts/python.exe", "Scripts/python", "bin/python3", "bin/python"):
        candidate = VENV / rel
        if candidate.exists():
            return candidate
    return None


def _can_import(python: Path) -> bool:
    """True if *python* can import the required third-party modules."""
    probe = (
        "import importlib.util as u, sys;"
        "sys.exit(0 if all(u.find_spec(m) for m in %r) else 1)" % (_REQUIRED_MODULES,)
    )
    try:
        return subprocess.call([str(python), "-c", probe],
                               stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL) == 0
    except OSError:
        return False


def _choose_interpreter() -> tuple[Path, str]:
    """Pick the interpreter to run commands with.

    Prefers the project venv, but only when it can actually import the
    dependencies — a venv created on another OS (or a half-installed one)
    falls back to the interpreter running this script.
    """
    venv_py = _venv_python()
    if venv_py is not None and _can_import(venv_py):
        return venv_py, "venv"
    if venv_py is not None:
        print(f"note: ignoring {VENV.name} (missing dependencies); "
              f"using {sys.executable}", file=sys.stderr)
    return Path(sys.executable), "system"


def _usage() -> str:
    return (
        "Usage: python run.py <command> [args...]\n"
        "\n"
        "Commands:\n"
        "  compile <file.vmdsl>      — compile MapDSL to VMF\n"
        "  check <file.vmdsl>        — validate MapDSL syntax + assets\n"
        "  preview <file.vmf>        — render a preview PNG\n"
        "  vmf_to_mapdsl <file.vmf>  — convert VMF back to MapDSL\n"
        "  test [--quick]            — run the full check suite (CI gate)\n"
        "       [--fuzz-iters N]      — fuzz iterations in the gate (default 200, 0 = skip)\n"
        "  setup                     — create/refresh the .venv and install deps\n"
    )


def setup_venv() -> int:
    """Create (or refresh) the project virtual environment and install deps.

    Handles the common cross-platform failure mode where ``.venv`` was created
    on a different OS (e.g. a Linux venv opened on Windows): such a venv has
    no usable interpreter, so it is removed and rebuilt for this platform.
    """
    import shutil
    import venv

    print("=== MapDSL environment setup ===")
    print(f"Project root: {ROOT}")
    print(f"Venv dir:     {VENV}")

    py = _venv_python()
    if py is None:
        if VENV.exists():
            print("Existing .venv has no usable interpreter for this platform")
            print("(for example it was created on a different OS) — recreating it.")
            try:
                shutil.rmtree(VENV)
            except OSError as e:
                print(f"WARNING: could not fully remove {VENV}: {e}", file=sys.stderr)
                print("         (check file permissions / antivirus locks)", file=sys.stderr)
        print("Creating virtual environment ...")
        # system_site_packages lets us reuse already-installed numpy/scipy
        # instead of re-downloading them.
        venv.EnvBuilder(with_pip=True, system_site_packages=True).create(str(VENV))
        py = _venv_python()

    if py is None:
        print("ERROR: no interpreter found inside the venv.", file=sys.stderr)
        return 1

    if REQUIREMENTS.exists():
        print(f"Installing dependencies from {REQUIREMENTS.name} ...")
        rc = subprocess.call([str(py), "-m", "pip", "install", "-r", str(REQUIREMENTS)])
        if rc != 0:
            print("WARNING: dependency installation did not complete cleanly.",
                  file=sys.stderr)

    if _can_import(py):
        print("Dependencies OK.")
        return 0

    missing = [m for m in _REQUIRED_MODULES if not _module_available(py, m)]
    print(f"WARNING: venv is missing: {', '.join(missing) or 'requirements'}", file=sys.stderr)
    print("The launcher will fall back to the system interpreter.", file=sys.stderr)
    return 1


def _module_available(python: Path, module: str) -> bool:
    probe = f"import importlib.util as u, sys; sys.exit(0 if u.find_spec({module!r}) else 1)"
    try:
        return subprocess.call([str(python), "-c", probe],
                               stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL) == 0
    except OSError:
        return False


def _run(cmd: list[str], cwd: Path | None = None) -> tuple[int, str]:
    """Run a command and return (returncode, combined output).

    Never raises on a non-zero exit — the caller decides what is a failure.
    """
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", cwd=str(cwd) if cwd else None)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except OSError as e:
        return 127, f"ERROR: {e}"


def _read_baseline() -> int | None:
    try:
        return int(BASELINE_FILE.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _stage_compileall(py: Path) -> bool:
    rc, out = _run([str(py), "-m", "compileall", "-q", "src", "tests", "research"], cwd=ROOT)
    ok = rc == 0
    print(f"  compileall (src, tests, research) .......... {'PASS' if ok else 'FAIL'}")
    if not ok:
        print(out[-1500:])
    return ok


def _stage_verify_fixes(py: Path) -> bool:
    rc, out = _run([str(py), str(SRC / "verify_fixes.py")], cwd=ROOT)
    summary = next((ln.strip() for ln in reversed(out.splitlines()) if "SUMMARY" in ln), "")
    ok = rc == 0 and "0 failed" in summary
    print(f"  verify_fixes ({summary or 'no summary'}) ... {'PASS' if ok else 'FAIL'}")
    if not ok:
        print(out[-1500:])
    return ok


def _stage_pytest(py: Path) -> bool:
    """Unit tests plus the wrapped legacy regression suite.

    Falls back to running verify_fixes directly when pytest is not installed,
    so the no-install launcher path keeps working.
    """
    if not _module_available(py, "pytest"):
        print("  pytest ........................ SKIPPED (not installed)")
        return _stage_verify_fixes(py)
    rc, out = _run([str(py), "-m", "pytest", "-q"], cwd=ROOT)
    summary = next((ln.strip() for ln in reversed(out.splitlines())
                    if " passed" in ln or " failed" in ln), "")
    ok = rc == 0
    print(f"  pytest ........................ {'PASS' if ok else 'FAIL'} ({summary or 'no summary'})")
    if not ok:
        print(out[-2000:])
    return ok


def _stage_examples(py: Path) -> bool:
    """Every example must compile except the deliberately-malformed ones."""
    unexpected = []
    examples = sorted((ROOT / "examples").glob("*.vmdsl"))
    with tempfile.TemporaryDirectory(prefix="mapdsl_runpy_") as tmp:
        out_vmf = Path(tmp) / "example.vmf"
        for f in examples:
            rc, out = _run([str(py), str(SRC / "mapdsl.py"), "compile", str(f),
                            "-o", str(out_vmf)], cwd=ROOT)
            if rc != 0 and f.name not in EXPECTED_COMPILE_FAILURES:
                unexpected.append(f.name)
                print(f"    unexpected failure: {f.name}\n{out[-600:]}")
    ok = not unexpected
    print(f"  examples compile ({len(examples)} files, {len(EXPECTED_COMPILE_FAILURES)} expected fail) ... "
          f"{'PASS' if ok else 'FAIL'}")
    return ok


def _stage_roundtrip(py: Path) -> bool:
    """Round-trip matrix: assert no regression against the recorded baseline."""
    baseline = _read_baseline()
    if baseline is None:
        print(f"  round-trip vs baseline ......... FAIL (cannot read {BASELINE_FILE.name})")
        return False
    rc, out = _run([str(py), str(TESTS / "run_tests.py")], cwd=ROOT)
    m = re.search(r"Round-trip PASS:\s+(\d+)/(\d+)", out)
    if not m:
        print("  round-trip vs baseline ......... FAIL (could not read a pass count)")
        print(out[-1500:])
        return False
    passed, total = int(m.group(1)), int(m.group(2))
    if passed < baseline:
        print(f"  round-trip vs baseline ......... FAIL ({passed}/{total} < baseline {baseline})")
        print(out[-1500:])
        return False
    note = f" (improved by {passed - baseline}; consider raising the baseline)" if passed > baseline else ""
    print(f"  round-trip vs baseline ({baseline}) ... PASS ({passed}/{total}){note}")
    return True


# Bounded fuzz run for the CI gate (ROADMAP.md Phase 2). The full local run is
# `python tests/fuzz_roundtrip.py --iters 2000`; this is the fast sanity slice.
FUZZ_ITERS = 200


def _stage_fuzz(py: Path, iters: int) -> bool:
    """Seeded round-trip fuzzer: every iteration must round-trip cleanly."""
    rc, out = _run([str(py), str(TESTS / "fuzz_roundtrip.py"),
                    "--iters", str(iters), "--quiet"], cwd=ROOT)
    passed = re.search(r"pass:\s+(\d+)/(\d+)", out)
    violations = re.search(r"violations:\s+(\d+)", out)
    gens = re.search(r"GENERATOR BUGS:\s+(\d+)", out)
    ok = rc == 0 and bool(passed) and (violations is None or violations.group(1) == "0")
    detail = (f"{passed.group(1)}/{passed.group(2)}" if passed else "no summary")
    bad = int(violations.group(1)) if violations else 0
    if gens:
        detail += f", {gens.group(1)} generator bug(s)"
    if bad:
        detail += f", {bad} violation(s)"
    print(f"  fuzz round-trip (seed 0, {iters} iters) ... {'PASS' if ok else 'FAIL'} ({detail})")
    if not ok:
        print(out[-2000:])
    return ok


def run_checks(quick: bool, fuzz_iters: int = FUZZ_ITERS) -> int:
    """Run the whole check suite. Returns 0 only if every stage passed."""
    py, which = _choose_interpreter()
    print("=== MapDSL check suite ===")
    print(f"Interpreter: {py} ({which})")
    print()

    failures = 0
    if not _stage_compileall(py):
        failures += 1
    if not _stage_pytest(py):
        failures += 1
    if not _stage_examples(py):
        failures += 1

    if quick:
        print("  round-trip vs baseline ......... SKIPPED (--quick)")
        print("  fuzz round-trip ............... SKIPPED (--quick)")
    else:
        if not _stage_roundtrip(py):
            failures += 1
        if fuzz_iters <= 0:
            print("  fuzz round-trip ............... SKIPPED (--fuzz-iters 0)")
        elif not _stage_fuzz(py, fuzz_iters):
            failures += 1

    print()
    if failures:
        print(f"=== {failures} STAGE(S) FAILED ===")
        return 1
    print("=== ALL CHECKS PASSED ===")
    return 0


def main(argv: list[str]) -> int:
    # Unicode usage text (—) must not depend on the console code page.
    enable_utf8_console()

    if not argv or argv[0] in ("-h", "--help", "help"):
        print(_usage())
        return 0

    cmd = argv[0]
    if cmd == "setup":
        return setup_venv()
    if cmd == "test":
        iters = FUZZ_ITERS
        for i, a in enumerate(argv[1:]):
            if a == "--fuzz-iters" and i + 2 <= len(argv[1:]):
                try:
                    iters = int(argv[1:][i + 1])
                except ValueError:
                    print(f"error: --fuzz-iters expects an integer", file=sys.stderr)
                    return 2
            elif a.startswith("--fuzz-iters="):
                try:
                    iters = int(a.split("=", 1)[1])
                except ValueError:
                    print(f"error: --fuzz-iters expects an integer", file=sys.stderr)
                    return 2
        return run_checks(quick="--quick" in argv[1:], fuzz_iters=iters)

    if cmd not in _COMMANDS:
        print(f"error: unknown command {cmd!r}\n", file=sys.stderr)
        print(_usage(), file=sys.stderr)
        return 1

    script_name, drop_first = _COMMANDS[cmd]
    script = SRC / script_name
    interpreter, _ = _choose_interpreter()
    args = argv[1:] if drop_first else argv

    # Pass through output, exit code, and stdin so this is a transparent wrapper.
    try:
        return subprocess.call([str(interpreter), str(script), *args])
    except FileNotFoundError:
        print(f"error: could not find {script}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
