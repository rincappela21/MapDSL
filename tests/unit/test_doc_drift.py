"""Documentation drift: the guide's helper reference must match the code.

These are cheap structural checks, not a prose review. They fail when a helper
is added to (or removed from) ``brush_helpers.HELPERS`` without the guide being
updated, or when the guide documents a helper the code does not have.
"""
import pathlib
import re

import mapdsl.midend.brush_helpers as brush_helpers
from mapdsl.frontend.parser import MULTI_HELPER_STATEMENTS

GUIDE = pathlib.Path(__file__).resolve().parents[2] / "docs" / "MAPDSL_GUIDE.md"


def _guide() -> str:
    return GUIDE.read_text(encoding="utf-8")


def _section_three(text: str) -> str:
    start = text.index("## 3. Brush Helpers")
    end = text.index("## 4.", start)
    return text[start:end]


def _mentions(text: str, name: str) -> bool:
    return re.search(rf"\b{re.escape(name)}\b", text) is not None


def test_every_registered_helper_is_documented():
    text = _guide()
    missing = sorted(n for n in brush_helpers.HELPERS if not _mentions(text, n))
    assert not missing, f"helpers missing from {GUIDE.name}: {missing}"


def test_helper_table_entries_are_registered():
    text = _section_three(_guide())
    documented = set(re.findall(r"^\|\s*`([a-z_]+)`\s*\|", text, re.MULTILINE))
    assert documented, "no helper table rows parsed from the guide"
    unknown = sorted(documented - set(brush_helpers.HELPERS))
    assert not unknown, f"documented but not registered helpers: {unknown}"


def test_multi_brush_statements_are_documented():
    text = _guide()
    missing = sorted(n for n in MULTI_HELPER_STATEMENTS if not _mentions(text, n))
    assert not missing, f"multi-brush helpers missing from the guide: {missing}"
