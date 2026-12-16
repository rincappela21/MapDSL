"""Preview smoke tests: mesh conversion and a full tiny render.

These guard the refactor-sensitive entry points (`solid_to_mesh` and
`render_vmf_to_png`) that unit tests elsewhere do not touch.
"""
from mapdsl.backend.emitter import emit_vmf
from mapdsl.frontend.parser import parse
from mapdsl.preview.render import render_vmf_to_png
from mapdsl.preview.vmf_mesh import parse_vmf, solid_to_mesh


def _vmf() -> str:
    return emit_vmf(parse('mapversion = "1"\n'
                          'brush "b" { box((0 0 0), (64 64 64)) }\n'))


def test_solid_to_mesh_smoke():
    solids = parse_vmf(_vmf(), is_path=False)
    mesh = solid_to_mesh(solids[0])
    assert mesh.volume > 0
    assert mesh.is_watertight


def test_render_vmf_to_png_smoke(tmp_path):
    vmf_path = tmp_path / "m.vmf"
    vmf_path.write_text(_vmf(), encoding="utf-8")
    out = tmp_path / "m.png"
    result = render_vmf_to_png(str(vmf_path), str(out), size=16,
                              views=("top",), check_stuck_lights=False,
                              verbose=False)
    assert out.exists() and out.stat().st_size > 0
    assert result["brush_count"] == 1
