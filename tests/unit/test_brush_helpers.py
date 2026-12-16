"""Geometry helpers: shape construction and coplanar-side collapsing."""
import pytest

from mapdsl.frontend.ast_nodes import Brush, Coord
from mapdsl.midend.brush_helpers import (box, chamfer, clip_brush, cylinder,
                           frustum, prism, revolve, subtract_brushes, wedge,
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


def _plane_set(sides):
    """Rounded (normal, offset) keys: two helpers match when planes match."""
    out = set()
    for s in sides:
        p = s.plane
        v1 = (p.p2.x - p.p1.x, p.p2.y - p.p1.y, p.p2.z - p.p1.z)
        v2 = (p.p3.x - p.p1.x, p.p3.y - p.p1.y, p.p3.z - p.p1.z)
        nx = v1[1] * v2[2] - v1[2] * v2[1]
        ny = v1[2] * v2[0] - v1[0] * v2[2]
        nz = v1[0] * v2[1] - v1[1] * v2[0]
        mag = (nx * nx + ny * ny + nz * nz) ** 0.5
        if mag < 1e-9:
            continue
        nx, ny, nz = nx / mag, ny / mag, nz / mag
        d = nx * p.p1.x + ny * p.p1.y + nz * p.p1.z
        out.add((round(nx, 4), round(ny, 4), round(nz, 4), round(d, 3)))
    return out


def test_wedge_all_directions_have_six_faces():
    for direction in ("n", "s", "e", "w"):
        sides = wedge(Coord(0, 0, 0), Coord(128, 64, 96), direction, "m/m")
        assert len(sides) == 6
        assert all(s.material == "m/m" for s in sides)
    with pytest.raises(ValueError):
        wedge(Coord(0, 0, 0), Coord(128, 64, 96), "q")


def test_frustum_has_six_tapered_faces():
    for axis in ("x", "y", "z"):
        sides = frustum(Coord(0, 0, 0), Coord(64, 48, 96), 0.5, axis, "m/m")
        assert len(sides) == 6
        assert len(_plane_set(sides)) == 6


def test_cylinder_has_one_side_per_segment_plus_two_caps():
    for axis in ("x", "y", "z"):
        for segments in (6, 8):
            sides = cylinder(Coord(10, 20, 30), 32, 64, segments, axis, "m/m")
            assert len(sides) == segments + 2
            assert len(_plane_set(sides)) == segments + 2


def test_chamfer_wrappers_share_one_plane_set():
    box_sides = box(Coord(0, 0, 0), Coord(128, 128, 128), "m/m")
    created = chamfer(Coord(0, 0, 0), Coord(128, 128, 128), "top+north", 16,
                      material="m/m")
    assert len(_plane_set(created)) == 7
    sliced = chamfer(Brush(sides=box_sides), "top+north", 16, material="m/m")
    clipped = clip_brush(Brush(sides=box_sides), Coord(64, 64, 32),
                         Coord(0, 0, 1), material="m/m")
    assert len(_plane_set(sliced.sides)) == 7
    assert len(_plane_set(clipped.sides)) == 6


def test_prism_convex_uses_shared_extrusion_core():
    verts = prism([Coord(0, 0, 0), Coord(128, 0, 0), Coord(64, 96, 0)],
                  64, "z", "m/m")
    # 3-gon: 1 bottom tri + 1 top tri + 2 triangles per wall (3 walls)
    assert len(verts) == 8
    assert len(_plane_set(verts)) == 5
