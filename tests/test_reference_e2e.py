"""End-to-end: the real reference_design converts without errors and the
input/output bounding boxes agree to 0.001 mm."""
import os
import xml.etree.ElementTree as ET

import pytest
from conftest import REFERENCE_DESIGN

from pcb2lburn.core.lbrn2_writer import computed_bbox_of_lbrn2, export_lbrn2
from pcb2lburn.importers import import_file

TOL = 0.001


@pytest.mark.skipif(not os.path.exists(REFERENCE_DESIGN),
                    reason="reference_design.svg not present")
def test_reference_design_end_to_end(template, tmp_path):
    doc = import_file(REFERENCE_DESIGN)
    assert doc.shapes, "reference design produced no shapes"
    in_bb = doc.bbox()

    out_path = str(tmp_path / "converted.lbrn2")
    msg = export_lbrn2(doc, template, out_path)   # raises ExportError on mismatch
    assert "deviation" in msg

    text = open(out_path, encoding="utf-8").read()
    out_bb = computed_bbox_of_lbrn2(text)
    for a, b in ((in_bb.min_x, out_bb.min_x), (in_bb.min_y, out_bb.min_y),
                 (in_bb.max_x, out_bb.max_x), (in_bb.max_y, out_bb.max_y)):
        assert abs(a - b) <= TOL

    # sanity: expected role distribution lands on the reference layer indices
    # (plus the generated 'mark' alignment layer, index 2)
    root = ET.fromstring(text)
    used = {int(s.get("CutIndex")) for s in root.findall("Shape")}
    assert used <= {2, 4, 6, 9, 17, 27, 29}
    assert {2, 4, 6, 9, 17, 27} <= used  # marks, screws, pads, etch, outline, holes
