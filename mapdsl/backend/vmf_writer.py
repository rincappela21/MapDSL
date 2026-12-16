"""VMF KeyValues text helpers shared by the VMF writers.

A VMF file is a KeyValues tree: `"key" "value"` lines inside `{ }` blocks.
String values are double-quoted and use C-style escaping: `\\"` for a literal
quote and `\\\\` for a literal backslash.
"""
from __future__ import annotations


def escape_value(value) -> str:
    """Escape a value for a VMF double-quoted string.

    `None` becomes an empty string, non-strings are converted with `str()`.
    """
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    return value.replace("\\", "\\\\").replace('"', '\\"')


def kv_line(key: str, value, indent: str = "", *, escape: bool = True) -> str:
    """Return one `"key" "value"` VMF line.

    Values are escaped by default. Pass `escape=False` for text that is
    already valid VMF (for example a pre-formatted plane or axis string).
    """
    text = escape_value(value) if escape else str(value)
    return f'{indent}"{key}" "{text}"'
