"""Declarative registry for single-solid reverse recognizers.

The reverse converter tries several shape recognizers on each solid.  They
compete: a sheared box looks like a sheared wedge to the wedge fit, a sheared
cylinder looks like a tilted prism, and so on.  The order is load-bearing, and
every variant needs its own *suppression key* so that the self-validation
guard can reject one candidate and retry the next without losing the rest of
the family.

Keeping that as a table (instead of an if-chain in the converter) makes the
competition explicit, keeps the order reviewable, and is the place where a
future fidelity ranking would live.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional


@dataclass(frozen=True)
class RecognizerSpec:
    """One candidate shape recognizer in the dispatch order.

    Attributes:
        key: suppression key; the guard adds the *reported kind* to the
            suppressed set, so this normally equals ``kind``.  It is a
            callable only for the chamfer family, whose reported kind is
            ``bevel``/``clip`` in legacy mode.
        kind: string reported to the guard/stats (may be dynamic for the
            chamfer family, which emits ``bevel``/``clip`` in legacy mode).
        gate: name of the ``MapDSLEmitter`` boolean that enables the family
            (``use_disp``, ``use_phase5``, ``use_phase6``, ``use_box``).
        recognize: callable ``solid -> record | None``.
        emit: name of the ``MapDSLEmitter`` method that renders the record.
        family: stats counter to increment, or None when the emitter adapter
            does its own accounting.
        accept: optional predicate refining a non-None record.
    """

    key: str | Callable[[Any], str]
    kind: str | Callable[[Any], str]
    gate: str
    recognize: Callable[[Any], Any]
    emit: str
    family: Optional[str] = None
    accept: Optional[Callable[[Any], bool]] = None

    def accepts(self, record: Any) -> bool:
        return record is not None and (self.accept is None or self.accept(record))

    def resolve_kind(self, record: Any) -> str:
        return self.kind(record) if callable(self.kind) else self.kind

    def resolve_key(self, record: Any) -> str:
        return self.key(record) if callable(self.key) else self.key
