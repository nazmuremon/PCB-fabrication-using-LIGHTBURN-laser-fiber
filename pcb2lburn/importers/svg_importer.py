"""SVG importer (KiCad, EasyEDA, Altium, Eagle exports and generic SVG).

Exact-scale rules:
* mm-per-user-unit is derived from width/height + viewBox; unit suffixes
  mm/cm/m/in/px/pt are honoured (px at CSS 96 dpi). Nothing is assumed.
* SVG is y-down; LightBurn is y-up. The SVG *page* is mapped onto the
  workspace: x_mm = (x - vb.x) * sx,  y_mm = (vb.y + vb.h - y) * sy.
  This preserves dimensions and page position exactly and never mirrors.
* All nested transforms (matrix/translate/scale/rotate/skewX/skewY) are
  flattened into final coordinates. <defs>/<use> are resolved.

EasyEDA exports are recognised by their c_partid/c_etype/layerid attributes
and used to classify geometry roles (trace/pad/hole/outline) for the default
LightBurn layer mapping. Generic SVGs import as 'unknown' role.
"""
from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Tuple

from ..core.geometry import (Affine, Document, EllipseShape, PathShape, RectShape,
                             Shape, SubPath, Vertex)
from ..core.units import MM_PER_PX, UnitError, parse_svg_length
from .base import (ImporterError, ImportOptions, ROLE_HOLE, ROLE_MARK,
                   ROLE_MASK, ROLE_MECH_HOLE, ROLE_OUTLINE, ROLE_OUTLINE_CHECK,
                   ROLE_PAD, ROLE_TRACE, ROLE_TRACE_TOP, ROLE_UNKNOWN)

_KAPPA = 0.5522847498307936  # cubic-bezier circle constant

_SVG_NS = "{http://www.w3.org/2000/svg}"
_XLINK_NS = "{http://www.w3.org/1999/xlink}"


def _local(tag: str) -> str:
    return tag.split("}")[-1]


# ---------------------------------------------------------------------------
# transform="" parser
# ---------------------------------------------------------------------------
_TRANSFORM_RE = re.compile(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)")
_NUM_RE = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


def parse_transform(text: str) -> Affine:
    m = Affine.identity()
    if not text:
        return m
    for name, args in _TRANSFORM_RE.findall(text):
        vals = [float(v) for v in _NUM_RE.findall(args)]
        if name == "matrix" and len(vals) == 6:
            t = Affine(*vals)
        elif name == "translate":
            t = Affine.translate(vals[0], vals[1] if len(vals) > 1 else 0.0)
        elif name == "scale":
            t = Affine.scale(vals[0], vals[1] if len(vals) > 1 else None)
        elif name == "rotate":
            if len(vals) == 3:
                t = Affine.rotate_deg(vals[0], vals[1], vals[2])
            else:
                t = Affine.rotate_deg(vals[0])
        elif name == "skewX":
            t = Affine.skew_x_deg(vals[0])
        elif name == "skewY":
            t = Affine.skew_y_deg(vals[0])
        else:  # pragma: no cover
            t = Affine.identity()
        m = m @ t
    return m


# ---------------------------------------------------------------------------
# path d="" parser  ->  list of SubPath in user coordinates
# ---------------------------------------------------------------------------
_TOKEN_RE = re.compile(r"([MmLlHhVvCcSsQqTtAaZz])|" + _NUM_RE.pattern)


def _arc_to_beziers(x1, y1, rx, ry, phi_deg, large_arc, sweep, x2, y2):
    """SVG endpoint arc -> list of cubic segments [(c1, c2, end), ...]."""
    if rx == 0 or ry == 0 or (x1 == x2 and y1 == y2):
        return None
    rx, ry = abs(rx), abs(ry)
    phi = math.radians(phi_deg % 360)
    cosp, sinp = math.cos(phi), math.sin(phi)
    dx2, dy2 = (x1 - x2) / 2.0, (y1 - y2) / 2.0
    x1p = cosp * dx2 + sinp * dy2
    y1p = -sinp * dx2 + cosp * dy2
    lam = (x1p / rx) ** 2 + (y1p / ry) ** 2
    if lam > 1:
        s = math.sqrt(lam)
        rx *= s
        ry *= s
    num = rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p
    den = rx * rx * y1p * y1p + ry * ry * x1p * x1p
    num = max(num, 0.0)
    coef = math.sqrt(num / den) if den else 0.0
    if large_arc == sweep:
        coef = -coef
    cxp = coef * rx * y1p / ry
    cyp = -coef * ry * x1p / rx
    cx = cosp * cxp - sinp * cyp + (x1 + x2) / 2.0
    cy = sinp * cxp + cosp * cyp + (y1 + y2) / 2.0

    def angle(ux, uy, vx, vy):
        dot = ux * vx + uy * vy
        length = math.hypot(ux, uy) * math.hypot(vx, vy)
        ang = math.acos(max(-1.0, min(1.0, dot / length)))
        if ux * vy - uy * vx < 0:
            ang = -ang
        return ang

    theta1 = angle(1, 0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    dtheta = angle((x1p - cxp) / rx, (y1p - cyp) / ry,
                   (-x1p - cxp) / rx, (-y1p - cyp) / ry)
    if not sweep and dtheta > 0:
        dtheta -= 2 * math.pi
    elif sweep and dtheta < 0:
        dtheta += 2 * math.pi

    n = max(1, int(math.ceil(abs(dtheta) / (math.pi / 2))))
    delta = dtheta / n
    t = 4.0 / 3.0 * math.tan(delta / 4.0)
    segs = []
    th = theta1
    for _ in range(n):
        cos1, sin1 = math.cos(th), math.sin(th)
        th2 = th + delta
        cos2, sin2 = math.cos(th2), math.sin(th2)

        def pt(c, s):
            return (cx + rx * cosp * c - ry * sinp * s,
                    cy + rx * sinp * c + ry * cosp * s)

        def dpt(c, s):
            return (-rx * cosp * s - ry * sinp * c,
                    -rx * sinp * s + ry * cosp * c)

        p1 = pt(cos1, sin1)
        p2 = pt(cos2, sin2)
        d1 = dpt(cos1, sin1)
        d2 = dpt(cos2, sin2)
        c1 = (p1[0] + t * d1[0], p1[1] + t * d1[1])
        c2 = (p2[0] - t * d2[0], p2[1] - t * d2[1])
        segs.append((c1, c2, p2))
        th = th2
    return segs


def parse_path_data(d: str) -> List[SubPath]:
    tokens: List[str] = []
    for m in _TOKEN_RE.finditer(d):
        tokens.append(m.group(0))
    subpaths: List[SubPath] = []
    cur: Optional[SubPath] = None
    cx = cy = 0.0            # current point
    sx = sy = 0.0            # subpath start
    last_cmd = ""
    last_ctrl: Optional[Tuple[float, float]] = None  # for S/T reflection
    i = 0

    def read(n: int) -> List[float]:
        nonlocal i
        vals = [float(tokens[i + k]) for k in range(n)]
        i += n
        return vals

    def start(x: float, y: float) -> None:
        nonlocal cur, cx, cy, sx, sy
        cur = SubPath([Vertex((x, y))], False)
        subpaths.append(cur)
        cx, cy, sx, sy = x, y, x, y

    def line_to(x: float, y: float) -> None:
        nonlocal cx, cy
        if cur is None:
            start(x, y)
            return
        cur.vertices.append(Vertex((x, y)))
        cx, cy = x, y

    def cubic_to(c1, c2, p) -> None:
        nonlocal cx, cy, last_ctrl
        if cur is None:
            start(*p)
            return
        cur.vertices[-1].c_out = c1
        cur.vertices.append(Vertex(p, c_in=c2))
        cx, cy = p
        last_ctrl = c2

    while i < len(tokens):
        tok = tokens[i]
        if tok.isalpha():
            cmd = tok
            i += 1
        else:
            # implicit command repetition; implicit M-continuation becomes L
            cmd = last_cmd
            if cmd == "M":
                cmd = "L"
            elif cmd == "m":
                cmd = "l"
            if not cmd:
                raise ImporterError("Malformed path data: coordinates before any command")
        rel = cmd.islower()
        C = cmd.upper()
        if C == "M":
            x, y = read(2)
            if rel and cur is not None:
                x, y = cx + x, cy + y
            elif rel and subpaths:
                x, y = cx + x, cy + y
            start(x, y)
        elif C == "L":
            x, y = read(2)
            if rel:
                x, y = cx + x, cy + y
            line_to(x, y)
        elif C == "H":
            (x,) = read(1)
            line_to(cx + x if rel else x, cy)
        elif C == "V":
            (y,) = read(1)
            line_to(cx, cy + y if rel else y)
        elif C == "C":
            x1, y1, x2, y2, x, y = read(6)
            if rel:
                x1, y1, x2, y2, x, y = (cx + x1, cy + y1, cx + x2, cy + y2,
                                        cx + x, cy + y)
            cubic_to((x1, y1), (x2, y2), (x, y))
        elif C == "S":
            x2, y2, x, y = read(4)
            if rel:
                x2, y2, x, y = cx + x2, cy + y2, cx + x, cy + y
            if last_cmd.upper() in ("C", "S") and last_ctrl is not None:
                x1, y1 = 2 * cx - last_ctrl[0], 2 * cy - last_ctrl[1]
            else:
                x1, y1 = cx, cy
            cubic_to((x1, y1), (x2, y2), (x, y))
        elif C == "Q":
            qx, qy, x, y = read(4)
            if rel:
                qx, qy, x, y = cx + qx, cy + qy, cx + x, cy + y
            c1 = (cx + 2.0 / 3.0 * (qx - cx), cy + 2.0 / 3.0 * (qy - cy))
            c2 = (x + 2.0 / 3.0 * (qx - x), y + 2.0 / 3.0 * (qy - y))
            prev_q = (qx, qy)
            cubic_to(c1, c2, (x, y))
            last_ctrl = prev_q  # store quadratic ctrl for T reflection
        elif C == "T":
            x, y = read(2)
            if rel:
                x, y = cx + x, cy + y
            if last_cmd.upper() in ("Q", "T") and last_ctrl is not None:
                qx, qy = 2 * cx - last_ctrl[0], 2 * cy - last_ctrl[1]
            else:
                qx, qy = cx, cy
            c1 = (cx + 2.0 / 3.0 * (qx - cx), cy + 2.0 / 3.0 * (qy - cy))
            c2 = (x + 2.0 / 3.0 * (qx - x), y + 2.0 / 3.0 * (qy - y))
            cubic_to(c1, c2, (x, y))
            last_ctrl = (qx, qy)
        elif C == "A":
            rx, ry, rot, laf, swf, x, y = read(7)
            if rel:
                x, y = cx + x, cy + y
            segs = _arc_to_beziers(cx, cy, rx, ry, rot, bool(laf), bool(swf), x, y)
            if segs is None:
                line_to(x, y)
            else:
                for c1, c2, p in segs:
                    cubic_to(c1, c2, p)
        elif C == "Z":
            if cur is not None and len(cur.vertices) > 1:
                first, last = cur.vertices[0], cur.vertices[-1]
                if (abs(first.pt[0] - last.pt[0]) < 1e-9
                        and abs(first.pt[1] - last.pt[1]) < 1e-9):
                    # merge duplicated closing vertex
                    first.c_in = last.c_in
                    cur.vertices.pop()
                cur.closed = True
            cx, cy = sx, sy
            cur = None
        else:  # pragma: no cover
            raise ImporterError(f"Unsupported path command '{cmd}'")
        last_cmd = cmd
        if C not in ("C", "S", "Q", "T"):
            last_ctrl = None
    return subpaths


# ---------------------------------------------------------------------------
# minimal CSS support (EasyEDA emits per-layerid rules in a <style> block)
# ---------------------------------------------------------------------------
# We only need the common EasyEDA selectors: `*[layerid="N"]` and bare tag
# selectors that set stroke/fill. Rule specificity is approximated so that an
# element's own presentation/style attribute always wins over a CSS rule.
_CSS_RULE_RE = re.compile(r"([^{}]+)\{([^}]*)\}")
_CSS_LAYERID_RE = re.compile(r'\[layerid\s*=\s*"([^"]+)"\]')


class CssStylesheet:
    """Resolves stroke/fill for an element from parsed <style> rules.

    Supports two selector shapes that EasyEDA uses for the properties we care
    about: an attribute selector on layerid, and a plain element-type selector
    (path/polyline/polygon/line/circle/ellipse/rect). Anything more specific is
    ignored — element attributes still take precedence, so this only fills in
    values that would otherwise be missing.
    """

    def __init__(self) -> None:
        # layerid -> {prop: value}; tag -> {prop: value}
        self.by_layerid: Dict[str, Dict[str, str]] = {}
        self.by_tag: Dict[str, Dict[str, str]] = {}

    def add_text(self, css: str) -> None:
        for sel_group, body in _CSS_RULE_RE.findall(css):
            decls: Dict[str, str] = {}
            for decl in body.split(";"):
                if ":" in decl:
                    k, v = decl.split(":", 1)
                    k = k.strip().lower()
                    if k in ("stroke", "fill"):
                        decls[k] = v.strip()
            if not decls:
                continue
            for sel in sel_group.split(","):
                sel = sel.strip()
                lm = _CSS_LAYERID_RE.search(sel)
                if lm:
                    # only apply simple `*[layerid="N"]` / `[layerid="N"]` rules,
                    # not the deep combinator rules EasyEDA uses for white masks
                    prefix = sel[:lm.start()].strip()
                    if prefix in ("", "*") and "[" not in sel[lm.end():]:
                        self.by_layerid.setdefault(lm.group(1), {}).update(decls)
                    continue
                if re.fullmatch(r"[a-zA-Z]+", sel):
                    self.by_tag.setdefault(sel.lower(), {}).update(decls)

    def resolve(self, tag: str, layerid: Optional[str], prop: str) -> Optional[str]:
        if layerid and layerid in self.by_layerid and prop in self.by_layerid[layerid]:
            return self.by_layerid[layerid][prop]
        if tag in self.by_tag and prop in self.by_tag[tag]:
            return self.by_tag[tag][prop]
        return None


def collect_stylesheet(root: ET.Element) -> CssStylesheet:
    sheet = CssStylesheet()
    for el in root.iter():
        if _local(el.tag) == "style" and el.text:
            sheet.add_text(el.text)
    return sheet


# ---------------------------------------------------------------------------
# style helpers
# ---------------------------------------------------------------------------
def _style_get(elem: ET.Element, prop: str, inherited: Optional[str]) -> Optional[str]:
    style = elem.get("style", "")
    if style:
        for decl in style.split(";"):
            if ":" in decl:
                k, v = decl.split(":", 1)
                if k.strip() == prop:
                    return v.strip()
    val = elem.get(prop)
    if val is not None:
        return val
    return inherited


def _is_conformal(m: Affine, tol: float = 1e-9) -> bool:
    """True if the transform preserves perpendicularity of the unit axes."""
    ax = m.apply_vector(1, 0)
    ay = m.apply_vector(0, 1)
    dot = ax[0] * ay[0] + ax[1] * ay[1]
    return abs(dot) <= tol * max(1.0, math.hypot(*ax) * math.hypot(*ay))


def _ellipse_shape(cx, cy, rx, ry, m: Affine, **kw) -> Shape:
    if _is_conformal(m):
        e = EllipseShape(cx, cy, rx, ry, 0.0, **kw)
        e.transform(m)
        return e
    # Skewed ellipse: exact form impossible as LightBurn Ellipse -> bezier path.
    k = _KAPPA
    pts = [
        Vertex((cx + rx, cy), c_out=(cx + rx, cy + k * ry), c_in=(cx + rx, cy - k * ry)),
        Vertex((cx, cy + ry), c_out=(cx - k * rx, cy + ry), c_in=(cx + k * rx, cy + ry)),
        Vertex((cx - rx, cy), c_out=(cx - rx, cy - k * ry), c_in=(cx - rx, cy + k * ry)),
        Vertex((cx, cy - ry), c_out=(cx + k * rx, cy - ry), c_in=(cx - k * rx, cy - ry)),
    ]
    p = PathShape([SubPath(pts, True)], **kw)
    p.transform(m)
    p.filled = True
    return p


# ---------------------------------------------------------------------------
# main importer
# ---------------------------------------------------------------------------
class _SvgWalker:
    def __init__(self, root: ET.Element, doc: Document, options: ImportOptions,
                 easyeda: bool, progress=None) -> None:
        self.root = root
        self.doc = doc
        self.options = options
        self.easyeda = easyeda
        self.progress = progress
        self.stylesheet = collect_stylesheet(root)
        self.defs: Dict[str, ET.Element] = {}
        self.count = 0
        self.total = sum(1 for _ in root.iter())
        for el in root.iter():
            eid = el.get("id")
            if eid:
                self.defs[eid] = el

    def _resolve_paint(self, elem: ET.Element, prop: str, ctx: dict) -> Optional[str]:
        """stroke/fill value: element style/attr first, then CSS, then inherited."""
        own = _style_get(elem, prop, None)
        if own is not None:
            return own
        css = self.stylesheet.resolve(_local(elem.tag),
                                      elem.get("layerid") or ctx.get("layerid"),
                                      prop)
        if css is not None:
            return css
        return ctx.get(prop)

    # -- role classification --------------------------------------------------
    def _classify(self, elem: ET.Element, ctx: dict) -> Optional[str]:
        """Return role, or None to skip the element entirely."""
        if not self.easyeda:
            return ROLE_UNKNOWN
        layerid = elem.get("layerid") or ctx.get("layerid")
        etype = elem.get("c_etype")
        partid = ctx.get("partid")
        tag = _local(elem.tag)

        if partid == "part_pad":
            if etype == "pad_hole":
                return ROLE_HOLE
            if etype == "pad_outer":
                return ROLE_MASK
            return ROLE_PAD
        if partid == "part_hole":
            return ROLE_MECH_HOLE
        if partid == "part_via":
            if tag == "circle" and ctx.get("via_circle_seen"):
                return ROLE_HOLE
            if tag == "circle":
                ctx["via_circle_seen"] = True
            return ROLE_PAD
        if layerid == "10":
            return ROLE_OUTLINE
        if layerid == "1":
            return ROLE_TRACE_TOP
        if layerid == "2":
            return ROLE_TRACE
        if layerid == "Hole":
            return ROLE_HOLE
        if layerid is None:
            return None  # EasyEDA background rect / decorations carry no layerid
        return ROLE_UNKNOWN

    def _add(self, shape: Optional[Shape], role: str, layer_desc: str) -> None:
        if shape is None:
            return
        shape.role = role
        shape.source_layer = layer_desc
        # which physical copper side this geometry belongs to
        shape.side = getattr(self, "_current_side", "")
        shape.cut_index = self.options.cut_index_for(role)
        self.doc.shapes.append(shape)

    def _add_pathlike(self, p: PathShape, role: str, layer_desc: str,
                      filled: bool, stroke_present: bool) -> None:
        """Add a path/polyline/line, guaranteeing fill-layer shapes are closed.

        * Filled paths: SVG paints fills as if open subpaths were closed —
          make that explicit so LightBurn never drops them.
        * Stroked (unfilled) geometry destined for a fill-mode layer: the
          physical shape is the stroke outline (trace width) — convert to
          closed outlines / exact circles for zero-length pad dots.
        """
        cut_index = self.options.cut_index_for(role)
        if filled:
            for sp in p.subpaths:
                if len(sp.vertices) >= 3:
                    sp.closed = True
        elif (stroke_present and p.stroke_width_mm > 0
                and self.options.is_fill_layer(cut_index)):
            from ..core.stroker import stroke_to_closed_shapes
            converted = stroke_to_closed_shapes(p, p.stroke_width_mm)
            if converted:
                for shape in converted:
                    # distinguishes routed trace lines from solid pours when
                    # placing alignment marks (a scratch on a thin trace cuts
                    # the net; on a large pour it is harmless)
                    shape.from_stroke = True
                    self._add(shape, role, layer_desc)
                return
        self._add(p, role, layer_desc)

    # -- element walk ----------------------------------------------------------
    def walk(self, elem: ET.Element, m: Affine, ctx: dict) -> None:
        self.count += 1
        if self.progress and self.total and self.count % 200 == 0:
            self.progress(int(90 * self.count / self.total))
        tag = _local(elem.tag)
        if tag in ("style", "title", "desc", "metadata", "text", "tspan", "image",
                   "linearGradient", "radialGradient", "pattern", "clipPath", "mask",
                   "marker", "symbol", "filter"):
            return
        m = m @ parse_transform(elem.get("transform", ""))
        ctx = dict(ctx)
        if elem.get("layerid"):
            ctx["layerid"] = elem.get("layerid")
        if elem.get("c_partid"):
            ctx["partid"] = elem.get("c_partid")
            ctx.pop("via_circle_seen", None)
        ctx["fill"] = self._resolve_paint(elem, "fill", ctx)
        ctx["stroke"] = self._resolve_paint(elem, "stroke", ctx)
        ctx["stroke-width"] = _style_get(elem, "stroke-width", ctx.get("stroke-width"))

        if tag in ("svg", "g", "a"):
            for child in elem:
                self.walk(child, m, ctx)
            return
        if tag == "defs":
            return  # instantiated only via <use>
        if tag == "use":
            href = elem.get("href") or elem.get(_XLINK_NS + "href") or ""
            target = self.defs.get(href.lstrip("#"))
            if target is None:
                self.doc.warnings.append(f"<use> references missing id '{href}'")
                return
            x = float(elem.get("x", "0") or 0)
            y = float(elem.get("y", "0") or 0)
            self.walk(target, m @ Affine.translate(x, y), ctx)
            return

        role = self._classify(elem, ctx)
        if role is None:
            return
        layer_desc = (f"EasyEDA layer {ctx.get('layerid')}" if self.easyeda and
                      ctx.get("layerid") else "SVG")
        # 1 = top copper, 2 = bottom copper, 11 = multi-layer (both sides)
        self._current_side = {"1": "top", "2": "bottom",
                              "11": "both"}.get(ctx.get("layerid"), "")

        fill = ctx.get("fill")
        stroke = ctx.get("stroke")
        filled = fill != "none" and fill is not None or (fill is None and stroke in (None, "none"))
        # SVG default: fill=black when neither attribute exists.
        if fill is None and stroke is None:
            filled = True
        try:
            sw_user = float(ctx.get("stroke-width") or 1.0)
        except ValueError:
            sw_user = 1.0
        stroke_present = stroke not in (None, "none")
        # Stroke width in *user units*; PathShape.transform scales it to mm
        # exactly once together with the coordinates.
        sw = sw_user if stroke_present else 0.0

        if tag == "path":
            d = elem.get("d", "")
            if not d.strip():
                return
            sps = parse_path_data(d)
            p = PathShape(sps, filled=filled, stroke_width_mm=sw)
            p.transform(m)
            self._add_pathlike(p, role, layer_desc, filled, stroke_present)
        elif tag in ("polygon", "polyline"):
            nums = [float(v) for v in _NUM_RE.findall(elem.get("points", ""))]
            pts = list(zip(nums[0::2], nums[1::2]))
            if len(pts) < 2:
                return
            closed = tag == "polygon"
            if closed and len(pts) > 2 and pts[0] == pts[-1]:
                pts = pts[:-1]
            if not closed and len(pts) > 2 and pts[0] == pts[-1]:
                pts, closed = pts[:-1], True  # EasyEDA closes outlines this way
            p = PathShape.from_points(pts, closed)
            p.filled = filled and tag == "polygon"
            p.stroke_width_mm = sw
            p.transform(m)
            self._add_pathlike(p, role, layer_desc, p.filled, stroke_present)
        elif tag == "line":
            pts = [(float(elem.get("x1", "0")), float(elem.get("y1", "0"))),
                   (float(elem.get("x2", "0")), float(elem.get("y2", "0")))]
            p = PathShape.from_points(pts, False)
            p.stroke_width_mm = sw
            p.transform(m)
            self._add_pathlike(p, role, layer_desc, False, stroke_present)
        elif tag == "circle":
            r = float(elem.get("r", "0"))
            if r <= 0:
                return  # EasyEDA SMD pads carry zero-radius drill circles
            cx, cy = float(elem.get("cx", "0")), float(elem.get("cy", "0"))
            self._add(_ellipse_shape(cx, cy, r, r, m), role, layer_desc)
        elif tag == "ellipse":
            rx, ry = float(elem.get("rx", "0")), float(elem.get("ry", "0"))
            if rx <= 0 or ry <= 0:
                return
            cx, cy = float(elem.get("cx", "0")), float(elem.get("cy", "0"))
            self._add(_ellipse_shape(cx, cy, rx, ry, m), role, layer_desc)
        elif tag == "rect":
            w, h = float(elem.get("width", "0")), float(elem.get("height", "0"))
            if w <= 0 or h <= 0:
                return
            x, y = float(elem.get("x", "0")), float(elem.get("y", "0"))
            rx = elem.get("rx")
            ry = elem.get("ry")
            rxv = float(rx) if rx else (float(ry) if ry else 0.0)
            ryv = float(ry) if ry else rxv
            if rxv <= 0 and _is_conformal(m):
                rect = RectShape(x + w / 2, y + h / 2, w, h)
                rect.transform(m)
                self._add(rect, role, layer_desc)
            else:
                p = _rounded_rect_path(x, y, w, h, min(rxv, w / 2), min(ryv, h / 2))
                p.filled = filled
                p.stroke_width_mm = sw
                p.transform(m)
                self._add(p, role, layer_desc)
        else:
            self.doc.warnings.append(f"Skipped unsupported SVG element <{tag}>")


def _rounded_rect_path(x, y, w, h, rx, ry) -> PathShape:
    if rx <= 0 or ry <= 0:
        return PathShape.from_points(
            [(x, y), (x + w, y), (x + w, y + h), (x, y + h)], True)
    k = _KAPPA
    v: List[Vertex] = []
    # clockwise in y-down user space, starting on top edge after the corner
    v.append(Vertex((x + rx, y), c_in=(x + rx - k * rx, y)))
    v.append(Vertex((x + w - rx, y), c_out=(x + w - rx + k * rx, y)))
    v.append(Vertex((x + w, y + ry), c_in=(x + w, y + ry - k * ry)))
    v.append(Vertex((x + w, y + h - ry), c_out=(x + w, y + h - ry + k * ry)))
    v.append(Vertex((x + w - rx, y + h), c_in=(x + w - rx + k * rx, y + h)))
    v.append(Vertex((x + rx, y + h), c_out=(x + rx - k * rx, y + h)))
    v.append(Vertex((x, y + h - ry), c_in=(x, y + h - ry + k * ry)))
    v.append(Vertex((x, y + ry), c_out=(x, y + ry - k * ry)))
    return PathShape([SubPath(v, True)])


def _side_of(shape) -> str:
    return getattr(shape, "side", "")


def _invert_copper_layer(doc: Document, options: ImportOptions):
    """Replace individual trace fills with etch regions (board − copper).

    Matches the reference .lbrn2: the copper layer holds a board-sized
    boundary with traces/pads as holes, so LightBurn scans away the mask
    around the copper instead of burning the copper itself.

    Double-sided boards: traces on EasyEDA layer 1 (top) and layer 2 (bottom)
    get separate etch regions. The primary side stays in doc.shapes; the
    second side is stored (unmirrored, same coordinates) in doc.top_shapes
    together with its pads and an outline-check duplicate, ready for the
    mirrored side-B export. The raw parsed geometry is kept in
    doc.preview_shapes for the input preview.
    """
    traces_b = [s for s in doc.shapes if s.role == ROLE_TRACE]
    traces_t = [s for s in doc.shapes if s.role == ROLE_TRACE_TOP]
    outline = [s for s in doc.shapes if s.role == ROLE_OUTLINE]
    raw_copper = [s for s in doc.shapes
                  if s.role in (ROLE_TRACE, ROLE_TRACE_TOP, ROLE_PAD, ROLE_MASK)]
    if not traces_b and not traces_t:
        return raw_copper, []
    if not outline:
        doc.warnings.append(
            "No board outline found — the copper layer keeps direct trace fills "
            "(NOT inverted). Add a board outline in your EDA tool for correct "
            "etch polarity.")
        return raw_copper, []

    from ..core.boolean import compute_etch_region
    doc.preview_shapes = [s.clone() for s in doc.shapes]

    def pads_for(sides) -> list:
        return [s for s in doc.shapes if s.role in (ROLE_PAD, ROLE_MASK)
                and _side_of(s) in sides]

    def make_etch(traces, pads, label) -> Optional[PathShape]:
        subpaths = compute_etch_region(outline, traces + pads)
        if not subpaths:
            return None
        etch = PathShape(subpaths, cut_index=options.cut_index_for(ROLE_TRACE),
                         role=ROLE_TRACE, source_layer=label)
        etch.filled = True
        return etch

    # Primary side shown/edited in the app: bottom if it has traces, else top.
    double_sided = bool(traces_b) and bool(traces_t)
    primary_traces = traces_b if traces_b else traces_t
    primary_sides = ("bottom", "both", "") if traces_b else ("top", "both", "")
    primary_copper = primary_traces + pads_for(primary_sides)
    etch_primary = make_etch(primary_traces, pads_for(primary_sides),
                             "Copper etch region (board − traces/pads)")
    if etch_primary is None:
        doc.warnings.append("Copper etch region computation produced no geometry; "
                            "trace fills left as-is.")
        doc.preview_shapes = None
        return raw_copper, []

    if double_sided:
        etch_top = make_etch(traces_t, pads_for(("top", "both")),
                             "Top copper etch region (side B)")
        top_shapes = []
        if etch_top is not None:
            etch_top.role = ROLE_TRACE_TOP
            top_shapes.append(etch_top)
        for p in pads_for(("top", "both")):
            c = p.clone()
            c.cut_index = options.cut_index_for(ROLE_PAD)
            c.role = ROLE_PAD
            top_shapes.append(c)
        for o in outline:
            c = o.clone()
            c.role = ROLE_OUTLINE_CHECK
            c.cut_index = options.cut_index_for(ROLE_OUTLINE_CHECK)
            top_shapes.append(c)
        doc.top_shapes = top_shapes
        doc.warnings.append(
            "Double-sided board detected (top + bottom copper). Use "
            "File → Export Double-Sided to write the bottom file and the "
            "mirrored top file sharing the same alignment marks.")

    bb = BBoxOf(outline)
    doc.board_center_at_import = ((bb.min_x + bb.max_x) / 2.0,
                                  (bb.min_y + bb.max_y) / 2.0)

    drop = {ROLE_TRACE, ROLE_TRACE_TOP}
    doc.shapes = [s for s in doc.shapes if s.role not in drop]
    if double_sided:
        # top-only pads belong to the side-B file (they are in top_shapes);
        # left here they would open the mask on the bottom side
        doc.shapes = [s for s in doc.shapes
                      if not (s.role in (ROLE_PAD, ROLE_MASK) and _side_of(s) == "top")]
    doc.shapes.append(etch_primary)
    top_copper = (traces_t + pads_for(("top", "both"))) if double_sided else []
    return primary_copper, top_copper


def BBoxOf(shapes):
    from ..core.geometry import BBox
    bb = BBox()
    for s in shapes:
        bb.add_bbox(s.bbox())
    return bb


# Registration ticks: half-length scales with the board (1.5 % of its larger
# dimension, clamped) so small boards get small marks; the placement search
# keeps the inner half clear of any copper.
MARK_TICK_MIN_MM = 0.8
MARK_TICK_MAX_MM = 2.0
MARK_CLEARANCE_MM = 0.5   # required copper-free margin around the inner half
MARK_HALF_WIDTH_MM = 0.5  # half-width of the collision box around the line


def _tick_half_mm(bb) -> float:
    return min(max(0.015 * max(bb.width, bb.height), MARK_TICK_MIN_MM),
               MARK_TICK_MAX_MM)


def _add_alignment_marks(doc: Document, options: ImportOptions,
                         copper_bottom=None, copper_top=None) -> None:
    """Tick lines CROSSING the board edges on the 'mark' layer.

    One line per side, perpendicular to the edge, half inside / half outside
    the board. The first burn splits each tick across the board edge: the
    inner half marks the board, the outer half the backing — placing the
    board back so the halves line up restores the exact position.

    Each tick is auto-placed along its edge (starting from the midpoint,
    stepping sideways) so its inner half never overlaps copper — checked
    against the bottom copper and, for double-sided boards, against the top
    copper at the mirrored position the flipped board will occupy. If a
    whole edge has no copper-free spot, the tick is kept outward-only.
    """
    outline = [s for s in doc.shapes if s.role == ROLE_OUTLINE]
    if not outline:
        return
    bb = BBoxOf(outline)
    if not bb.valid():
        return

    from ..core.boolean import build_copper_union_scaled, rect_touches_copper

    def critical_only(shapes):
        """Trace lines and pads — the copper a mark must NEVER touch.
        Solid pours are excluded: they are the level-2 fallback for boards
        whose pour runs right up to the outline."""
        return [s for s in shapes
                if getattr(s, "from_stroke", False)
                or s.role in (ROLE_PAD, ROLE_MASK)]

    copper_bottom = copper_bottom or []
    copper_top = copper_top or []
    unions = [
        # (bottom union, top union, note-if-used)
        (build_copper_union_scaled(copper_bottom),
         build_copper_union_scaled(copper_top), ""),
        (build_copper_union_scaled(critical_only(copper_bottom)),
         build_copper_union_scaled(critical_only(copper_top)),
         "it may touch the ground pour (no trace/pad is crossed)"),
    ]

    t = _tick_half_mm(bb)
    w = MARK_HALF_WIDTH_MM
    clear = MARK_CLEARANCE_MM
    cx = (bb.min_x + bb.max_x) / 2.0
    cy = (bb.min_y + bb.max_y) / 2.0
    ci = options.cut_index_for(ROLE_MARK)

    # (edge point at offset u, inward unit normal)
    edges = [
        ("left",   lambda u: (bb.min_x, cy + u), (+1.0, 0.0)),
        ("right",  lambda u: (bb.max_x, cy + u), (-1.0, 0.0)),
        ("bottom", lambda u: (cx + u, bb.min_y), (0.0, +1.0)),
        ("top",    lambda u: (cx + u, bb.max_y), (0.0, -1.0)),
    ]

    def depth_is_free(union_b, union_t, px, py, nx, ny, depth) -> bool:
        """Is a tick inner-segment of this depth copper-free at (px,py)?"""
        ex = px + nx * (depth + clear)
        ey = py + ny * (depth + clear)
        if nx:
            box = (min(px, ex), py - w - clear, max(px, ex), py + w + clear)
        else:
            box = (px - w - clear, min(py, ey), px + w + clear, max(py, ey))
        if rect_touches_copper(union_b, *box):
            return False
        if union_t is not None:
            # after the left-right flip this bed spot meets the top copper
            # at the position mirrored about the board centre
            x0, y0, x1, y1 = box
            if rect_touches_copper(union_t, 2 * cx - x1, y0, 2 * cx - x0, y1):
                return False
        return True

    # boards often route copper right along their edges, so the inner half
    # shrinks to whatever gap exists; the outer half keeps full size
    depths = [t, 0.75 * t, 0.5 * t, max(0.3, 0.25 * t)]

    for name, at, (nx, ny) in edges:
        half_span = (bb.height if nx else bb.width) / 2.0
        limit = max(half_span - t - 0.5, 0.0)
        step = max(0.5, half_span / 50.0)
        offsets = [0.0]
        u = step
        while u <= limit:
            offsets.extend((u, -u))
            u += step

        best = None       # (depth, px, py) — deepest wins, midpoint first
        used_note = ""
        for union_b, union_t, note in unions:
            for off in offsets:
                px, py = at(off)
                for depth in depths:
                    if best is not None and depth <= best[0]:
                        break
                    if depth_is_free(union_b, union_t, px, py, nx, ny, depth):
                        best = (depth, px, py)
                        break
                if best is not None and best[0] >= t:
                    break
            if best is not None:
                used_note = note
                break

        if best is None:
            px, py = at(0.0)
            pts = [(px, py), (px - nx * t, py - ny * t)]  # outward-only
            doc.warnings.append(
                f"No copper-free spot on the {name} edge for an alignment "
                f"tick — placed outward-only at the edge midpoint.")
        else:
            depth, px, py = best
            pts = [(px - nx * t, py - ny * t), (px + nx * depth, py + ny * depth)]
            if used_note:
                doc.warnings.append(
                    f"Alignment tick on the {name} edge: {used_note}.")
        mark = PathShape.from_points(pts, False, cut_index=ci, role=ROLE_MARK,
                                     source_layer="Alignment mark (generated)")
        doc.shapes.append(mark)


def import_svg(path: str, options: ImportOptions, progress=None) -> Document:
    try:
        tree = ET.parse(path)
    except ET.ParseError as exc:
        raise ImporterError(f"Malformed SVG: {exc}") from exc
    except OSError as exc:
        raise ImporterError(f"Cannot open file: {exc}") from exc
    root = tree.getroot()
    if _local(root.tag) != "svg":
        raise ImporterError(f"Not an SVG document (root element <{root.tag}>)")

    doc = Document()
    doc.source_path = path

    # --- resolve real mm per user unit (never assume 1 unit = 1 mm) ----------
    vb_attr = root.get("viewBox")
    w_attr, h_attr = root.get("width"), root.get("height")
    if vb_attr:
        vb = [float(v) for v in _NUM_RE.findall(vb_attr)]
        if len(vb) != 4 or vb[2] <= 0 or vb[3] <= 0:
            raise ImporterError(f"Invalid viewBox: '{vb_attr}'")
    else:
        vb = None
    if w_attr and h_attr:
        try:
            w_mm = parse_svg_length(w_attr)
            h_mm = parse_svg_length(h_attr)
        except UnitError as exc:
            raise ImporterError(str(exc)) from exc
        if vb is None:
            # width/height only: user units are px mapped onto the given size
            try:
                w_units = parse_svg_length(w_attr, unitless_factor_mm=1.0)
                h_units = parse_svg_length(h_attr, unitless_factor_mm=1.0)
            except UnitError as exc:  # pragma: no cover
                raise ImporterError(str(exc)) from exc
            # If width had units, the user-unit count equals the CSS px size:
            vb = [0.0, 0.0, w_mm / MM_PER_PX, h_mm / MM_PER_PX]
            del w_units, h_units
        sx = w_mm / vb[2]
        sy = h_mm / vb[3]
        if abs(sx - sy) > 1e-9 * max(sx, sy):
            doc.warnings.append(
                f"Non-uniform SVG scale: {sx:.6f} mm/unit in X vs {sy:.6f} mm/unit in Y "
                f"(width/height vs viewBox). Both honoured exactly.")
    elif vb is not None:
        sx = sy = MM_PER_PX
        doc.warnings.append(
            "SVG has no width/height attributes; user units are treated as CSS px "
            f"(1 unit = {MM_PER_PX:.6f} mm per the SVG specification). "
            "Verify the imported dimensions.")
    else:
        raise ImporterError("SVG has neither width/height nor viewBox — "
                            "physical size cannot be determined.")

    # Page mapping, y-down -> y-up (see module docstring). Exact, no fitting.
    root_m = Affine(sx, 0.0, 0.0, -sy, -vb[0] * sx, (vb[1] + vb[3]) * sy)

    raw = ET.tostring(root, encoding="unicode")[:200000]
    easyeda = "c_partid" in raw or "gCurParts" in raw

    walker = _SvgWalker(root, doc, options, easyeda, progress)
    ctx = {"fill": None, "stroke": None, "stroke-width": None}
    for child in root:
        walker.walk(child, root_m, ctx)

    if easyeda:
        # outline → Outline Check duplicate, copper inversion, alignment marks
        # (SVG page coordinates are already positive: no move)
        from .pcb_finalize import finalize_board
        finalize_board(doc, options, positive=False)

    if not doc.shapes:
        raise ImporterError("No importable vector geometry found in the SVG.")
    if progress:
        progress(100)
    return doc
