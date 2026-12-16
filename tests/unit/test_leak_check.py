"""Leak check: sealed rooms pass, gaps and outside entities leak."""
from mapdsl.frontend.parser import parse
from mapdsl.midend.leak_check import check_leaks

ROOM = ('mapversion = "1"\n'
        'hollow((0 0 0), (256 256 256), 16)\n'
        'entity "spawn" info_player_start { origin = 128 128 32 }\n')


def test_sealed_room_has_no_leak():
    ast = parse(ROOM)
    assert not ast.errors
    result = check_leaks(ast.brushes, ast.entities)
    assert not result.leaked, result.reason


def test_missing_wall_leaks_with_a_path():
    ast = parse(ROOM)
    ast.brushes.pop(0)          # open one wall
    result = check_leaks(ast.brushes, ast.entities)
    assert result.leaked
    assert result.path
    assert result.entity == "spawn"


def test_entity_outside_the_room_leaks():
    ast = parse('mapversion = "1"\n'
                'hollow((0 0 0), (256 256 256), 16)\n'
                'entity "spawn" info_player_start { origin = 512 512 128 }\n')
    result = check_leaks(ast.brushes, ast.entities)
    assert result.leaked
    assert result.entity == "spawn"


def test_func_detail_does_not_seal():
    ast = parse('mapversion = "1"\n'
                'brush "wall" { box((0 0 0), (256 16 256)) func = detail }\n'
                'entity "spawn" info_player_start { origin = 128 128 128 }\n')
    result = check_leaks(ast.brushes, ast.entities)
    assert result.leaked
    assert "no sealing" in result.reason


def test_open_room_with_no_entities_leaks():
    ast = parse('mapversion = "1"\nhollow((0 0 0), (256 256 256), 16)\n')
    ast.brushes.pop(0)          # one wall missing
    result = check_leaks(ast.brushes, [])
    assert result.leaked
    assert result.path


def test_sealed_room_with_no_entities_is_sealed():
    ast = parse('mapversion = "1"\nhollow((0 0 0), (256 256 256), 16)\n')
    result = check_leaks(ast.brushes, [])
    assert not result.leaked, result.reason
