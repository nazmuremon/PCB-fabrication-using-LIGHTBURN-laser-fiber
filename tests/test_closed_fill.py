"""LightBurn removes open shapes on fill-mode (Scan/Offset) layers.
Every Path shape the app writes to such a layer must be fully closed, and
the reference workflow layers must all be populated (outline also on 29)."""
import re
import xml.etree.ElementTree as ET

from conftest import REFERENCE_DESIGN, export_text

from pcb2lburn.core.geometry import PathShape, SubPath, Vertex, Document
from pcb2lburn.importers import import_file

_PRIM_RE = re.compile(r"([LB])(\d+) (\d+)")


def _prims_all_closed(prim_text: str) -> bool:
    """True if every connected chain in the PrimList is a cycle."""
    if prim_text == "LineClosed":
        return True
    outdeg, indeg, verts = {}, {}, set()
    for _k, i, j in _PRIM_RE.findall(prim_text):
        i, j = int(i), int(j)
        outdeg[i] = outdeg.get(i, 0) + 1
        indeg[j] = indeg.get(j, 0) + 1
        verts.update((i, j))
    return all(outdeg.get(v, 0) == 1 and indeg.get(v, 0) == 1 for v in verts)


def _fill_indices(template):
    return {cs.index for cs in template.cut_settings
            if cs.type in ("Scan", "Offset", "Image")}


def test_reference_design_fill_layers_all_closed(template):
    doc = import_file(REFERENCE_DESIGN)
    text = export_text(doc, template)
    root = ET.fromstring(text)
    fill = _fill_indices(template)
    checked = 0
    for shape in root.findall("Shape"):
        if int(shape.get("CutIndex")) not in fill:
            continue
        if shape.get("Type") != "Path":
            continue  # Ellipse/Rect are inherently closed
        pl = shape.find("PrimList")
        assert pl is not None and pl.text, "fill-layer Path without PrimList"
        assert _prims_all_closed(pl.text), (
            f"open shape on fill layer {shape.get('CutIndex')}: {pl.text[:80]}")
        checked += 1
    assert checked > 30  # pads/holes paths + the etch region, none dropped


def test_trace_strokes_become_outlines(template):
    """Stroked trace/pad geometry becomes closed; dots become circles."""
    doc = import_file(REFERENCE_DESIGN)
    from pcb2lburn.core.geometry import EllipseShape
    traces = [s for s in doc.shapes if s.role == "trace" and isinstance(s, PathShape)]
    assert traces
    for t in traces:
        assert all(sp.closed for sp in t.subpaths), "trace not closed"
    # EasyEDA round pad dots (Ø 6.2992 units × 0.254 = Ø 1.6 mm) -> circles
    dot_pads = [s for s in doc.shapes if s.role == "pad"
                and isinstance(s, EllipseShape)
                and abs(s.rx - 0.8) < 1e-3]
    assert len(dot_pads) >= 15


def test_copper_layer_is_inverted(template):
    """The copper layer must hold ONE etch-region shape: a board-sized
    boundary with the traces/pads as interior holes (reference polarity) —
    NOT direct trace fills."""
    doc = import_file(REFERENCE_DESIGN)
    traces = [s for s in doc.shapes if s.cut_index == 9]
    assert len(traces) == 1, f"expected 1 etch shape on layer 9, got {len(traces)}"
    etch = traces[0]
    assert isinstance(etch, PathShape)
    assert all(sp.closed for sp in etch.subpaths)
    assert len(etch.subpaths) > 100  # boundary + many copper islands
    # etch region spans the whole board (same bbox as the outline)
    outline = next(s for s in doc.shapes if s.role == "outline")
    ebb, obb = etch.bbox(), outline.bbox()
    for a, b in ((ebb.min_x, obb.min_x), (ebb.min_y, obb.min_y),
                 (ebb.max_x, obb.max_x), (ebb.max_y, obb.max_y)):
        assert abs(a - b) < 1e-4
    # raw parsed geometry preserved for the input preview
    assert doc.preview_shapes and len(doc.preview_shapes) > 400


def test_outline_duplicated_to_outline_check(template):
    doc = import_file(REFERENCE_DESIGN)
    text = export_text(doc, template)
    root = ET.fromstring(text)
    used = {int(s.get("CutIndex")) for s in root.findall("Shape")}
    assert used == {2, 4, 6, 9, 17, 27, 29}, f"layers used: {sorted(used)}"
    on_17 = [s for s in root.findall("Shape") if s.get("CutIndex") == "17"]
    on_29 = [s for s in root.findall("Shape") if s.get("CutIndex") == "29"]
    assert len(on_17) == len(on_29) == 1
    # identical geometry on both layers, like the reference
    assert on_17.pop().find("VertList").text == on_29.pop().find("VertList").text


def test_writer_autocloses_leftover_open_fill_shapes(template):
    """Safety net: an open path forced onto a Scan layer is closed on write."""
    doc = Document()
    p = PathShape([SubPath([Vertex((0, 0)), Vertex((10, 0)), Vertex((10, 10))],
                           closed=False)], cut_index=9)
    doc.shapes.append(p)
    text = export_text(doc, template)
    root = ET.fromstring(text)
    pl = root.findall("Shape")[0].find("PrimList").text
    assert _prims_all_closed(pl)
    assert not p.subpaths[0].closed  # document itself is not mutated
