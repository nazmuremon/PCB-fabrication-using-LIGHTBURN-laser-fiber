"""Dialogs: bitmap import options, layer mapping, settings, about."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QSpinBox, QVBoxLayout)

from ..core.template import ReferenceTemplate
from ..importers.base import ImportOptions, ROLE_LABELS


def detect_lightburn_exe() -> str:
    """Best-effort search for LightBurn.exe in the usual install locations."""
    candidates = [
        r"C:\Program Files\LightBurn\LightBurn.exe",
        r"C:\Program Files (x86)\LightBurn\LightBurn.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\LightBurn\LightBurn.exe"),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return ""


class SettingsDialog(QDialog):
    """App settings: LightBurn location + auto-open behaviour."""

    def __init__(self, parent, exe_path: str, auto_open: bool) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)

        lay.addWidget(QLabel("<b>LightBurn integration</b>"))
        row = QHBoxLayout()
        self.exe_edit = QLineEdit(exe_path)
        self.exe_edit.setPlaceholderText(r"C:\Program Files\LightBurn\LightBurn.exe")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        detect = QPushButton("Auto-detect")
        detect.clicked.connect(self._detect)
        row.addWidget(QLabel("LightBurn.exe"))
        row.addWidget(self.exe_edit, 1)
        row.addWidget(browse)
        row.addWidget(detect)
        lay.addLayout(row)

        self.auto_open = QCheckBox(
            "Open exported .lbrn2 files in LightBurn automatically")
        self.auto_open.setChecked(auto_open)
        lay.addWidget(self.auto_open)

        note = QLabel("Tip: start LightBurn normally (not 'Run as "
                      "administrator'), otherwise Windows blocks other "
                      "programs from handing files to it.")
        note.setWordWrap(True)
        lay.addWidget(note)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def _browse(self) -> None:
        path, _f = QFileDialog.getOpenFileName(
            self, "Locate LightBurn.exe", self.exe_edit.text() or "C:\\",
            "LightBurn (LightBurn.exe);;Programs (*.exe)")
        if path:
            self.exe_edit.setText(path)

    def _detect(self) -> None:
        found = detect_lightburn_exe()
        if found:
            self.exe_edit.setText(found)
        else:
            self.exe_edit.setPlaceholderText("Not found — browse manually")

    def values(self):
        return self.exe_edit.text().strip(), self.auto_open.isChecked()


class ImageImportDialog(QDialog):
    """Trace options for bitmap import.

    The reference file contains no Image-mode layer, so embedding as a
    LightBurn Image shape is unavailable (per spec); tracing is the only mode.
    """

    def __init__(self, parent, detected_dpi: float | None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Import bitmap — vector trace")
        lay = QVBoxLayout(self)
        note = QLabel(
            "The bitmap will be vector-traced (potrace).\n"
            "Embedding as a LightBurn Image layer is unavailable because the\n"
            "reference file contains no Image-mode CutSetting.")
        note.setWordWrap(True)
        lay.addWidget(note)

        form = QFormLayout()
        self.dpi = QDoubleSpinBox()
        self.dpi.setRange(1.0, 100000.0)
        self.dpi.setDecimals(2)
        self.dpi.setValue(detected_dpi or 96.0)
        suffix = " (from file metadata)" if detected_dpi else " (no metadata — verify!)"
        form.addRow("Resolution (DPI)" + suffix, self.dpi)
        self.threshold = QSpinBox()
        self.threshold.setRange(1, 254)
        self.threshold.setValue(128)
        form.addRow("Threshold (dark below)", self.threshold)
        self.invert = QCheckBox("Invert (trace light areas)")
        form.addRow("", self.invert)
        lay.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def apply_to(self, options: ImportOptions) -> None:
        options.image_dpi = self.dpi.value()
        options.trace_threshold = self.threshold.value()
        options.trace_invert = self.invert.isChecked()


class AddDiscDialog(QDialog):
    """Options for the manual pad/hole mask-spot tool: diameter + layer."""

    def __init__(self, parent, template: ReferenceTemplate,
                 diameter: float, cut_index: int) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add pad/hole spot (click on the output canvas)")
        lay = QVBoxLayout(self)
        note = QLabel("Every left-click on the output preview places a disc.\n"
                      "Toggle the tool off (or press Esc) when done. Each "
                      "spot is undoable (Ctrl+Z).")
        note.setWordWrap(True)
        lay.addWidget(note)
        form = QFormLayout()
        self.diameter = QDoubleSpinBox()
        self.diameter.setRange(0.05, 50.0)
        self.diameter.setDecimals(3)
        self.diameter.setSuffix(" mm")
        self.diameter.setValue(diameter)
        form.addRow("Spot diameter", self.diameter)
        self.layer = QComboBox()
        for cs in template.cut_settings:
            self.layer.addItem(f"{cs.index}: {cs.name}", cs.index)
        idx = self.layer.findData(cut_index)
        self.layer.setCurrentIndex(idx if idx >= 0 else 0)
        form.addRow("Target layer", self.layer)
        lay.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def values(self):
        return self.diameter.value(), self.layer.currentData()


class LayerMappingDialog(QDialog):
    """Role -> LightBurn layer defaults used on the next import."""

    def __init__(self, parent, template: ReferenceTemplate,
                 role_map: dict) -> None:
        super().__init__(parent)
        self.setWindowTitle("Layer mapping (applied on import)")
        self.combos: dict = {}
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Where each recognised geometry role is placed:"))
        form = QFormLayout()
        for role, label in ROLE_LABELS.items():
            combo = QComboBox()
            for cs in template.cut_settings:
                combo.addItem(f"{cs.index}: {cs.name}", cs.index)
            idx = combo.findData(role_map.get(role))
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            form.addRow(label, combo)
            self.combos[role] = combo
        lay.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def result_map(self) -> dict:
        return {role: combo.currentData() for role, combo in self.combos.items()}


ABOUT_TEXT = """<h3>PCB2LBurn Studio</h3>
<p>Converts PCB designs into LightBurn <code>.lbrn2</code> files for laser PCB
making: KiCad boards (<code>.kicad_pcb</code>), Gerber + Excellon sets from any
EDA tool (KiCad, Altium, Eagle/Fusion 360, EasyEDA, DipTrace, Proteus,
OrCAD, PADS, …) as files, folder or .zip, plus SVG, DXF, vector PDF and
bitmaps.</p>
<p>All LightBurn cut settings, layer structure and file conventions are taken
verbatim from the bundled reference file. Dimensions are preserved exactly
(verified to 0.001&nbsp;mm on every export).</p>
<p><b>Shortcuts:</b> Ctrl+O open · Ctrl+E export · Ctrl+Z/Y undo/redo ·
Del delete · F zoom fit · M measure · arrows move 1&nbsp;mm
(Shift+arrows 0.1&nbsp;mm)</p>"""
