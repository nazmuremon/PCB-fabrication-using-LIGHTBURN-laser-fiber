"""Exact scaling: a synthetic 10 mm x 10 mm SVG must export as exactly
10 x 10 mm; unit suffixes must resolve correctly."""
import xml.etree.ElementTree as ET

from conftest import export_text

from pcb2lburn.core.lbrn2_writer import computed_bbox_of_lbrn2
from pcb2lburn.importers import import_file

TOL = 0.001


def test_10mm_square_exports_10mm(square_svg, template):
    doc = import_file(square_svg)
    bb = doc.bbox()
    assert abs(bb.width - 10.0) <= 1e-9
    assert abs(bb.height - 10.0) <= 1e-9

    text = export_text(doc, template)
    out_bb = computed_bbox_of_lbrn2(text)
    assert abs(out_bb.width - 10.0) <= TOL
    assert abs(out_bb.height - 10.0) <= TOL


def test_unit_suffixes(tmp_path, template):
    # 1 inch page mapped over 100 user units -> 0.254 mm per unit
    p = tmp_path / "inch.svg"
    p.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="1in" height="1in" '
                 'viewBox="0 0 100 100"><rect x="0" y="0" width="100" height="50"/></svg>')
    doc = import_file(str(p))
    bb = doc.bbox()
    assert abs(bb.width - 25.4) <= 1e-9
    assert abs(bb.height - 12.7) <= 1e-9

    # cm suffix
    p2 = tmp_path / "cm.svg"
    p2.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="2cm" height="1cm" '
                  'viewBox="0 0 20 10"><circle cx="10" cy="5" r="5"/></svg>')
    doc2 = import_file(str(p2))
    bb2 = doc2.bbox()
    assert abs(bb2.width - 10.0) <= 1e-9   # r=5 units * 1 mm/unit * 2
    assert abs(bb2.height - 10.0) <= 1e-9


def test_no_silent_flip(square_svg, template):
    """A shape near the SVG top-left must land at the top-left of the page in
    LightBurn's y-up space (page-anchored mapping, never mirrored)."""
    import os
    p = os.path.join(os.path.dirname(square_svg), "corner.svg")
    with open(p, "w") as fh:
        fh.write('<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="50mm" '
                 'viewBox="0 0 100 50">'
                 '<rect x="0" y="0" width="10" height="5"/></svg>')
    doc = import_file(p)
    bb = doc.bbox()
    # top-left of a 50mm-tall page -> y in [45, 50] in y-up mm
    assert abs(bb.min_x - 0.0) <= 1e-9
    assert abs(bb.max_y - 50.0) <= 1e-9
    assert abs(bb.min_y - 45.0) <= 1e-9
