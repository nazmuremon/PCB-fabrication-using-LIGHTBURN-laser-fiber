# PCB2LBurn Studio — Development Notes

Notes for anyone working on the code. Related documents:
- [README](../README.md): user guide (features, workflow, shortcuts)
- [EXPORTING.md](EXPORTING.md): how each EDA tool should export
- [LASER_WORKFLOW.md](LASER_WORKFLOW.md): layers, burn order, double-sided boards
- [ANALYSIS.md](ANALYSIS.md): analysis of the reference files and the `.lbrn2`
  format conventions (VertList/PrimList encoding, CutSetting tables)

## What this is

PCB2LBurn Studio is a PySide6 desktop app (plus a headless CLI). It converts
PCB designs into LightBurn `.lbrn2` files for laser PCB manufacturing. Inputs:
- Gerber RS-274X and Excellon sets
- native KiCad boards
- EasyEDA SVG
- DXF, vector PDF and bitmaps

Everything on the LightBurn side comes from the bundled reference file
`pcb2lburn/resources/reference_output.lbrn2`: CutSetting blocks, root
attributes, element order and shape encoding.

```
pip install -r requirements-dev.txt
python -m pytest tests                 # ~65 tests, ~20 s
python -m pcb2lburn                    # GUI
python -m pcb2lburn convert <inputs…> -o out.lbrn2 [--double-sided]
build_windows.bat  /  ./build_linux.sh  # portable build -> dist/ (zip / tar.gz)
```

## Repo layout

```
pcb2lburn/
  cli.py            entry point: `convert` subcommand (headless) or the GUI
  app.py            QApplication setup; opens files given on the command line
  core/
    geometry.py     model: PathShape/EllipseShape/RectShape, Affine, BBox,
                    exact bezier bbox; Document (+ preview_shapes, top_shapes)
    arcs.py         exact arcs as cubic beziers (centre / 3-point / circle)
    template.py     reference loader; MARK layer; user overrides (layer 6)
    lbrn2_writer.py serializer + independent read-back bbox verification
                    (blocks export > 0.001 mm); auto-closes open fill shapes
    stroker.py      stroke -> closed outline (QPainterPathStroker, round caps)
    boolean.py      etch region = board - union(copper); compose_polarity
                    (dark/clear sequences, merged pads); copper collision
                    queries for mark placement (all at 100x scale)
    doubleside.py   build_top_document (mirror about board centre),
                    attach_top_document (two-file registration by outline)
    units.py        SVG length parsing, DXF $INSUNITS table
  importers/
    __init__.py     detect_format + import_file dispatcher; native EDA project
                    files get an "export Gerbers" error with instructions
    base.py         roles, DEFAULT_ROLE_TO_CUTINDEX, ImportOptions
    layer_detect.py which file is which layer: Gerber X2 FileFunction,
                    Eagle %IN, EasyEDA layer comments, Altium/Eagle/Protel
                    extensions, then name patterns; Excellon sniffing + PTH/NPTH
    gerber_set.py   Gerber/Excellon -> shapes with gerbonara (no SVG detour):
                    flashes = pads, draws/regions = copper, clear polarity
                    composed, outline loops stitched, drills/slots (incl. G85)
    kicad_importer.py  .kicad_pcb: kicad-cli plot (KiCad 7+) when installed,
                    otherwise a native s-expression reader (tracks, arcs, vias,
                    zones, pads of every shape, graphics, footprints)
    pcb_finalize.py shared finishing: move to positive bed coordinates,
                    outline -> Outline Check, copper inversion, alignment
                    marks, pad merging per output file
    svg_importer.py SVG + EasyEDA semantics, inversion, alignment marks
    dxf_importer.py ezdxf make_path; CIRCLE/ELLIPSE stay exact
    pdf_importer.py PyMuPDF get_drawings, pt -> mm
    image_importer.py  potrace (NOTE: potracer 0.0.4 nonzero = BACKGROUND,
                    array is inverted on purpose)
  gui/
    main_window.py  everything is wired together here
    canvas.py       CanvasView (zoom/pan/grid/measure/add-disc/arrow-nudge),
                    rulers; scene coords = mm y-up, view flips y
    items.py        ShapeItem <-> model binding
    commands.py     QUndoCommands (Transform/Delete/SetLayer/AddShape)
    overlay.py      selection bbox + corner scale handles
    layers_dock.py  layer table (reference values read-only until unlocked)
    properties_dock.py, dialogs.py, workers.py, theme.py
tests/              invariants and every input path are covered here
```

## Invariants (do not break; tests enforce them)

1. **Reference verbatim**: the six reference CutSettings (indices 4, 6, 9,
   17, 27, 29) are written byte-identical to `reference_output.lbrn2`.
   Exception: two workflow overrides on layer 6 (maxPower 20→15, interval
   0.0084667 = 3000 LPI), applied in `template.apply_workflow_overrides()`.
   Never hardcode settings anywhere else.
2. **Exact dimensions**: nothing is auto-fitted, centred or scaled. Every
   export re-parses the written XML, recomputes the bbox, and blocks the
   export if it deviates > 0.001 mm from the scene (`lbrn2_writer.verify_export`).
   The only automatic move is the translation into positive bed coordinates
   (`pcb_finalize.move_to_positive`). It is reported in the import warnings.
3. **Closed on fill layers**: LightBurn deletes open shapes on Scan/Offset
   layers. Importers close or convert everything; `_autoclose_for_fill` in the
   writer is the last-resort guard.
4. **Copper layer is inverted**: layer 9 holds ONE multi-subpath shape =
   board outline − union(traces ∪ pads), even-odd filled. Never emit direct
   trace fills on layer 9 when an outline exists, because that etches the
   copper you want to keep.
5. **Unique layer priorities**: reference priorities are 0..5; the generated
   mark layer uses 6. A collision makes LightBurn reshuffle its cut list.
6. **No overlapping shapes on one fill layer**: LightBurn fills a layer
   even-odd, so where two shapes overlap, nothing is burned. Every shape that
   can overlap is unioned first:
   - aperture-macro pads (several primitives) → one shape
   - KiCad custom/chamfered pads → one shape
   - through-hole pads present on both copper layers → one pad (side `both`)
   - via-in-pad and thermal-pad via arrays → merged per output file
     (`pcb_finalize.merge_overlapping_pads`)
   - copper without a board outline → merged per side

## PCB import pipeline (Gerber / KiCad)

1. **Find the layers** (`layer_detect.build_layer_set`). Gerber X2
   attributes win. Then come tool-specific header comments, then
   extensions, then file-name patterns. Silkscreen, mask, paste and
   fab/assembly files are ignored. Excellon files are recognised by content.
   Plating comes from the X2 attribute, `;TYPE=NON_PLATED`, or "NPTH" in
   the name.
2. **Convert each layer** (`gerber_set`):
   - Copper: flashes → pads (one shape per flash). Draws and regions → copper.
     If a layer uses clear polarity, it is composed in file order into one
     region.
   - Outline: centrelines (the drawn width is ignored), stitched into closed
     loops. Open fragments such as dimension marks or EasyEDA's "+" markers
     are dropped with a warning.
   - Drill: holes and slots. Sizes come from each tool's own unit. Canned
     `G85` slots are rewritten to route commands before parsing. An
     unreadable drill file produces a `HOLES MISSING` warning instead of
     failing the import.
3. **Roles**: bottom copper → `trace`, top copper → `trace_top`. Pads carry
   `shape.side`. A pad found identically on both layers becomes one `both`
   pad.
4. **Finish** (`pcb_finalize.finalize_board`): move into positive
   coordinates, duplicate the outline to layer 29, invert the copper per side,
   add alignment marks, then merge overlapping pads in each output file.

KiCad boards: `kicad-cli` (KiCad 7+, found on PATH or in the standard
install folders) plots F.Cu/B.Cu/Edge.Cuts + Excellon. Its output then goes
through the Gerber pipeline above. Without KiCad, the native reader builds the
same roles directly. Its only known gap is text on copper layers, which is
skipped with a warning.

KiCad uses y-down coordinates. The reader maps (x, y) → (x, −y), the same
mapping as KiCad's own Gerber output. For rotations, KiCad's `(at x y r)`
has r counter-clockwise in the y-down view, so it is applied as
`Affine.rotate_deg(-r)` before the flip. A pad's own `at` angle is
absolute; only its position goes through the footprint transform.

Pixel comparisons on real boards (KiCad 8 and 10 projects): native reader
vs `kicad-cli` agree exactly on pads, holes and outline. Copper differs only
by the skipped copper text.

## EasyEDA SVG path (`svg_importer.py`)

1. **Scale**: mm-per-unit strictly from width/height + viewBox. Page-anchored
   y-flip: y_mm = (vb.y+vb.h−y)·sy.
2. **Roles** via EasyEDA attrs:
   - layerid 1 → trace_top, 2 → trace, 10 → outline
   - part_pad/pad_shell → pad
   - pad_hole (r>0) → hole
   - part_hole → mech_hole
   - part_via → pad + hole

   Each shape also records its side in `shape.side`.
3. **Stroke handling** (`_add_pathlike`): filled paths get their open
   subpaths closed. Stroked geometry for a fill layer becomes its closed
   outline (`stroker.py`, round caps). Zero-length "dot" strokes become exact
   circles. Stroke widths are in user units, and `PathShape.transform`
   scales them exactly once.
4. **Inversion** (`_invert_copper_layer`): etch = outline − union(copper).
   The union is a pairwise `united()` tree reduction (`boolean._union_all`),
   not one WindingFill path. Stroke outlines wind by drawing direction, and
   opposite windings would cancel at trace junctions;
   `tests/test_junctions.py` guards this. On double-sided boards each side
   gets its own etch. The top side is stored unmirrored in `doc.top_shapes`,
   and top-only pads are removed from the bottom file.
5. **Alignment marks** (`_add_alignment_marks`): four ticks on layer 2
   ("mark", Cut, priority 6, doOutput 0), one per edge, crossing the border.
   - Size: t = clamp(1.5 % of the larger board dimension, 0.8..2.0 mm).
   - Placement slides along the edge from the midpoint and must clear
     copper. The fallbacks, in order: ignore ground pours (with a warning),
     then an outward-only tick.
   - Double-sided boards: the mirrored position is checked against the top
     copper as well.

## Double-sided model

- One file with both copper layers → detected automatically.
- Two files: Tools → Double-Sided Mode, then File → Open Top Side. The top
  doc registers to the bottom by the board-outline centre.
- Export (File → Export Double-Sided, or CLI `--double-sided`) writes
  `<base>_bottom.lbrn2` and `<base>_top.lbrn2`.
  - Marks have identical coordinates in both files.
  - The top artwork is mirrored about the board centre's X axis.
  - Any later whole-design move is compensated via
    `doc.board_center_at_import`.

## GUI notes / bugs already hit once

- **QAction.triggered passes a `checked` bool.** A slot connected with
  `functools.partial(...)` fails silently. Use `lambda checked=False: ...`
  (tests/test_gui_actions.py).
- QGraphicsView consumes the arrow keys. CanvasView intercepts them and
  emits `arrowNudged` when a selection exists.
- Scene coordinates ARE model coordinates (mm, y-up); the views apply
  scale(z, −z).
- Undo: the Document is the single source of truth. Every command mutates
  the model, then calls back into MainWindow.
- The LightBurn exe path lives in QSettings ("lightburnExe") and is
  auto-detected by `dialogs.detect_lightburn_exe`.

## Checking output with LightBurn

- LightBurn is single-instance: launching it with a file path hands the file
  to the running instance.
- If LightBurn runs as administrator, Windows UIPI blocks simulated input
  from normal processes. Start it normally when automating.
- Polarity check without LightBurn: LightBurn's fill is even-odd over the
  shape's subpaths. `QPainterPath.contains()` with OddEvenFill reproduces it,
  and that is how the tests assert burned vs protected points.

## Loose ends

- Edits made in the app are not reflected into `doc.top_shapes`; only a
  whole-design translation is compensated at export. Rotating or scaling
  before a double-sided export is not supported.
- Kerf compensation (offsetting the etch by half the beam width) is not
  implemented on purpose. LightBurn's own kerf offset does it.
- The native KiCad reader skips text on copper layers. kicad-cli or a Gerber
  export includes it.
- Inner layers of multilayer boards are reported and ignored. A laser
  process makes at most two copper sides.
- Bitmap import is trace-only by design (the reference has no Image layer).
