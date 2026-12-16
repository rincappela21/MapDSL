"""Geometry helpers: shape construction and coplanar-side collapsing."""
from mapdsl.frontend.ast_nodes import Brush, Coord
from mapdsl.midend.brush_helpers import (box, cylinder, revolve, subtract_brushes,
                           collapse_duplicate_planes)


def test_box_has_six_sides():
    assert len(box(Coord(0, 0, 0), Coord(64, 64, 64))) == 6


def test_cylinder_has_a_side_per_segment_plus_caps():
    sides = cylinder(Coord(0, 0, 0), 64, 128, 8)
    # 8 wall quads + 2 caps (each cap may be triangulated into several sides)
    assert len(sides) >= 10


def test_revolve_segments_are_closed_solids():
    ring = revolve([Coord(32, 0, 0), Coord(64, 0, 0),
                    Coord(64, 0, 16), Coord(32, 0, 16)], "z", 8, 360)
    assert len(ring) == 8
    for segment in ring:
        assert segment.sides


def test_collapse_duplicate_planes_keeps_one_side_per_plane():
    ring = revolve([Coord(32, 0, 0), Coord(64, 0, 0),
                    Coord(64, 0, 16), Coord(32, 0, 16)], "z", 8, 360)
    raw = ring[0].sides
    unique, conflicts = collapse_duplicate_planes(raw)
    assert len(unique) < len(raw)
    assert len(unique) == 6
    assert not conflicts


def test_subtract_two_boxes_produces_multiple_pieces():
    a = Brush(sides=box(Coord(0, 0, 0), Coord(128, 128, 128)))
    b = Brush(sides=box(Coord(64, 64, 0), Coord(192, 192, 128)))
    pieces = subtract_brushes(a, b)
    assert len(pieces) >= 2
    for piece in pieces:
        assert piece.sides
