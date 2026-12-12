"""PCB2LBurn Studio main window."""
from __future__ import annotations

import os
from functools import partial

from PySide6.QtCore import QBuffer, QIODevice, QRectF, QSettings, Qt
from PySide6.QtGui import (QAction, QColor, QIcon, QImage, QKeySequence,
                           QPainter, QUndoStack)
from PySide6.QtWidgets import (QApplication, QDockWidget, QFileDialog,
                               QGraphicsScene, QLabel, QMainWindow,
                               QMessageBox, QProgressDialog, QSplitter,
                               QStyle, QToolBar, QVBoxLayout, QWidget)

from ..core.geometry import BBox, Document
from ..core.template import (ReferenceTemplate, layer_color,
                             load_default_template, TemplateError)
from ..importers import detect_format
from ..importers.base import DEFAULT_ROLE_TO_CUTINDEX, ImportOptions
from . import theme
from .canvas import CanvasPanel
from .commands import (AddShapeCommand, DeleteCommand, SetLayerCommand,
                       TransformCommand)
from .dialogs import (ABOUT_TEXT, AddDiscDialog, ImageImportDialog,
                      LayerMappingDialog, SettingsDialog, detect_lightburn_exe)
from .items import ShapeItem
from .layers_dock import LayersDock
from .overlay import SelectionOverlay
from .properties_dock import PropertiesDock
from .workers import ExportWorker, ImportWorker

ORG, APPNAME = "PCB2LBurn", "Studio"
MAX_RECENT = 8

_GERBER_GLOBS = ("*.gbr *.ger *.gbx *.pho *.art *.gtl *.gbl *.gts *.gbs *.gto *.gbo "
                 "*.gtp *.gbp *.gko *.gm *.gm1 *.gml *.cmp *.sol *.stc *.sts *.plc "
                 "*.pls *.dim *.mil *.top *.bot")
_DRILL_GLOBS = "*.drl *.xln *.exc *.drd *.txt *.nc *.tap"
FILE_FILTER = (
    f"All supported (*.kicad_pcb *.zip {_GERBER_GLOBS} {_DRILL_GLOBS} *.svg *.dxf "
    "*.pdf *.png *.bmp *.jpg *.jpeg);;"
    "KiCad board (*.kicad_pcb);;"
    f"Gerber + drill set — select all files (*.zip {_GERBER_GLOBS} {_DRILL_GLOBS});;"
    "SVG (*.svg);;DXF (*.dxf);;PDF (*.pdf);;Images (*.png *.bmp *.jpg *.jpeg);;"
    "All files (*)")


def _source_label(source) -> str:
    if isinstance(source, (list, tuple)):
        return f"{len(source)} files from {os.path.basename(os.path.dirname(source[0]))}"
    return os.path.basename(source.rstrip("\\/")) or source


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("PCB2LBurn Studio")
        self.settings = QSettings(ORG, APPNAME)

        try:
            self.reference = load_default_template()
        except TemplateError as exc:
            QMessageBox.critical(None, "Reference template missing", str(exc))
            raise
        self.template = self.reference.clone()   # working copy (unlock edits land here)

        self.doc = Document()          # editable output document
        self.input_doc = Document()    # immutable, as parsed
        self.role_map = dict(DEFAULT_ROLE_TO_CUTINDEX)
        self.undo_stack = QUndoStack(self)
        self._syncing = False
        self._worker = None
        self._progress = None

        self._disc_diameter = 1.6   # last-used manual spot settings
        self._disc_cut_index = 6

        self._build_scenes()
        self._build_docks()
        self._build_actions()
        self._build_menus()
        self._build_toolbar()
        self._build_statusbar()
        self._connect_views()
        self._default_layout = self.saveState()   # for View > Reset Window Layout
        self._restore_settings()
        self._update_status()

    # ------------------------------------------------------------------ UI --
    def _build_scenes(self) -> None:
        self.input_scene = QGraphicsScene(self)
        self.output_scene = QGraphicsScene(self)
        self.input_panel = CanvasPanel(self.input_scene, editable=False)
        self.output_panel = CanvasPanel(self.output_scene, editable=True)
        self.overlay = SelectionOverlay(self)
        self.output_scene.addItem(self.overlay)

        def titled(title: str, panel: CanvasPanel) -> QWidget:
            w = QWidget()
            lay = QVBoxLayout(w)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(0)
            lbl = QLabel(f"  {title}")
            lbl.setStyleSheet("font-weight: bold; padding: 4px;")
            lay.addWidget(lbl)
            lay.addWidget(panel, 1)
            return w

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.addWidget(titled("Input Preview", self.input_panel))
        self.splitter.addWidget(titled("Output Preview (LightBurn)", self.output_panel))
        self.splitter.setSizes([600, 600])
        self.setCentralWidget(self.splitter)

        self.output_scene.selectionChanged.connect(self._on_selection_changed)
        self.output_panel.view.editReleased.connect(self._on_drag_finished)
        self.output_panel.view.arrowNudged.connect(self._nudge_selection)
        self.output_panel.view.discPlaced.connect(self._on_disc_placed)

    def _build_docks(self) -> None:
        self.layers = LayersDock(self.template)
        dock = QDockWidget("Layers (LightBurn)", self)
        dock.setObjectName("layersDock")
        dock.setWidget(self.layers)
        self.addDockWidget(Qt.RightDockWidgetArea, dock)
        self.layers.visibilityChanged.connect(self._on_layer_visibility)
        self.layers.assignRequested.connect(self._assign_selection_to_layer)
        self.layers.settingsEdited.connect(
            lambda: self.statusBar().showMessage(
                "Reference settings modified — export will differ from reference.", 5000))

        self.properties = PropertiesDock(self.template)
        pdock = QDockWidget("Properties", self)
        pdock.setObjectName("propertiesDock")
        pdock.setWidget(self.properties)
        self.addDockWidget(Qt.BottomDockWidgetArea, pdock)
        self.properties.moveRequested.connect(self._prop_move)
        self.properties.sizeRequested.connect(self._prop_size)
        self.properties.rotateRequested.connect(self._prop_rotate)
        self.properties.layerRequested.connect(self._assign_selection_to_layer)

    def _icon(self, name: str) -> QIcon:
        std = {
            "open": QStyle.SP_DialogOpenButton, "export": QStyle.SP_DialogSaveButton,
            "undo": QStyle.SP_ArrowBack, "redo": QStyle.SP_ArrowForward,
            "fit": QStyle.SP_FileDialogContentsView,
            "mirror_x": QStyle.SP_ToolBarHorizontalExtensionButton,
            "mirror_y": QStyle.SP_ToolBarVerticalExtensionButton,
            "rotate": QStyle.SP_BrowserReload, "measure": QStyle.SP_FileDialogInfoView,
        }
        return self.style().standardIcon(std.get(name, QStyle.SP_FileIcon))

    def _build_actions(self) -> None:
        A = QAction
        self.act_open = A(self._icon("open"), "&Open…", self,
                          shortcut=QKeySequence("Ctrl+O"), triggered=self.open_file)
        self.act_open.setToolTip("Open a KiCad board, a Gerber/drill set (select all "
                                 "files or a .zip), SVG, DXF, PDF or image")
        self.act_open_folder = A("Open Gerber &Folder…", self,
                                 shortcut=QKeySequence("Ctrl+Shift+O"),
                                 triggered=self.open_folder)
        self.act_export = A(self._icon("export"), "&Export .lbrn2…", self,
                            shortcut=QKeySequence("Ctrl+E"), triggered=self.export_file)
        self.act_export_ds = A("Export &Double-Sided (2 files)…", self,
                               triggered=self.export_double_sided)
        self.act_exit = A("E&xit", self, shortcut=QKeySequence("Alt+F4"),
                          triggered=self.close)

        self.act_undo = self.undo_stack.createUndoAction(self, "&Undo")
        self.act_undo.setShortcut(QKeySequence("Ctrl+Z"))
        self.act_undo.setIcon(self._icon("undo"))
        self.act_redo = self.undo_stack.createRedoAction(self, "&Redo")
        self.act_redo.setShortcut(QKeySequence("Ctrl+Y"))
        self.act_redo.setIcon(self._icon("redo"))

        self.act_select_all = A("Select &All", self, shortcut=QKeySequence("Ctrl+A"),
                                triggered=self._select_all)
        self.act_delete = A("&Delete", self, shortcut=QKeySequence("Del"),
                            triggered=self._delete_selection)
        # NOTE: QAction.triggered emits a `checked` bool — functools.partial
        # would receive it as an extra argument and raise TypeError silently,
        # so these lambdas swallow it explicitly.
        self.act_rot_cw = A(self._icon("rotate"), "Rotate 90° CW", self,
                            triggered=lambda checked=False: self._rotate_selection(-90.0))
        self.act_rot_ccw = A("Rotate 90° CCW", self,
                             triggered=lambda checked=False: self._rotate_selection(90.0))
        self.act_mirror_x = A(self._icon("mirror_x"), "Mirror X", self,
                              triggered=lambda checked=False: self._mirror_selection(True))
        self.act_mirror_y = A(self._icon("mirror_y"), "Mirror Y", self,
                              triggered=lambda checked=False: self._mirror_selection(False))

        self.act_zoom_in = A("Zoom &In", self, shortcut=QKeySequence("Ctrl++"),
                             triggered=lambda: self._active_view().zoom_in())
        self.act_zoom_out = A("Zoom &Out", self, shortcut=QKeySequence("Ctrl+-"),
                              triggered=lambda: self._active_view().zoom_out())
        self.act_zoom_fit = A(self._icon("fit"), "Zoom &Fit", self,
                              shortcut=QKeySequence("F"), triggered=self._zoom_fit)
        self.act_grid = A("&Grid", self, checkable=True, checked=True,
                          triggered=self._toggle_grid)
        self.act_rulers = A("&Rulers", self, checkable=True, checked=True,
                            triggered=self._toggle_rulers)
        self.act_sync = A("&Synchronize views", self, checkable=True, checked=True)
        self.act_dark = A("&Dark theme", self, checkable=True, checked=True,
                          triggered=self._toggle_theme)

        self.act_mapping = A("&Layer Mapping…", self, triggered=self._edit_mapping)
        self.act_measure = A(self._icon("measure"), "&Measure", self, checkable=True,
                             shortcut=QKeySequence("M"), triggered=self._toggle_measure)
        self.act_add_disc = A("Add &Pad/Hole Spot (mouse)", self, checkable=True,
                              triggered=self._toggle_add_disc)
        self.act_double_side = A("&Double-Sided Mode", self, checkable=True,
                                 triggered=self._toggle_double_side)
        self.act_open_top = A("Open &Top Side…", self, enabled=False,
                              triggered=self.open_top_file)
        self.act_reset_layout = A("Reset &Window Layout", self,
                                  triggered=self._reset_layout)
        self.act_settings = A("&Settings…", self, triggered=self._edit_settings)
        self.act_export_open = A("Export && Open in Light&Burn…", self,
                                 shortcut=QKeySequence("Ctrl+Shift+E"),
                                 triggered=lambda checked=False:
                                 self.export_file(open_after=True))
        self.act_about = A("&About…", self, triggered=lambda: QMessageBox.about(
            self, "About PCB2LBurn Studio", ABOUT_TEXT))

    def _build_menus(self) -> None:
        m = self.menuBar()
        fm = m.addMenu("&File")
        fm.addAction(self.act_open)
        fm.addAction(self.act_open_folder)
        fm.addAction(self.act_open_top)
        self.recent_menu = fm.addMenu("Recent Files")
        self._rebuild_recent_menu()
        fm.addSeparator()
        fm.addAction(self.act_export)
        fm.addAction(self.act_export_open)
        fm.addAction(self.act_export_ds)
        fm.addSeparator()
        fm.addAction(self.act_exit)

        em = m.addMenu("&Edit")
        em.addAction(self.act_undo)
        em.addAction(self.act_redo)
        em.addSeparator()
        em.addAction(self.act_select_all)
        em.addAction(self.act_delete)
        tm = em.addMenu("&Transform")
        for a in (self.act_rot_cw, self.act_rot_ccw, self.act_mirror_x,
                  self.act_mirror_y):
            tm.addAction(a)

        vm = m.addMenu("&View")
        for a in (self.act_zoom_in, self.act_zoom_out, self.act_zoom_fit):
            vm.addAction(a)
        vm.addSeparator()
        for a in (self.act_grid, self.act_rulers, self.act_sync, self.act_dark):
            vm.addAction(a)
        vm.addSeparator()
        vm.addAction(self.act_reset_layout)

        tmn = m.addMenu("&Tools")
        tmn.addAction(self.act_mapping)
        tmn.addAction(self.act_measure)
        tmn.addAction(self.act_add_disc)
        tmn.addSeparator()
        tmn.addAction(self.act_double_side)
        tmn.addSeparator()
        tmn.addAction(self.act_settings)

        hm = m.addMenu("&Help")
        hm.addAction(self.act_about)

    def _build_toolbar(self) -> None:
        tb = QToolBar("Main")
        tb.setObjectName("mainToolbar")
        tb.setMovable(False)
        for a in (self.act_open, self.act_export, None, self.act_undo,
                  self.act_redo, None, self.act_zoom_fit, None,
                  self.act_mirror_x, self.act_mirror_y, self.act_rot_cw, None,
                  self.act_measure, self.act_add_disc, None,
                  self.act_double_side):
            if a is None:
                tb.addSeparator()
            else:
                tb.addAction(a)
        self.addToolBar(tb)

    def _build_statusbar(self) -> None:
        sb = self.statusBar()
        self.lbl_cursor = QLabel("X: —  Y: —")
        self.lbl_sel = QLabel("0 selected")
        self.lbl_bbox = QLabel("Design: —")
        self.lbl_zoom = QLabel("Zoom: —")
        for w in (self.lbl_cursor, self.lbl_sel, self.lbl_bbox, self.lbl_zoom):
            sb.addPermanentWidget(w)

    def _connect_views(self) -> None:
        iv, ov = self.input_panel.view, self.output_panel.view
        for v in (iv, ov):
            v.cursorMoved.connect(self._on_cursor)
            v.measureUpdated.connect(self._on_measure)
            v.viewChanged.connect(self._on_view_changed)

    # ---------------------------------------------------------------- state --
    def _restore_settings(self) -> None:
        s = self.settings
        geo = s.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        else:
            self.resize(1400, 860)
        state = s.value("windowState")
        if state is not None:
            self.restoreState(state)
        self.act_dark.setChecked(s.value("darkTheme", "true") == "true")
        self.act_sync.setChecked(s.value("syncViews", "true") == "true")
        self.act_grid.setChecked(s.value("grid", "true") == "true")
        self.act_rulers.setChecked(s.value("rulers", "true") == "true")
        self._toggle_grid()
        self._toggle_rulers()

    def closeEvent(self, event) -> None:
        s = self.settings
        s.setValue("geometry", self.saveGeometry())
        s.setValue("windowState", self.saveState())
        s.setValue("darkTheme", "true" if self.act_dark.isChecked() else "false")
        s.setValue("syncViews", "true" if self.act_sync.isChecked() else "false")
        s.setValue("grid", "true" if self.act_grid.isChecked() else "false")
        s.setValue("rulers", "true" if self.act_rulers.isChecked() else "false")
        super().closeEvent(event)

    def _recent_files(self) -> list:
        return self.settings.value("recentFiles", []) or []

    def _add_recent(self, path: str) -> None:
        files = [f for f in self._recent_files() if f != path]
        files.insert(0, path)
        self.settings.setValue("recentFiles", files[:MAX_RECENT])
        self._rebuild_recent_menu()

    def _rebuild_recent_menu(self) -> None:
        self.recent_menu.clear()
        files = self._recent_files()
        if not files:
            self.recent_menu.addAction("(empty)").setEnabled(False)
            return
        for f in files:
            self.recent_menu.addAction(
                os.path.basename(f), partial(self._start_import, f)).setToolTip(f)

    # ---------------------------------------------------------------- open --
    def _ask_sources(self, title: str):
        """File dialog with multi-select: one file -> str, several -> list
        (treated as one Gerber/drill set)."""
        paths, _f = QFileDialog.getOpenFileNames(
            self, title, self.settings.value("lastDir", ""), FILE_FILTER)
        if not paths:
            return None
        self.settings.setValue("lastDir", os.path.dirname(paths[0]))
        return paths[0] if len(paths) == 1 else paths

    def open_file(self) -> None:
        source = self._ask_sources(
            "Open PCB design — KiCad board, Gerber set (select all files), SVG, …")
        if source:
            self._start_import(source)

    def open_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Open folder with Gerber + drill files",
            self.settings.value("lastDir", ""))
        if folder:
            self.settings.setValue("lastDir", folder)
            self._start_import(folder)

    def _start_import(self, path) -> None:
        missing = [p for p in (path if isinstance(path, (list, tuple)) else [path])
                   if not os.path.exists(p)]
        if missing:
            QMessageBox.warning(self, "File not found",
                                "No longer exists:\n" + "\n".join(missing[:5]))
            return
        self._import_source = path
        options = ImportOptions(
            role_map=dict(self.role_map),
            fill_cut_indices=frozenset(
                cs.index for cs in self.template.cut_settings
                if cs.type in ("Scan", "Offset", "Image")))
        try:
            fmt = detect_format(path)
        except Exception as exc:
            QMessageBox.critical(self, "Cannot open file", str(exc))
            return
        if fmt == "image":
            detected = None
            try:
                from PIL import Image
                with Image.open(path) as img:
                    meta = img.info.get("dpi")
                    if meta and float(meta[0]) > 0:
                        detected = float(meta[0])
            except Exception:
                pass
            dlg = ImageImportDialog(self, detected)
            if dlg.exec() != dlg.DialogCode.Accepted:
                return
            dlg.apply_to(options)

        self._progress = QProgressDialog(f"Importing {_source_label(path)}…",
                                         None, 0, 100, self)
        self._progress.setWindowModality(Qt.WindowModal)
        self._progress.setMinimumDuration(300)
        self._worker = ImportWorker(path, options)
        self._worker.progressed.connect(self._progress.setValue)
        self._worker.failed.connect(self._on_import_failed)
        self._worker.finished_ok.connect(self._on_import_done)
        self._worker.start()

    def _on_import_failed(self, message: str) -> None:
        self._progress.close()
        QMessageBox.critical(self, "Import failed", message)

    def _on_import_done(self, doc: Document) -> None:
        self._progress.setValue(100)
        self._progress.close()
        self.doc = doc
        self.input_doc = Document()
        # Input preview shows the design exactly as parsed; when the importer
        # post-processed the output (copper inversion), the raw geometry is
        # kept in doc.preview_shapes.
        source = doc.preview_shapes if doc.preview_shapes else doc.shapes
        self.input_doc.shapes = [s.clone() for s in source]
        self.undo_stack.clear()
        self._rebuild_scenes()
        self._zoom_fit()
        source = getattr(self, "_import_source", doc.source_path)
        if isinstance(source, str):      # multi-file selections are not re-openable
            self._add_recent(source)
        self._update_status()
        if doc.top_shapes and not self.act_double_side.isChecked():
            self.act_double_side.setChecked(True)
            self._toggle_double_side(True)
        bb = doc.bbox()
        lines = [f"Imported {len(doc.shapes)} shapes from "
                 f"{_source_label(source)}.",
                 "",
                 f"Input bounding box: {bb.width:.3f} × {bb.height:.3f} mm",
                 f"  X: {bb.min_x:.3f} … {bb.max_x:.3f} mm",
                 f"  Y: {bb.min_y:.3f} … {bb.max_y:.3f} mm"]
        if doc.warnings:
            lines += ["", "Warnings:"] + [f"• {w}" for w in doc.warnings[:12]]
            if len(doc.warnings) > 12:
                lines.append(f"… and {len(doc.warnings) - 12} more")
        QMessageBox.information(self, "Import complete", "\n".join(lines))

    # ------------------------------------------------------------- scenes --
    def _cut_setting_fill(self, cut_index: int) -> bool:
        cs = self.template.cut_setting_by_index(cut_index)
        return bool(cs and cs.type in ("Scan", "Offset", "Image"))

    def _rebuild_scenes(self) -> None:
        self.output_scene.blockSignals(True)
        self.input_scene.clear()
        self.output_scene.clear()
        self.overlay = SelectionOverlay(self)
        self.output_scene.addItem(self.overlay)
        self.items_by_id = {}
        input_color = QColor(theme.current()["input_shape"])
        for s in self.input_doc.shapes:
            item = ShapeItem(s, input_color, bool(getattr(s, "filled", True)),
                             editable=False,
                             stroke_width_mm=getattr(s, "stroke_width_mm", 0.0))
            self.input_scene.addItem(item)
        for s in self.doc.shapes:
            self._make_output_item(s)
        self.output_scene.blockSignals(False)
        self._on_selection_changed()

    def _make_output_item(self, s) -> ShapeItem:
        item = ShapeItem(s, QColor(layer_color(s.cut_index)),
                         self._cut_setting_fill(s.cut_index), editable=True,
                         stroke_width_mm=getattr(s, "stroke_width_mm", 0.0))
        item.setVisible(s.cut_index in self.layers.visible_indices())
        self.output_scene.addItem(item)
        self.items_by_id[s.id] = item
        return item

    # ---- callbacks used by undo commands ----
    def refresh_shapes(self, shape_ids) -> None:
        by_id = self.doc.shapes_by_id()
        for i in shape_ids:
            if i in by_id and i in self.items_by_id:
                self.items_by_id[i].sync_from(by_id[i])
        self.overlay.refresh()
        self._push_selection_to_properties()
        self._update_status()

    def refresh_shape_layers(self, shape_ids) -> None:
        by_id = self.doc.shapes_by_id()
        visible = self.layers.visible_indices()
        for i in shape_ids:
            s, item = by_id.get(i), self.items_by_id.get(i)
            if s and item:
                item._fill = self._cut_setting_fill(s.cut_index)
                item.set_color(QColor(layer_color(s.cut_index)))
                item.setVisible(s.cut_index in visible)
        self._push_selection_to_properties()

    def remove_shape_items(self, shape_ids) -> None:
        for i in shape_ids:
            item = self.items_by_id.pop(i, None)
            if item is not None:
                self.output_scene.removeItem(item)
        self.overlay.refresh()
        self._update_status()

    def add_shape_items(self, shapes) -> None:
        for s in shapes:
            self._make_output_item(s)
        self.overlay.refresh()
        self._update_status()

    # ----------------------------------------------------------- selection --
    def selected_ids(self) -> list:
        return [it.shape_id for it in self.output_scene.selectedItems()
                if isinstance(it, ShapeItem)]

    def selection_bbox(self) -> BBox | None:
        ids = set(self.selected_ids())
        if not ids:
            return None
        bb = BBox()
        for s in self.doc.shapes:
            if s.id in ids:
                bb.add_bbox(s.bbox())
        return bb if bb.valid() else None

    def _on_selection_changed(self) -> None:
        self.overlay.refresh()
        self._push_selection_to_properties()
        self._update_status()

    def _push_selection_to_properties(self) -> None:
        bb = self.selection_bbox()
        ids = set(self.selected_ids())
        cut = None
        if ids:
            cuts = {s.cut_index for s in self.doc.shapes if s.id in ids}
            cut = cuts.pop() if len(cuts) == 1 else None
        self.properties.set_selection(bb, cut)

    def _select_all(self) -> None:
        for item in self.items_by_id.values():
            if item.isVisible():
                item.setSelected(True)

    # ------------------------------------------------------------- editing --
    def _on_drag_finished(self) -> None:
        moved = [(it, it.pos()) for it in self.output_scene.selectedItems()
                 if isinstance(it, ShapeItem) and
                 (abs(it.pos().x()) > 1e-12 or abs(it.pos().y()) > 1e-12)]
        if not moved:
            return
        delta = moved[0][1]
        ids = [it.shape_id for it, _p in moved]
        self.undo_stack.push(TransformCommand.move(self, ids, delta.x(), delta.y()))

    def _delete_selection(self) -> None:
        ids = self.selected_ids()
        if ids:
            self.undo_stack.push(DeleteCommand(self, ids))

    def _rotate_selection(self, angle: float) -> None:
        ids = self.selected_ids()
        bb = self.selection_bbox()
        if ids and bb:
            cx, cy = (bb.min_x + bb.max_x) / 2, (bb.min_y + bb.max_y) / 2
            self.undo_stack.push(TransformCommand.rotate(self, ids, angle, cx, cy))

    def _mirror_selection(self, horizontal: bool) -> None:
        ids = self.selected_ids() or [s.id for s in self.doc.shapes]
        bb = self.selection_bbox() or self.doc.bbox()
        if ids and bb.valid():
            cx, cy = (bb.min_x + bb.max_x) / 2, (bb.min_y + bb.max_y) / 2
            self.undo_stack.push(TransformCommand.mirror(self, ids, horizontal, cx, cy))

    def apply_corner_scale(self, sx: float, sy: float, cx: float, cy: float) -> None:
        ids = self.selected_ids()
        if ids and sx > 1e-9 and sy > 1e-9:
            self.undo_stack.push(TransformCommand.scale(self, ids, sx, sy, cx, cy))

    def _assign_selection_to_layer(self, cut_index: int) -> None:
        ids = self.selected_ids()
        if not ids:
            self.statusBar().showMessage("Nothing selected.", 3000)
            return
        self.undo_stack.push(SetLayerCommand(self, ids, cut_index))

    def _prop_move(self, new_x: float, new_y: float) -> None:
        bb = self.selection_bbox()
        ids = self.selected_ids()
        if bb and ids:
            dx, dy = new_x - bb.min_x, new_y - bb.min_y
            if abs(dx) > 1e-9 or abs(dy) > 1e-9:
                self.undo_stack.push(TransformCommand.move(self, ids, dx, dy))

    def _prop_size(self, w: float, h: float, _aspect: bool) -> None:
        bb = self.selection_bbox()
        ids = self.selected_ids()
        if bb and ids and bb.width > 1e-9 and bb.height > 1e-9:
            sx, sy = w / bb.width, h / bb.height
            if abs(sx - 1) > 1e-9 or abs(sy - 1) > 1e-9:
                self.undo_stack.push(TransformCommand.scale(
                    self, ids, sx, sy, bb.min_x, bb.min_y))

    def _prop_rotate(self, angle: float) -> None:
        self._rotate_selection(angle)

    def _nudge_selection(self, dx: float, dy: float) -> None:
        ids = self.selected_ids()
        if ids:
            self.undo_stack.push(TransformCommand.move(self, ids, dx, dy))

    def _on_layer_visibility(self, cut_index: int, visible: bool) -> None:
        for s in self.doc.shapes:
            if s.cut_index == cut_index and s.id in self.items_by_id:
                self.items_by_id[s.id].setVisible(visible)
                if not visible:
                    self.items_by_id[s.id].setSelected(False)

    # --------------------------------------------------------------- tools --
    def _edit_mapping(self) -> None:
        dlg = LayerMappingDialog(self, self.template, self.role_map)
        if dlg.exec() == dlg.DialogCode.Accepted:
            self.role_map = dlg.result_map()
            self.statusBar().showMessage(
                "Layer mapping updated — applies to the next import.", 5000)

    def _toggle_measure(self, on: bool) -> None:
        if on and self.act_add_disc.isChecked():
            self.act_add_disc.setChecked(False)
            self.output_panel.view.set_add_disc_mode(False)
        self.input_panel.view.set_measure_mode(on)
        self.output_panel.view.set_measure_mode(on)

    # ---- manual pad/hole mask spots -----------------------------------------
    def _toggle_add_disc(self, on: bool) -> None:
        if on:
            if self.act_measure.isChecked():
                self.act_measure.setChecked(False)
                self._toggle_measure(False)
            dlg = AddDiscDialog(self, self.template, self._disc_diameter,
                                self._disc_cut_index)
            if dlg.exec() != dlg.DialogCode.Accepted:
                self.act_add_disc.setChecked(False)
                return
            self._disc_diameter, self._disc_cut_index = dlg.values()
            self.statusBar().showMessage(
                f"Click on the output preview to add Ø{self._disc_diameter:g} mm "
                f"spots on layer {self._disc_cut_index}. Toggle the tool off "
                f"when done.", 8000)
        self.output_panel.view.set_add_disc_mode(on)

    def _on_disc_placed(self, x: float, y: float) -> None:
        from ..core.geometry import EllipseShape
        r = self._disc_diameter / 2.0
        spot = EllipseShape(x, y, r, r, cut_index=self._disc_cut_index,
                            role="manual_spot", source_layer="Added manually")
        self.undo_stack.push(AddShapeCommand(self, spot))

    # ---- double-sided mode ---------------------------------------------------
    def _toggle_double_side(self, on: bool) -> None:
        self.act_open_top.setEnabled(on)
        if on:
            msg = ("Double-sided mode: load the bottom design with Open, the "
                   "top design with Open Top Side, then Export Double-Sided.")
            if self.doc.top_shapes:
                msg = ("Double-sided mode: top copper already loaded "
                       f"({len(self.doc.top_shapes)} shapes).")
            self.statusBar().showMessage(msg, 8000)

    def open_top_file(self) -> None:
        if not self.doc.shapes:
            QMessageBox.warning(self, "Load the bottom side first",
                                "Open the bottom design before the top side.")
            return
        path = self._ask_sources("Open TOP side design")
        if not path:
            return
        options = ImportOptions(
            role_map=dict(self.role_map),
            fill_cut_indices=frozenset(
                cs.index for cs in self.template.cut_settings
                if cs.type in ("Scan", "Offset", "Image")))
        self._progress = QProgressDialog(
            f"Importing top side {_source_label(path)}…", None, 0, 100, self)
        self._progress.setWindowModality(Qt.WindowModal)
        self._progress.setMinimumDuration(300)
        self._top_worker = ImportWorker(path, options)
        self._top_worker.progressed.connect(self._progress.setValue)
        self._top_worker.failed.connect(self._on_import_failed)
        self._top_worker.finished_ok.connect(self._on_top_import_done)
        self._top_worker.start()

    def _on_top_import_done(self, top_doc: Document) -> None:
        self._progress.setValue(100)
        self._progress.close()
        from ..core.doubleside import DoubleSideError, attach_top_document
        try:
            count = attach_top_document(self.doc, top_doc)
        except DoubleSideError as exc:
            QMessageBox.critical(self, "Top side not usable", str(exc))
            return
        lines = [f"Top side loaded: {count} shapes registered to the board "
                 f"centre of the bottom design.",
                 "", "Use File → Export Double-Sided to write both files."]
        if top_doc.warnings:
            lines += ["", "Warnings:"] + [f"• {w}" for w in top_doc.warnings[:8]]
        QMessageBox.information(self, "Top side attached", "\n".join(lines))

    def _reset_layout(self) -> None:
        self.restoreState(self._default_layout)
        self.splitter.setSizes([600, 600])
        self._zoom_fit()

    def _on_measure(self, dist: float, p1, p2) -> None:
        if p1 is not None and p2 is not None:
            self.statusBar().showMessage(
                f"Measured: {dist:.3f} mm   "
                f"(ΔX {abs(p2.x()-p1.x()):.3f}, ΔY {abs(p2.y()-p1.y()):.3f})")

    # ----------------------------------------------------------------- view --
    def _active_view(self):
        return (self.output_panel.view
                if self.output_panel.view.hasFocus() else self.input_panel.view
                if self.input_panel.view.hasFocus() else self.output_panel.view)

    def _zoom_fit(self) -> None:
        self.output_panel.view.zoom_fit()
        if not self.act_sync.isChecked():
            self.input_panel.view.zoom_fit()

    def _toggle_grid(self) -> None:
        on = self.act_grid.isChecked()
        for v in (self.input_panel.view, self.output_panel.view):
            v.grid_visible = on
            v.viewport().update()

    def _toggle_rulers(self) -> None:
        on = self.act_rulers.isChecked()
        self.input_panel.set_rulers_visible(on)
        self.output_panel.set_rulers_visible(on)

    def _toggle_theme(self) -> None:
        theme.apply_theme(QApplication.instance(), self.act_dark.isChecked())
        input_color = QColor(theme.current()["input_shape"])
        for item in self.input_scene.items():
            if isinstance(item, ShapeItem):
                item.set_color(input_color)
        for v in (self.input_panel.view, self.output_panel.view):
            v.viewport().update()
        self.input_panel.h_ruler.update()
        self.input_panel.v_ruler.update()
        self.output_panel.h_ruler.update()
        self.output_panel.v_ruler.update()

    def _on_view_changed(self) -> None:
        self._update_zoom_label()
        if not self.act_sync.isChecked() or self._syncing:
            return
        src = self.sender()
        iv, ov = self.input_panel.view, self.output_panel.view
        dst = ov if src is iv else iv
        self._syncing = True
        try:
            dst.setTransform(src.transform())
            center = src.mapToScene(src.viewport().rect().center())
            dst.centerOn(center)
        finally:
            self._syncing = False

    # --------------------------------------------------------------- status --
    def _on_cursor(self, x: float, y: float) -> None:
        self.lbl_cursor.setText(f"X: {x:.3f}  Y: {y:.3f} mm")

    def _update_zoom_label(self) -> None:
        z = self.output_panel.view.zoom_px_per_mm()
        pct = z / (96.0 / 25.4) * 100.0   # 100% = true size on a 96 dpi screen
        self.lbl_zoom.setText(f"Zoom: {pct:.0f}%")

    def _update_status(self) -> None:
        self.lbl_sel.setText(f"{len(self.selected_ids())} selected")
        bb = self.doc.bbox()
        self.lbl_bbox.setText(
            f"Design: {bb.width:.3f} × {bb.height:.3f} mm" if bb.valid()
            else "Design: —")
        self._update_zoom_label()

    # --------------------------------------------------------------- export --
    def _render_thumbnail(self) -> bytes:
        rect = self.output_scene.itemsBoundingRect()
        img = QImage(256, 256, QImage.Format_ARGB32)
        img.fill(Qt.white)
        if not rect.isEmpty():
            painter = QPainter(img)
            painter.setRenderHint(QPainter.Antialiasing)
            self.overlay.setVisible(False)
            self.output_scene.render(painter, QRectF(8, 8, 240, 240), rect)
            self.overlay.setVisible(True)
            painter.end()
        buf = QBuffer()
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "PNG")
        return bytes(buf.data())

    def export_file(self, open_after: bool = False) -> None:
        if not self.doc.shapes:
            QMessageBox.warning(self, "Nothing to export",
                                "Open a design first (Ctrl+O).")
            return
        base = os.path.splitext(self.doc.source_path or "design")[0] + ".lbrn2"
        path, _f = QFileDialog.getSaveFileName(self, "Export LightBurn file",
                                               base, "LightBurn (*.lbrn2)")
        if not path:
            return
        self._open_after_export = (open_after or
                                   self.settings.value("autoOpenLightBurn",
                                                       "false") == "true")
        thumb = self._render_thumbnail()
        self._progress = QProgressDialog("Exporting…", None, 0, 0, self)
        self._progress.setWindowModality(Qt.WindowModal)
        self._progress.setMinimumDuration(300)
        self._worker = ExportWorker(self.doc, self.template, path, thumb)
        self._worker.failed.connect(self._on_export_failed)
        self._worker.finished_ok.connect(partial(self._on_export_done, path))
        self._worker.start()

    # ---- LightBurn integration ----------------------------------------------
    def _lightburn_exe(self) -> str:
        exe = self.settings.value("lightburnExe", "") or ""
        if not exe or not os.path.isfile(exe):
            exe = detect_lightburn_exe()
            if exe:
                self.settings.setValue("lightburnExe", exe)
        return exe

    def _launch_lightburn(self, file_path: str) -> bool:
        exe = self._lightburn_exe()
        if not exe:
            QMessageBox.warning(
                self, "LightBurn not found",
                "LightBurn.exe was not found. Set its location in "
                "Tools → Settings.")
            self._edit_settings()
            exe = self.settings.value("lightburnExe", "") or ""
            if not exe or not os.path.isfile(exe):
                return False
        from PySide6.QtCore import QProcess
        ok = QProcess.startDetached(exe, [file_path])
        if not ok:
            QMessageBox.critical(self, "Could not start LightBurn",
                                 f"Failed to launch:\n{exe}")
        else:
            self.statusBar().showMessage(
                f"Opened {os.path.basename(file_path)} in LightBurn.", 6000)
        return ok

    def _edit_settings(self) -> None:
        dlg = SettingsDialog(
            self, self.settings.value("lightburnExe", "") or "",
            self.settings.value("autoOpenLightBurn", "false") == "true")
        if dlg.exec() == dlg.DialogCode.Accepted:
            exe, auto = dlg.values()
            self.settings.setValue("lightburnExe", exe)
            self.settings.setValue("autoOpenLightBurn",
                                   "true" if auto else "false")

    def export_double_sided(self) -> None:
        if not self.doc.shapes:
            QMessageBox.warning(self, "Nothing to export",
                                "Open a design first (Ctrl+O).")
            return
        from ..core.doubleside import DoubleSideError, build_top_document
        try:
            top_doc = build_top_document(self.doc)
        except DoubleSideError as exc:
            QMessageBox.information(self, "Double-sided export", str(exc))
            return
        stem = os.path.splitext(self.doc.source_path or "design")[0]
        path, _f = QFileDialog.getSaveFileName(
            self, "Export double-sided (base name — _bottom/_top are appended)",
            stem + ".lbrn2", "LightBurn (*.lbrn2)")
        if not path:
            return
        base = os.path.splitext(path)[0]
        for suffix in ("_bottom", "_top"):
            if base.endswith(suffix):
                base = base[: -len(suffix)]
        bottom_path = base + "_bottom.lbrn2"
        top_path = base + "_top.lbrn2"
        from ..core.lbrn2_writer import ExportError, export_lbrn2
        try:
            msg_b = export_lbrn2(self.doc, self.template, bottom_path,
                                 self._render_thumbnail())
            msg_t = export_lbrn2(top_doc, self.template, top_path)
        except ExportError as exc:
            QMessageBox.critical(self, "Export blocked", str(exc))
            return
        QMessageBox.information(
            self, "Double-sided export complete",
            f"Saved:\n  {os.path.basename(bottom_path)}\n"
            f"  {os.path.basename(top_path)}\n\n"
            "Workflow:\n"
            "1. Burn the BOTTOM file (the 'mark' layer burns the corner "
            "brackets into the backing).\n"
            "2. Flip the board LEFT↔RIGHT and place it back flush into the "
            "same corner marks.\n"
            "3. Burn the TOP file — its artwork is pre-mirrored about the "
            "board centre; the marks are identical in both files and must "
            "not be moved.\n\n"
            f"Verification: {msg_b}")

    def _on_export_failed(self, message: str) -> None:
        self._progress.close()
        QMessageBox.critical(self, "Export blocked", message)

    def _on_export_done(self, path: str, verify_msg: str) -> None:
        self._progress.close()
        open_now = getattr(self, "_open_after_export", False)
        self._open_after_export = False
        box = QMessageBox(QMessageBox.Information, "Export complete",
                          f"Saved {os.path.basename(path)}\n\nDimension "
                          f"verification passed (≤ 0.001 mm):\n{verify_msg}",
                          parent=self)
        ok_btn = box.addButton(QMessageBox.Ok)
        lb_btn = None
        if not open_now:
            lb_btn = box.addButton("Open in LightBurn", QMessageBox.ActionRole)
        box.exec()
        if open_now or (lb_btn is not None and box.clickedButton() is lb_btn):
            self._launch_lightburn(path)
