#!/usr/bin/env python3
"""List the recognizer candidates the self-validation guard rejected.

Useful when improving reverse-converter fidelity: a rejection means a
recognizer claimed a solid but re-compiling its MapDSL did not reproduce the
original geometry, so the solid fell back to `raw` (or to a later strategy).

Usage:
    python tests/diagnose_rejections.py tests/out/vmf
"""
from __future__ import annotations

import collections
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from mapdsl.console_compat import enable_utf8_console  # noqa: E402

enable_utf8_console()

import mapdsl.reverse.converter as v  # noqa: E402


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    files = sorted(Path(sys.argv[1]).glob("*.vmf"))
    if not files:
        print(f"no .vmf files in {sys.argv[1]}")
        return 2

    totals: collections.Counter = collections.Counter()
    for f in files:
        text = f.read_text(encoding="utf-8", errors="replace")
        doc = v._parse_vmf_document_rich(text)
        emitter = v.MapDSLEmitter(phase=6)
        emitter.emit_document(doc)
        if emitter.rejected_candidates:
            kinds = collections.Counter(k for _name, k in emitter.rejected_candidates)
            totals.update(kinds)
            names = ", ".join(f"{n or '<unnamed>'}:{k}"
                              for n, k in emitter.rejected_candidates)
            print(f"{f.stem}: {dict(kinds)}  [{names}]")

    print()
    print(f"rejected candidates by kind: {dict(totals)}")
    print(f"total: {sum(totals.values())}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
