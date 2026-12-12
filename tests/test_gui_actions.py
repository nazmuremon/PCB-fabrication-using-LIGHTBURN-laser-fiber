"""Toolbar action regression test: Mirror X/Y and Rotate 90° must actually
transform the model when triggered as QActions (QAction.triggered passes a
`checked` bool — this broke functools.partial-connected slots silently)."""
import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def window(app, tmp_path):
    from pcb2lburn.gui import theme
    theme.apply_theme(app, True)
    from pcb2lburn.gui.main_window import MainWindow
    from pcb2lburn.importers import import_file

    p = tmp_path / "two.svg"
    p.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="20mm" '
                 'height="10mm" viewBox="0 0 20 10">'
                 '<rect x="1" y="1" width="4" height="4"/>'
                 '<circle cx="15" cy="5" r="2"/></svg>')
    w = MainWindow()
    doc = import_file(str(p))
    w.doc = doc
    w.input_doc = type(doc)()
    w.input_doc.shapes = [s.clone() for s in doc.shapes]
    w._rebuild_scenes()
    yield w
    w.close()


def test_mirror_actions_transform_model(window):
    w = window
    w._select_all()
    circle = next(s for s in w.doc.shapes if hasattr(s, "cx"))
    x_before = circle.cx
    w.act_mirror_x.trigger()
    assert abs(circle.cx - x_before) > 1.0, "Mirror X did not move the circle"
    assert w.undo_stack.count() == 1
    w.undo_stack.undo()
    assert abs(circle.cx - x_before) < 1e-9

    y_before = circle.cy
    w._select_all()
    w.act_mirror_y.trigger()
    assert abs(circle.cy - y_before) > 0.5, "Mirror Y did not move the circle"


def test_rotate_action_transforms_model(window):
    w = window
    w._select_all()
    circle = next(s for s in w.doc.shapes if hasattr(s, "cx"))
    before = (circle.cx, circle.cy)
    w.act_rot_cw.trigger()
    after = (circle.cx, circle.cy)
    assert abs(before[0] - after[0]) > 0.5 or abs(before[1] - after[1]) > 0.5


def test_add_disc_tool_places_undoable_spot(window):
    """Manual pad/hole mask-spot tool: a click adds a disc on the chosen
    layer; Ctrl+Z removes it."""
    w = window
    w._disc_diameter = 2.0
    w._disc_cut_index = 6
    n_before = len(w.doc.shapes)
    w._on_disc_placed(12.5, 4.5)   # what a canvas click emits
    assert len(w.doc.shapes) == n_before + 1
    spot = w.doc.shapes[-1]
    assert (spot.cx, spot.cy) == (12.5, 4.5)
    assert spot.rx == 1.0 and spot.cut_index == 6
    assert spot.id in w.items_by_id
    w.undo_stack.undo()
    assert len(w.doc.shapes) == n_before
    assert spot.id not in w.items_by_id
    w.undo_stack.redo()
    assert len(w.doc.shapes) == n_before + 1


def test_reset_layout_action(window):
    window.act_reset_layout.trigger()  # must not raise; layout restored


def test_lightburn_autodetect():
    import os
    from pcb2lburn.gui.dialogs import detect_lightburn_exe
    exe = detect_lightburn_exe()
    # on machines with LightBurn installed the standard path must be found
    if os.path.isfile(r"C:\Program Files\LightBurn\LightBurn.exe"):
        assert exe.lower().endswith("lightburn.exe")
