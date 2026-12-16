#!/usr/bin/env python3
"""Measure helper-recognition fidelity with and without self-validation.

Phase 1 of ROADMAP.md adds a guard that rejects a recognition when re-compiling
it does not reproduce the original solid.  That can only *improve* geometric
fidelity (a rejected recognition falls back to `raw`, which is exact), but it
could in principle *degrade* MapDSL quality by turning recognisable shapes into
raw side blocks.  This script measures both sides of that trade so the guard's
effect is a number rather than an assumption.

Usage:
    python tests/measure_recognition_fidelity.py <dir-of-vmf-files>
"""
from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
SRC_DIR = REPO_ROOT
sys.path.insert(0, str(SRC_DIR))
sys.path.insert(0, str(SRC_DIR / "preview"))

from mapdsl.console_compat import enable_utf8_console  # noqa: E402

enable_utf8_console()

import mapdsl.reverse.converter as v  # noqa: E402


def tally(vmf_text: str, validate: bool) -> tuple[Counter, int, int]:
    """Return (helper counts, validated, rejected) for one VMF."""
    out = v.convert_vmf_text(vmf_text, phase=6, validate_recognitions=validate)
    counts: Counter = Counter()
    for line in out.splitlines():
        if "Helper stats:" in line:
            for part in line.split("Helper stats:")[1].strip().split(","):
                if "=" in part:
                    k, val = part.split("=", 1)
                    try:
                        counts[k.strip()] += int(val.strip())
                    except ValueError:
                        pass
    m = re.search(r"validated=(\d+) rejected=(\d+)", out)
    validated = int(m.group(1)) if m else 0
    rejected = int(m.group(2)) if m else 0
    return counts, validated, rejected


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    vmf_dir = Path(sys.argv[1])
    files = sorted(vmf_dir.glob("*.vmf"))
    if not files:
        print(f"no .vmf files in {vmf_dir}")
        return 2

    on_total: Counter = Counter()
    off_total: Counter = Counter()
    n_validated = n_rejected = 0

    for f in files:
        text = f.read_text(encoding="utf-8", errors="replace")
        on_counts, validated, rejected = tally(text, validate=True)
        off_counts, _, _ = tally(text, validate=False)
        on_total += on_counts
        off_total += off_counts
        n_validated += validated
        n_rejected += rejected

    def helper_total(c: Counter) -> int:
        return sum(v for k, v in c.items() if k != "raw")

    raw_on, raw_off = on_total.get("raw", 0), off_total.get("raw", 0)
    total_on, total_off = sum(on_total.values()), sum(off_total.values())

    print(f"Files: {len(files)}")
    print(f"Solids: {total_on}")
    print()
    print(f"{'helper':<14} {'off':>6} {'on':>6}  delta")
    for k in sorted(set(on_total) | set(off_total)):
        a, b = off_total.get(k, 0), on_total.get(k, 0)
        flag = "" if a == b else ("  <-- changed" if k == "raw" else "  <-- LOST FIDELITY")
        print(f"{k:<14} {a:>6} {b:>6}  {b - a:+d}{flag}")
    print()
    print(f"helper recognitions  off={helper_total(off_total)}  on={helper_total(on_total)}")
    pct_off = 100 * helper_total(off_total) / max(total_off, 1)
    pct_on = 100 * helper_total(on_total) / max(total_on, 1)
    print(f"helper coverage      off={pct_off:.1f}%  on={pct_on:.1f}%")
    print(f"raw fallbacks        off={raw_off}  on={raw_on}  ({raw_on - raw_off:+d})")
    print(f"validated={n_validated} rejected={n_rejected}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
