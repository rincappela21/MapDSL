"""Texture alignment: justify modes and `rotate_texture` (spec §6.3/§11.3)."""
from mapdsl.backend.emitter import emit_vmf
from mapdsl.frontend.parser import parse
from mapdsl.reverse.converter import convert_vmf_text

BOX = 'brush "b" { box((16 16 0), (80 64 32)) }\n'


def _vmf(src):
    ast = parse('mapversion = "1"\ngrid = "1"\n' + src)
    assert not ast.errors, [e.message for e in ast.errors]
    return emit_vmf(ast)


def test_justify_left_sets_u_offset_to_face_min():
    vmf = _vmf('brush "b" { box((16 16 0), (80 64 32)) align = L }\n')
    # Top/bottom faces use u = +X, whose face minimum is 16.
    assert "[1 0 0 -16] 0.25" in vmf


def test_justify_center_centres_both_axes():
    vmf = _vmf('brush "b" { box((16 16 0), (80 64 32)) align = C }\n')
    # +Z face: u spans 16..80 -> -48, v spans 16..64 -> -40.
    assert "[1 0 0 -48] 0.25" in vmf
    assert "[0 1 0 -40] 0.25" in vmf


def test_justify_aliases_normalize():
    vmf = _vmf('brush "b" { box((16 16 0), (80 64 32)) align = center }\n')
    assert "[1 0 0 -48] 0.25" in vmf


def test_rotate_texture_rotates_basis_and_writes_key():
    vmf = _vmf('brush "b" { box((16 16 0), (80 64 32)) rotate_texture = 45 }\n')
    assert '"rotation" "45"' in vmf
    assert "[0.707107 0.707107 0" in vmf


def test_per_face_rotate_texture():
    vmf = _vmf('brush "b" { box((16 16 0), (80 64 32))\n'
               '  face +z { rotate_texture = 90 } }\n')
    assert '"rotation" "90"' in vmf
    assert "[0 1 0 0] 0.25" in vmf       # u rotated to +Y on the top face


def test_reverse_carries_explicit_uvs_into_face_overrides():
    vmf = _vmf('brush "b" { box((16 16 0), (80 64 32)) align = C }\n')
    out = convert_vmf_text(vmf, phase=6)
    assert "face +z" in out
    assert "uaxis = [1 0 0 -48] 0.25" in out
    assert "vaxis = [0 1 0 -40] 0.25" in out


def test_reverse_carries_rotate_texture():
    vmf = _vmf('brush "b" { box((16 16 0), (80 64 32)) rotate_texture = 45 }\n')
    out = convert_vmf_text(vmf, phase=6)
    assert "rotate_texture = 45" in out


def test_reverse_plain_box_has_no_face_overrides():
    out = convert_vmf_text(_vmf(BOX), phase=6)
    assert "face +" not in out


def test_raw_side_rotation_is_not_double_applied():
    # A raw side already carries rotated axes plus the rotation key: the
    # emitter must keep the axes verbatim.
    vmf = _vmf('brush "b" { side { plane = (0 0 0) (0 64 0) (64 0 0)\n'
               '  uaxis = [0 1 0 0] 0.25  vaxis = [-1 0 0 0] 0.25\n'
               '  rotation = 90 } }\n')
    assert "[0 1 0 0] 0.25" in vmf
    assert "[-1 0 0 0] 0.25" in vmf
    assert '"rotation" "90"' in vmf
