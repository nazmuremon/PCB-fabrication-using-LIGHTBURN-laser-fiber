"""LightBurn .lbrn2 writer.

Reproduces the reference file's structure exactly:

  <?xml version="1.0" encoding="UTF-8"?>
  <LightBurnProject ...root attrs from reference...>
      <Thumbnail Source="..."/>
      <VariableText>...</VariableText>          (verbatim from reference)
      <UIPrefs>...</UIPrefs>                    (verbatim from reference)
      <CutSetting type="...">...</CutSetting>   (all blocks, verbatim, reference order)
      <Shape .../>                              (document geometry, mm, y-up)
      <Notes .../>
  </LightBurnProject>

Path encoding follows the reference conventions:
  VertList: "V{x} {y}" + control tokens; bare "c0x1"/"c1x1" = no control on that side.
  PrimList: "LineClosed" shorthand for all-line closed loops, otherwise explicit
  "L{i} {j}" / "B{i} {j}" prims (B uses vertex i's c0 and vertex j's c1).
"""
from __future__ import annotations

import base64
import xml.etree.ElementTree as ET
from typing import List, Optional
from xml.sax.saxutils import quoteattr

from .geometry import BBox, Document, EllipseShape, PathShape, RectShape, Shape
from .template import ReferenceTemplate

BBOX_TOLERANCE_MM = 0.001

# 1x1 transparent PNG used when the caller supplies no rendered thumbnail,
# so file structure (element order) always matches the reference.
_PLACEHOLDER_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGBgAAAABQAB"
    "pfZFQAAAAABJRU5ErkJggg=="
)


class ExportError(Exception):
    pass


def fmt(v: float) -> str:
    """Format a number the way LightBurn does: plain decimal, no trailing zeros."""
    if v == int(v) and abs(v) < 1e15:
        return str(int(v))
    s = f"{v:.7f}".rstrip("0").rstrip(".")
    return s if s not in ("-0", "") else "0"


def _vertlist(path: PathShape) -> str:
    parts: List[str] = []
    for sp in path.subpaths:
        for v in sp.vertices:
            parts.append(f"V{fmt(v.pt[0])} {fmt(v.pt[1])}")
            if v.c_out is not None:
                parts.append(f"c0x{fmt(v.c_out[0])}c0y{fmt(v.c_out[1])}")
            else:
                parts.append("c0x1")
            if v.c_in is not None:
                parts.append(f"c1x{fmt(v.c_in[0])}c1y{fmt(v.c_in[1])}")
            else:
                parts.append("c1x1")
    return "".join(parts)


def _primlist(path: PathShape) -> str:
    # Shorthand used by LightBurn for a single all-line closed loop.
    if len(path.subpaths) == 1:
        sp = path.subpaths[0]
        if sp.closed and len(sp.vertices) >= 3 and all(
                v.c_out is None and v.c_in is None for v in sp.vertices):
            return "LineClosed"
    parts: List[str] = []
    base = 0
    for sp in path.subpaths:
        n = len(sp.vertices)
        if n < 2:
            base += n
            continue
        seg_count = n if sp.closed else n - 1
        for i in range(seg_count):
            a, b = i, (i + 1) % n
            va, vb = sp.vertices[a], sp.vertices[b]
            kind = "B" if (va.c_out is not None or vb.c_in is not None) else "L"
            parts.append(f"{kind}{base + a} {base + b}")
        base += n
    return "".join(parts)


def _shape_xml(shape: Shape, out: List[str], ids: List[int]) -> None:
    ci = shape.cut_index
    if isinstance(shape, PathShape):
        if not any(len(sp.vertices) >= 2 for sp in shape.subpaths):
            return
        vert_id, prim_id = ids[0], ids[0] + 1
        ids[0] += 2
        out.append(f'    <Shape Type="Path" CutIndex="{ci}" '
                   f'VertID="{vert_id}" PrimID="{prim_id}">')
        out.append("        <XForm>1 0 0 1 0 0</XForm>")
        out.append(f"        <VertList>{_vertlist(shape)}</VertList>")
        out.append(f"        <PrimList>{_primlist(shape)}</PrimList>")
        out.append("    </Shape>")
    elif isinstance(shape, EllipseShape):
        import math
        rad = math.radians(shape.rotation)
        cos, sin = math.cos(rad), math.sin(rad)
        xform = f"{fmt(cos)} {fmt(sin)} {fmt(-sin)} {fmt(cos)} {fmt(shape.cx)} {fmt(shape.cy)}"
        out.append(f'    <Shape Type="Ellipse" CutIndex="{ci}" '
                   f'Rx="{fmt(shape.rx)}" Ry="{fmt(shape.ry)}">')
        out.append(f"        <XForm>{xform}</XForm>")
        out.append("    </Shape>")
    elif isinstance(shape, RectShape):
        import math
        rad = math.radians(shape.rotation)
        cos, sin = math.cos(rad), math.sin(rad)
        xform = f"{fmt(cos)} {fmt(sin)} {fmt(-sin)} {fmt(cos)} {fmt(shape.cx)} {fmt(shape.cy)}"
        out.append(f'    <Shape Type="Rect" CutIndex="{ci}" '
                   f'W="{fmt(shape.w)}" H="{fmt(shape.h)}" Cr="{fmt(shape.corner_radius)}">')
        out.append(f"        <XForm>{xform}</XForm>")
        out.append("    </Shape>")
    else:  # pragma: no cover - future shape types
        raise ExportError(f"Unsupported shape type: {type(shape).__name__}")


def _autoclose_for_fill(doc: Document, template: ReferenceTemplate,
                        stats: Optional[dict]) -> List[Shape]:
    """LightBurn removes OPEN shapes on fill-mode (Scan/Offset/Image) layers.

    Importers already produce closed geometry for those layers; this is the
    final guarantee: any path still open on a fill layer is serialized with
    its subpaths closed (a closing segment between existing endpoints — never
    changes the bounding box). Returns serialization clones; the document is
    not mutated.
    """
    fill_indices = {cs.index for cs in template.cut_settings
                    if cs.type in ("Scan", "Offset", "Image")}
    out: List[Shape] = []
    closed_count = 0
    for s in doc.shapes:
        if (isinstance(s, PathShape) and s.cut_index in fill_indices
                and any(not sp.closed and len(sp.vertices) >= 2
                        for sp in s.subpaths)):
            c = s.clone()
            c.id = s.id
            for sp in c.subpaths:
                if not sp.closed and len(sp.vertices) >= 2:
                    sp.closed = True
            closed_count += 1
            out.append(c)
        else:
            out.append(s)
    if stats is not None:
        stats["autoclosed"] = closed_count
    return out


def build_lbrn2(doc: Document, template: ReferenceTemplate,
                thumbnail_png: Optional[bytes] = None,
                stats: Optional[dict] = None) -> str:
    """Serialize the document to .lbrn2 text using the reference template."""
    indices = set(template.indices())
    for s in doc.shapes:
        if s.cut_index not in indices:
            raise ExportError(
                f"Shape {s.id} is assigned to CutIndex {s.cut_index}, which does not "
                f"exist in the reference CutSettings {sorted(indices)}")
    shapes = _autoclose_for_fill(doc, template, stats)

    out: List[str] = ['<?xml version="1.0" encoding="UTF-8"?>']
    attrs = " ".join(f"{k}={quoteattr(v)}" for k, v in template.root_attrs)
    out.append(f"<LightBurnProject {attrs}>")

    png = thumbnail_png if thumbnail_png else _PLACEHOLDER_PNG
    out.append(f'    <Thumbnail Source="{base64.b64encode(png).decode("ascii")}"/>')

    out.append("    <VariableText>")
    for tag, val in template.variable_text:
        out.append(f'        <{tag} Value={quoteattr(val)}/>')
    out.append("    </VariableText>")

    out.append("    <UIPrefs>")
    for tag, val in template.ui_prefs:
        out.append(f'        <{tag} Value={quoteattr(val)}/>')
    out.append("    </UIPrefs>")

    for cs in template.cut_settings:
        out.append(f'    <CutSetting type={quoteattr(cs.type)}>')
        for tag, val in cs.children:
            out.append(f'        <{tag} Value={quoteattr(val)}/>')
        out.append("    </CutSetting>")

    ids = [100]
    for shape in shapes:
        _shape_xml(shape, out, ids)

    notes = " ".join(f"{k}={quoteattr(v)}" for k, v in
                     (template.notes_attrs or [("ShowOnLoad", "0"), ("Notes", "")]))
    out.append(f"    <Notes {notes}/>")
    out.append("</LightBurnProject>")
    out.append("")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Independent read-back verification (dimension guarantee)
# ---------------------------------------------------------------------------
def _parse_vertlist(text: str):
    """Parse a VertList string back into [(pt, c_out, c_in)] — for verification."""
    verts = []
    i, n = 0, len(text)

    def read_num(j):
        k = j
        while k < n and (text[k] in "+-.eE0123456789"):
            k += 1
        return float(text[j:k]), k

    while i < n:
        if text[i] == "V":
            x, i = read_num(i + 1)
            while i < n and text[i] == " ":
                i += 1
            y, i = read_num(i)
            c0 = c1 = None
            while i < n and text[i] == "c":
                tag = text[i:i + 3]  # c0x / c0y / c1x / c1y
                val, i2 = read_num(i + 3)
                # sentinel: cNx with value then immediately another token letter
                # real control: cNx{X}cNy{Y}
                if tag == "c0x":
                    if text[i2:i2 + 3] == "c0y":
                        y2, i3 = read_num(i2 + 3)
                        c0 = (val, y2)
                        i = i3
                    else:
                        i = i2  # sentinel c0x1
                elif tag == "c1x":
                    if text[i2:i2 + 3] == "c1y":
                        y2, i3 = read_num(i2 + 3)
                        c1 = (val, y2)
                        i = i3
                    else:
                        i = i2  # sentinel c1x1
                else:  # pragma: no cover - malformed
                    i = i2
            verts.append(((x, y), c0, c1))
        else:  # pragma: no cover - malformed
            i += 1
    return verts


def _apply_xform(xf: str, x: float, y: float):
    a, b, c, d, e, f = (float(t) for t in xf.split())
    return a * x + c * y + e, b * x + d * y + f


def computed_bbox_of_lbrn2(text: str) -> BBox:
    """Compute the exact geometry bounding box of an .lbrn2 document string."""
    from .geometry import PathShape, SubPath, Vertex

    root = ET.fromstring(text)
    bb = BBox()
    for shape in root.iter("Shape"):
        stype = shape.get("Type")
        xf_el = shape.find("XForm")
        xf = xf_el.text.strip() if xf_el is not None and xf_el.text else "1 0 0 1 0 0"
        if stype == "Path":
            vl = shape.find("VertList")
            if vl is None or not vl.text:
                continue
            verts = _parse_vertlist(vl.text)
            pl = shape.find("PrimList")
            prim_text = pl.text.strip() if pl is not None and pl.text else "LineClosed"
            # Build a PathShape to reuse the exact bezier bbox math.
            vv = []
            for pt, c0, c1 in verts:
                p = _apply_xform(xf, *pt)
                co = _apply_xform(xf, *c0) if c0 else None
                ci = _apply_xform(xf, *c1) if c1 else None
                vv.append(Vertex(p, co, ci))
            if prim_text == "LineClosed":
                ps = PathShape([SubPath(vv, True)])
            else:
                # Explicit prims may skip controls; bbox from prims:
                ps = PathShape([])
                import re
                bbp = BBox()
                for kind, i, j in re.findall(r"([LB])(\d+) (\d+)", prim_text):
                    i, j = int(i), int(j)
                    seg = PathShape([SubPath([
                        Vertex(vv[i].pt, vv[i].c_out if kind == "B" else None, None),
                        Vertex(vv[j].pt, None, vv[j].c_in if kind == "B" else None),
                    ], False)])
                    bbp.add_bbox(seg.bbox())
                bb.add_bbox(bbp)
                continue
            bb.add_bbox(ps.bbox())
        elif stype == "Ellipse":
            rx, ry = float(shape.get("Rx", "0")), float(shape.get("Ry", "0"))
            a, b, c, d, e, f = (float(t) for t in xf.split())
            import math
            ex = math.sqrt((a * rx) ** 2 + (c * ry) ** 2)
            ey = math.sqrt((b * rx) ** 2 + (d * ry) ** 2)
            bb.add(e - ex, f - ey)
            bb.add(e + ex, f + ey)
        elif stype == "Rect":
            w, h = float(shape.get("W", "0")), float(shape.get("H", "0"))
            for sx, sy in ((-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5)):
                bb.add(*_apply_xform(xf, sx * w, sy * h))
        elif stype == "Group":  # pragma: no cover - we never write groups
            pass
    return bb


def verify_export(doc: Document, lbrn2_text: str,
                  tolerance: float = BBOX_TOLERANCE_MM) -> tuple:
    """Compare the document bbox against the written file's bbox.

    Returns (ok, doc_bbox, file_bbox, message).
    """
    doc_bb = doc.bbox()
    file_bb = computed_bbox_of_lbrn2(lbrn2_text)
    if not doc_bb.valid() and not file_bb.valid():
        return True, doc_bb, file_bb, "Document is empty."
    deltas = [abs(doc_bb.min_x - file_bb.min_x), abs(doc_bb.min_y - file_bb.min_y),
              abs(doc_bb.max_x - file_bb.max_x), abs(doc_bb.max_y - file_bb.max_y)]
    worst = max(deltas)
    ok = worst <= tolerance
    msg = (f"Scene bounds {doc_bb.width:.3f} × {doc_bb.height:.3f} mm; "
           f"file bounds {file_bb.width:.3f} × {file_bb.height:.3f} mm; "
           f"worst deviation {worst:.6f} mm (tolerance {tolerance} mm).")
    return ok, doc_bb, file_bb, msg


def export_lbrn2(doc: Document, template: ReferenceTemplate, path: str,
                 thumbnail_png: Optional[bytes] = None,
                 tolerance: float = BBOX_TOLERANCE_MM) -> str:
    """Serialize, verify to tolerance, then write. Raises ExportError on mismatch."""
    stats: dict = {}
    text = build_lbrn2(doc, template, thumbnail_png, stats)
    ok, _doc_bb, _file_bb, msg = verify_export(doc, text, tolerance)
    if not ok:
        raise ExportError(f"Dimension verification failed — export blocked. {msg}")
    if stats.get("autoclosed"):
        msg += (f" {stats['autoclosed']} open shape(s) on fill layers were "
                f"auto-closed so LightBurn accepts them.")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    return msg
