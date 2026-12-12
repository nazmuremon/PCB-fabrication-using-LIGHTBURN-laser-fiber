"""Command-line conversion (no GUI window).

    python -m pcb2lburn convert board.kicad_pcb -o board.lbrn2
    python -m pcb2lburn convert gerbers/ -o board.lbrn2
    python -m pcb2lburn convert fab.zip -o board.lbrn2 --double-sided
    python -m pcb2lburn convert a-F_Cu.gbr a-B_Cu.gbr a-Edge_Cuts.gbr a.drl -o a.lbrn2

Several input files are treated as one Gerber/drill set. Exit code 0 on
success, 1 on an import/export error.
"""
from __future__ import annotations

import argparse
import os
import sys
from collections import Counter


def _layer_names(template) -> dict:
    return {cs.index: cs.name for cs in template.cut_settings}


def convert(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="pcb2lburn convert",
        description="Convert a PCB design to a LightBurn .lbrn2 file.")
    ap.add_argument("inputs", nargs="+",
                    help="KiCad .kicad_pcb, Gerber folder/.zip, Gerber+drill files, "
                         "SVG, DXF, PDF or image")
    ap.add_argument("-o", "--output", help="output .lbrn2 (default: next to the input)")
    ap.add_argument("--double-sided", action="store_true",
                    help="write <name>_bottom.lbrn2 and <name>_top.lbrn2 for boards "
                         "with copper on both sides")
    ap.add_argument("--no-kicad-cli", action="store_true",
                    help="read .kicad_pcb natively even if kicad-cli is installed")
    ap.add_argument("-q", "--quiet", action="store_true", help="only print errors")
    args = ap.parse_args(argv)

    # Qt geometry helpers need an application object, but no display.
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])  # noqa: F841

    from .core.lbrn2_writer import ExportError, export_lbrn2
    from .core.template import load_default_template
    from .importers import import_file
    from .importers.base import ImporterError, ImportOptions

    source = args.inputs[0] if len(args.inputs) == 1 else list(args.inputs)
    template = load_default_template()
    options = ImportOptions(fill_cut_indices=frozenset(
        cs.index for cs in template.cut_settings
        if cs.type in ("Scan", "Offset", "Image")))
    try:
        if args.no_kicad_cli and isinstance(source, str) and source.lower().endswith(".kicad_pcb"):
            from .importers.kicad_importer import import_kicad_pcb
            doc = import_kicad_pcb(source, options, use_cli=False)
        else:
            doc = import_file(source, options)
    except ImporterError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    first = args.inputs[0].rstrip("\\/")
    out = args.output or (os.path.splitext(first)[0] + ".lbrn2")
    if not out.lower().endswith(".lbrn2"):
        out += ".lbrn2"

    if not args.quiet:
        names = _layer_names(template)
        bb = doc.bbox()
        print(f"Imported {len(doc.shapes)} shapes — design {bb.width:.3f} x "
              f"{bb.height:.3f} mm")
        for ci, n in sorted(Counter(s.cut_index for s in doc.shapes).items()):
            print(f"  layer {ci:>2} {names.get(ci, '?'):<24} {n:>5} shape(s)")
        for w in doc.warnings:
            print(f"  note: {w}")

    try:
        if args.double_sided and doc.top_shapes:
            from .core.doubleside import build_top_document
            base = os.path.splitext(out)[0]
            msg_b = export_lbrn2(doc, template, base + "_bottom.lbrn2")
            msg_t = export_lbrn2(build_top_document(doc), template, base + "_top.lbrn2")
            if not args.quiet:
                print(f"Wrote {base}_bottom.lbrn2 ({msg_b})")
                print(f"Wrote {base}_top.lbrn2 ({msg_t})")
        else:
            if args.double_sided and not args.quiet:
                print("  note: no top-side copper — wrote a single file.")
            msg = export_lbrn2(doc, template, out)
            if not args.quiet:
                print(f"Wrote {out} ({msg})")
    except ExportError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "convert":
        return convert(argv[1:])
    from .app import main as gui_main
    return gui_main()
