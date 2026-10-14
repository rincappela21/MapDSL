"""Cross-platform console setup for MapDSL command-line entry points.

MapDSL prints Unicode symbols (``✗``, ``⚠``, ``✓``, ``ℹ``, ``→``) in its
diagnostics and progress messages. On Windows, ``sys.stdout``/``sys.stderr``
default to the process's ANSI code page (typically cp1252) whenever output is
redirected to a pipe or a file, and writing those glyphs raises
``UnicodeEncodeError`` — which aborts the command with an ugly traceback
(``python mapdsl.py check foo.vmdsl`` used to die this way).

Calling :func:`enable_utf8_console` once at the start of ``main()``
reconfigures the standard streams to UTF-8 and forbids hard failures
(``errors="replace"``), so the same code path works on Linux, macOS, and
Windows. On a real Windows console Python already writes through
``WriteConsoleW``, so this only changes the redirected/legacy-code-page case.

The function is intentionally defensive: if a stream has already been replaced
(e.g. by a test harness) or does not support ``reconfigure``, it does nothing.
"""
from __future__ import annotations

import sys


def enable_utf8_console() -> None:
    """Reconfigure stdout/stderr so Unicode glyphs never crash the process.

    Safe to call multiple times and on any platform. Never raises.
    """
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError, AttributeError):
            # Stream is detached, read-only, or a non-TextIOWrapper — skip it.
            pass


__all__ = ["enable_utf8_console"]
