"""No point on any trace centerline may fall inside the etch region.

Guards against fill-polarity/overlap regressions: where trace outlines
overlap (junctions, trace-into-pad), a winding or even-odd mistake in the
copper union flips the overlap back to 'burn', etching notches into the
copper. Sampled against the raw EasyEDA SVG centerlines."""
import re

import pytest
from conftest import REFERENCE_DESIGN

from pcb2lburn.importers import import_file

_SCALE = 0.254  # reference_design.svg: mm per EasyEDA unit
_VB = (3962.1, 3000.3, 610.0, 377.0)


def _to_mm(x, y):
    return ((x - _VB[0]) * _SCALE, (_VB[1] + _VB[3] - y) * _SCALE)


def test_no_burned_copper_on_trace_centerlines():
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QPointF, Qt

    from pcb2lburn.core.stroker import _qpath_from_subpaths

    doc = import_file(REFERENCE_DESIGN)
    etch = next(s for s in doc.shapes if s.cut_index == 9)
    qp = _qpath_from_subpaths(etch.subpaths)
    qp.setFillRule(Qt.OddEvenFill)  # LightBurn's fill rule for one shape

    svg = open(REFERENCE_DESIGN, encoding="utf-8").read()
    body = svg[svg.index("</style>"):]
    burned = []
    total = 0
    for m in re.finditer(r'<polyline([^>]*layerid="2"[^>]*)/>', body):
        attrs = m.group(1)
        if 'points="' not in attrs or "c_etype" in attrs:
            continue
        nums = [float(v) for v in re.findall(
            r"[-\d.]+", re.search(r'points="([^"]+)"', attrs).group(1))]
        pts = [_to_mm(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]
        samples = list(pts)
        for a, b in zip(pts, pts[1:]):
            samples.append(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
        for p in samples:
            total += 1
            if qp.contains(QPointF(*p)):
                burned.append(p)

    assert total > 500  # sanity: the sampler actually found the traces
    assert not burned, (f"{len(burned)} centreline points inside the etch "
                        f"region (copper would be burned), e.g. {burned[:3]}")
