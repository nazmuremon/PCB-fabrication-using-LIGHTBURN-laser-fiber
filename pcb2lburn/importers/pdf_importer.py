"""Vector PDF importer via PyMuPDF.

PDF user space is points (1 pt = 25.4/72 mm). PyMuPDF reports drawings in a
top-left-origin space, so y is flipped against the page height — the same
page-anchored mapping used for SVG. Only page 1 is imported (PCB exports are
single-page); extra pages produce a warning.
"""
from __future__ import annotations

import os

from ..core.geometry import Document, PathShape, SubPath, Vertex
from ..core.units import MM_PER_PT
from .base import ImporterError, ImportOptions, ROLE_UNKNOWN


def import_pdf(path: str, options: ImportOptions, progress=None) -> Document:
    try:
        import pymupdf
    except ImportError:  # pragma: no cover
        try:
            import fitz as pymupdf  # older installs expose only 'fitz'
        except ImportError as exc:
            raise ImporterError(
                "PDF support requires the 'PyMuPDF' package (pip install pymupdf)."
            ) from exc

    try:
        pdf = pymupdf.open(path)
    except Exception as exc:
        raise ImporterError(f"Cannot open PDF: {exc}") from exc
    if pdf.page_count == 0:
        raise ImporterError("The PDF contains no pages.")

    doc = Document()
    doc.source_path = path
    if pdf.page_count > 1:
        doc.warnings.append(
            f"PDF has {pdf.page_count} pages; only page 1 was imported.")

    page = pdf[0]
    h_pt = page.rect.height
    ci = options.cut_index_for(ROLE_UNKNOWN)

    def mm(p):  # fitz.Point -> mm, y-up
        return (p.x * MM_PER_PT, (h_pt - p.y) * MM_PER_PT)

    drawings = page.get_drawings()
    if not drawings:
        raise ImporterError(
            "No vector graphics found in the PDF (is it a scanned/raster PDF? "
            "Import it as an image instead).")

    for di, drawing in enumerate(drawings):
        subpaths = []
        cur = None
        last = None
        for item in drawing["items"]:
            op = item[0]
            if op == "l":
                p1, p2 = mm(item[1]), mm(item[2])
                if cur is None or last != p1:
                    cur = SubPath([Vertex(p1)], False)
                    subpaths.append(cur)
                cur.vertices.append(Vertex(p2))
                last = p2
            elif op == "c":
                p1, c1, c2, p2 = (mm(item[1]), mm(item[2]), mm(item[3]), mm(item[4]))
                if cur is None or last != p1:
                    cur = SubPath([Vertex(p1)], False)
                    subpaths.append(cur)
                cur.vertices[-1].c_out = c1
                cur.vertices.append(Vertex(p2, c_in=c2))
                last = p2
            elif op == "re":
                r = item[1]
                pts = [mm(pymupdf.Point(r.x0, r.y0)), mm(pymupdf.Point(r.x1, r.y0)),
                       mm(pymupdf.Point(r.x1, r.y1)), mm(pymupdf.Point(r.x0, r.y1))]
                subpaths.append(SubPath([Vertex(p) for p in pts], True))
                cur, last = None, None
            elif op == "qu":
                q = item[1]
                pts = [mm(q.ul), mm(q.ur), mm(q.lr), mm(q.ll)]
                subpaths.append(SubPath([Vertex(p) for p in pts], True))
                cur, last = None, None
        # close subpaths whose ends coincide, that the drawing marks closed,
        # or that carry a fill (PDF paints fills as if closed — and LightBurn
        # drops open shapes on fill-mode layers)
        is_filled = drawing.get("fill") is not None
        for sp in subpaths:
            if sp.closed or len(sp.vertices) < 3:
                continue
            f, l = sp.vertices[0], sp.vertices[-1]
            if (abs(f.pt[0] - l.pt[0]) < 1e-9 and abs(f.pt[1] - l.pt[1]) < 1e-9):
                f.c_in = l.c_in
                sp.vertices.pop()
                sp.closed = True
            elif drawing.get("closePath") or is_filled:
                sp.closed = True
        subpaths = [sp for sp in subpaths if len(sp.vertices) >= 2]
        if not subpaths:
            continue
        shape = PathShape(subpaths, cut_index=ci, role=ROLE_UNKNOWN,
                          source_layer="PDF page 1")
        shape.filled = is_filled
        w = drawing.get("width")
        shape.stroke_width_mm = (w or 0.0) * MM_PER_PT
        doc.shapes.append(shape)
        if progress and di % 50 == 0:
            progress(int(100 * di / len(drawings)))

    pdf.close()
    if not doc.shapes:
        raise ImporterError("No usable vector geometry found in the PDF.")
    if progress:
        progress(100)
    return doc
