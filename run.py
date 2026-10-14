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

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
VENV = ROOT / ".venv"
REQUIREMENTS = ROOT / "requirements.txt"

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


def main(argv: list[str]) -> int:
    # Unicode usage text (—) must not depend on the console code page.
    enable_utf8_console()

    if not argv or argv[0] in ("-h", "--help", "help"):
        print(_usage())
        return 0

    cmd = argv[0]
    if cmd == "setup":
        return setup_venv()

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
