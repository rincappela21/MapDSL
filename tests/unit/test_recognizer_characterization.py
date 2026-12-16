"""Per-shape characterization for the reverse recognizers.

Each case compiles a small MapDSL snippet, runs the reverse converter on the
resulting VMF (with the self-validation guard on) and asserts which helper
family survived.  This is the fast, per-shape counterpart to the 91-fixture
round-trip matrix: a new fitting path can be developed against one shape
without waiting for the whole corpus.

Known gaps are marked xfail (non-strict), so fixing one shows up as XPASS.
"""
import pytest

from mapdsl.backend.emitter import emit_vmf
from mapdsl.frontend.parser import parse
import mapdsl.reverse.converter as converter


def _reverse(src: str):
    ast = parse('mapversion = "1"\ngrid = "1"\n' + src)
    assert not ast.errors, [e.message for e in ast.errors]
    vmf = emit_vmf(ast)
    emitter = converter.MapDSLEmitter(phase=6)
    text = emitter.emit_document(converter._parse_vmf_document_rich(vmf))
    return text, emitter


def _helpers(emitter):
    return {k for k, n in emitter.stats.items() if n and k != "raw"}


def test_plain_cylinder():
    _text, em = _reverse(
        'brush "c" { cylinder((128 128 0) 64 256 12 "z" "dev/dev_measurewall01a") }')
    assert em.stats["raw"] == 0
    assert "cylinder" in _helpers(em)


def test_sheared_cylinder_recovers_as_prism():
    _text, em = _reverse(
        'brush "c" { cylinder((128 128 0) 64 256 12 "z" "dev/dev_measurewall01a" '
        'shear=(0.794 0.047 0.754)) }')
    assert em.stats["raw"] == 0
    assert "prism" in _helpers(em)


def test_sheared_scaled_cylinder_recovers_as_prism():
    _text, em = _reverse(
        'brush "c" { cylinder((128 128 0) 64 256 12 "z" "dev/dev_measurewall01a" '
        'scale=(0.529 1.894 1.818) shear=(0.049 -0.799 -0.281)) }')
    assert em.stats["raw"] == 0
    assert "prism" in _helpers(em)


@pytest.mark.xfail(reason="sheared wedge: no recognizer reproduces it yet")
def test_sheared_wedge():
    _text, em = _reverse(
        'brush "w" { wedge((-128 -128 0) (128 128 128) "e" "dev/dev_measurewall01a" '
        'shear=(0.368 -0.478 -0.301)) }')
    assert em.stats["raw"] == 0


@pytest.mark.xfail(reason="rotated + sheared cylinder: no combined fit yet")
def test_rotated_and_sheared_cylinder():
    _text, em = _reverse(
        'brush "src" { cylinder((128 128 0) 64 256 12 "z" "dev/dev_measurewall01a") }\n'
        'shear(ref("src"), -0.215, 0.197, 0.231, 0.283, 0.162, -0.013)')
    assert em.stats["raw"] == 0
