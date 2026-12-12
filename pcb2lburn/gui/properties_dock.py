"""Bottom dock: numeric properties of the current selection.

Position is the selection bounding box's lower-left corner (mm, y-up world);
width/height scale about that corner; rotation is applied about the bbox
centre. All edits are exact and undoable.
"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox,
                               QHBoxLayout, QLabel, QWidget)

from ..core.template import ReferenceTemplate


def _spin(minimum=-100000.0, maximum=100000.0, decimals=3, step=0.1) -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(minimum, maximum)
    s.setDecimals(decimals)
    s.setSingleStep(step)
    s.setKeyboardTracking(False)
    s.setSuffix(" mm")
    s.setMinimumWidth(110)
    return s


class PropertiesDock(QWidget):
    moveRequested = Signal(float, float)         # new bbox min x, y
    sizeRequested = Signal(float, float, bool)   # new w, h, aspect_locked
    rotateRequested = Signal(float)              # relative angle (deg)
    layerRequested = Signal(int)                 # cut index

    def __init__(self, template: ReferenceTemplate) -> None:
        super().__init__()
        self.template = template
        self._updating = False
        self._bbox = None

        self.x = _spin()
        self.y = _spin()
        self.w = _spin(minimum=0.001)
        self.h = _spin(minimum=0.001)
        self.aspect = QCheckBox("Lock aspect")
        self.aspect.setChecked(True)
        self.rot = QDoubleSpinBox()
        self.rot.setRange(-360.0, 360.0)
        self.rot.setDecimals(2)
        self.rot.setSuffix(" °")
        self.rot.setKeyboardTracking(False)
        self.rot.setToolTip("Rotate selection by this angle (applied once)")
        self.layer = QComboBox()
        for cs in template.cut_settings:
            self.layer.addItem(f"{cs.index}: {cs.name}", cs.index)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        for label, widget in (("X", self.x), ("Y", self.y), ("W", self.w),
                              ("H", self.h)):
            lay.addWidget(QLabel(label))
            lay.addWidget(widget)
        lay.addWidget(self.aspect)
        lay.addWidget(QLabel("Rotate"))
        lay.addWidget(self.rot)
        lay.addWidget(QLabel("Layer"))
        lay.addWidget(self.layer)
        lay.addStretch(1)

        self.x.valueChanged.connect(self._emit_move)
        self.y.valueChanged.connect(self._emit_move)
        self.w.valueChanged.connect(lambda v: self._emit_size(True))
        self.h.valueChanged.connect(lambda v: self._emit_size(False))
        self.rot.editingFinished.connect(self._emit_rotate)
        self.layer.activated.connect(
            lambda i: None if self._updating else
            self.layerRequested.emit(self.layer.itemData(i)))
        self.set_selection(None, None)

    # ------------------------------------------------------------------
    def set_selection(self, bbox, cut_index) -> None:
        self._updating = True
        self._bbox = bbox
        enabled = bbox is not None
        for wdg in (self.x, self.y, self.w, self.h, self.rot, self.layer,
                    self.aspect):
            wdg.setEnabled(enabled)
        if bbox is not None:
            self.x.setValue(bbox.min_x)
            self.y.setValue(bbox.min_y)
            self.w.setValue(max(bbox.width, 0.001))
            self.h.setValue(max(bbox.height, 0.001))
            self.rot.setValue(0.0)
            if cut_index is not None:
                idx = self.layer.findData(cut_index)
                self.layer.setCurrentIndex(idx if idx >= 0 else 0)
            else:
                self.layer.setCurrentIndex(-1)
        self._updating = False

    def _emit_move(self) -> None:
        if not self._updating and self._bbox is not None:
            self.moveRequested.emit(self.x.value(), self.y.value())

    def _emit_size(self, width_changed: bool) -> None:
        if self._updating or self._bbox is None:
            return
        w, h = self.w.value(), self.h.value()
        if self.aspect.isChecked() and self._bbox.width > 0 and self._bbox.height > 0:
            ratio = self._bbox.height / self._bbox.width
            self._updating = True
            if width_changed:
                h = w * ratio
                self.h.setValue(h)
            else:
                w = h / ratio
                self.w.setValue(w)
            self._updating = False
        self.sizeRequested.emit(w, h, self.aspect.isChecked())

    def _emit_rotate(self) -> None:
        if self._updating or self._bbox is None:
            return
        angle = self.rot.value()
        if abs(angle) > 1e-9:
            self.rotateRequested.emit(angle)
            self._updating = True
            self.rot.setValue(0.0)
            self._updating = False
