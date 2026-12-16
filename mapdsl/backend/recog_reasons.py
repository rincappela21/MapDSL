#!/usr/bin/env python3
"""Why a recognizer refused a solid.

Every recognizer is a chain of gates that each `return None`, so a census can
only count *shape classes* ("6 faces, 3 sloped") and never the gate that
actually fired.  This module gives each recognizer one place to record the
reason for its last miss, which turns "why is this solid raw?" into a lookup.

Usage in a recognizer::

    from mapdsl.backend.recog_reasons import enter
    ...
    def recognize_prism(solid):
        miss = enter('prism')          # clears the previous solid's reason
        ...
        if height < 1.0:
            return miss(f"height {height:.2f} < 1.0")
        ...
        return PrismRec(...)

`miss()` records the message and returns None, so it drops into every existing
`return None` without changing control flow.  A recognizer that returns a
record leaves its reason at None.

The history is a plain dict keyed by recognizer name; nothing here touches
geometry, and the cost is one dict store per miss.  `tests/out/probe_why.py`
renders it as a histogram over a whole map.
"""
from __future__ import annotations

# recognizer name -> reason for the most recent miss (None = last call hit)
_reasons: dict = {}


def enter(name: str):
    """Clear `name`'s reason and return the `miss(reason)` helper to use."""
    _reasons[name] = None

    def _miss(reason: str):
        _reasons[name] = reason
        return None

    return _miss


def get(name: str):
    """Reason for `name`'s most recent miss, or None if it last hit."""
    return _reasons.get(name)


def snapshot() -> dict:
    """Copy of every recorder's current state."""
    return dict(_reasons)


def reset() -> None:
    _reasons.clear()
