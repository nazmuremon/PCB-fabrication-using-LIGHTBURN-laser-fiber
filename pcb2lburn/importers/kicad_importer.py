"""KiCad board importer (.kicad_pcb, KiCad 5 … 10).

Two routes, best first:

1. **kicad-cli** (ships with KiCad 7+): if it is installed, the board is
   plotted to Gerber + Excellon by KiCad itself and imported through the
   Gerber-set importer. This is pixel-identical to what a fab house gets
   and covers everything KiCad can draw (text on copper, every pad type).
2. **Native reader** (no KiCad needed): the S-expression board file is
   parsed directly — tracks and arcs, vias, every standard pad shape
   (circle, rect, oval, roundrect, chamfered rect, trapezoid, custom
   primitives), filled zones, graphic copper and the Edge.Cuts outline,
   including items inside footprints. Text drawn on copper layers is the
   only thing it cannot render (reported as a warning).

KiCad works in mm, y-down. Coordinates are mapped x → x, y → −y, which is
exactly what KiCad's own Gerber output does, so both routes agree.
"""
from __future__ import annotations

import glob
import math
import os
import shutil
import subprocess
import tempfile
from typing import List, Optional, Tuple

from ..core.geometry import (Affine, Document, EllipseShape, PathShape, RectShape,
                             Shape, SubPath, Vertex)
from .base import (ImporterError, ImportOptions, ROLE_HOLE, ROLE_MECH_HOLE,
                   ROLE_OUTLINE, ROLE_PAD, ROLE_TRACE, ROLE_TRACE_TOP)

# KiCad y-down -> LightBurn y-up (same as KiCad's Gerber plot)
_FLIP = Affine(1.0, 0.0, 0.0, -1.0, 0.0, 0.0)


# ---------------------------------------------------------------------------
# S-expression reader
# ---------------------------------------------------------------------------
class SexprError(ImporterError):
    pass


def parse_sexpr(text: str):
    """Parse a KiCad S-expression into nested Python lists of str."""
    stack: list = [[]]
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "(":
            stack.append([])
            i += 1
        elif ch == ")":
            if len(stack) < 2:
                raise SexprError("Unbalanced ')' in board file")
            done = stack.pop()
            stack[-1].append(done)
            i += 1
        elif ch.isspace():
            i += 1
        elif ch == '"':
            j = i + 1
            buf = []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    buf.append(text[j + 1])
                    j += 2
                else:
                    buf.append(text[j])
                    j += 1
            stack[-1].append("".join(buf))
            i = j + 1
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in '()"':
                j += 1
            stack[-1].append(text[i:j])
            i = j
    if len(stack) != 1 or not stack[0]:
        raise SexprError("Truncated board file (unbalanced parentheses)")
    return stack[0][0]


def _head(node) -> str:
    return node[0] if isinstance(node, list) and node and isinstance(node[0], str) else ""


def _find(node, key):
    for c in node[1:] if isinstance(node, list) else ():
        if _head(c) == key:
            return c
    return None


def _findall(node, key):
    return [c for c in node[1:] if _head(c) == key] if isinstance(node, list) else []


def _xy(node, key) -> Optional[Tuple[float, float]]:
    c = _find(node, key)
    if c is None or len(c) < 3:
        return None
    return (float(c[1]), float(c[2]))


def _num(node, key, default=None) -> Optional[float]:
    c = _find(node, key)
    if c is None or len(c) < 2:
        return default
    try:
        return float(c[1])
    except ValueError:
        return default


def _layer(node) -> str:
    c = _find(node, "layer")
    return c[1] if c is not None and len(c) > 1 else ""


def _layers(node) -> List[str]:
    c = _find(node, "layers")
    return [str(v) for v in c[1:]] if c is not None else []


def _width(node) -> float:
    st = _find(node, "stroke")
    if st is not None:
        w = _num(st, "width")
        if w is not None:
            return w
    return _num(node, "width", 0.0) or 0.0


def _is_filled(node) -> bool:
    f = _find(node, "fill")
    if f is None or len(f) < 2:
        return False
    v = f[1] if not isinstance(f[1], list) else (_find(f, "type") or ["", "none"])[1]
    return v in ("yes", "solid", "true")


# ---------------------------------------------------------------------------
# geometry helpers (KiCad frame: mm, y-down)
# ---------------------------------------------------------------------------
def _kicad_rot(deg: float) -> Affine:
    """KiCad rotation: positive = counter-clockwise on screen (y-down)."""
    return Affine.rotate_deg(-deg)


from ..core.arcs import arc3 as arc3_segments  # noqa: E402
from ..core.arcs import arc_beziers as _arc_beziers  # noqa: E402
from ..core.arcs import circle_subpath as _circle_subpath  # noqa: E402
from ..core.arcs import close_subpath as _close_subpath  # noqa: E402
from ..core.arcs import subpath_from_segments as _path_from_segments  # noqa: E402


def center_arc_segments(center, start, angle_deg):
    """Legacy KiCad (5.x) arc: centre, start point and angle in degrees —
    positive is clockwise on KiCad's y-down screen, i.e. a positive math
    angle in the y-down coordinates used while reading."""
    r = math.hypot(start[0] - center[0], start[1] - center[1])
    a0 = math.atan2(start[1] - center[1], start[0] - center[0])
    return _arc_beziers(center[0], center[1], r, a0, math.radians(angle_deg))


def _pts_subpath(pts_node, closed=True) -> Optional[SubPath]:
    """(pts (xy ..) (arc (start)(mid)(end)) ...) -> SubPath."""
    if pts_node is None:
        return None
    verts: List[Vertex] = []
    for c in pts_node[1:]:
        h = _head(c)
        if h == "xy":
            verts.append(Vertex((float(c[1]), float(c[2]))))
        elif h == "arc":
            s, m, e = _xy(c, "start"), _xy(c, "mid"), _xy(c, "end")
            if not (s and m and e):
                continue
            if not verts or (abs(verts[-1].pt[0] - s[0]) > 1e-9
                             or abs(verts[-1].pt[1] - s[1]) > 1e-9):
                verts.append(Vertex(s))
            for c1, c2, p in arc3_segments(s, m, e):
                if c1 is not None:
                    verts[-1].c_out = c1
                verts.append(Vertex(p, c_in=c2))
    if len(verts) < 2:
        return None
    if closed:
        _close_subpath(verts)
    return SubPath(verts, closed)

def _copy_sp(sp: SubPath) -> SubPath:
    """Independent copy — shapes are transformed in place, so a fill and a
    stroke made from the same outline must never share vertices."""
    return SubPath([Vertex(v.pt, v.c_out, v.c_in) for v in sp.vertices], sp.closed)


def _stadium(length, width) -> List[Shape]:
    """Oval/slot centred at the origin, long axis along x, as closed shapes."""
    from ..core.stroker import stroke_to_closed_shapes
    if abs(length - width) < 1e-9:
        return [EllipseShape(0.0, 0.0, width / 2, width / 2)]
    if length < width:  # long axis along y
        shapes = _stadium(width, length)
        for s in shapes:
            s.transform(Affine.rotate_deg(90))
        return shapes
    half = (length - width) / 2.0
    line = PathShape.from_points([(-half, 0.0), (half, 0.0)], False)
    return stroke_to_closed_shapes(line, width)


def _rounded_rect(w, h, r) -> PathShape:
    r = max(0.0, min(r, w / 2, h / 2))
    if r <= 1e-9:
        return PathShape.from_points([(-w / 2, -h / 2), (w / 2, -h / 2),
                                      (w / 2, h / 2), (-w / 2, h / 2)], True)
    hw, hh = w / 2, h / 2
    corners = [((hw - r, -hh + r), -math.pi / 2), ((hw - r, hh - r), 0.0),
               ((-hw + r, hh - r), math.pi / 2), ((-hw + r, -hh + r), math.pi)]
    verts: List[Vertex] = []
    for (cx, cy), a0 in corners:
        p0 = (cx + r * math.cos(a0), cy + r * math.sin(a0))
        verts.append(Vertex(p0))
        for c1, c2, p in _arc_beziers(cx, cy, r, a0, math.pi / 2):
            verts[-1].c_out = c1
            verts.append(Vertex(p, c_in=c2))
    return PathShape([SubPath(verts, True)], filled=True)


def _chamfered_rect(w, h, c, corners) -> PathShape:
    hw, hh = w / 2, h / 2
    c = max(0.0, min(c, hw, hh))
    # KiCad corner names, y-down: top = -y
    pts = []
    tl, tr = "top_left" in corners, "top_right" in corners
    br, bl = "bottom_right" in corners, "bottom_left" in corners
    pts += [(-hw, -hh + c), (-hw + c, -hh)] if tl else [(-hw, -hh)]
    pts += [(hw - c, -hh), (hw, -hh + c)] if tr else [(hw, -hh)]
    pts += [(hw, hh - c), (hw - c, hh)] if br else [(hw, hh)]
    pts += [(-hw + c, hh), (-hw, hh - c)] if bl else [(-hw, hh)]
    p = PathShape.from_points(pts, True)
    p.filled = True
    return p


# ---------------------------------------------------------------------------
# the reader
# ---------------------------------------------------------------------------
_COPPER = {"F.Cu": "top", "B.Cu": "bottom"}


class _Board:
    def __init__(self, options: ImportOptions, doc: Document) -> None:
        self.options = options
        self.doc = doc
        self.text_on_copper = 0
        self.unsupported: dict = {}

    # -- emitting -------------------------------------------------------------
    def _emit(self, shape: Shape, role: str, side: str, m: Affine,
              from_stroke: bool = False) -> None:
        shape.transform(_FLIP @ m)
        shape.role = role
        shape.side = side
        shape.cut_index = self.options.cut_index_for(role)
        shape.source_layer = {"top": "KiCad F.Cu", "bottom": "KiCad B.Cu",
                              "both": "KiCad F.Cu+B.Cu"}.get(side, "KiCad Edge.Cuts"
                                                             if role == ROLE_OUTLINE
                                                             else "KiCad drill")
        if from_stroke:
            shape.from_stroke = True
        if isinstance(shape, PathShape) and role != ROLE_OUTLINE:
            shape.filled = True
        self.doc.shapes.append(shape)

    def _trace_role(self, side: str) -> str:
        return ROLE_TRACE_TOP if side == "top" else ROLE_TRACE

    def _emit_stroke(self, sp: SubPath, width: float, side: str, m: Affine) -> None:
        from ..core.stroker import stroke_to_closed_shapes
        if width <= 0:
            return
        # stroke in board coordinates (after transform) so widths stay exact
        p = PathShape([_copy_sp(sp)])
        p.transform(m)
        for s in stroke_to_closed_shapes(p, width):
            self._emit(s, self._trace_role(side), side, Affine.identity(), True)

    # -- graphic items (gr_* and fp_*) ----------------------------------------
    def _graphic_subpath(self, node, kind: str) -> Optional[SubPath]:
        if kind == "line":
            s, e = _xy(node, "start"), _xy(node, "end")
            if s and e:
                return SubPath([Vertex(s), Vertex(e)], False)
        elif kind == "arc":
            s, mid, e = _xy(node, "start"), _xy(node, "mid"), _xy(node, "end")
            if s and mid and e:
                return _path_from_segments(s, arc3_segments(s, mid, e))
            ang = _num(node, "angle")
            if s and e and ang is not None:   # legacy: start=centre, end=start pt
                return _path_from_segments(e, center_arc_segments(s, e, ang))
        elif kind == "circle":
            c, e = _xy(node, "center"), _xy(node, "end")
            if c and e:
                r = math.hypot(e[0] - c[0], e[1] - c[1])
                if r > 0:
                    return _circle_subpath(c[0], c[1], r)
        elif kind == "rect":
            s, e = _xy(node, "start"), _xy(node, "end")
            if s and e:
                return SubPath([Vertex(s), Vertex((e[0], s[1])), Vertex(e),
                                Vertex((s[0], e[1]))], True)
        elif kind == "poly":
            return _pts_subpath(_find(node, "pts"), True)
        elif kind == "curve":
            pts = [(float(c[1]), float(c[2])) for c in _findall(_find(node, "pts") or [], "xy")]
            if len(pts) == 4:
                v0 = Vertex(pts[0], c_out=pts[1])
                v1 = Vertex(pts[3], c_in=pts[2])
                return SubPath([v0, v1], False)
        return None

    def graphic(self, node, m: Affine) -> None:
        h = _head(node)
        kind = h.split("_", 1)[1] if "_" in h else ""
        layer = _layer(node)
        if kind == "text" or h in ("fp_text", "gr_text", "gr_text_box", "fp_text_box"):
            if layer in _COPPER:
                self.text_on_copper += 1
            return
        sp = self._graphic_subpath(node, kind)
        if sp is None:
            return
        if layer == "Edge.Cuts":
            p = PathShape([sp], stroke_width_mm=_width(node))
            self._emit(p, ROLE_OUTLINE, "", m)
            return
        side = _COPPER.get(layer)
        if side is None:
            return
        width = _width(node)
        filled = _is_filled(node) or (kind == "poly" and _find(node, "fill") is None
                                      and h == "gr_poly")
        if filled and sp.closed:
            p = PathShape([_copy_sp(sp)])
            self._emit(p, self._trace_role(side), side, m)
        if width > 0 or not (filled and sp.closed):
            self._emit_stroke(sp, max(width, 0.0), side, m)

    # -- tracks / vias / zones -------------------------------------------------
    def segment(self, node) -> None:
        side = _COPPER.get(_layer(node))
        s, e = _xy(node, "start"), _xy(node, "end")
        if side and s and e:
            self._emit_stroke(SubPath([Vertex(s), Vertex(e)], False),
                              _num(node, "width", 0.0), side, Affine.identity())

    def track_arc(self, node) -> None:
        side = _COPPER.get(_layer(node))
        s, mid, e = _xy(node, "start"), _xy(node, "mid"), _xy(node, "end")
        if side and s and mid and e:
            self._emit_stroke(_path_from_segments(s, arc3_segments(s, mid, e)),
                              _num(node, "width", 0.0), side, Affine.identity())

    def via(self, node) -> None:
        at = _xy(node, "at")
        size = _num(node, "size", 0.0)
        drill = _num(node, "drill", 0.0)
        if not at:
            return
        layers = _layers(node) or ["F.Cu", "B.Cu"]
        sides = {_COPPER[l] for l in layers if l in _COPPER}
        if "F.Cu" in layers and "B.Cu" in layers or len(sides) == 2:
            side = "both"
        else:
            side = next(iter(sides), "both")
        m = Affine.translate(*at)
        if size > 0:
            self._emit(EllipseShape(0, 0, size / 2, size / 2), ROLE_PAD, side, m)
        if drill > 0:
            self._emit(EllipseShape(0, 0, drill / 2, drill / 2), ROLE_HOLE, "", m)

    def zone(self, node) -> None:
        thick = _find(node, "filled_areas_thickness")
        min_t = _num(node, "min_thickness", 0.0)
        zone_layer = _layer(node)
        for fp in _findall(node, "filled_polygon"):
            layer = _layer(fp) or zone_layer
            side = _COPPER.get(layer)
            if side is None:
                continue
            sp = _pts_subpath(_find(fp, "pts"), True)
            if sp is None:
                continue
            self._emit(PathShape([_copy_sp(sp)]), self._trace_role(side), side,
                       Affine.identity())
            if thick is not None and len(thick) > 1 and thick[1] == "yes" and min_t > 0:
                self._emit_stroke(sp, min_t, side, Affine.identity())

    # -- footprints / pads -----------------------------------------------------
    def footprint(self, node) -> None:
        at = _find(node, "at")
        fx, fy = (float(at[1]), float(at[2])) if at is not None else (0.0, 0.0)
        frot = float(at[3]) if at is not None and len(at) > 3 else 0.0
        m = Affine.translate(fx, fy) @ _kicad_rot(frot)
        for c in node[1:]:
            h = _head(c)
            if h == "pad":
                self.pad(c, m, frot)
            elif h.startswith("fp_"):
                self.graphic(c, m)

    def _pad_shapes(self, node, shape: str, size: Tuple[float, float]) -> List[Shape]:
        w, h = size
        if shape == "circle":
            return [EllipseShape(0.0, 0.0, w / 2, w / 2)]
        if shape == "oval":
            return _stadium(w, h)
        if shape == "rect":
            return [RectShape(0.0, 0.0, w, h)]
        if shape == "roundrect":
            ratio = _num(node, "roundrect_rratio", 0.25)
            if _find(node, "chamfer") is not None:
                return [self._chamfer(node, w, h)]
            return [_rounded_rect(w, h, ratio * min(w, h))]
        if shape == "trapezoid":
            d = _xy(node, "rect_delta") or (0.0, 0.0)
            hx, hy = w / 2, h / 2
            dx, dy = d[0] / 2, d[1] / 2
            pts = [(-hx - dy, hy + dx), (-hx + dy, -hy - dx),
                   (hx - dy, -hy + dx), (hx + dy, hy - dx)]
            p = PathShape.from_points(pts, True)
            p.filled = True
            return [p]
        if shape == "custom":
            out: List[Shape] = []
            opts = _find(node, "options")
            anchor = _find(opts, "anchor") if opts is not None else None
            a_shape = anchor[1] if anchor is not None and len(anchor) > 1 else "circle"
            out += self._pad_shapes(node, "circle" if a_shape == "circle" else "rect", size)
            prims = _find(node, "primitives")
            for pr in (prims[1:] if prims is not None else []):
                ph = _head(pr)
                kind = ph.split("_", 1)[1] if "_" in ph else ""
                sp = self._graphic_subpath(pr, kind)
                if sp is None:
                    continue
                width = _width(pr)
                filled = _is_filled(pr) or kind == "poly"
                if filled and sp.closed:
                    p = PathShape([_copy_sp(sp)])
                    p.filled = True
                    out.append(p)
                if width > 0:
                    from ..core.stroker import stroke_to_closed_shapes
                    out += stroke_to_closed_shapes(PathShape([sp]), width)
            return out
        self.unsupported[f"pad shape '{shape}'"] = self.unsupported.get(
            f"pad shape '{shape}'", 0) + 1
        return [RectShape(0.0, 0.0, w, h)]

    def _chamfer(self, node, w, h) -> PathShape:
        ratio = _num(node, "chamfer_ratio", 0.2)
        ch = _find(node, "chamfer")
        corners = set(ch[1:]) if ch is not None else set()
        return _chamfered_rect(w, h, ratio * min(w, h), corners)

    def pad(self, node, fp_m: Affine, frot: float) -> None:
        if len(node) < 4:
            return
        ptype, shape = str(node[2]), str(node[3])
        at = _find(node, "at")
        if at is None:
            return
        px, py = float(at[1]), float(at[2])
        prot = float(at[3]) if len(at) > 3 else frot
        size = _xy(node, "size") or (0.0, 0.0)
        gx, gy = fp_m.apply(px, py)
        pad_m = Affine.translate(gx, gy) @ _kicad_rot(prot)

        drill = _find(node, "drill")
        dsize = (0.0, 0.0)
        offset = (0.0, 0.0)
        if drill is not None:
            vals = [v for v in drill[1:] if not isinstance(v, list)]
            off = _find(drill, "offset")
            if off is not None:
                offset = (float(off[1]), float(off[2]))
            if vals and vals[0] == "oval":
                nums = [float(v) for v in vals[1:3]]
                dsize = (nums[0], nums[1] if len(nums) > 1 else nums[0])
            elif vals:
                d = float(vals[0])
                dsize = (d, float(vals[1]) if len(vals) > 1 else d)

        layers = _layers(node)
        on = set()
        for l in layers:
            if l in ("*.Cu", "F&B.Cu"):
                on |= {"top", "bottom"}
            elif l in _COPPER:
                on.add(_COPPER[l])
        has_copper = bool(on) and size[0] > 0 and size[1] > 0
        if ptype == "np_thru_hole" and size[0] <= dsize[0] + 1e-6 and size[1] <= dsize[1] + 1e-6:
            has_copper = False   # a bare hole, nothing plotted on copper
        if has_copper:
            side = "both" if on == {"top", "bottom"} else next(iter(on))
            shape_m = pad_m @ Affine.translate(*offset)
            shapes = self._pad_shapes(node, shape, size)
            if len(shapes) > 1:
                # custom pad = anchor + primitives that overlap: one shape,
                # or LightBurn's even-odd fill leaves the overlaps unburned
                from ..core.boolean import compose_polarity
                merged = compose_polarity([(s, True) for s in shapes])
                shapes = [merged] if merged is not None else shapes
            for s in shapes:
                self._emit(s, ROLE_PAD, side, shape_m)

        if dsize[0] > 0:
            role = ROLE_MECH_HOLE if ptype == "np_thru_hole" else ROLE_HOLE
            if abs(dsize[0] - dsize[1]) < 1e-9:
                self._emit(EllipseShape(0, 0, dsize[0] / 2, dsize[0] / 2), role, "", pad_m)
            else:
                for s in _stadium(*dsize):
                    self._emit(s, role, "", pad_m)

    # -- walk -------------------------------------------------------------------
    def walk(self, root) -> None:
        for c in root[1:]:
            h = _head(c)
            if h in ("footprint", "module"):
                self.footprint(c)
            elif h == "segment":
                self.segment(c)
            elif h == "arc":
                self.track_arc(c)
            elif h == "via":
                self.via(c)
            elif h == "zone":
                self.zone(c)
            elif h.startswith("gr_"):
                self.graphic(c, Affine.identity())
            elif h == "group":
                continue  # groups only reference members by uuid


# ---------------------------------------------------------------------------
# kicad-cli route
# ---------------------------------------------------------------------------
def find_kicad_cli() -> Optional[str]:
    exe = shutil.which("kicad-cli")
    if exe:
        return exe
    patterns = [
        r"C:\Program Files\KiCad\*\bin\kicad-cli.exe",
        r"C:\Program Files (x86)\KiCad\*\bin\kicad-cli.exe",
        os.path.expanduser(r"~\AppData\Local\Programs\KiCad\*\bin\kicad-cli.exe"),
        "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli",
        "/usr/bin/kicad-cli", "/usr/local/bin/kicad-cli",
    ]
    for pat in patterns:
        hits = sorted(glob.glob(pat), reverse=True)  # newest version first
        if hits:
            return hits[0]
    return None


def _plot_with_kicad_cli(cli: str, path: str, outdir: str) -> None:
    kw = {"capture_output": True, "text": True, "timeout": 300}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    cmds = [
        [cli, "pcb", "export", "gerbers", "--output", outdir + os.sep,
         "--layers", "F.Cu,B.Cu,Edge.Cuts", path],
        [cli, "pcb", "export", "drill", "--output", outdir + os.sep,
         "--format", "excellon", "--excellon-units", "mm",
         "--excellon-separate-th", path],
    ]
    for cmd in cmds:
        res = subprocess.run(cmd, **kw)
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "").strip()[:400])


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------
def import_kicad_pcb(path: str, options: ImportOptions, progress=None,
                     use_cli: Optional[bool] = None) -> Document:
    """Import a .kicad_pcb. use_cli: None = auto (kicad-cli when installed)."""
    cli = find_kicad_cli() if use_cli is not False else None
    cli_error = None
    if cli:
        tmp = tempfile.mkdtemp(prefix="pcb2lburn_kicad_")
        try:
            if progress:
                progress(5)
            _plot_with_kicad_cli(cli, path, tmp)
            from .gerber_set import import_gerber_set
            doc = import_gerber_set(tmp, options, progress, finalize=True)
            doc.warnings.insert(0, f"KiCad board plotted with {os.path.basename(cli)} "
                                   "(KiCad's own Gerber/drill output).")
            doc.source_path = path
            return doc
        except Exception as exc:   # fall back to the native reader
            cli_error = str(exc) or type(exc).__name__
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    if progress:
        progress(10)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError as exc:
        raise ImporterError(f"Cannot open file: {exc}") from exc
    root = parse_sexpr(text)
    if _head(root) not in ("kicad_pcb",):
        raise ImporterError("Not a KiCad board file (missing 'kicad_pcb' header).")
    if progress:
        progress(30)

    doc = Document()
    doc.source_path = path
    board = _Board(options, doc)
    board.walk(root)
    if progress:
        progress(60)

    version = _num(root, "version")
    fmt = int(version) if version else "?"
    if cli_error:
        doc.warnings.append(f"KiCad board read natively (file format {fmt}); "
                            f"kicad-cli failed: {cli_error}")
    else:
        doc.warnings.append(f"KiCad board read natively (file format {fmt}). "
                            "With KiCad 7+ installed, kicad-cli plots it instead.")
    if board.text_on_copper:
        doc.warnings.append(
            f"{board.text_on_copper} text item(s) on copper layers were skipped "
            "(native reader). Install KiCad 7+ (kicad-cli) or export Gerbers to "
            "include them.")
    for what, n in board.unsupported.items():
        doc.warnings.append(f"{n} × unsupported {what} approximated by its bounding rectangle.")
    if not any(s.role in (ROLE_TRACE, ROLE_TRACE_TOP, ROLE_PAD) for s in doc.shapes):
        raise ImporterError("The KiCad board contains no copper on F.Cu or B.Cu.")
    from .pcb_finalize import finalize_board
    finalize_board(doc, options)
    if progress:
        progress(100)
    return doc
