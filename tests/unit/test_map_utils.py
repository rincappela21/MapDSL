"""Shared plane/axis math used by the midend and the reverse converter."""
from mapdsl.frontend.ast_nodes import Coord
from mapdsl.midend.map_utils import (dominant_axis, plane_key_from_points,
                                     project_points, projection_axes)


def test_dominant_axis():
    assert dominant_axis((0.9, 0.1, 0.2)) == 0
    assert dominant_axis((0.1, -0.9, 0.2)) == 1
    assert dominant_axis((0.1, 0.2, -0.9)) == 2


def test_projection_axes_for_each_face_direction():
    assert projection_axes((1, 0, 0)) == (1, 2, 0)
    assert projection_axes((0, -1, 0)) == (0, 2, 1)
    assert projection_axes((0, 0, 1)) == (0, 1, 2)


def test_project_points_returns_uv_bounds_and_fixed_value():
    quad = [(0, 0, 5), (8, 0, 5), (8, 4, 5), (0, 4, 5)]
    (min_a, min_b), (max_a, max_b), axes, fixed = project_points(quad, (0, 0, 1))
    assert (min_a, min_b, max_a, max_b) == (0, 0, 8, 4)
    assert axes == (0, 1, 2)
    assert fixed == 5


def test_plane_key_is_winding_insensitive():
    a = Coord(0, 0, 0)
    b = Coord(0, 8, 0)
    c = Coord(8, 0, 0)
    assert plane_key_from_points(a, b, c) == plane_key_from_points(a, c, b)


def test_plane_key_distinguishes_parallel_planes():
    a = Coord(0, 0, 0)
    b = Coord(0, 8, 0)
    c = Coord(8, 0, 0)
    shifted = Coord(0, 0, 4)
    assert plane_key_from_points(a, b, c) != plane_key_from_points(
        shifted, Coord(0, 8, 4), Coord(8, 0, 4))


def test_plane_key_rejects_degenerate_triangle():
    a = Coord(0, 0, 0)
    assert plane_key_from_points(a, Coord(1, 1, 1), Coord(2, 2, 2)) is None
