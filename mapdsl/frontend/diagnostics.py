"""Shared helpers for building ``CompileError`` diagnostics.

Every compiler stage (parser, emitter, displacement, reachability) reports the
same structured message: a severity, an error class name, a message and an
optional source location.  Before this module each stage built the dataclass by
hand, so a misspelled severity or a forgotten class name only showed up at
runtime.  These factories are the one place that knows the field layout.
"""
from __future__ import annotations

from mapdsl.frontend.ast_nodes import CompileError


def diagnostic(
    severity: str,
    class_name: str,
    message: str,
    *,
    line: int = 0,
    col: int = 0,
    block_kind: str = "",
    block_name: str = "",
) -> CompileError:
    """Build one diagnostic with an explicit severity."""
    return CompileError(
        severity=severity,
        class_name=class_name,
        message=message,
        line=line,
        col=col,
        block_kind=block_kind,
        block_name=block_name,
    )


def error(
    class_name: str,
    message: str,
    *,
    line: int = 0,
    col: int = 0,
    block_kind: str = "",
    block_name: str = "",
) -> CompileError:
    """Build an ``error`` diagnostic."""
    return diagnostic(
        "error", class_name, message,
        line=line, col=col, block_kind=block_kind, block_name=block_name,
    )


def warning(
    class_name: str,
    message: str,
    *,
    line: int = 0,
    col: int = 0,
    block_kind: str = "",
    block_name: str = "",
) -> CompileError:
    """Build a ``warning`` diagnostic."""
    return diagnostic(
        "warning", class_name, message,
        line=line, col=col, block_kind=block_kind, block_name=block_name,
    )


def info(
    class_name: str,
    message: str,
    *,
    line: int = 0,
    col: int = 0,
    block_kind: str = "",
    block_name: str = "",
) -> CompileError:
    """Build an ``info`` diagnostic."""
    return diagnostic(
        "info", class_name, message,
        line=line, col=col, block_kind=block_kind, block_name=block_name,
    )
