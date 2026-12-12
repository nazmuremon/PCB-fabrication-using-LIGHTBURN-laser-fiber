"""Canvas: QGraphicsView with mm grid, rulers, zoom/pan, measure overlay.

Scene units are mm (y-up); the view applies scale(z, -z). Rulers are separate
widgets kept in sync with the view transform.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (QGraphicsScene, QGraphicsView, QGridLayout,
                               QWidget)

from . import theme

RULER_PX = 24
MIN_ZOOM = 0.05   # px per mm
MAX_ZOOM = 5000.0


class CanvasView(QGraphicsView):
    viewChanged = Signal()            # zoom or scroll changed
    cursorMoved = Signal(float, float)
    measureUpdated = Signal(float, object, object)  # distance mm, p1, p2 (QPointF|None)
    editReleased = Signal()           # mouse released after moving items
    arrowNudged = Signal(float, float)  # dx, dy in mm (selection move request)
    discPlaced = Signal(float, float)   # add-spot tool click (scene mm)

    def __init__(self, scene: QGraphicsScene, editable: bool) -> None:
        super().__init__(scene)
        self.editable = editable
        self.setRenderHints(QPainter.Antialiasing)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setDragMode(QGraphicsView.RubberBandDrag if editable
                         else QGraphicsView.NoDrag)
        self.setMouseTracking(True)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.grid_visible = True
        self.measure_mode = False
        self.add_disc_mode = False
        self._measure_p1: QPointF | None = None
        self._measure_p2: QPointF | None = None
        self._panning = False
        self._pan_start = QPoint()
        self._moved_any = False
        self.scale(4.0, -4.0)  # initial: 4 px per mm, y-up

    # -- zoom -----------------------------------------------------------------
    def zoom_px_per_mm(self) -> float:
        return abs(self.transform().m11())

    def set_zoom(self, px_per_mm: float, anchor_scene: QPointF | None = None) -> None:
        px_per_mm = max(MIN_ZOOM, min(MAX_ZOOM, px_per_mm))
        cur = self.zoom_px_per_mm()
        if cur > 0:
            f = px_per_mm / cur
            self.scale(f, f)
        self.viewChanged.emit()

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y()
        if delta == 0:
            return
        factor = 1.25 if delta > 0 else 0.8
        new = self.zoom_px_per_mm() * factor
        if MIN_ZOOM <= new <= MAX_ZOOM:
            self.scale(factor, factor)
            self.viewChanged.emit()

    def zoom_in(self) -> None:
        self.scale(1.25, 1.25)
        self.viewChanged.emit()

    def zoom_out(self) -> None:
        self.scale(0.8, 0.8)
        self.viewChanged.emit()

    def zoom_fit(self) -> None:
        rect = self.scene().itemsBoundingRect()
        if rect.isEmpty():
            return
        m = max(rect.width(), rect.height()) * 0.05
        self.fitInView(rect.adjusted(-m, -m, m, m), Qt.KeepAspectRatio)
        self.viewChanged.emit()

    # -- pan ------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MiddleButton or (
                event.button() == Qt.LeftButton
                and event.modifiers() & Qt.AltModifier):
            self._panning = True
            self._pan_start = event.position().toPoint()
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        if self.measure_mode and event.button() == Qt.LeftButton:
            p = self.mapToScene(event.position().toPoint())
            if self._measure_p1 is None or self._measure_p2 is not None:
                self._measure_p1, self._measure_p2 = p, None
            else:
                self._measure_p2 = p
                d = math.hypot(p.x() - self._measure_p1.x(),
                               p.y() - self._measure_p1.y())
                self.measureUpdated.emit(d, self._measure_p1, self._measure_p2)
            self.viewport().update()
            event.accept()
            return
        if self.add_disc_mode and event.button() == Qt.LeftButton:
            p = self.mapToScene(event.position().toPoint())
            self.discPlaced.emit(p.x(), p.y())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position().toPoint()
        sp = self.mapToScene(pos)
        self.cursorMoved.emit(sp.x(), sp.y())
        if self._panning:
            delta = pos - self._pan_start
            self._pan_start = pos
            self.horizontalScrollBar().setValue(
                self.horizontalScrollBar().value() - delta.x())
            self.verticalScrollBar().setValue(
                self.verticalScrollBar().value() - delta.y())
            self.viewChanged.emit()
            event.accept()
            return
        if self.measure_mode and self._measure_p1 is not None and self._measure_p2 is None:
            self.viewport().update()
        if event.buttons() & Qt.LeftButton and self.editable:
            self._moved_any = True
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._panning:
            self._panning = False
            self.setCursor(Qt.ArrowCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)
        if self.editable and self._moved_any and event.button() == Qt.LeftButton:
            self._moved_any = False
            self.editReleased.emit()

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        super().scrollContentsBy(dx, dy)
        self.viewChanged.emit()

    def keyPressEvent(self, event) -> None:
        # Arrow keys nudge the selection (1 mm, Shift = 0.1 mm) instead of
        # scrolling, whenever something is selected on an editable canvas.
        if self.editable and self.scene() and self.scene().selectedItems():
            step = 0.1 if event.modifiers() & Qt.ShiftModifier else 1.0
            moves = {Qt.Key_Left: (-step, 0.0), Qt.Key_Right: (step, 0.0),
                     Qt.Key_Up: (0.0, step), Qt.Key_Down: (0.0, -step)}
            if event.key() in moves:
                self.arrowNudged.emit(*moves[event.key()])
                event.accept()
                return
        super().keyPressEvent(event)

    def set_measure_mode(self, on: bool) -> None:
        self.measure_mode = on
        if on:
            self.add_disc_mode = False
        if not on:
            self._measure_p1 = self._measure_p2 = None
            self.measureUpdated.emit(0.0, None, None)
        self._update_tool_cursor()

    def set_add_disc_mode(self, on: bool) -> None:
        self.add_disc_mode = on
        if on:
            self.measure_mode = False
            self._measure_p1 = self._measure_p2 = None
        self._update_tool_cursor()

    def _update_tool_cursor(self) -> None:
        tool_active = self.measure_mode or self.add_disc_mode
        self.setCursor(Qt.CrossCursor if tool_active else Qt.ArrowCursor)
        self.setDragMode(QGraphicsView.NoDrag if tool_active or not self.editable
                         else QGraphicsView.RubberBandDrag)
        self.viewport().update()

    # -- background grid --------------------------------------------------------
    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        col = theme.current()
        painter.fillRect(rect, QColor(col["canvas_bg"]))
        if not self.grid_visible:
            return
        z = self.zoom_px_per_mm()
        if z <= 0:
            return
        step = 1.0
        while step * z < 6:
            step *= 10
        minor, major = step, step * 10

        def draw_lines(spacing: float, color: QColor) -> None:
            pen = QPen(color)
            pen.setCosmetic(True)
            painter.setPen(pen)
            x = math.floor(rect.left() / spacing) * spacing
            while x <= rect.right():
                painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
                x += spacing
            y = math.floor(rect.top() / spacing) * spacing
            while y <= rect.bottom():
                painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
                y += spacing

        if minor * z >= 6:
            draw_lines(minor, QColor(col["grid_minor"]))
        draw_lines(major, QColor(col["grid_major"]))
        axis = QPen(QColor(col["grid_axis"]))
        axis.setCosmetic(True)
        axis.setWidth(2)
        painter.setPen(axis)
        painter.drawLine(QPointF(rect.left(), 0), QPointF(rect.right(), 0))
        painter.drawLine(QPointF(0, rect.top()), QPointF(0, rect.bottom()))

    # -- measure overlay ---------------------------------------------------------
    def drawForeground(self, painter: QPainter, rect: QRectF) -> None:
        if not self.measure_mode or self._measure_p1 is None:
            return
        p1 = self._measure_p1
        p2 = self._measure_p2
        if p2 is None:
            gp = self.viewport().mapFromGlobal(self.cursor().pos())
            p2 = self.mapToScene(gp)
        col = QColor(theme.current()["measure"])
        pen = QPen(col)
        pen.setCosmetic(True)
        pen.setWidth(2)
        painter.setPen(pen)
        painter.drawLine(p1, p2)
        r = 3.0 / self.zoom_px_per_mm()
        painter.drawEllipse(p1, r, r)
        painter.drawEllipse(p2, r, r)
        d = math.hypot(p2.x() - p1.x(), p2.y() - p1.y())
        mid = (p1 + p2) / 2
        painter.save()
        painter.translate(mid)
        z = self.zoom_px_per_mm()
        painter.scale(1.0 / z, -1.0 / z)
        f = QFont()
        f.setPointSizeF(10)
        painter.setFont(f)
        text = f"{d:.3f} mm"
        painter.drawText(QPointF(8, -8), text)
        painter.restore()


class RulerWidget(QWidget):
    """mm ruler along one edge of a CanvasView."""

    def __init__(self, view: CanvasView, horizontal: bool) -> None:
        super().__init__()
        self.view = view
        self.horizontal = horizontal
        if horizontal:
            self.setFixedHeight(RULER_PX)
        else:
            self.setFixedWidth(RULER_PX)
        view.viewChanged.connect(self.update)

    def paintEvent(self, event) -> None:
        col = theme.current()
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(col["ruler_bg"]))
        painter.setPen(QColor(col["ruler_fg"]))
        f = QFont()
        f.setPointSizeF(7)
        painter.setFont(f)
        z = self.view.zoom_px_per_mm()
        if z <= 0:
            return
        step = 1.0
        while step * z < 40:
            step *= (10 if (step * z < 4) else (2 if step * z < 20 else 2.5))
        # ticks at 'step' mm; sub-ticks at step/5
        vp = self.view.viewport()
        if self.horizontal:
            left = self.view.mapToScene(QPoint(0, 0)).x()
            right = self.view.mapToScene(QPoint(vp.width(), 0)).x()
            start = math.floor(left / step) * step
            v = start
            while v <= right:
                x = self.view.mapFromScene(QPointF(v, 0)).x()
                painter.drawLine(x, self.height() - 8, x, self.height())
                painter.drawText(x + 2, self.height() - 10, f"{v:g}")
                sub = step / 5
                for k in range(1, 5):
                    xs = self.view.mapFromScene(QPointF(v + k * sub, 0)).x()
                    painter.drawLine(xs, self.height() - 4, xs, self.height())
                v += step
        else:
            top = self.view.mapToScene(QPoint(0, 0)).y()
            bottom = self.view.mapToScene(QPoint(0, vp.height())).y()
            lo, hi = min(top, bottom), max(top, bottom)
            start = math.floor(lo / step) * step
            v = start
            while v <= hi:
                y = self.view.mapFromScene(QPointF(0, v)).y()
                painter.drawLine(self.width() - 8, y, self.width(), y)
                painter.save()
                painter.translate(self.width() - 10, y - 2)
                painter.rotate(-90)
                painter.drawText(0, 0, f"{v:g}")
                painter.restore()
                sub = step / 5
                for k in range(1, 5):
                    ys = self.view.mapFromScene(QPointF(0, v + k * sub)).y()
                    painter.drawLine(self.width() - 4, ys, self.width(), ys)
                v += step


class CanvasPanel(QWidget):
    """View + two rulers + corner box, arranged in a grid."""

    def __init__(self, scene: QGraphicsScene, editable: bool) -> None:
        super().__init__()
        self.view = CanvasView(scene, editable)
        self.h_ruler = RulerWidget(self.view, True)
        self.v_ruler = RulerWidget(self.view, False)
        corner = QWidget()
        corner.setFixedSize(RULER_PX, RULER_PX)
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(corner, 0, 0)
        layout.addWidget(self.h_ruler, 0, 1)
        layout.addWidget(self.v_ruler, 1, 0)
        layout.addWidget(self.view, 1, 1)

    def set_rulers_visible(self, on: bool) -> None:
        self.h_ruler.setVisible(on)
        self.v_ruler.setVisible(on)
