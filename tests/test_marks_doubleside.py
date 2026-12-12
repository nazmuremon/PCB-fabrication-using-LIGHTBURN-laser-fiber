"""Alignment marks + double-sided export logic."""
import xml.etree.ElementTree as ET

from conftest import REFERENCE_DESIGN, export_text

from pcb2lburn.core.doubleside import build_top_document
from pcb2lburn.core.geometry import BBox, PathShape
from pcb2lburn.importers import import_file

MARK_CI = 2


def _bbox(shapes):
    bb = BBox()
    for s in shapes:
        bb.add_bbox(s.bbox())
    return bb


def test_marks_are_small_copper_free_edge_ticks(template):
    """One tick per side, crossing the board edge, sized to the board
    (1.5 % of the larger dimension, clamped 0.8–2 mm per half) and
    auto-placed so the inner half never touches copper."""
    import pytest
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QPointF, Qt

    from pcb2lburn.core.stroker import _qpath_from_subpaths
    from pcb2lburn.importers.svg_importer import (_tick_half_mm,
                                                  MARK_TICK_MAX_MM,
                                                  MARK_TICK_MIN_MM)

    doc = import_file(REFERENCE_DESIGN)
    marks = [s for s in doc.shapes if s.role == "mark"]
    assert len(marks) == 4
    outline = next(s for s in doc.shapes if s.role == "outline")
    obb = outline.bbox()
    t = _tick_half_mm(obb)
    assert MARK_TICK_MIN_MM <= t <= MARK_TICK_MAX_MM

    from pcb2lburn.core.geometry import EllipseShape

    pads = [s for s in doc.shapes if s.role == "pad"]
    edges_hit = set()
    for m in marks:
        assert m.cut_index == MARK_CI
        assert isinstance(m, PathShape)
        sp = m.subpaths[0]
        assert len(sp.vertices) == 2 and not sp.closed
        a, b = sp.vertices[0].pt, sp.vertices[1].pt
        length = ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
        # outer half is always t; inner half adapts to the copper-free gap
        assert t - 1e-6 <= length <= 2 * t + 1e-6

        def inside(p):
            return (obb.min_x < p[0] < obb.max_x) and (obb.min_y < p[1] < obb.max_y)
        ins = [p for p in (a, b) if inside(p)]
        outs = [p for p in (a, b) if not inside(p)]
        assert len(ins) == 1 and len(outs) == 1, "tick must cross the border"

        inner = ins[0]
        if abs(a[0] - b[0]) < 1e-9:
            edges_hit.add("bottom" if inner[1] < (obb.min_y + obb.max_y) / 2 else "top")
        else:
            edges_hit.add("left" if inner[0] < (obb.min_x + obb.max_x) / 2 else "right")

        # the inner half must never touch a pad (a scratch there matters)
        for k in range(0, 7):
            f = k / 6.0
            px = inner[0] * f + (a[0] + b[0]) / 2 * (1 - f)
            py = inner[1] * f + (a[1] + b[1]) / 2 * (1 - f)
            for p in pads:
                if isinstance(p, EllipseShape):
                    d = ((px - p.cx) ** 2 + (py - p.cy) ** 2) ** 0.5
                    assert d > max(p.rx, p.ry), \
                        f"tick touches pad at {p.cx:.2f},{p.cy:.2f}"
    assert edges_hit == {"left", "right", "bottom", "top"}
    # this board's ground pour reaches the outline, so the pour note applies
    assert any("ground pour" in w for w in doc.warnings)


def test_two_file_double_side_attach(tmp_path, template):
    """Double-sided mode with separately loaded top and bottom files:
    the top design registers to the bottom board centre by outline."""
    from pcb2lburn.core.doubleside import attach_top_document, build_top_document

    bottom_svg = tmp_path / "bot.svg"
    bottom_svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="60mm" '
        'viewBox="0 0 100 60">'
        '<style>*[layerid="2"]{stroke:#000;fill:#000;}'
        '*[layerid="10"]{stroke:#000;fill:#000;}*[fill="none"]{fill:none;}</style>'
        '<g c_partid="p">'
        '<polyline points="10 10 90 10 90 50 10 50 10 10" stroke-width="1" '
        'fill="none" layerid="10"/>'
        '<polyline points="20 30 40 30" stroke-width="2" fill="none" layerid="2"/>'
        '</g></svg>')
    # top design exported with the board at a DIFFERENT page position:
    top_svg = tmp_path / "top.svg"
    top_svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="120mm" height="80mm" '
        'viewBox="0 0 120 80">'
        '<style>*[layerid="2"]{stroke:#000;fill:#000;}'
        '*[layerid="10"]{stroke:#000;fill:#000;}*[fill="none"]{fill:none;}</style>'
        '<g c_partid="p">'
        '<polyline points="25 15 105 15 105 55 25 55 25 15" stroke-width="1" '
        'fill="none" layerid="10"/>'
        '<polyline points="75 35 95 35" stroke-width="2" fill="none" layerid="2"/>'
        '</g></svg>')

    bottom = import_file(str(bottom_svg))
    top = import_file(str(top_svg))
    n = attach_top_document(bottom, top)
    assert n >= 1 and bottom.top_shapes

    top_doc = build_top_document(bottom)
    # In y-up mm: bottom board x 10..90 / y 10..50 (centre 50,30). Top board
    # (page 120x80, y flipped): x 25..105 / y 25..65 (centre 65,45) ->
    # registration shift (-15,-15). Top trace user (75..95, y35) = mm
    # (75..95, y45) -> shifted to (60..80, y30) -> mirrored about x=50 the
    # copper channel must protect (30, 30) and etch (70, 30).
    import pytest
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QPointF, Qt
    from pcb2lburn.core.stroker import _qpath_from_subpaths
    etch = next(s for s in top_doc.shapes if s.role == "trace_top")
    qp = _qpath_from_subpaths(etch.subpaths)
    qp.setFillRule(Qt.OddEvenFill)
    assert not qp.contains(QPointF(30.0, 30.0)), "registered+mirrored copper burned!"
    assert qp.contains(QPointF(70.0, 30.0))


def test_marks_exported_on_mark_layer(template):
    doc = import_file(REFERENCE_DESIGN)
    root = ET.fromstring(export_text(doc, template))
    mark_shapes = [s for s in root.findall("Shape")
                   if s.get("CutIndex") == str(MARK_CI)]
    assert len(mark_shapes) == 4


def _double_sided_svg(tmp_path):
    """Synthetic EasyEDA-style double-sided design (top + bottom traces).

    Includes the per-layerid CSS block real EasyEDA exports always carry —
    it is what makes the stroked trace polylines actually painted."""
    p = tmp_path / "double.svg"
    p.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="60mm" '
        'viewBox="0 0 100 60">'
        '<style type="text/css">'
        '*[layerid="1"] {stroke:#000000;fill:#000000;}'
        '*[layerid="2"] {stroke:#000000;fill:#000000;}'
        '*[layerid="10"] {stroke:#000000;fill:#000000;}'
        '*[fill="none"] {fill: none;}'
        '</style>'
        '<g c_partid="part_x">'  # marks the file as EasyEDA
        '<polyline points="10 10 90 10 90 50 10 50 10 10" stroke-width="1" '
        ' fill="none" layerid="10"/>'                       # board outline
        '<polyline points="20 30 40 30" stroke-width="2" fill="none" '
        ' layerid="2"/>'                                    # bottom trace
        '<polyline points="60 30 80 30" stroke-width="2" fill="none" '
        ' layerid="1"/>'                                    # top trace
        '</g></svg>')
    return str(p)


def test_double_sided_detection_and_mirror(tmp_path, template):
    doc = import_file(_double_sided_svg(tmp_path))
    assert doc.top_shapes, "top copper not detected"
    assert any("Double-sided" in w for w in doc.warnings)

    top_doc = build_top_document(doc)

    # marks: identical coordinates in both documents (bed-fixed)
    marks_b = _bbox([s for s in doc.shapes if s.role == "mark"])
    marks_t = _bbox([s for s in top_doc.shapes if s.role == "mark"])
    for a, b in ((marks_b.min_x, marks_t.min_x), (marks_b.max_x, marks_t.max_x),
                 (marks_b.min_y, marks_t.min_y), (marks_b.max_y, marks_t.max_y)):
        assert abs(a - b) < 1e-9

    # the top trace ran x=60..80 (y-up world same coords); board centre x=50.
    # Mirrored about the board centre it must land at x=20..40. Its etch
    # region spans the whole board, so verify via the top pads/etch holes —
    # simplest: outline-check must still span the full board (symmetric):
    oc = [s for s in top_doc.shapes if s.role == "outline_check"]
    assert oc
    ocb = _bbox(oc)
    assert abs(ocb.min_x - 10.0) < 1e-6 and abs(ocb.max_x - 90.0) < 1e-6

    # the mirrored top etch: the copper channel (unburned hole) must now be
    # on the LEFT half. Check: point on the original top-trace centreline
    # (70,30) mirrored -> (30,30) must be outside the etch fill, while the
    # original location (70,30) is now etched.
    import pytest
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QPointF, Qt
    from pcb2lburn.core.stroker import _qpath_from_subpaths
    etch = next(s for s in top_doc.shapes if s.role == "trace_top")
    qp = _qpath_from_subpaths(etch.subpaths)
    qp.setFillRule(Qt.OddEvenFill)
    assert not qp.contains(QPointF(30.0, 30.0)), "mirrored copper burned!"
    assert qp.contains(QPointF(70.0, 30.0)), "old location not etched"


def test_double_sided_export_files(tmp_path, template):
    from pcb2lburn.core.lbrn2_writer import export_lbrn2
    doc = import_file(_double_sided_svg(tmp_path))
    top_doc = build_top_document(doc)
    b = str(tmp_path / "b.lbrn2")
    t = str(tmp_path / "t.lbrn2")
    export_lbrn2(doc, template, b)
    export_lbrn2(top_doc, template, t)
    for path in (b, t):
        root = ET.parse(path).getroot()
        used = {int(s.get("CutIndex")) for s in root.findall("Shape")}
        assert MARK_CI in used
