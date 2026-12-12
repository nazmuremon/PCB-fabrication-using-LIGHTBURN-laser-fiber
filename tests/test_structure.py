"""Structure: root attributes and element ordering match the reference,
XML is well-formed, and every shape's CutIndex exists in CutSettings."""
import xml.etree.ElementTree as ET

from conftest import REFERENCE_LBRN2, export_text

from pcb2lburn.core.geometry import Document, EllipseShape, PathShape


def _element_order(root):
    """Collapse runs: [Thumbnail, VariableText, UIPrefs, CutSetting, Shape, Notes]."""
    order = []
    for el in root:
        if not order or order[-1] != el.tag:
            order.append(el.tag)
    return order


def _make_doc(template):
    doc = Document()
    doc.shapes.append(EllipseShape(5, 5, 2, 2, cut_index=template.indices()[0]))
    doc.shapes.append(PathShape.from_points(
        [(0, 0), (20, 0), (20, 12)], False, cut_index=template.indices()[1]))
    return doc


def test_root_attributes_match_reference(template):
    generated = ET.fromstring(export_text(_make_doc(template), template))
    reference = ET.parse(REFERENCE_LBRN2).getroot()
    assert generated.tag == reference.tag == "LightBurnProject"
    assert dict(generated.attrib) == dict(reference.attrib)


def test_element_ordering_matches_reference(template):
    generated = ET.fromstring(export_text(_make_doc(template), template))
    reference = ET.parse(REFERENCE_LBRN2).getroot()
    assert _element_order(generated) == _element_order(reference)


def test_wellformed_and_cutindex_valid(template):
    text = export_text(_make_doc(template), template)
    root = ET.fromstring(text)  # raises if not well-formed
    valid = set(template.indices())
    shapes = root.findall("Shape")
    assert shapes, "export contains no shapes"
    for shape in shapes:
        assert int(shape.get("CutIndex")) in valid
        assert shape.find("XForm") is not None


def test_path_encoding_conventions(template):
    doc = Document()
    doc.shapes.append(PathShape.from_points(
        [(0, 0), (10, 0), (10, 10), (0, 10)], True, cut_index=4))
    text = export_text(doc, template)
    root = ET.fromstring(text)
    path = root.findall("Shape")[0]
    vl = path.find("VertList").text
    pl = path.find("PrimList").text
    assert vl.count("V") == 4
    assert "c0x1c1x1" in vl  # line-vertex sentinel, as in the reference
    assert pl == "LineClosed"
