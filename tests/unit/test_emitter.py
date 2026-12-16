"""Emitter behaviour: winding convention, plane formatting and output validation."""
from mapdsl.frontend.ast_nodes import Coord
from mapdsl.frontend.parser import parse
from mapdsl.backend.emitter import VMFEmitter, emit_vmf


def test_box_emits_six_sides():
    vmf = emit_vmf(parse('mapversion = "1"\nbrush "b" { box((0 0 0), (64 64 64)) }\n'))
    assert vmf.count("side\n") == 6 or vmf.count("\t\t\tside") == 6


def test_plane_normals_point_inward():
    """Source convention: (p2-p1) x (p3-p1) points INTO the brush."""
    ast = parse('mapversion = "1"\nbrush "b" { box((0 0 0), (64 64 64)) }\n')
    emitter = VMFEmitter()
    brush = ast.brushes[0]
    center = emitter.compute_brush_center(brush.sides)
    for side in brush.sides:
        normal = emitter.compute_normal(side.plane)
        to_center = (center.x - side.plane.p1.x,
                     center.y - side.plane.p1.y,
                     center.z - side.plane.p1.z)
        dot = sum(n * c for n, c in zip(normal, to_center))
        assert dot > 0, f"outward normal on {side.plane}"


def test_grid_snapping_never_collapses_a_thin_brush():
    ast = parse('mapversion = "1"\ngrid = 64\n'
                'brush "floor" { box((-256 -256 0), (256 256 8)) }\n')
    vmf = emit_vmf(ast)
    z = {p.z for s in ast.brushes[0].sides for p in (s.plane.p1, s.plane.p2, s.plane.p3)}
    assert z == {0.0, 8.0}
    assert not [e for e in ast.errors
                if e.class_name in ("duplicate_plane", "degenerate_face")], \
        [e.class_name for e in ast.errors]
    assert "(256 256 8)" in vmf


def test_duplicate_plane_validation_rejects_repeated_side():
    vmf = ('\tsolid\n\t{\n'
           '\t\tside\n\t\t{\n\t\t\t"plane" "(0 0 0) (0 1 0) (1 0 0)"\n\t\t}\n'
           '\t\tside\n\t\t{\n\t\t\t"plane" "(0 0 0) (0 1 0) (1 0 0)"\n\t\t}\n'
           '\t}\n')
    errors = VMFEmitter()._validate_brush_planes(vmf)
    assert len(errors) == 1
    assert errors[0].severity == "error"


def test_negative_zero_is_not_emitted():
    emitter = VMFEmitter()
    assert emitter.format_coord(Coord(-0.0, 0.0, -0.0)) == "0 0 0"
