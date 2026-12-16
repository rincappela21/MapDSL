#!/usr/bin/env python3
"""Regenerate the material/model tables in docs/MAPDSL_GUIDE.md."""
from __future__ import annotations

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mapdsl.backend.asset_tables import load_asset_db, update_guide  # noqa: E402


def main() -> int:
    db = load_asset_db(ROOT / "asset_db.json")
    changed = update_guide(ROOT / "docs" / "MAPDSL_GUIDE.md", db)
    print("updated" if changed else "already up to date")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
