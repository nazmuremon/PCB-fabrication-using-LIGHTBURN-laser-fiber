"""Stroke -> closed outline conversion.

LightBurn removes open shapes on fill-mode (Scan/Offset) layers. EDA exports
draw traces and some pads as *stroked* open polylines whose stroke width is
the copper width, so the physically correct closed shape is the stroke's
outline (round caps/joins — what every EDA tool uses, and what the reference
.lbrn2's trace shapes look like).

Zero-length "dot" strokes (EasyEDA round pads) become exact circles; anything
else goes through Qt's QPainterPathStroker, which emits native bezier arcs
for the round caps/joins (no polyline flattening of the result).
"""
from __future__ import annotations

from typing import List

from .geometry import EllipseShape, PathShape, SubPath, Vertex

_DOT_TOL = 1e-9


def _subpath_is_dot(sp: SubPath) -> bool:
    """All vertices at (numerically) the same point, no curve controls."""
    if not sp.vertices:
        return False
    x0, y0 = sp.vertices[0].pt
    for v in sp.vertices:
        if (abs(v.pt[0] - x0) > _DOT_TOL or abs(v.pt[1] - y0) > _DOT_TOL
                or v.c_in is not None or v.c_out is not None):
            return False
    return True


def _qpath_from_subpaths(subpaths) -> "QPainterPath":
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QPainterPath

    qp = QPainterPath()
    for sp in subpaths:
        if len(sp.vertices) < 2:
            continue
        qp.moveTo(QPointF(*sp.vertices[0].pt))
        n = len(sp.vertices)
        seg_count = n if sp.closed else n - 1
        for i in range(seg_count):
            v0, v1 = sp.vertices[i], sp.vertices[(i + 1) % n]
            if v0.c_out is None and v1.c_in is None:
                qp.lineTo(QPointF(*v1.pt))
            else:
                c1 = v0.c_out if v0.c_out is not None else v0.pt
                c2 = v1.c_in if v1.c_in is not None else v1.pt
                qp.cubicTo(QPointF(*c1), QPointF(*c2), QPointF(*v1.pt))
        if sp.closed:
            qp.closeSubpath()
    return qp


def _subpaths_from_qpath(qp) -> List[SubPath]:
    from PySide6.QtGui import QPainterPath

    subpaths: List[SubPath] = []
    cur: SubPath | None = None
    i = 0
    n = qp.elementCount()
    while i < n:
        el = qp.elementAt(i)
        if el.type == QPainterPath.ElementType.MoveToElement:
            cur = SubPath([Vertex((el.x, el.y))], False)
            subpaths.append(cur)
            i += 1
        elif el.type == QPainterPath.ElementType.LineToElement:
            cur.vertices.append(Vertex((el.x, el.y)))
            i += 1
        elif el.type == QPainterPath.ElementType.CurveToElement:
            c1 = (el.x, el.y)
            d1 = qp.elementAt(i + 1)
            d2 = qp.elementAt(i + 2)
            cur.vertices[-1].c_out = c1
            cur.vertices.append(Vertex((d2.x, d2.y), c_in=(d1.x, d1.y)))
            i += 3
        else:  # pragma: no cover
            i += 1
    # Stroke outlines are loops by construction: merge duplicated end vertex
    # and mark closed.
    for sp in subpaths:
        if len(sp.vertices) > 2:
            f, l = sp.vertices[0], sp.vertices[-1]
            if (abs(f.pt[0] - l.pt[0]) < 1e-9 and abs(f.pt[1] - l.pt[1]) < 1e-9):
                f.c_in = l.c_in
                sp.vertices.pop()
        sp.closed = True
    return [sp for sp in subpaths if len(sp.vertices) >= 2]


def stroke_to_closed_shapes(path: PathShape, width_mm: float) -> List:
    """Convert a stroked path (mm coordinates) to closed filled shapes.

    Returns EllipseShape for zero-length dot subpaths, plus one filled
    PathShape holding the stroke outline of everything else.
    """
    out: List = []
    r = width_mm / 2.0
    rest = []
    for sp in path.subpaths:
        if _subpath_is_dot(sp):
            cx, cy = sp.vertices[0].pt
            out.append(EllipseShape(cx, cy, r, r, cut_index=path.cut_index,
                                    role=path.role, source_layer=path.source_layer))
        elif len(sp.vertices) >= 2:
            rest.append(sp)
    if rest:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QPainterPathStroker

        stroker = QPainterPathStroker()
        stroker.setWidth(width_mm)
        stroker.setCapStyle(Qt.RoundCap)
        stroker.setJoinStyle(Qt.RoundJoin)
        stroker.setCurveThreshold(0.002)  # mm — flattening accuracy for curved input
        outline = stroker.createStroke(_qpath_from_subpaths(rest))
        sps = _subpaths_from_qpath(outline)
        if sps:
            shape = PathShape(sps, cut_index=path.cut_index, role=path.role,
                              source_layer=path.source_layer)
            shape.filled = True
            out.append(shape)
    return out
