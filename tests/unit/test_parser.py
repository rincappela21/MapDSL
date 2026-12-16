"""Parser behaviour: valid constructs build the AST, invalid ones report errors."""
from mapdsl.frontend.parser import parse


def test_minimal_map():
    ast = parse('mapversion = "1"\nbrush "floor" { box((0 0 0), (64 64 8)) }\n')
    assert not ast.errors
    assert len(ast.brushes) == 1
    assert ast.brushes[0].name == "floor"
    assert len(ast.brushes[0].sides) == 6


def test_variables_and_arithmetic():
    ast = parse('mapversion = "1"\nlet w = 128\n'
                'brush "b" { box((0 0 0), ($w / 2 $w * 2 16)) }\n')
    assert not ast.errors
    xs = {p.x for s in ast.brushes[0].sides for p in (s.plane.p1, s.plane.p2, s.plane.p3)}
    assert xs == {0.0, 64.0}


def test_entity_output_and_keyvalues():
    ast = parse('mapversion = "1"\n'
                'entity "door1" func_door {\n'
                '    origin = 0 0 16\n'
                '    output OnOpen -> door1 Open() after 0.5\n'
                '}\n')
    assert not ast.errors
    ent = ast.entities[0]
    assert ent.name == "door1"
    assert ent.classname == "func_door"
    assert ent.connections[0].output == "OnOpen"
    assert ent.connections[0].target == "door1"


def test_invalid_input_reports_instead_of_crashing():
    ast = parse('mapversion = "1"\nbrush "b" { box({ invalid }) }\n')
    assert ast.errors  # recovery, not an exception
    assert any(e.severity == "error" for e in ast.errors)


def test_face_override_after_box_is_applied():
    ast = parse('mapversion = "1"\n'
                'brush "b" { box((0 0 0), (16 16 16))\n'
                '  face +z { mat = "test/testmat" } }\n')
    assert not ast.errors
    materials = {s.material for s in ast.brushes[0].sides}
    assert "test/testmat" in materials
