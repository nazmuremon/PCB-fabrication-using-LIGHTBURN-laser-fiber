"""Dark (default) and light Fusion themes."""
from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication


def _palette(colors: dict) -> QPalette:
    p = QPalette()
    roles = {
        "window": QPalette.Window, "window_text": QPalette.WindowText,
        "base": QPalette.Base, "alt_base": QPalette.AlternateBase,
        "text": QPalette.Text, "button": QPalette.Button,
        "button_text": QPalette.ButtonText, "highlight": QPalette.Highlight,
        "highlight_text": QPalette.HighlightedText, "tooltip_base": QPalette.ToolTipBase,
        "tooltip_text": QPalette.ToolTipText, "link": QPalette.Link,
        "placeholder": QPalette.PlaceholderText,
    }
    for key, role in roles.items():
        if key in colors:
            p.setColor(role, QColor(colors[key]))
    if "disabled_text" in colors:
        for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
            p.setColor(QPalette.Disabled, role, QColor(colors["disabled_text"]))
    return p


DARK = {
    "window": "#2b2d31", "window_text": "#e4e6ea", "base": "#1e2023",
    "alt_base": "#26282c", "text": "#e4e6ea", "button": "#35373c",
    "button_text": "#e4e6ea", "highlight": "#3d6fb4", "highlight_text": "#ffffff",
    "tooltip_base": "#1e2023", "tooltip_text": "#e4e6ea", "link": "#6cb2ff",
    "placeholder": "#7a7d85", "disabled_text": "#6a6d75",
    # canvas
    "canvas_bg": "#17181b", "grid_minor": "#232529", "grid_major": "#2f3238",
    "grid_axis": "#4a4e58", "ruler_bg": "#232529", "ruler_fg": "#9a9da8",
    "selection": "#61a1ff", "measure": "#ffb347", "input_shape": "#c8cad0",
}

LIGHT = {
    "window": "#f2f3f5", "window_text": "#1d1f23", "base": "#ffffff",
    "alt_base": "#eceef1", "text": "#1d1f23", "button": "#e3e5e9",
    "button_text": "#1d1f23", "highlight": "#3d6fb4", "highlight_text": "#ffffff",
    "tooltip_base": "#ffffff", "tooltip_text": "#1d1f23", "link": "#1a63c4",
    "placeholder": "#8a8d95", "disabled_text": "#a2a5ad",
    "canvas_bg": "#fafbfc", "grid_minor": "#eceef0", "grid_major": "#d8dade",
    "grid_axis": "#b8bbc2", "ruler_bg": "#e8eaed", "ruler_fg": "#5a5d66",
    "selection": "#1f6fe0", "measure": "#c46a00", "input_shape": "#2a2c31",
}

_current = dict(DARK)


def current() -> dict:
    return _current


def apply_theme(app: QApplication, dark: bool) -> None:
    global _current
    _current = dict(DARK if dark else LIGHT)
    app.setStyle("Fusion")
    app.setPalette(_palette(_current))
    app.setStyleSheet(
        "QToolBar { spacing: 3px; padding: 2px; border: none; }"
        "QStatusBar QLabel { padding: 0 8px; }"
        "QDockWidget::title { padding: 5px; }"
    )
