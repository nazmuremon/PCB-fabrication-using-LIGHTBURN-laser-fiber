"""Graphics items bound to model shapes.

Scene coordinates == model coordinates (mm, y-up). Views apply a y-flip, so
no coordinate juggling happens here.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QPainterPath, QPen, QTransform
from PySide6.QtWidgets import QGraphicsPathItem

from ..core.geometry import EllipseShape, PathShape, RectShape, Shape


def shape_to_painter_path(shape: Shape) -> QPainterPath:
    path = QPainterPath()
    path.setFillRule(Qt.OddEvenFill)
    if isinstance(shape, PathShape):
        for sp in shape.subpaths:
            if not sp.vertices:
                continue
            path.moveTo(*sp.vertices[0].pt)
            for v0, v1 in sp.segments():
                if v0.c_out is None and v1.c_in is None:
                    path.lineTo(*v1.pt)
                else:
                    c1 = v0.c_out if v0.c_out is not None else v0.pt
                    c2 = v1.c_in if v1.c_in is not None else v1.pt
                    path.cubicTo(QPointF(*c1), QPointF(*c2), QPointF(*v1.pt))
            if sp.closed:
                path.closeSubpath()
    elif isinstance(shape, EllipseShape):
        p = QPainterPath()
        p.addEllipse(QRectF(-shape.rx, -shape.ry, 2 * shape.rx, 2 * shape.ry))
        t = QTransform()
        t.translate(shape.cx, shape.cy)
        t.rotate(shape.rotation)
        path = t.map(p)
    elif isinstance(shape, RectShape):
        p = QPainterPath()
        if shape.corner_radius > 0:
            p.addRoundedRect(QRectF(-shape.w / 2, -shape.h / 2, shape.w, shape.h),
                             shape.corner_radius, shape.corner_radius)
        else:
            p.addRect(QRectF(-shape.w / 2, -shape.h / 2, shape.w, shape.h))
        t = QTransform()
        t.translate(shape.cx, shape.cy)
        t.rotate(shape.rotation)
        path = t.map(p)
    return path


class ShapeItem(QGraphicsPathItem):
    """One model shape on a canvas.

    editable=True (output canvas): selectable + movable.
    editable=False (input preview): static.
    """

    def __init__(self, shape: Shape, color: QColor, fill: bool,
                 editable: bool, stroke_width_mm: float = 0.0) -> None:
        super().__init__()
        self.shape_id = shape.id
        self._color = QColor(color)
        self._fill = fill
        self._stroke_w = stroke_width_mm
        self.setPath(shape_to_painter_path(shape))
        if editable:
            self.setFlag(QGraphicsPathItem.ItemIsSelectable, True)
            self.setFlag(QGraphicsPathItem.ItemIsMovable, True)
        self.refresh_style()

    def refresh_style(self, selected_color: QColor | None = None) -> None:
        pen = QPen(self._color)
        pen.setWidthF(self._stroke_w if self._stroke_w > 0 else 0.0)
        if self._stroke_w <= 0:
            pen.setCosmetic(True)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        self.setPen(pen)
        if self._fill:
            c = QColor(self._color)
            c.setAlpha(150)
            self.setBrush(c)
        else:
            self.setBrush(Qt.NoBrush)

    def set_color(self, color: QColor) -> None:
        self._color = QColor(color)
        self.refresh_style()

    def sync_from(self, shape: Shape) -> None:
        """Re-read geometry from the model (after an edit command)."""
        self.setPos(0, 0)
        self.setPath(shape_to_painter_path(shape))

    def paint(self, painter, option, widget=None):
        # strip Qt's dashed selection rect; selection look is our own pen change
        from PySide6.QtWidgets import QStyle
        opt = option
        selected = bool(opt.state & QStyle.State_Selected)
        opt.state = opt.state & ~QStyle.State_Selected
        if selected:
            from . import theme
            pen = QPen(QColor(theme.current()["selection"]))
            pen.setWidthF(self._stroke_w if self._stroke_w > 0 else 0.0)
            if self._stroke_w <= 0:
                pen.setCosmetic(True)
            painter.setPen(pen)
            if self._fill:
                c = QColor(theme.current()["selection"])
                c.setAlpha(150)
                painter.setBrush(c)
            painter.drawPath(self.path())
        else:
            super().paint(painter, opt, widget)
