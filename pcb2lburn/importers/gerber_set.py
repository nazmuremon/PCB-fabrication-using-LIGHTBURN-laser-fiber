"""Gerber / Excellon importer — single layers and complete fabrication sets.

Works with the fabrication output of every mainstream EDA tool (KiCad,
Altium Designer, Eagle / Fusion 360, EasyEDA Std & Pro, DipTrace, Proteus,
OrCAD / Allegro, PADS, CircuitMaker, LibrePCB, Horizon EDA, gEDA/pcb-rnd,
Fritzing, ...): RS-274X Gerber + Excellon drill is the one format they all
write. A set can be given as a folder, a .zip archive or a list of files;
layers are identified by `layer_detect`.

Geometry is converted natively from gerbonara's graphic primitives (no SVG
round trip):

* draws (D01 with a round aperture) -> closed stroke outline, round caps
* flashes (D03, any aperture incl. macros) -> pads (exact circles / rects /
  polygons)
* regions (G36/G37, pours) -> closed filled paths, arcs kept as beziers
* clear polarity (%LPC%) is honoured by composing the layer in file order
  (dark adds, clear subtracts)

Gerber coordinates are y-up already, so nothing is mirrored. Units come
from the file (%MOMM / %MOIN) and are always converted to mm.
"""
from __future__ import annotations

import math
import os
import re
import shutil
import tempfile
import zipfile
from typing import Iterable, List, Optional, Sequence, Tuple, Union

from ..core.arcs import center_arc, circle_subpath, subpath_from_segments
from ..core.geometry import (Document, EllipseShape, PathShape, RectShape, Shape,
                             SubPath, Vertex)
from . import layer_detect as ld
from .base import (ImporterError, ImportOptions, ROLE_HOLE, ROLE_MECH_HOLE,
                   ROLE_OUTLINE, ROLE_PAD, ROLE_TRACE, ROLE_TRACE_TOP)

MAX_SCAN_DEPTH = 4
MAX_FILES = 400


def _require_gerbonara():
    try:
        import gerbonara  # noqa: F401
        return gerbonara
    except ImportError as exc:  # pragma: no cover
        raise ImporterError(
            "Gerber/Excellon support requires the 'gerbonara' package "
            "(pip install gerbonara).") from exc


# ---------------------------------------------------------------------------
# primitives -> shapes
# ---------------------------------------------------------------------------
def _stroke(sp: SubPath, width: float) -> List[Shape]:
    from ..core.stroker import stroke_to_closed_shapes
    if width <= 1e-9:
        return []
    out = stroke_to_closed_shapes(PathShape([sp]), width)
    for s in out:
        s.from_stroke = True
    return out


def _arcpoly_subpath(outline, arc_centers) -> Optional[SubPath]:
    pts = [(float(x), float(y)) for x, y in outline]
    if len(pts) < 2:
        return None
    centers = list(arc_centers or [])
    verts = [Vertex(pts[0])]
    n = len(pts)
    for i in range(n):
        p0 = pts[i]
        p1 = pts[(i + 1) % n]
        last = i == n - 1
        arc = centers[i] if i < len(centers) else None
        if last and arc is None and abs(p0[0] - p1[0]) < 1e-12 and abs(p0[1] - p1[1]) < 1e-12:
            break
        if arc:
            clockwise, (cx, cy) = arc
            for c1, c2, p in center_arc(p0, p1, (float(cx), float(cy)), bool(clockwise)):
                if c1 is not None:
                    verts[-1].c_out = c1
                verts.append(Vertex(p, c_in=c2))
        else:
            verts.append(Vertex(p1))
    # the loop always returns to pts[0]: merge the duplicated vertex
    if len(verts) > 2:
        f, l = verts[0], verts[-1]
        if abs(f.pt[0] - l.pt[0]) < 1e-9 and abs(f.pt[1] - l.pt[1]) < 1e-9:
            f.c_in = l.c_in
            verts.pop()
    if len(verts) < 3:
        return None
    return SubPath(verts, True)


def primitive_to_shapes(prim) -> List[Shape]:
    """One gerbonara graphic primitive (mm) -> closed filled shapes."""
    name = type(prim).__name__
    if name == "Circle":
        if prim.r <= 0:
            return []
        return [EllipseShape(float(prim.x), float(prim.y), float(prim.r), float(prim.r))]
    if name == "Rectangle":
        if prim.w <= 0 or prim.h <= 0:
            return []
        return [RectShape(float(prim.x), float(prim.y), float(prim.w), float(prim.h),
                          rotation=math.degrees(float(prim.rotation or 0.0)))]
    if name == "Line":
        sp = SubPath([Vertex((float(prim.x1), float(prim.y1))),
                      Vertex((float(prim.x2), float(prim.y2)))], False)
        return _stroke(sp, float(prim.width))
    if name == "Arc":
        p0 = (float(prim.x1), float(prim.y1))
        p1 = (float(prim.x2), float(prim.y2))
        c = (float(prim.cx), float(prim.cy))
        sp = subpath_from_segments(p0, center_arc(p0, p1, c, bool(prim.clockwise)))
        return _stroke(sp, float(prim.width))
    if name == "ArcPoly":
        sp = _arcpoly_subpath(prim.outline, getattr(prim, "arc_centers", None))
        if sp is None:
            return []
        p = PathShape([sp])
        p.filled = True
        return [p]
    return []


def _arc_center_abs(obj) -> Tuple[float, float]:
    """gerbonara stores an Arc's centre relative to its start point."""
    return (float(obj.x1) + float(obj.cx), float(obj.y1) + float(obj.cy))


# ---------------------------------------------------------------------------
# per-layer conversion
# ---------------------------------------------------------------------------
class _Layer:
    """Converted copper layer: pads (flashes) + traces/pours, or one composed
    region when the layer uses clear polarity."""

    def __init__(self) -> None:
        self.pads: List[Shape] = []
        self.traces: List[Shape] = []
        self.warnings: List[str] = []


def _quiet(fn, *args, **kw):
    """gerbonara reports harmless dialect quirks (e.g. G90 after the
    Excellon header, implicit number formats) as SyntaxWarnings."""
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        return fn(*args, **kw)


def _open_gerber(path: str):
    from gerbonara.rs274x import GerberFile
    try:
        gf = _quiet(GerberFile.open, path)
    except Exception as exc:
        raise ImporterError(f"Cannot parse Gerber file {os.path.basename(path)}: {exc}") from exc
    return gf


def convert_copper(path: str) -> _Layer:
    from gerbonara.utils import MM

    gf = _open_gerber(path)
    layer = _Layer()
    items: List[Tuple[List[Shape], bool, bool]] = []   # (shapes, dark, is_flash)
    any_clear = False
    for obj in gf.objects:
        kind = type(obj).__name__
        try:
            prims = list(obj.to_primitives(unit=MM))
        except Exception as exc:  # pragma: no cover - malformed aperture
            layer.warnings.append(f"Skipped a {kind} in {os.path.basename(path)}: {exc}")
            continue
        # gerbonara resolves object polarity and macro exposure into each
        # primitive's own polarity
        parts = [(s, bool(getattr(prim, "polarity_dark", True)))
                 for prim in prims for s in primitive_to_shapes(prim)]
        if not parts:
            continue
        if kind == "Flash" and len(parts) > 1 and any(d for _s, d in parts):
            # Aperture macros (KiCad round-rect, thermals, custom pads) are
            # built from overlapping primitives. Merge them into one pad:
            # LightBurn fills overlapping shapes even-odd, which would leave
            # the overlaps unburned.
            from ..core.boolean import compose_polarity
            merged = compose_polarity(parts)
            if merged is None:
                continue
            items.append(([merged], True, True))
            continue
        for s, dark in parts:
            if not dark:
                any_clear = True
            items.append(([s], dark, kind == "Flash"))

    if not any_clear:
        for shapes, _dark, is_flash in items:
            (layer.pads if is_flash else layer.traces).extend(shapes)
        return layer

    # Clear polarity present: compose in file order (dark ∪, clear −).
    from ..core.boolean import compose_polarity
    region = compose_polarity([(s, d) for shapes, d, _f in items for s in shapes])
    if region is not None:
        layer.traces.append(region)
    # flashes that survive as dark still mark pads for the mask layer
    layer.pads = [s for shapes, d, f in items if f and d for s in shapes]
    layer.warnings.append(
        f"{os.path.basename(path)} uses clear (negative) polarity — layer "
        "composed with boolean operations.")
    return layer


def convert_outline(path: str) -> Tuple[List[Shape], List[str]]:
    """Board outline as centre-line geometry (the aperture width is the
    drawing pen, not part of the board)."""
    from gerbonara.utils import MM

    gf = _open_gerber(path)
    subpaths: List[SubPath] = []
    for obj in gf.objects:
        kind = type(obj).__name__
        try:
            o = obj.converted(MM)
        except Exception:
            o = obj
        if kind == "Line":
            subpaths.append(SubPath([Vertex((float(o.x1), float(o.y1))),
                                     Vertex((float(o.x2), float(o.y2)))], False))
        elif kind == "Arc":
            p0 = (float(o.x1), float(o.y1))
            p1 = (float(o.x2), float(o.y2))
            subpaths.append(subpath_from_segments(
                p0, center_arc(p0, p1, _arc_center_abs(o), bool(o.clockwise))))
        elif kind == "Region":
            sp = _arcpoly_subpath(o.outline, getattr(o, "arc_centers", None))
            if sp is not None:
                subpaths.append(sp)
        elif kind == "Flash":
            # round flashes on an outline layer are usually drawn circles/holes
            d = getattr(getattr(o, "aperture", None), "diameter", None)
            if d and float(d) > 0.5:
                subpaths.append(circle_subpath(float(o.x), float(o.y), float(d) / 2))
    return _outline_loops(subpaths)


def _outline_loops(subpaths: List[SubPath]) -> Tuple[List[Shape], List[str]]:
    """Stitch outline pieces into closed loops; report stray open pieces."""
    from ..core.boolean import STITCH_TOL_MM, _stitch_loops
    warnings: List[str] = []
    loops, opens = [], []
    for tol in (STITCH_TOL_MM, 4 * STITCH_TOL_MM):
        loops, opens = _stitch_loops(subpaths, tol)
        if loops:
            break
    shapes: List[Shape] = []
    for sp in loops:
        p = PathShape([sp], stroke_width_mm=0.1)
        shapes.append(p)
    if opens and loops:
        warnings.append(f"Board outline: {len(opens)} open fragment(s) that are not "
                        "part of a closed contour were left out (dimension lines, "
                        "text or gaps on the outline layer).")
    elif opens and not loops:
        # nothing closes: keep the raw pieces, board_region_path tries harder
        shapes = [PathShape([sp], stroke_width_mm=0.1) for sp in opens]
        warnings.append("Board outline does not form a closed contour — check the "
                        "outline layer in your EDA tool.")
    return shapes, warnings


def _slot_shapes(p0, p1, width) -> List[Shape]:
    sp = SubPath([Vertex(p0), Vertex(p1)], False)
    out = _stroke(sp, width)
    for s in out:
        s.from_stroke = False
    return out


_G85_RE = re.compile(r"^\s*(X[-+\d.]+Y[-+\d.]+|X[-+\d.]+|Y[-+\d.]+)\s*G85\s*"
                     r"(X[-+\d.]+Y[-+\d.]+|X[-+\d.]+|Y[-+\d.]+)\s*$", re.MULTILINE)


def _g85_to_route(text: str) -> str:
    """Excellon canned slot 'X1Y1G85X2Y2' (EasyEDA, Altium, Eagle) ->
    equivalent route commands, which gerbonara understands:
    G00 to the start, plunge (M15), G01 to the end, retract (M16), back to
    drill mode (G05)."""
    return _G85_RE.sub(lambda m: f"G00{m.group(1)}\nM15\nG01{m.group(2)}\nM16\nG05", text)


def _read_excellon(lf: ld.LayerFile):
    from gerbonara.excellon import ExcellonFile
    path = lf.path
    tmp = None
    try:
        with open(path, "r", errors="ignore") as fh:
            text = fh.read()
        if "G85" in text:
            tmp = tempfile.NamedTemporaryFile("w", suffix=os.path.splitext(path)[1],
                                              delete=False, encoding="utf-8")
            tmp.write(_g85_to_route(text))
            tmp.close()
            path = tmp.name
        ef = _quiet(ExcellonFile.open, path)
    except Exception as exc:
        raise ImporterError(f"Cannot parse drill file {lf.name}: {exc}") from exc
    finally:
        if tmp is not None:
            os.unlink(tmp.name)
    return ef.objects


def convert_drill(lf: ld.LayerFile) -> Tuple[List[Tuple[Shape, str]], List[str]]:
    """Excellon (or Gerber X2 drill) file -> [(hole shape, role)], warnings.

    Plating decides the role: plated → Hole Cut, non-plated → screw cut.
    A per-tool plating flag in the file (KiCad/Altium mixed files) wins
    over the file-level classification."""
    from gerbonara.utils import MM
    file_role = ROLE_MECH_HOLE if lf.kind == ld.DRILL_NPTH else ROLE_HOLE
    warnings: List[str] = []
    shapes: List[Tuple[Shape, str]] = []
    head = ld._read_head(lf.path)
    if ld.looks_like_excellon(head):
        objects = _read_excellon(lf)
    else:
        objects = _open_gerber(lf.path).objects

    slots = 0
    for obj in objects:
        kind = type(obj).__name__
        try:
            o = obj.converted(MM)
        except Exception:
            o = obj
        ap = getattr(o, "aperture", None) or getattr(o, "tool", None)
        if ap is None:
            continue
        try:
            d = float(ap.equivalent_width(MM))   # tool diameter in its own unit -> mm
        except Exception:
            d = float(getattr(ap, "diameter", 0.0) or 0.0)
        if d <= 0:
            continue
        plated = getattr(ap, "plated", None)
        role = file_role if plated is None else (ROLE_HOLE if plated else ROLE_MECH_HOLE)
        if kind == "Flash":
            shapes.append((EllipseShape(float(o.x), float(o.y), d / 2, d / 2), role))
        elif kind in ("Line", "Arc"):
            slots += 1
            if kind == "Line":
                out = _slot_shapes((float(o.x1), float(o.y1)),
                                   (float(o.x2), float(o.y2)), d)
            else:
                p0 = (float(o.x1), float(o.y1))
                p1 = (float(o.x2), float(o.y2))
                sp = subpath_from_segments(p0, center_arc(p0, p1, _arc_center_abs(o),
                                                          bool(o.clockwise)))
                out = _stroke(sp, d)
                for s in out:
                    s.from_stroke = False
            shapes += [(s, role) for s in out]
    if slots:
        warnings.append(f"{lf.name}: {slots} routed slot(s) converted to closed "
                        "slot outlines.")
    return shapes, warnings


# ---------------------------------------------------------------------------
# collecting files
# ---------------------------------------------------------------------------
def _collect_dir(folder: str) -> List[str]:
    out: List[str] = []
    base_depth = folder.rstrip("\\/").count(os.sep)
    for root, dirs, files in os.walk(folder):
        if root.count(os.sep) - base_depth >= MAX_SCAN_DEPTH:
            dirs[:] = []
        dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() not in
                   ("odb", "odb++ files", "__macosx", "backups") and not d.endswith("-backups")]
        for f in files:
            p = os.path.join(root, f)
            if ld.is_candidate_file(p):
                out.append(p)
        if len(out) > MAX_FILES:
            raise ImporterError(f"More than {MAX_FILES} candidate files under "
                                f"{folder} — pick the Gerber output folder itself.")
    return sorted(out)


def _extract_zip(path: str, dest: str) -> List[str]:
    try:
        with zipfile.ZipFile(path) as zf:
            out = []
            for info in zf.infolist():
                if info.is_dir() or info.file_size > 64 * 1024 * 1024:
                    continue
                name = os.path.normpath(info.filename)
                if name.startswith("..") or os.path.isabs(name) or "__MACOSX" in name:
                    continue  # zip-slip / resource forks
                target = os.path.join(dest, name)
                if not ld.is_candidate_file(target):
                    continue
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with zf.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                out.append(target)
            return sorted(out)
    except zipfile.BadZipFile as exc:
        raise ImporterError(f"Not a valid zip archive: {exc}") from exc


# ---------------------------------------------------------------------------
# entry points
# ---------------------------------------------------------------------------
Source = Union[str, Sequence[str]]


def import_gerber_set(source: Source, options: ImportOptions, progress=None,
                      finalize: bool = True) -> Document:
    """Import a complete set: folder, .zip or list of Gerber/drill files."""
    _require_gerbonara()
    tmp = None
    try:
        if isinstance(source, (list, tuple)):
            files = [str(p) for p in source]
            label = os.path.dirname(files[0]) if files else ""
        elif os.path.isdir(source):
            files = _collect_dir(source)
            label = source
        elif zipfile.is_zipfile(source):
            tmp = tempfile.mkdtemp(prefix="pcb2lburn_zip_")
            files = _extract_zip(source, tmp)
            label = source
        else:
            files = [source]
            label = source
        if not files:
            raise ImporterError("No Gerber or drill files found.")
        doc = _import_files(files, options, progress)
        doc.source_path = label if not isinstance(source, (list, tuple)) else files[0]
        if finalize:
            from .pcb_finalize import finalize_board
            finalize_board(doc, options)
        return doc
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def _import_files(files: List[str], options: ImportOptions, progress) -> Document:
    ls = ld.build_layer_set(files)
    if not (ls.top_copper or ls.bottom_copper):
        found = ", ".join(f"{f.name} → {ld.KIND_LABELS[f.kind]}" for f in ls.ignored[:8])
        raise ImporterError(
            "No top or bottom copper layer found among the selected files."
            + (f"\nDetected: {found}" if found else ""))

    doc = Document()
    doc.warnings.append("Layers detected — " + "; ".join(ls.summary()))
    steps = 2 + len(ls.drills)
    done = 0

    def tick():
        nonlocal done
        done += 1
        if progress:
            progress(min(80, int(80 * done / steps)))

    pads_by_side = {}
    for lf, side, role in ((ls.bottom_copper, "bottom", ROLE_TRACE),
                           (ls.top_copper, "top", ROLE_TRACE_TOP)):
        if lf is None:
            continue
        layer = convert_copper(lf.path)
        doc.warnings.extend(layer.warnings)
        src = f"{'Top' if side == 'top' else 'Bottom'} copper: {lf.name}"
        for s in layer.traces:
            _tag(s, role, side, src, options)
            doc.shapes.append(s)
        for s in layer.pads:
            _tag(s, ROLE_PAD, side, src, options)
        pads_by_side[side] = layer.pads
        tick()
    doc.shapes.extend(_merge_through_pads(pads_by_side.get("bottom", []),
                                          pads_by_side.get("top", [])))

    if ls.outline:
        shapes, warns = convert_outline(ls.outline.path)
        doc.warnings.extend(warns)
        for s in shapes:
            _tag(s, ROLE_OUTLINE, "", f"Outline: {ls.outline.name}", options)
            doc.shapes.append(s)
    tick()

    for lf in ls.drills:
        try:
            holes, warns = convert_drill(lf)
        except ImporterError as exc:
            # one unreadable drill file must not lose the whole board — but
            # make the missing holes impossible to overlook
            doc.warnings.insert(0, f"HOLES MISSING — {exc}")
            tick()
            continue
        doc.warnings.extend(warns)
        for s, role in holes:
            _tag(s, role, "", f"Drill: {lf.name}", options)
            doc.shapes.append(s)
        tick()

    _check_drill_registration(doc)
    return doc


def _pad_signature(s: Shape):
    b = s.bbox()
    return (type(s).__name__, round(b.min_x, 3), round(b.min_y, 3),
            round(b.max_x, 3), round(b.max_y, 3))


def _merge_through_pads(bottom: List[Shape], top: List[Shape]) -> List[Shape]:
    """Through-hole pads are flashed on both copper layers. Keep ONE shape
    (side 'both') for an identical pad on both sides: two coincident shapes
    on the pad layer cancel under LightBurn's even-odd fill, leaving the pad
    unburned."""
    by_sig = {}
    for s in bottom:
        by_sig.setdefault(_pad_signature(s), []).append(s)
    out = list(bottom)
    for s in top:
        twins = by_sig.get(_pad_signature(s))
        if twins:
            twin = twins.pop()
            twin.side = "both"
            twin.source_layer = "Pads (top + bottom copper)"
        else:
            out.append(s)
    return out


def _tag(shape: Shape, role: str, side: str, src: str, options: ImportOptions) -> None:
    shape.role = role
    shape.side = side
    shape.source_layer = src
    shape.cut_index = options.cut_index_for(role)
    if isinstance(shape, PathShape) and role != ROLE_OUTLINE:
        shape.filled = True


def _check_drill_registration(doc: Document) -> None:
    """Drill files with wrong units / zero suppression land far off the
    board; catch that instead of silently burning holes in the wrong place."""
    from ..core.geometry import BBox
    ref = BBox()
    for s in doc.shapes:
        if s.role in (ROLE_OUTLINE, ROLE_TRACE, ROLE_TRACE_TOP, ROLE_PAD):
            ref.add_bbox(s.bbox())
    holes = [s for s in doc.shapes if s.role in (ROLE_HOLE, ROLE_MECH_HOLE)]
    if not holes or not ref.valid():
        return
    margin = 1.0
    outside = 0
    for h in holes:
        b = h.bbox()
        cx, cy = (b.min_x + b.max_x) / 2, (b.min_y + b.max_y) / 2
        if not (ref.min_x - margin <= cx <= ref.max_x + margin
                and ref.min_y - margin <= cy <= ref.max_y + margin):
            outside += 1
    if outside:
        doc.warnings.append(
            f"{outside} of {len(holes)} drill holes lie outside the board — the drill "
            "file's units or number format may have been misread. Check the holes "
            "against the pads before burning.")


def import_single_gerber(path: str, options: ImportOptions, progress=None) -> Document:
    """One Gerber file on its own: imported as that layer only (no outline
    → no copper inversion). Tip in the warnings on how to load the set."""
    _require_gerbonara()
    lf = ld.classify_file(path)
    doc = Document()
    doc.source_path = path
    if lf.kind == ld.OUTLINE:
        shapes, warns = convert_outline(path)
        doc.warnings.extend(warns)
        for s in shapes:
            _tag(s, ROLE_OUTLINE, "", f"Outline: {lf.name}", options)
            doc.shapes.append(s)
    elif lf.kind in (ld.DRILL_PTH, ld.DRILL_NPTH):
        holes, warns = convert_drill(lf)
        doc.warnings.extend(warns)
        for s, role in holes:
            _tag(s, role, "", f"Drill: {lf.name}", options)
            doc.shapes.append(s)
    else:
        layer = convert_copper(path)
        doc.warnings.extend(layer.warnings)
        src = f"Gerber: {lf.name}"
        for s in layer.traces:
            _tag(s, ROLE_TRACE, "", src, options)
            doc.shapes.append(s)
        for s in layer.pads:
            _tag(s, ROLE_PAD, "", src, options)
            doc.shapes.append(s)
        from .pcb_finalize import merge_copper_fills
        merge_copper_fills(doc)
    if progress:
        progress(100)
    if not doc.shapes:
        raise ImporterError(f"No geometry found in {lf.name}.")
    doc.warnings.append(
        f"Single layer imported ({ld.KIND_LABELS.get(lf.kind, lf.kind)}). For a "
        "ready-to-burn board select ALL Gerber + drill files at once, or open "
        "the folder / .zip (File → Open Gerber Folder / Zip) — then the board "
        "outline, holes and copper inversion are added automatically.")
    return doc


def import_excellon_file(path: str, options: ImportOptions, progress=None) -> Document:
    return import_single_gerber(path, options, progress)


def files_from_sources(paths: Iterable[str]) -> List[str]:
    return [p for p in paths if os.path.isfile(p)]
