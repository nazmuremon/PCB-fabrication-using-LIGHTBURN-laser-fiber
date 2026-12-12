"""Application bootstrap."""
from __future__ import annotations

import sys


def main() -> int:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from . import gui  # noqa: F401
    from .gui import theme
    from .gui.main_window import MainWindow, ORG, APPNAME

    app = QApplication(sys.argv)
    app.setOrganizationName(ORG)
    app.setApplicationName("PCB2LBurn Studio")
    dark = QSettings(ORG, APPNAME).value("darkTheme", "true") == "true"
    theme.apply_theme(app, dark)

    window = MainWindow()
    window.show()
    # files / folders given on the command line (or dropped on the .exe)
    paths = [p for p in sys.argv[1:] if not p.startswith("-")]
    if paths:
        from PySide6.QtCore import QTimer
        source = paths[0] if len(paths) == 1 else paths
        QTimer.singleShot(0, lambda: window._start_import(source))
    return app.exec()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
