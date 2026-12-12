"""Format auto-detection and import dispatch.

`import_file` accepts:
* a single file — SVG, DXF, PDF, bitmap, KiCad .kicad_pcb, one Gerber
  layer or one Excellon drill file, a .zip of Gerber/drill files;
* a folder — scanned for a Gerber/drill set (any EDA tool);
* a list of files — treated as one Gerber/drill set (multi-select).
"""
from __future__ import annotations

import os
import zipfile
from typing import Sequence, Union

from .base import ImporterError, ImportOptions
from ..core.geometry import Document

_IMAGE_EXT = {".png", ".bmp", ".jpg", ".jpeg"}

FORMAT_LABELS = {
    "svg": "SVG", "dxf": "DXF", "pdf": "PDF", "image": "bitmap image",
    "kicad": "KiCad board", "gerber": "Gerber layer", "excellon": "Excellon drill",
    "gerber_set": "Gerber/drill set",
}

Source = Union[str, Sequence[str]]


def detect_format(path: Source) -> str:
    """Return one of: svg, dxf, pdf, image, kicad, gerber, excellon,
    gerber_set."""
    from . import layer_detect as ld

    if isinstance(path, (list, tuple)):
        if len(path) == 1:
            return detect_format(path[0])
        return "gerber_set"
    if os.path.isdir(path):
        return "gerber_set"
    ext = os.path.splitext(path)[1].lower()
    if ext == ".svg":
        return "svg"
    if ext == ".dxf":
        return "dxf"
    if ext == ".pdf":
        return "pdf"
    if ext in _IMAGE_EXT:
        return "image"
    if ext == ".kicad_pcb":
        return "kicad"
    if ext == ".zip":
        if not zipfile.is_zipfile(path):
            raise ImporterError(f"Not a valid zip archive: {os.path.basename(path)}")
        return "gerber_set"
    if ext in (".pcbdoc", ".brd", ".pcb", ".dip", ".epro", ".fbrd", ".pdsprj", ".lpp"):
        raise ImporterError(
            f"'{ext}' is a native EDA project file, which only its own program can "
            "read. Export Gerber + drill files from it (every PCB tool can) and "
            "open the folder or .zip here. KiCad .kicad_pcb boards open directly.")
    head = ld._read_head(path) if os.path.isfile(path) else ""
    if not head and not os.path.isfile(path):
        raise ImporterError(f"File not found: {path}")
    if ld.looks_like_excellon(head):
        return "excellon"
    if ld.looks_like_gerber(head):
        return "gerber"
    raise ImporterError(
        f"Unsupported file type: '{ext or os.path.basename(path)}'. Supported: KiCad "
        ".kicad_pcb, Gerber + Excellon from any EDA tool (files, folder or .zip), "
        "SVG, DXF, vector PDF, PNG/BMP/JPG.")


def import_file(path: Source, options: ImportOptions | None = None,
                progress=None) -> Document:
    """Import any supported input into the internal geometry model (mm)."""
    options = options or ImportOptions()
    fmt = detect_format(path)
    if isinstance(path, (list, tuple)) and len(path) == 1:
        path = path[0]
    if fmt == "svg":
        from .svg_importer import import_svg
        return import_svg(path, options, progress)
    if fmt == "gerber_set":
        from .gerber_set import import_gerber_set
        return import_gerber_set(path, options, progress)
    if fmt in ("gerber", "excellon"):
        from .gerber_set import import_single_gerber
        return import_single_gerber(path, options, progress)
    if fmt == "kicad":
        from .kicad_importer import import_kicad_pcb
        return import_kicad_pcb(path, options, progress)
    if fmt == "dxf":
        from .dxf_importer import import_dxf
        return import_dxf(path, options, progress)
    if fmt == "pdf":
        from .pdf_importer import import_pdf
        return import_pdf(path, options, progress)
    if fmt == "image":
        from .image_importer import import_image
        return import_image(path, options, progress)
    raise ImporterError(f"No importer for format '{fmt}'")  # pragma: no cover
