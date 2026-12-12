"""Layers dock: LightBurn layers exactly as they will be exported.

Parameter values come from the reference template and are read-only unless
the user explicitly unlocks them (with a warning). Visibility toggles affect
the output preview only; 'Assign selection' reassigns shapes via undo command.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QHeaderView,
                               QLabel, QMessageBox, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ..core.template import ReferenceTemplate, layer_color

_EDITABLE_TAGS = ("speed", "maxPower", "minPower", "numPasses", "globalRepeat",
                  "interval")


class LayersDock(QWidget):
    visibilityChanged = Signal(int, bool)      # cut_index, visible
    assignRequested = Signal(int)              # cut_index
    settingsEdited = Signal()

    def __init__(self, template: ReferenceTemplate) -> None:
        super().__init__()
        self.template = template
        self._building = False

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["", "#", "Name", "Mode", "Speed", "Power", "Passes"])
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        for c in (0, 1, 3, 4, 5, 6):
            self.table.horizontalHeader().setSectionResizeMode(
                c, QHeaderView.ResizeToContents)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.itemChanged.connect(self._on_item_changed)

        self.unlock = QCheckBox("Unlock reference settings")
        self.unlock.toggled.connect(self._on_unlock)

        self.assign_combo = QComboBox()
        assign_btn = QPushButton("Assign selection")
        assign_btn.clicked.connect(
            lambda: self.assignRequested.emit(self.assign_combo.currentData()))
        assign_row = QHBoxLayout()
        assign_row.addWidget(QLabel("To layer:"))
        assign_row.addWidget(self.assign_combo, 1)
        assign_row.addWidget(assign_btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addWidget(self.table, 1)
        lay.addLayout(assign_row)
        lay.addWidget(self.unlock)
        self.rebuild()

    # ------------------------------------------------------------------
    def rebuild(self) -> None:
        self._building = True
        css = self.template.cut_settings
        self.table.setRowCount(len(css))
        self.assign_combo.clear()
        for row, cs in enumerate(css):
            color = layer_color(cs.index)

            vis = QTableWidgetItem()
            vis.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            vis.setCheckState(Qt.Checked)
            vis.setToolTip("Show/hide layer in the output preview")
            self.table.setItem(row, 0, vis)

            idx = QTableWidgetItem(str(cs.index))
            idx.setFlags(Qt.ItemIsEnabled)
            idx.setBackground(QColor(color))
            idx.setForeground(QColor("#000000") if QColor(color).lightness() > 110
                              else QColor("#ffffff"))
            self.table.setItem(row, 1, idx)

            name = QTableWidgetItem(cs.name)
            name.setFlags(Qt.ItemIsEnabled)
            self.table.setItem(row, 2, name)

            mode = QTableWidgetItem(cs.type)
            mode.setFlags(Qt.ItemIsEnabled)
            self.table.setItem(row, 3, mode)

            for col, tag in ((4, "speed"), (5, "maxPower")):
                it = QTableWidgetItem(cs.get(tag, "—"))
                it.setFlags(Qt.ItemIsEnabled)
                self.table.setItem(row, col, it)
            passes = cs.get("numPasses") or cs.get("globalRepeat") or "1"
            it = QTableWidgetItem(passes)
            it.setFlags(Qt.ItemIsEnabled)
            self.table.setItem(row, 6, it)

            self.assign_combo.addItem(f"{cs.index}: {cs.name}", cs.index)
        self._building = False

    def _on_unlock(self, on: bool) -> None:
        if on:
            ans = QMessageBox.warning(
                self, "Unlock reference settings",
                "Layer parameters (speed/power/passes/interval) are copied "
                "verbatim from the reference file. Editing them means the "
                "exported .lbrn2 will no longer match the reference.\n\n"
                "Unlock anyway?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if ans != QMessageBox.Yes:
                self.unlock.setChecked(False)
                return
        self._building = True
        for row in range(self.table.rowCount()):
            for col in (4, 5, 6):
                it = self.table.item(row, col)
                flags = it.flags()
                if on:
                    it.setFlags(flags | Qt.ItemIsEditable)
                else:
                    it.setFlags(flags & ~Qt.ItemIsEditable)
        self._building = False

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if self._building:
            return
        row, col = item.row(), item.column()
        if col == 0:
            cs = self.template.cut_settings[row]
            self.visibilityChanged.emit(cs.index,
                                        item.checkState() == Qt.Checked)
            return
        if col not in (4, 5, 6):
            return
        cs = self.template.cut_settings[row]
        text = item.text().strip()
        try:
            float(text)
        except ValueError:
            self._building = True
            if col == 4:
                item.setText(cs.get("speed", "1"))
            elif col == 5:
                item.setText(cs.get("maxPower", "1"))
            else:
                item.setText(cs.get("numPasses") or cs.get("globalRepeat") or "1")
            self._building = False
            return
        if col == 4:
            cs.set("speed", text)
        elif col == 5:
            cs.set("maxPower", text)
        else:
            # write whichever pass mechanism this layer already uses
            if cs.get("numPasses"):
                cs.set("numPasses", text)
            else:
                cs.set("globalRepeat", text)
        self.settingsEdited.emit()

    def visible_indices(self) -> set:
        out = set()
        for row in range(self.table.rowCount()):
            if self.table.item(row, 0).checkState() == Qt.Checked:
                out.add(self.template.cut_settings[row].index)
        return out
