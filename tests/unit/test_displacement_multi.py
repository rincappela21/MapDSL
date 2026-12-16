"""A brush with displacements on more than one face survives the round-trip."""
from mapdsl.backend.emitter import emit_vmf
from mapdsl.frontend.parser import parse
from mapdsl.reverse.converter import convert_vmf_text

SRC = ('mapversion = "1"\ngrid = "1"\n'
       'brush "b" { box((0 0 0), (256 256 64)) }\n'
       'displacement "d1" { base = ref("b") face = top power = 2 }\n'
       'displacement "d2" { base = ref("b") face = +x power = 2 }\n')


def test_forward_emits_two_dispinfo_blocks():
    ast = parse(SRC)
    assert not ast.errors
    assert emit_vmf(ast).count("dispinfo") == 2


def test_reverse_emits_two_displacement_blocks_on_one_base():
    out = convert_vmf_text(emit_vmf(parse(SRC)), phase=6)
    assert out.count("displacement ") == 2
    assert out.count("base = ref(") == 2
    # The shared base brush is emitted once.
    assert out.count('brush "') == 1


def test_multi_face_round_trips():
    out = convert_vmf_text(emit_vmf(parse(SRC)), phase=6)
    ast = parse(out)
    assert not ast.errors, [e.message for e in ast.errors]
    assert emit_vmf(ast).count("dispinfo") == 2
