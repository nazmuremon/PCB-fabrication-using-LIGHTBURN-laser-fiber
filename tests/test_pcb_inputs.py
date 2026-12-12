"""Gerber/Excellon sets (any EDA tool) and native KiCad boards.

Synthetic fixtures only: each one mimics the file naming / attributes of a
real EDA tool, so detection, geometry, polarity and the full post-processing
chain (inversion, outline check, marks, exact export) are exercised without
shipping anyone's design files.
"""
import math
import os
import zipfile

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("gerbonara")

from pcb2lburn.core.lbrn2_writer import export_lbrn2  # noqa: E402
from pcb2lburn.importers import detect_format, import_file  # noqa: E402
from pcb2lburn.importers import layer_detect as ld  # noqa: E402
from pcb2lburn.importers.base import ImporterError  # noqa: E402

# ---------------------------------------------------------------------------
# synthetic Gerber / Excellon content (mm, 4.6 format)
# ---------------------------------------------------------------------------
HDR = "%FSLAX46Y46*%\n%MOMM*%\n%LPD*%\n"


def _c(v):
    return str(int(round(v * 1e6)))


OUTLINE = (HDR + "%ADD10C,0.100000*%\nD10*\n"
           f"X0Y0D02*\nX{_c(20)}Y0D01*\nX{_c(20)}Y{_c(10)}D01*\n"
           f"X0Y{_c(10)}D01*\nX0Y0D01*\nM02*\n")

# one 0.5 mm trace from (3,5) to (17,5), a 2x2 mm square pad and a round pad
COPPER = (HDR + "%ADD10C,0.500000*%\n%ADD11R,2.000000X2.000000*%\n"
          "%ADD12C,1.600000*%\nD10*\n"
          f"X{_c(3)}Y{_c(5)}D02*\nX{_c(17)}Y{_c(5)}D01*\n"
          f"D11*\nX{_c(3)}Y{_c(5)}D03*\nD12*\nX{_c(17)}Y{_c(5)}D03*\nM02*\n")

# top copper: a short vertical trace near the right edge
COPPER_TOP = (HDR + "%ADD10C,0.400000*%\nD10*\n"
              f"X{_c(15)}Y{_c(2)}D02*\nX{_c(15)}Y{_c(8)}D01*\nM02*\n")

DRILL_PTH = "M48\nMETRIC\nT1C0.800\n%\nG90\nG05\nT1\nX3.0Y5.0\nX17.0Y5.0\nM30\n"
DRILL_NPTH = "M48\nMETRIC\nT1C3.000\n%\nG90\nG05\nT1\nX10.0Y8.0\nM30\n"

SILK = HDR + "%ADD10C,0.150000*%\nD10*\nX0Y0D02*\nX1000000Y1000000D01*\nM02*\n"


def _write(folder, files):
    os.makedirs(folder, exist_ok=True)
    paths = []
    for name, text in files.items():
        p = os.path.join(folder, name)
        with open(p, "w", newline="\n") as fh:
            fh.write(text)
        paths.append(p)
    return paths


KICAD_NAMES = {
    "board-B_Cu.gbr": "%TF.FileFunction,Copper,L2,Bot*%\n" + COPPER,
    "board-Edge_Cuts.gbr": "%TF.FileFunction,Profile,NP*%\n" + OUTLINE,
    "board-F_Silkscreen.gbr": "%TF.FileFunction,Legend,Top*%\n" + SILK,
    "board-PTH.drl": DRILL_PTH,
    "board-NPTH.drl": DRILL_NPTH,
    "board-job.gbrjob": '{"Header": {}}',
}
ALTIUM_NAMES = {          # no X2 file function: extension conventions only
    "PCB1.GBL": COPPER, "PCB1.GM1": OUTLINE, "PCB1.GTO": SILK,
    "PCB1.GTS": SILK, "PCB1.TXT": DRILL_PTH,
}
EAGLE_NAMES = {
    "board.sol": COPPER, "board.dim": OUTLINE, "board.plc": SILK,
    "board.drd": DRILL_PTH,
}
EASYEDA_NAMES = {
    "Gerber_BottomLayer.GBL": "G04 Layer: BottomLayer*\n" + COPPER,
    "Gerber_BoardOutlineLayer.GKO": "G04 Layer: BoardOutlineLayer*\n" + OUTLINE,
    "Gerber_TopSilkscreenLayer.GTO": "G04 Layer: TopSilkscreenLayer*\n" + SILK,
    "Drill_PTH_Through.DRL": ";TYPE=PLATED\n" + DRILL_PTH,
    "Drill_NPTH_Through.DRL": ";TYPE=NON_PLATED\n" + DRILL_NPTH,
}
GENERIC_NAMES = {         # DipTrace / Proteus / fab-house style names
    "Bottom.gbr": COPPER, "BoardOutline.gbr": OUTLINE,
    "TopSilk.gbr": SILK, "Through Hole.drl": DRILL_PTH,
}


# ---------------------------------------------------------------------------
# layer detection
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("names", [KICAD_NAMES, ALTIUM_NAMES, EAGLE_NAMES,
                                   EASYEDA_NAMES, GENERIC_NAMES],
                         ids=["kicad", "altium", "eagle", "easyeda", "generic"])
def test_layer_detection_per_tool(tmp_path, names):
    paths = _write(str(tmp_path), names)
    ls = ld.build_layer_set(paths)
    assert ls.bottom_copper is not None and ls.top_copper is None
    assert ls.outline is not None
    assert ls.drills, "drill file not found"
    ignored = {os.path.basename(f.path) for f in ls.ignored}
    for n in names:
        if "silk" in n.lower() or n.upper().endswith((".GTO", ".GTS", ".PLC")):
            assert n in ignored, f"{n} should be skipped, not used as copper"


def test_x2_attributes_beat_file_names(tmp_path):
    # a file *named* like top copper but declaring itself bottom copper
    p = _write(str(tmp_path), {"weird-F_Cu.gbr": "%TF.FileFunction,Copper,L2,Bot*%\n" + COPPER})
    assert ld.classify_file(p[0]).kind == ld.BOTTOM_COPPER


def test_npth_detection(tmp_path):
    p = _write(str(tmp_path), {
        "a-NPTH.drl": DRILL_NPTH,
        "b.drl": "; #@! TF.FileFunction,NonPlated,1,2,NPTH\n" + DRILL_NPTH,
        "c.TXT": ";TYPE=NON_PLATED\n" + DRILL_NPTH,
        "d-PTH.drl": DRILL_PTH,
    })
    kinds = [ld.classify_file(x).kind for x in p]
    assert kinds == [ld.DRILL_NPTH, ld.DRILL_NPTH, ld.DRILL_NPTH, ld.DRILL_PTH]


def test_project_name_words_do_not_confuse_extension(tmp_path):
    p = _write(str(tmp_path), {"power-supply-top.GBL": COPPER})
    assert ld.classify_file(p[0]).kind == ld.BOTTOM_COPPER


def test_native_eda_files_get_a_helpful_error(tmp_path):
    p = tmp_path / "board.PcbDoc"
    p.write_bytes(b"\xd0\xcf\x11\xe0")
    with pytest.raises(ImporterError, match="Export Gerber"):
        detect_format(str(p))


# ---------------------------------------------------------------------------
# complete set -> ready-to-burn document
# ---------------------------------------------------------------------------
def _etch_contains(doc, x, y):
    from PySide6.QtCore import QPointF, Qt

    from pcb2lburn.core.stroker import _qpath_from_subpaths
    etch = [s for s in doc.shapes if s.role == "trace" and s.cut_index == 9]
    assert len(etch) == 1, "expected exactly one inverted etch shape"
    qp = _qpath_from_subpaths(etch[0].subpaths)
    qp.setFillRule(Qt.OddEvenFill)   # LightBurn's fill rule
    return qp.contains(QPointF(x, y))


def _check_board(doc):
    by_ci = {}
    for s in doc.shapes:
        by_ci.setdefault(s.cut_index, []).append(s)
    # outline exact 20 x 10 mm at the Gerber origin
    outline = by_ci[17]
    bb = outline[0].bbox()
    assert (bb.min_x, bb.min_y, bb.max_x, bb.max_y) == pytest.approx((0, 0, 20, 10), abs=1e-6)
    assert len(by_ci[29]) == len(outline)          # outline check duplicate
    assert len(by_ci[27]) == 2                     # plated holes Ø0.8
    for h in by_ci[27]:
        assert h.rx == pytest.approx(0.4)
    assert len(by_ci[6]) == 2                      # pads -> mask-remove layer
    assert len(by_ci[2]) == 4                      # alignment marks
    # polarity: copper protected, bare board burned
    assert not _etch_contains(doc, 10.0, 5.0)      # on the trace
    assert not _etch_contains(doc, 3.9, 5.9)       # inside the square pad corner
    assert _etch_contains(doc, 10.0, 8.0)          # empty board area
    assert _etch_contains(doc, 10.0, 5.4)          # just beside the 0.5 mm trace
    assert not doc.top_shapes                      # single-sided


@pytest.mark.parametrize("names", [KICAD_NAMES, ALTIUM_NAMES, EAGLE_NAMES,
                                   EASYEDA_NAMES, GENERIC_NAMES],
                         ids=["kicad", "altium", "eagle", "easyeda", "generic"])
def test_gerber_set_folder_is_ready_to_burn(tmp_path, names, template):
    folder = str(tmp_path / "gerbers")
    _write(folder, names)
    assert detect_format(folder) == "gerber_set"
    doc = import_file(folder)
    _check_board(doc)
    out = str(tmp_path / "out.lbrn2")
    assert "deviation" in export_lbrn2(doc, template, out)   # exact-size check


def test_gerber_set_from_zip_and_multiselect(tmp_path):
    folder = str(tmp_path / "g")
    paths = _write(folder, KICAD_NAMES)
    z = str(tmp_path / "board.zip")
    with zipfile.ZipFile(z, "w") as zf:
        for p in paths:
            zf.write(p, "fab/" + os.path.basename(p))
    _check_board(import_file(z))
    _check_board(import_file(paths))                 # list = multi-select


def test_npth_goes_to_screw_layer(tmp_path):
    folder = str(tmp_path / "g")
    _write(folder, KICAD_NAMES)
    doc = import_file(folder)
    screws = [s for s in doc.shapes if s.cut_index == 4]
    assert len(screws) == 1 and screws[0].rx == pytest.approx(1.5)


def test_double_sided_set(tmp_path):
    names = dict(KICAD_NAMES)
    names["board-F_Cu.gbr"] = "%TF.FileFunction,Copper,L1,Top*%\n" + COPPER_TOP
    folder = str(tmp_path / "g")
    _write(folder, names)
    doc = import_file(folder)
    assert doc.top_shapes, "top copper should be kept for the side-B export"
    assert any(s.role == "trace_top" for s in doc.top_shapes)


def test_single_layer_still_imports_with_a_tip(tmp_path):
    p = _write(str(tmp_path), {"x-B_Cu.gbr": COPPER})[0]
    doc = import_file(p)
    assert doc.shapes
    assert any("select ALL" in w for w in doc.warnings)


def test_clear_polarity_is_subtracted(tmp_path):
    text = (HDR + "%ADD10C,4.000000*%\n"
            "G36*\nX0Y0D02*\nX10000000Y0D01*\nX10000000Y10000000D01*\n"
            "X0Y10000000D01*\nX0Y0D01*\nG37*\n"
            "%LPC*%\nD10*\nX5000000Y5000000D03*\nM02*\n")
    p = _write(str(tmp_path), {"x-B_Cu.gbr": text})[0]
    doc = import_file(p)
    from PySide6.QtCore import QPointF, Qt

    from pcb2lburn.core.stroker import _qpath_from_subpaths
    region = [s for s in doc.shapes if s.role == "trace"]
    assert len(region) == 1
    qp = _qpath_from_subpaths(region[0].subpaths)
    qp.setFillRule(Qt.OddEvenFill)
    assert not qp.contains(QPointF(5, 5))     # cleared hole
    assert qp.contains(QPointF(1, 1))         # copper remains
    assert qp.contains(QPointF(5, 7.5))


def test_drill_in_inches_is_converted(tmp_path):
    inch = "M48\nINCH,LZ\nT1C0.0315\n%\nT1\nX0.1181Y0.1969\nM30\n"
    names = dict(KICAD_NAMES)
    names["board-PTH.drl"] = inch
    names.pop("board-NPTH.drl")
    folder = str(tmp_path / "g")
    _write(folder, names)
    doc = import_file(folder)
    h = [s for s in doc.shapes if s.cut_index == 27][0]
    assert h.rx == pytest.approx(0.0315 * 25.4 / 2, rel=1e-6)
    assert (h.cx, h.cy) == pytest.approx((3.0, 5.0), abs=0.01)


# ---------------------------------------------------------------------------
# native KiCad board reader
# ---------------------------------------------------------------------------
KICAD_PCB = """(kicad_pcb (version 20240108) (generator "pcbnew")
  (gr_rect (start 100 50) (end 130 70) (stroke (width 0.1) (type default))
    (fill none) (layer "Edge.Cuts"))
  (segment (start 105 60) (end 125 60) (width 0.4) (layer "B.Cu") (net 1))
  (arc (start 110 65) (mid 112 63) (end 114 65) (width 0.3) (layer "B.Cu") (net 2))
  (via (at 115 60) (size 0.8) (drill 0.4) (layers "F.Cu" "B.Cu") (net 1))
  (footprint "R" (layer "B.Cu") (at 105 60 90)
    (pad "1" smd rect (at 2 0 90) (size 1 2) (layers "B.Cu" "B.Mask")))
  (footprint "J" (layer "F.Cu") (at 125 60)
    (pad "1" thru_hole circle (at 0 0) (size 1.7 1.7) (drill 1)
      (layers "*.Cu" "*.Mask"))
    (pad "" np_thru_hole circle (at 0 -5) (size 3 3) (drill 3)
      (layers "*.Cu" "*.Mask"))
    (pad "2" thru_hole oval (at 0 6) (size 1.7 2.5) (drill oval 0.8 1.4)
      (layers "*.Cu" "*.Mask")))
)
"""


def _kicad_doc(tmp_path):
    p = tmp_path / "test.kicad_pcb"
    p.write_text(KICAD_PCB)
    from pcb2lburn.importers.kicad_importer import import_kicad_pcb
    from pcb2lburn.importers.base import ImportOptions
    return import_kicad_pcb(str(p), ImportOptions(), use_cli=False)


def test_kicad_native_geometry(tmp_path, template):
    doc = _kicad_doc(tmp_path)
    # KiCad y-down board 100..130 x 50..70 -> y flipped, then moved so the
    # design sits 5 mm from the bed origin: dy = 5 + 70 = 75
    outline = [s for s in doc.shapes if s.cut_index == 17]
    bb = outline[0].bbox()
    assert (bb.min_x, bb.min_y, bb.max_x, bb.max_y) == pytest.approx(
        (100, 5, 130, 25), abs=1e-6)

    def ky(y):  # KiCad y -> output y
        return -y + 75

    pads = [s for s in doc.shapes if s.role == "pad"]
    # footprint rotated 90°: local (2,0) -> KiCad (105, 58); pad 1x2 -> 2x1
    rpad = [p for p in pads if abs(p.bbox().min_x - 104) < 1e-6]
    assert rpad, "rotated SMD pad not at the expected position"
    b = rpad[0].bbox()
    assert (b.width, b.height) == pytest.approx((2.0, 1.0), abs=1e-6)
    assert ((b.min_y + b.max_y) / 2) == pytest.approx(ky(58), abs=1e-6)

    holes = [s for s in doc.shapes if s.cut_index == 27]
    screws = [s for s in doc.shapes if s.cut_index == 4]
    assert len(holes) == 3        # via 0.4, pad 1.0, oval slot
    assert len(screws) == 1 and screws[0].rx == pytest.approx(1.5)
    assert screws[0].cy == pytest.approx(ky(55))
    slot = [h for h in holes if h.bbox().height > 1.3]
    assert slot and slot[0].bbox().height == pytest.approx(1.4, abs=1e-3)

    # arc direction: its midpoint (112, 63) is copper, the far side is not
    assert not _etch_contains(doc, 112.0, ky(63))
    assert _etch_contains(doc, 112.0, ky(67))
    # straight trace protected, bare board burned
    assert not _etch_contains(doc, 110.0, ky(60))
    assert _etch_contains(doc, 110.0, ky(68))

    out = str(tmp_path / "k.lbrn2")
    assert "deviation" in export_lbrn2(doc, template, out)


def test_kicad_sexpr_parser_handles_strings_and_nesting():
    from pcb2lburn.importers.kicad_importer import parse_sexpr
    tree = parse_sexpr('(a "x y" (b 1 2) (c "q\\"uote") d)')
    assert tree == ["a", "x y", ["b", "1", "2"], ["c", 'q"uote'], "d"]


def test_kicad_detected_by_extension(tmp_path):
    p = tmp_path / "x.kicad_pcb"
    p.write_text(KICAD_PCB)
    assert detect_format(str(p)) == "kicad"


def test_arc3_direction_helper():
    from pcb2lburn.core.arcs import arc3
    # counter-clockwise half circle through the top (y-up frame)
    segs = arc3((1.0, 0.0), (0.0, 1.0), (-1.0, 0.0))
    ys = [p[1] for _c1, _c2, p in segs]
    assert max(ys) == pytest.approx(1.0) and min(ys) >= -1e-9
    # clockwise half circle through the bottom
    segs = arc3((1.0, 0.0), (0.0, -1.0), (-1.0, 0.0))
    ys = [p[1] for _c1, _c2, p in segs]
    assert min(ys) == pytest.approx(-1.0) and max(ys) <= 1e-9
    assert math.isclose(segs[-1][2][0], -1.0)


# ---------------------------------------------------------------------------
# regressions found on real boards
# ---------------------------------------------------------------------------
def test_easyeda_g85_slots(tmp_path):
    """EasyEDA writes slots as 'X..Y..G85X..Y..' (canned slot), which the
    Excellon parser does not know — they must become closed slot shapes."""
    drill = ("M48\nMETRIC,LZ,000.000\n;FILE_FORMAT=3:3\n;TYPE=PLATED\nT01C0.800\n"
             "T02C1.000\n%\nT01\nX003000Y005000\nT02\nX010000Y002000G85X010000Y004000\n"
             "T01\nX017000Y005000\nM30\n")
    names = dict(EASYEDA_NAMES)
    names["Drill_PTH_Through.DRL"] = drill
    folder = str(tmp_path / "g")
    _write(folder, names)
    doc = import_file(folder)
    holes = [s for s in doc.shapes if s.cut_index == 27]
    assert len(holes) == 3
    slot = [h for h in holes if h.bbox().height > 2.5]
    assert len(slot) == 1
    b = slot[0].bbox()
    assert (b.width, b.height) == pytest.approx((1.0, 3.0), abs=1e-3)
    assert ((b.min_x + b.max_x) / 2, (b.min_y + b.max_y) / 2) == pytest.approx((10, 3), abs=1e-6)


def test_unreadable_drill_file_does_not_lose_the_board(tmp_path):
    names = dict(KICAD_NAMES)
    names["board-PTH.drl"] = "M48\nMETRIC\nT1C0.8\n%\nT1\nX1.0Y1.0Q7?!\nM30\n"
    folder = str(tmp_path / "g")
    _write(folder, names)
    doc = import_file(folder)
    assert any(s.cut_index == 9 for s in doc.shapes)
    if not any(s.cut_index == 27 for s in doc.shapes):
        assert doc.warnings[0].startswith("HOLES MISSING")


def test_aperture_macro_pad_is_one_shape(tmp_path):
    """KiCad round-rect pads are macros of overlapping circles and rects;
    LightBurn's even-odd fill would leave the overlaps unburned."""
    macro = ("%AMRoundRect*\n0 Rectangle with rounded corners*\n"
             "21,1,$1,$2,0,0,0*\n1,1,0.5,0.75,0.25*\n1,1,0.5,-0.75,0.25*\n"
             "1,1,0.5,0.75,-0.25*\n1,1,0.5,-0.75,-0.25*\n%\n")
    text = (HDR + macro + "%ADD10RoundRect,2.000000X1.000000*%\nD10*\n"
            f"X{_c(5)}Y{_c(5)}D03*\nM02*\n")
    p = _write(str(tmp_path), {"x-F_Cu.gbr": "%TF.FileFunction,Copper,L1,Top*%\n" + text})[0]
    doc = import_file(p)
    pads = [s for s in doc.shapes if s.role == "pad"]
    assert len(pads) == 1, "macro primitives must be merged into a single pad"
    b = pads[0].bbox()
    assert (b.width, b.height) == pytest.approx((2.0, 1.0), abs=1e-3)


def test_double_sided_top_pads_stay_out_of_bottom_file(tmp_path):
    top = (HDR + "%ADD10C,0.400000*%\n%ADD11R,1.000000X1.000000*%\nD10*\n"
           f"X{_c(15)}Y{_c(2)}D02*\nX{_c(15)}Y{_c(8)}D01*\n"
           f"D11*\nX{_c(15)}Y{_c(8)}D03*\nM02*\n")
    names = dict(KICAD_NAMES)
    names["board-F_Cu.gbr"] = "%TF.FileFunction,Copper,L1,Top*%\n" + top
    folder = str(tmp_path / "g")
    _write(folder, names)
    doc = import_file(folder)
    bottom_pads = [s for s in doc.shapes if s.role == "pad"]
    assert all(getattr(s, "side", "") != "top" for s in bottom_pads)
    assert any(s.role == "pad" for s in doc.top_shapes)


def test_no_outline_warns_and_merges_copper(tmp_path):
    names = {k: v for k, v in KICAD_NAMES.items() if "Edge_Cuts" not in k}
    folder = str(tmp_path / "g")
    _write(folder, names)
    doc = import_file(folder)
    assert doc.warnings[0].startswith("No board outline found")
    assert len([s for s in doc.shapes if s.role == "trace"]) == 1
    assert not any(s.cut_index == 2 for s in doc.shapes)   # no marks


def test_gui_imports_a_file_list(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    app = QApplication.instance() or QApplication([])  # noqa: F841
    from pcb2lburn.gui.main_window import MainWindow
    paths = _write(str(tmp_path / "g"), KICAD_NAMES)
    w = MainWindow()
    try:
        w._import_source = paths
        orig = QMessageBox.information
        QMessageBox.information = staticmethod(lambda *a, **k: None)
        try:
            from PySide6.QtWidgets import QProgressDialog
            w._progress = QProgressDialog()
            w._on_import_done(import_file(paths))
        finally:
            QMessageBox.information = orig
        assert any(s.cut_index == 9 for s in w.doc.shapes)
        assert all(isinstance(f, str) for f in w._recent_files())
    finally:
        w.close()


def test_kicad_filled_and_stroked_graphic_stays_on_the_board(tmp_path):
    """A filled gr_rect with a stroke width used to share its vertices with
    the stroke and was transformed twice — landing far off the board."""
    board = KICAD_PCB.replace(
        "  (segment (start 105 60)",
        '  (gr_rect (start 110 52) (end 114 55) (stroke (width 0.2) (type solid))'
        ' (fill solid) (layer "B.Cu"))\n  (segment (start 105 60)')
    p = tmp_path / "t.kicad_pcb"
    p.write_text(board)
    from pcb2lburn.importers.kicad_importer import import_kicad_pcb
    from pcb2lburn.importers.base import ImportOptions
    doc = import_kicad_pcb(str(p), ImportOptions(), use_cli=False)
    board = [s for s in doc.shapes if s.role == "outline"][0].bbox()
    for s in doc.shapes + (doc.preview_shapes or []):
        if s.role not in ("mark", "outline", "outline_check"):
            b = s.bbox()
            assert board.min_x - 1e-6 <= b.min_x and b.max_x <= board.max_x + 1e-6
            assert board.min_y - 1e-6 <= b.min_y and b.max_y <= board.max_y + 1e-6
    # the rectangle (KiCad y 52..55 -> 75-55..75-52 = 20..23) is copper: not etched
    assert not _etch_contains(doc, 112, 21.5)


def test_via_in_pad_is_merged_in_each_file(tmp_path):
    """Vias (both sides) inside a top-only thermal pad: in the top file they
    must form ONE pad shape (even-odd fill would leave the overlaps unburned);
    the bottom file keeps the via pads on their own."""
    top = (HDR + "%ADD10C,0.400000*%\n%ADD11R,3.000000X3.000000*%\n%ADD12C,0.600000*%\n"
           f"D10*\nX{_c(15)}Y{_c(2)}D02*\nX{_c(15)}Y{_c(8)}D01*\n"
           f"D11*\nX{_c(10)}Y{_c(5)}D03*\n"
           f"D12*\nX{_c(9.5)}Y{_c(5)}D03*\nX{_c(10.5)}Y{_c(5)}D03*\nM02*\n")
    bottom = (HDR + "%ADD10C,0.500000*%\n%ADD12C,0.600000*%\n"
              f"D10*\nX{_c(2)}Y{_c(2)}D02*\nX{_c(5)}Y{_c(2)}D01*\n"
              f"D12*\nX{_c(9.5)}Y{_c(5)}D03*\nX{_c(10.5)}Y{_c(5)}D03*\nM02*\n")
    names = {k: v for k, v in KICAD_NAMES.items() if "drl" not in k}
    names["board-F_Cu.gbr"] = "%TF.FileFunction,Copper,L1,Top*%\n" + top
    names["board-B_Cu.gbr"] = "%TF.FileFunction,Copper,L2,Bot*%\n" + bottom
    folder = str(tmp_path / "g")
    _write(folder, names)
    doc = import_file(folder)
    top_pads = [s for s in doc.top_shapes if s.role == "pad"]
    near = [s for s in top_pads if abs((s.bbox().min_x + s.bbox().max_x) / 2 - 10) < 2]
    assert len(near) == 1
    b = near[0].bbox()
    assert (b.width, b.height) == pytest.approx((3, 3), abs=1e-3)
    bottom_vias = [s for s in doc.shapes if s.role == "pad"]
    assert len(bottom_vias) == 2
