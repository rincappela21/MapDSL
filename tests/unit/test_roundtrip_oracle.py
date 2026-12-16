"""The round-trip oracle's AABB comparison is a tolerance, not bucketing."""
from mapdsl.reverse.roundtrip_check import aabbs_match


def test_within_tolerance_matches():
    a = [(0.0, 0.0, 0.0, 10.0, 10.0, 10.0)]
    b = [(0.4, -0.4, 0.0, 10.4, 9.6, 10.0)]
    assert aabbs_match(a, b, eps=1.0)


def test_beyond_tolerance_differs():
    a = [(0.0, 0.0, 0.0, 10.0, 10.0, 10.0)]
    b = [(0.0, 0.0, 0.0, 10.0, 10.0, 12.1)]
    assert not aabbs_match(a, b, eps=1.0)


def test_boundary_straddle_is_not_a_false_negative():
    # The old bucketed comparison rounded each coordinate to the nearest 1 HU,
    # so 9.49 vs 9.51 landed in different buckets despite being 0.02 HU apart.
    a = [(0.0, 0.0, 9.49, 1.0, 1.0, 10.0)]
    b = [(0.0, 0.0, 9.51, 1.0, 1.0, 10.0)]
    assert aabbs_match(a, b, eps=1.0)


def test_count_mismatch_fails():
    assert not aabbs_match([(0, 0, 0, 1, 1, 1)], [], eps=1.0)


def test_near_zero_does_not_reorder_solids():
    # Sorting raw tuples puts a -7e-14 minimum before a 0.0 one, pairing the
    # wrong solids.  The canonical sort key clamps it.
    a = [(0.0, 302.851, 32.0, 302.851, 512.0, 224.0),
         (0.0, 0.0, 32.0, 256.0, 443.405, 224.0)]
    b = [(-7e-14, -7e-14, 32.0, 255.999, 443.404, 224.0),
         (-7e-14, 302.85, 32.0, 302.851, 512.0, 224.0)]
    assert aabbs_match(a, b, eps=1.0)
