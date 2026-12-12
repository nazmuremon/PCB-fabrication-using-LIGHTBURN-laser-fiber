"""Selection overlay: bounding box + 4 draggable corner scale handles.

Dragging a corner shows a live outline preview; the exact scale command is
pushed on release (about the opposite corner), honouring the aspect-lock
toggle in the Properties dock.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPen
from PySide6.QtWidgets import QGraphicsItem

from . import theme

HANDLE_PX = 8.0


class SelectionOverlay(QGraphicsItem):
    def __init__(self, window) -> None:
        super().__init__()
        self.window = window
        self.setZValue(1e6)
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self._bbox = None            # core BBox of selection
        self._drag_corner = None     # 0..3 while dragging
        self._drag_scale = (1.0, 1.0)
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations, False)

    # ------------------------------------------------------------------
    def refresh(self) -> None:
        self.prepareGeometryChange()
        self._bbox = self.window.selection_bbox()
        self.update()

    def _zoom(self) -> float:
        views = self.scene().views() if self.scene() else []
        return views[0].zoom_px_per_mm() if views else 4.0

    def _handle_size(self) -> float:
        return HANDLE_PX / max(self._zoom(), 1e-6)

    def _corners(self):
        bb = self._bbox
        return [QPointF(bb.min_x, bb.min_y), QPointF(bb.max_x, bb.min_y),
                QPointF(bb.max_x, bb.max_y), QPointF(bb.min_x, bb.max_y)]

    def boundingRect(self) -> QRectF:
        if self._bbox is None:
            return QRectF()
        h = self._handle_size() * 3
        return QRectF(self._bbox.min_x - h, self._bbox.min_y - h,
                      self._bbox.width + 2 * h, self._bbox.height + 2 * h)

    def paint(self, painter, option, widget=None) -> None:
        if self._bbox is None:
            return
        col = QColor(theme.current()["selection"])
        pen = QPen(col)
        pen.setCosmetic(True)
        pen.setStyle(Qt.DashLine)
        painter.setPen(pen)
        rect = QRectF(self._bbox.min_x, self._bbox.min_y,
                      self._bbox.width, self._bbox.height)
        if self._drag_corner is not None:
            sx, sy = self._drag_scale
            fx, fy = self._fixed_point()
            preview = QRectF(fx + (rect.left() - fx) * sx, fy + (rect.top() - fy) * sy,
                             rect.width() * sx, rect.height() * sy)
            painter.drawRect(preview.normalized())
        else:
            painter.drawRect(rect)
        pen.setStyle(Qt.SolidLine)
        painter.setPen(pen)
        painter.setBrush(col)
        s = self._handle_size()
        for c in self._corners():
            painter.drawRect(QRectF(c.x() - s / 2, c.y() - s / 2, s, s))

    # ------------------------------------------------------------------
    def _corner_at(self, pos: QPointF):
        if self._bbox is None:
            return None
        s = self._handle_size() * 1.6
        for i, c in enumerate(self._corners()):
            if abs(pos.x() - c.x()) <= s and abs(pos.y() - c.y()) <= s:
                return i
        return None

    def _fixed_point(self):
        # opposite corner of the dragged one
        bb = self._bbox
        opp = {0: (bb.max_x, bb.max_y), 1: (bb.min_x, bb.max_y),
               2: (bb.min_x, bb.min_y), 3: (bb.max_x, bb.min_y)}
        return opp[self._drag_corner]

    def mousePressEvent(self, event) -> None:
        corner = self._corner_at(event.pos())
        if corner is None or self._bbox is None or self._bbox.width < 1e-9 \
                or self._bbox.height < 1e-9:
            event.ignore()
            return
        self._drag_corner = corner
        self._drag_scale = (1.0, 1.0)
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_corner is None:
            return
        fx, fy = self._fixed_point()
        start = self._corners()[self._drag_corner]
        denx, deny = start.x() - fx, start.y() - fy
        if abs(denx) < 1e-12 or abs(deny) < 1e-12:
            return
        sx = (event.pos().x() - fx) / denx
        sy = (event.pos().y() - fy) / deny
        sx, sy = max(sx, 0.01), max(sy, 0.01)
        if self.window.properties.aspect.isChecked():
            s = max(sx, sy)
            sx = sy = s
        self._drag_scale = (sx, sy)
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_corner is None:
            return
        sx, sy = self._drag_scale
        fx, fy = self._fixed_point()
        self._drag_corner = None
        if abs(sx - 1.0) > 1e-9 or abs(sy - 1.0) > 1e-9:
            self.window.apply_corner_scale(sx, sy, fx, fy)
        self.update()
        event.accept()
