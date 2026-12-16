"""`group` / `hidden` blocks and attributes (spec §11 editor organization)."""
from mapdsl.backend.emitter import emit_vmf
from mapdsl.frontend.parser import parse


def test_group_tags_brushes_and_entities():
    ast = parse('mapversion = "1"\n'
                'group "g" {\n'
                '  brush "a" { box((0 0 0), (16 16 16)) }\n'
                '  entity "e" light { origin = 0 0 8 }\n'
                '}\n')
    assert not ast.errors
    assert ast.brushes[0].group == "g"
    assert ast.entities[0].group == "g"


def test_nested_group_innermost_wins():
    ast = parse('mapversion = "1"\n'
                'group "outer" {\n'
                '  brush "a" { box((0 0 0), (16 16 16)) }\n'
                '  group "inner" { brush "b" { box((32 0 0), (48 16 16)) } }\n'
                '}\n')
    assert not ast.errors
    assert ast.brushes[0].group == "outer"
    assert ast.brushes[1].group == "inner"


def test_hidden_block_is_sticky():
    ast = parse('mapversion = "1"\n'
                'hidden {\n'
                '  brush "a" { box((0 0 0), (16 16 16)) }\n'
                '  group "g" { brush "b" { box((32 0 0), (48 16 16)) } }\n'
                '}\n')
    assert not ast.errors
    assert all(b.hidden for b in ast.brushes)
    assert ast.brushes[1].group == "g"


def test_hidden_attribute_forms():
    ast = parse('mapversion = "1"\n'
                'brush "a" { box((0 0 0), (16 16 16)) hidden = true }\n'
                'entity "e" light { origin = 0 0 8\n hidden = false }\n')
    assert not ast.errors
    assert ast.brushes[0].hidden is True
    assert ast.entities[0].hidden is False
    # `hidden` is an editor flag, not a VMF keyvalue.
    assert all(kv.key != "hidden" for kv in ast.entities[0].keyvalues)


def test_emitter_writes_group_metadata_and_ids():
    ast = parse('mapversion = "1"\n'
                'group "g" {\n'
                '  brush "a" { box((0 0 0), (16 16 16)) }\n'
                '  entity "e" light { origin = 0 0 8 }\n'
                '}\n')
    vmf = emit_vmf(ast)
    assert '"groupid" "1"' in vmf
    assert "\t\tgroup\n" in vmf
    assert '\t\t\t"id" "1"' in vmf


def test_emitter_marks_hidden_items():
    ast = parse('mapversion = "1"\n'
                'hidden { brush "a" { box((0 0 0), (16 16 16)) } }\n')
    vmf = emit_vmf(ast)
    assert '"visgroupshown" "0"' in vmf
    assert '"visgroupshown" "1"' not in vmf
