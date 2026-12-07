"""Unit tests for pure-CPU panel geometry fast paths."""
import numpy as np

from manga_translator.utils.panel.lib.segment import Segment


def test_segment_cached_geometry_and_projected_point_shapes():
    s = Segment((0, 0), (10, 0))
    assert s.dist() == 10.0
    assert s.dist_x() == 10
    assert s.dist_y() == 0
    assert s.left() == 0 and s.right() == 10
    assert s.top() == 0 and s.bottom() == 0
    assert s.projected_point((4, 7)) == (4, 0)
    assert s.projected_point(np.array([[4, 7]])) == (4, 0)
    assert s.may_contain((4, 0))
    assert not s.may_contain((11, 0))


def test_segment_union_all_merges_overlapping_collinear_segments():
    segs = [
        Segment((0, 0), (100, 0)),
        Segment((50, 1), (150, 1)),
        Segment((0, 200), (0, 300)),
    ]
    merged = Segment.union_all(segs)
    assert len(merged) == 2
    lengths = sorted(round(s.dist()) for s in merged)
    assert lengths == [100, 150]
