"""Shared cross-section helpers used by the reverse recognizers."""
from types import SimpleNamespace

from mapdsl.reverse.extrusion import (cap_edges_congruent, clip_halfplanes_2d,
                                      profile_area, profile_from_wall_planes,
                                      volumes_match)


def test_clip_halfplanes_bounds_a_square():
    planes = [(1, 0, 4), (-1, 0, 0), (0, 1, 6), (0, -1, 0)]
    pts = [(0, 0), (4, 0), (4, 6), (0, 6)]
    poly = clip_halfplanes_2d(planes, pts)
    assert poly is not None
    xs = {p[0] for p in poly}
    ys = {p[1] for p in poly}
    assert xs == {0.0, 4.0}
    assert ys == {0.0, 6.0}


def test_clip_halfplanes_rejects_unbounded_points():
    planes = [(1, 0, 4), (-1, 0, 0)]
    assert clip_halfplanes_2d(planes, [(10, 0)]) is None


def test_profile_area_of_unit_square():
    assert profile_area([(0, 0), (1, 0), (1, 1), (0, 1)]) == 1.0


def test_cap_edges_congruent_for_translated_copy():
    a = [(0, 0), (4, 0), (4, 3)]
    b = [(10, 5), (14, 5), (14, 8)]
    assert cap_edges_congruent(a, b)
    assert not cap_edges_congruent(a, [(0, 0), (8, 0), (8, 3)])


def test_volumes_match_uses_emitted_volume():
    square = [(0, 0), (4, 0), (4, 4), (0, 4)]      # area 16
    assert volumes_match(square, 10, 160)
    assert not volumes_match(square, 10, 320)
    # A shear with det != 1 scales the emitted volume.
    assert volumes_match(square, 10, 80, shear_det=0.5)


def test_profile_from_wall_planes_square():
    faces = [
        SimpleNamespace(normal=(1.0, 0.0, 0.0), points=[(5, 0, 0), (5, 1, 0), (5, 0, 1)]),
        SimpleNamespace(normal=(-1.0, 0.0, 0.0), points=[(0, 0, 0), (0, 1, 0), (0, 0, 1)]),
        SimpleNamespace(normal=(0.0, 1.0, 0.0), points=[(0, 5, 0), (1, 5, 0), (0, 5, 1)]),
        SimpleNamespace(normal=(0.0, -1.0, 0.0), points=[(0, 0, 0), (1, 0, 0), (0, 0, 1)]),
    ]
    poly = profile_from_wall_planes(faces, 2, 0.0)
    assert poly is not None
    assert {p[0] for p in poly} == {0.0, 5.0}
    assert {p[1] for p in poly} == {0.0, 5.0}
