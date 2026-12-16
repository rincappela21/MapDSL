"""Render the guide's material/model tables from ``asset_db.json``.

The guide used to keep these lists by hand, so they drifted from the asset
database the validator actually uses.  The tables between the marker comments
in ``docs/MAPDSL_GUIDE.md`` are now generated from the database; run

    python tools/generate_asset_tables.py

after changing ``asset_db.json``.  ``tests/unit/test_doc_drift.py`` fails when
the guide and the database disagree.
"""
from __future__ import annotations

import json
import pathlib
from collections import defaultdict

MATERIAL_MARKER = "<!-- BEGIN GENERATED: material-groups -->"
MATERIAL_END = "<!-- END GENERATED: material-groups -->"
MODEL_MARKER = "<!-- BEGIN GENERATED: model-groups -->"
MODEL_END = "<!-- END GENERATED: model-groups -->"

EXAMPLES_PER_GROUP = 3


def load_asset_db(path) -> dict:
    """Load an asset database JSON file."""
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _groups(entries, key_fn, prefix: str = "") -> list[tuple[str, list[str]]]:
    grouped = defaultdict(list)
    for entry in sorted(set(entries)):
        grouped[key_fn(entry)].append(entry)
    return sorted(grouped.items(), key=lambda item: (-len(item[1]), item[0]))


def render_material_groups(db: dict) -> str:
    """Markdown table of material prefixes with counts and examples."""
    groups = _groups(db.get("materials", []), lambda m: m.split("/", 1)[0])
    lines = [
        "| Prefix | Count | Examples |",
        "|--------|------:|----------|",
    ]
    for prefix, items in groups:
        examples = ", ".join(f"`{item}`" for item in items[:EXAMPLES_PER_GROUP])
        lines.append(f"| `{prefix}/` | {len(items)} | {examples} |")
    return "\n".join(lines)


def render_model_groups(db: dict) -> str:
    """Markdown table of model folders with counts and examples."""
    def folder(model: str) -> str:
        parts = model.split("/")
        return parts[1] if len(parts) > 2 else "/".join(parts[:-1]) or "models"

    groups = _groups(db.get("models", []), folder)
    lines = [
        "| Folder | Count | Examples |",
        "|--------|------:|----------|",
    ]
    for prefix, items in groups:
        examples = ", ".join(f"`{item}.mdl`" for item in items[:EXAMPLES_PER_GROUP])
        lines.append(f"| `models/{prefix}/` | {len(items)} | {examples} |")
    return "\n".join(lines)


def _replace_between(text: str, start: str, end: str, body: str) -> str:
    i = text.index(start) + len(start)
    j = text.index(end, i)
    return text[:i] + "\n" + body + "\n" + text[j:]


def update_guide(guide_path, db: dict) -> bool:
    """Rewrite the generated tables in the guide. Returns True if changed."""
    path = pathlib.Path(guide_path)
    text = path.read_text(encoding="utf-8")
    updated = _replace_between(
        text, MATERIAL_MARKER, MATERIAL_END, render_material_groups(db))
    updated = _replace_between(
        updated, MODEL_MARKER, MODEL_END, render_model_groups(db))
    if updated == text:
        return False
    path.write_text(updated, encoding="utf-8")
    return True


def extract_generated(guide_text: str) -> dict[str, str]:
    """Return the generated table bodies currently in the guide."""
    out = {}
    for name, start, end in (
        ("materials", MATERIAL_MARKER, MATERIAL_END),
        ("models", MODEL_MARKER, MODEL_END),
    ):
        i = guide_text.index(start) + len(start)
        j = guide_text.index(end, i)
        out[name] = guide_text[i:j].strip()
    return out
