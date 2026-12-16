"""Shared diagnostic factories produce valid CompileError objects."""
from mapdsl.frontend.ast_nodes import CompileError
from mapdsl.frontend.diagnostics import diagnostic, error, info, warning


def test_factories_set_severity_and_fields():
    e = error("bad_brush", "not convex", line=3, col=4,
              block_kind="brush", block_name="wall")
    assert isinstance(e, CompileError)
    assert (e.severity, e.class_name, e.message) == ("error", "bad_brush", "not convex")
    assert (e.line, e.col, e.block_kind, e.block_name) == (3, 4, "brush", "wall")
    assert warning("w", "careful").severity == "warning"
    assert info("i", "note").severity == "info"


def test_diagnostic_accepts_keyword_form():
    e = diagnostic(severity="warning", class_name="x", message="y", line=1)
    assert (e.severity, e.class_name, e.message, e.line) == ("warning", "x", "y", 1)
