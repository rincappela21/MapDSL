"""Vis/detail analysis: fully enclosed brushes are detail candidates."""
from mapdsl.frontend.parser import parse
from mapdsl.midend.vis_estimate import analyze_vis, estimate_leaves

ROOM = ('mapversion = "1"\n'
        'hollow((0 0 0), (256 256 256), 16)\n')


def test_enclosed_pillar_is_a_candidate():
    ast = parse(ROOM + 'brush "pillar" { box((96 96 0), (160 160 200)) }\n')
    assert not ast.errors
    report = analyze_vis(ast.brushes)
    names = [n for n, _sides in report.candidates]
    assert "pillar" in names
    # The sealing walls must not be suggested.
    assert len(report.candidates) == 1


def test_empty_room_has_no_candidates():
    ast = parse(ROOM)
    report = analyze_vis(ast.brushes)
    assert report.candidates == []
    assert report.world_brushes == 6


def test_func_detail_is_not_counted_as_world():
    ast = parse(ROOM + 'brush "trim" { box((96 96 0), (160 160 200)) func = detail }\n')
    report = analyze_vis(ast.brushes)
    assert report.detail_brushes == 1
    assert report.candidates == []


def test_two_pillars():
    ast = parse(ROOM
                + 'brush "a" { box((64 64 0), (96 96 100)) }\n'
                + 'brush "b" { box((160 160 0), (192 192 100)) }\n')
    names = {n for n, _ in analyze_vis(ast.brushes).candidates}
    assert names == {"a", "b"}


def test_leaf_estimate_on_a_sealed_room():
    ast = parse(ROOM)
    est = estimate_leaves(ast.brushes)
    assert est.leaves > 0
    assert not est.capped
    assert est.leaves < 100


def test_interior_geometry_does_not_reduce_leaves():
    room = estimate_leaves(parse(ROOM).brushes)
    with_pillar = estimate_leaves(
        parse(ROOM + 'brush "pillar" { box((96 96 0), (160 160 200)) }\n').brushes)
    assert with_pillar.leaves >= room.leaves


def test_func_detail_does_not_split_leaves():
    room = estimate_leaves(parse(ROOM).brushes)
    with_detail = estimate_leaves(
        parse(ROOM + 'brush "trim" { box((96 96 0), (160 160 200)) func = detail }\n').brushes)
    assert with_detail.leaves == room.leaves


def test_single_box_has_leaves_around_it():
    ast = parse('mapversion = "1"\nbrush "b" { box((0 0 0), (64 64 64)) }\n')
    est = estimate_leaves(ast.brushes)
    assert est.leaves > 0
    assert est.solid_leaves >= 1
