#!/usr/bin/env python3
"""VMF → MapDSL reverse converter — repository-root launcher.

The implementation lives in ``src/vmf_to_mapdsl.py``.  This shim exists so that
the documented invocation

    python vmf_to_mapdsl.py input.vmf -o output.vmdsl

keeps working from the repository root, while leaving exactly ONE copy of the
converter to maintain.  Previously this file was a full duplicate of the
``src/`` copy, and the two had already drifted apart once.

All arguments are forwarded verbatim and the child's exit status is preserved.
"""
from __future__ import annotations

import runpy
import sys
from pathlib import Path

SRC_SCRIPT = Path(__file__).resolve().parent / "src" / "vmf_to_mapdsl.py"


def main() -> int:
    if not SRC_SCRIPT.exists():
        print(f"error: converter not found at {SRC_SCRIPT}", file=sys.stderr)
        return 1
    # Run the real script as __main__.  It sets __file__ to the src path, so its
    # own sys.path bootstrap (which adds its containing directory) works — and
    # a SystemExit it raises propagates out of run_path unchanged.
    sys.argv[0] = str(SRC_SCRIPT)
    runpy.run_path(str(SRC_SCRIPT), run_name="__main__")
    return 0


if __name__ == "__main__":
    sys.exit(main())
