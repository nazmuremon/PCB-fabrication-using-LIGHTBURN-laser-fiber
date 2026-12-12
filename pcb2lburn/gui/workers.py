"""Worker threads: parsing/exporting never blocks the GUI."""
from __future__ import annotations

import traceback

from PySide6.QtCore import QThread, Signal

from ..core.geometry import Document
from ..core.lbrn2_writer import ExportError, export_lbrn2
from ..core.template import ReferenceTemplate
from ..importers import import_file
from ..importers.base import ImporterError, ImportOptions


class ImportWorker(QThread):
    progressed = Signal(int)
    failed = Signal(str)
    finished_ok = Signal(object)  # Document

    def __init__(self, path: str, options: ImportOptions) -> None:
        super().__init__()
        self.path = path
        self.options = options

    def run(self) -> None:
        try:
            doc = import_file(self.path, self.options,
                              progress=lambda p: self.progressed.emit(int(p)))
            self.finished_ok.emit(doc)
        except ImporterError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # noqa: BLE001 — surfaced verbatim in a dialog
            self.failed.emit(f"Unexpected error while importing:\n{exc}\n\n"
                             f"{traceback.format_exc(limit=3)}")


class ExportWorker(QThread):
    failed = Signal(str)
    finished_ok = Signal(str)  # verification message

    def __init__(self, doc: Document, template: ReferenceTemplate, path: str,
                 thumbnail_png: bytes | None) -> None:
        super().__init__()
        self.doc = doc
        self.template = template
        self.path = path
        self.thumbnail_png = thumbnail_png

    def run(self) -> None:
        try:
            msg = export_lbrn2(self.doc, self.template, self.path,
                               self.thumbnail_png)
            self.finished_ok.emit(msg)
        except ExportError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"Unexpected error while exporting:\n{exc}\n\n"
                             f"{traceback.format_exc(limit=3)}")
