"""Round-trip edit: move a shape exactly 5 mm, export, verify the 5 mm shift."""
from conftest import export_text

from pcb2lburn.core.geometry import Affine
from pcb2lburn.core.lbrn2_writer import computed_bbox_of_lbrn2
from pcb2lburn.importers import import_file

TOL = 0.001


def test_move_5mm_roundtrip(square_svg, template):
    doc = import_file(square_svg)
    before = computed_bbox_of_lbrn2(export_text(doc, template))

    doc.shapes[0].translate(5.0, 0.0)
    after = computed_bbox_of_lbrn2(export_text(doc, template))

    assert abs((after.min_x - before.min_x) - 5.0) <= TOL
    assert abs((after.max_x - before.max_x) - 5.0) <= TOL
    assert abs(after.min_y - before.min_y) <= TOL
    assert abs(after.width - before.width) <= TOL


def test_transform_inverse_restores(square_svg, template):
    """The undo path (inverse affine) restores coordinates exactly."""
    doc = import_file(square_svg)
    before = doc.bbox()
    s = doc.shapes[0]
    s.transform(Affine.rotate_deg(90, 5, 5))
    s.transform(Affine.rotate_deg(-90, 5, 5))
    after = doc.bbox()
    assert abs(before.min_x - after.min_x) <= 1e-9
    assert abs(before.max_y - after.max_y) <= 1e-9
