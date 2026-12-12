"""Board outlines that arrive as several open pieces must still enclose the board.

EasyEDA writes the board edge as one polyline per drawn track, in arbitrary
order, and often repeats an edge so the run doubles back on itself. Closing
each polyline on its own turns that into a self-intersecting bowtie whose
halves cancel: the board region collapses to roughly half the board and the
copper etch region loses every trace outside the surviving part.
"""
import os

import pytest
from conftest import ROOT

from pcb2lburn.core.boolean import _stitch_loops, board_region_path
from pcb2lburn.core.geometry import PathShape
from pcb2lburn.importers import import_file

DEVBOARD = os.path.join(ROOT, "PCB_PCB_ht5023-devboard-lcd_2_2026-09-09.svg")


def _filled_area(qpath):
    """Area actually painted, holes excluded (signed shoelace over the loops)."""
    total = 0.0
    for poly in qpath.toFillPolygons():
        pts = [(poly.at(i).x(), poly.at(i).y()) for i in range(poly.count())]
        a = 0.0
        for i in range(len(pts)):
            x1, y1 = pts[i]
            x2, y2 = pts[(i + 1) % len(pts)]
            a += x1 * y2 - x2 * y1
        total += a / 2.0
    return abs(total)


def test_open_pieces_with_doubled_back_edge_close_into_one_loop():
    """The exact shape of the devboard outline: 4 edges split over 2 polylines,
    a 0.13 mm corner gap, and a duplicate bottom edge running backwards."""
    run = PathShape.from_points(
        [(0.0, 0.0), (100.0, 0.0), (100.0, 50.0), (0.05, 50.13), (99.0, 50.0)],
        closed=False)
    left = PathShape.from_points([(0.0, 50.0), (0.0, 0.0)], closed=False)

    loops, opens = _stitch_loops(run.subpaths + left.subpaths)
    assert len(loops) == 1, "the four real edges should stitch into one loop"
    assert loops[0].closed
    # the doubled-back duplicate edge is left over, not woven into the loop
    assert len(opens) == 1 and len(opens[0].vertices) == 2

    area = _filled_area(board_region_path([run, left]))
    assert area == pytest.approx(100.0 * 50.0, rel=0.01)


def test_naive_per_polyline_closing_would_have_lost_half_the_board():
    """Guards the specific regression: closing each piece alone cancels area."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPainterPath

    from pcb2lburn.core.boolean import _shape_to_qpath

    run = PathShape.from_points(
        [(0.0, 0.0), (100.0, 0.0), (100.0, 50.0), (0.05, 50.13), (99.0, 50.0)],
        closed=False)
    left = PathShape.from_points([(0.0, 50.0), (0.0, 0.0)], closed=False)

    naive = QPainterPath()          # what the importer used to build
    naive.setFillRule(Qt.WindingFill)
    for shape in (run, left):
        naive.addPath(_shape_to_qpath(shape))
    assert _filled_area(naive) < 0.75 * 100.0 * 50.0  # the bug being fixed

    fixed = board_region_path([run, left])
    assert _filled_area(fixed) == pytest.approx(5000, rel=0.02)


@pytest.mark.skipif(not os.path.exists(DEVBOARD), reason="devboard SVG absent")
def test_devboard_etch_covers_the_whole_board():
    doc = import_file(DEVBOARD)
    outline = [s for s in doc.shapes if s.role == "outline"]
    assert outline

    board = board_region_path(outline)
    bb = board.boundingRect()
    # the stitched region must fill its own bounding box (it is a rectangle)
    assert _filled_area(board) == pytest.approx(bb.width() * bb.height(), rel=0.01)

    # every raw trace must be excluded from the etch region, board-wide
    from pcb2lburn.core.boolean import _shape_to_qpath
    from PySide6.QtCore import Qt

    etch = [s for s in doc.shapes if s.role == "trace"]
    assert len(etch) == 1
    ep = _shape_to_qpath(etch[0])
    ep.setFillRule(Qt.OddEvenFill)
    traces = [s for s in doc.preview_shapes if s.role == "trace"]
    assert len(traces) == 41
    for i, t in enumerate(traces):
        tp = _shape_to_qpath(t)
        ta = _filled_area(tp)
        if ta <= 0:
            continue
        left_in_etch = _filled_area(ep.intersected(tp))
        assert left_in_etch / ta < 0.02, f"trace {i} was not etched around"
