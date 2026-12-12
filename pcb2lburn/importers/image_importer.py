"""Bitmap importer (PNG/BMP/JPG) — vector trace via potrace.

The reference .lbrn2 contains no Image-mode CutSetting, so embedding bitmaps
as LightBurn Image shapes is not available in this workflow (per spec, that
option only applies when the reference has an Image layer); bitmaps are always
vector-traced. The import dialog exposes threshold, invert and DPI.

Scale: pixels -> mm strictly via DPI. DPI priority: user override, then file
metadata; without either, 96 dpi is used and a warning is recorded so the
user can verify dimensions.
"""
from __future__ import annotations

import os

from ..core.geometry import Document, PathShape, SubPath, Vertex
from ..core.units import MM_PER_INCH
from .base import ImporterError, ImportOptions, ROLE_UNKNOWN


def import_image(path: str, options: ImportOptions, progress=None) -> Document:
    try:
        from PIL import Image
    except ImportError as exc:  # pragma: no cover
        raise ImporterError(
            "Bitmap support requires the 'Pillow' package (pip install pillow).") from exc
    try:
        import potrace
    except ImportError as exc:  # pragma: no cover
        raise ImporterError(
            "Bitmap tracing requires the 'potracer' package (pip install potracer).") from exc
    import numpy as np

    try:
        img = Image.open(path)
        img.load()
    except Exception as exc:
        raise ImporterError(f"Cannot open image: {exc}") from exc

    doc = Document()
    doc.source_path = path

    dpi = float(options.image_dpi or 0)
    if dpi <= 0:
        meta = img.info.get("dpi")
        if meta and float(meta[0]) > 0:
            dpi = float(meta[0])
        else:
            dpi = 96.0
            doc.warnings.append(
                "Image has no DPI metadata — 96 dpi assumed. Set the DPI in the "
                "import dialog to get exact physical dimensions.")
    mm_per_px = MM_PER_INCH / dpi
    height_px = img.height

    if progress:
        progress(10)
    gray = np.asarray(img.convert("L"), dtype=np.uint8)
    dark = gray < int(options.trace_threshold)
    if options.trace_invert:
        dark = ~dark
    if not dark.any():
        raise ImporterError(
            "Tracing produced nothing: no pixels below the threshold "
            f"({options.trace_threshold}). Adjust threshold/invert in the dialog.")

    if progress:
        progress(30)
    # potracer's Bitmap treats nonzero as background — pass the inverse so the
    # dark pixels are what gets traced (verified against potracer 0.0.4).
    bmp = potrace.Bitmap(~dark)
    try:
        trace = bmp.trace()
    except Exception as exc:  # pragma: no cover
        raise ImporterError(f"potrace tracing failed: {exc}") from exc
    if progress:
        progress(80)

    ci = options.cut_index_for(ROLE_UNKNOWN)
    layer = f"Traced bitmap ({dpi:g} dpi)"

    def mm(pt):  # potrace pixel coords (y-down) -> mm (y-up)
        x, y = (pt.x, pt.y) if hasattr(pt, "x") else (pt[0], pt[1])
        return (x * mm_per_px, (height_px - y) * mm_per_px)

    subpaths = []
    for curve in trace:
        verts = [Vertex(mm(curve.start_point))]
        for seg in curve:
            if seg.is_corner:
                verts.append(Vertex(mm(seg.c)))
                verts.append(Vertex(mm(seg.end_point)))
            else:
                verts[-1].c_out = mm(seg.c1)
                verts.append(Vertex(mm(seg.end_point), c_in=mm(seg.c2)))
        # potrace curves are closed loops; drop duplicated end vertex if any
        if len(verts) > 2:
            f, l = verts[0], verts[-1]
            if abs(f.pt[0] - l.pt[0]) < 1e-9 and abs(f.pt[1] - l.pt[1]) < 1e-9:
                f.c_in = l.c_in
                verts.pop()
        subpaths.append(SubPath(verts, True))

    if not subpaths:
        raise ImporterError("Tracing produced no outlines.")
    shape = PathShape(subpaths, cut_index=ci, role=ROLE_UNKNOWN, source_layer=layer)
    shape.filled = True
    doc.shapes.append(shape)
    if progress:
        progress(100)
    return doc
