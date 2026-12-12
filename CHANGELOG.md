# Changelog

## 1.1.0

### Added
- **KiCad boards** (`.kicad_pcb`, KiCad 5–10) open directly. Uses
  `kicad-cli` when KiCad 7+ is installed, otherwise a native reader for
  tracks, arcs, vias, every pad shape (incl. custom and chamfered), filled
  zones, graphic copper and the Edge.Cuts outline (also inside footprints).
- **Complete Gerber + Excellon sets from any EDA tool** — open a folder, a
  `.zip` or select several files. Layers are identified from Gerber X2
  attributes, embedded layer names (Eagle, EasyEDA) and the file-naming
  conventions of KiCad, Altium, Eagle / Fusion 360, EasyEDA, DipTrace,
  Proteus, OrCAD / Allegro, PADS and others. The full PCB pipeline (copper
  inversion, outline check, alignment marks, double-sided split) now runs
  for Gerber and KiCad input, not only for EasyEDA SVG.
- Native Gerber geometry conversion: flashes with any aperture (incl.
  macros) become exact pads, draws become closed trace outlines, regions
  keep their arcs, clear-polarity (`%LPC%`) layers are composed with
  boolean operations.
- Plated vs. non-plated drill detection (per file and per tool); routed
  slots become closed slot outlines; warning when drill holes fall outside
  the board (unit / format mismatch).
- Boards at negative EDA coordinates are translated onto the bed (reported).
- **File → Open Gerber Folder…** and multi-file selection in File → Open.
- Command line: `python -m pcb2lburn convert INPUT… -o OUT.lbrn2
  [--double-sided]`; files given on the command line open in the app.
- Clear error for native project files of closed tools (`.PcbDoc`, `.brd`)
  explaining how to export Gerbers.
- Excellon canned slots (`G85`, used by EasyEDA and others) are supported.
- Overlapping shapes on one layer are merged, so LightBurn's even-odd fill
  can no longer leave holes: aperture-macro pads, through-hole pads on both
  copper layers, via-in-pad / thermal-pad vias, and copper on boards
  without an outline.
- An unreadable drill file gives a `HOLES MISSING` warning instead of
  aborting the whole import. A missing board outline is reported.

### Fixed
- Double-sided boards: pads that exist only on the top side no longer
  appear in the bottom file.

### Changed
- Single Gerber files are converted natively instead of via an SVG round
  trip and get their role from the layer detection.
- Documentation reorganised into `docs/` (export guide per EDA tool, laser
  workflow, development notes).

## 1.0.0

- First release: EasyEDA SVG, Gerber, Excellon, DXF, PDF and bitmap import;
  copper inversion; alignment marks; double-sided export; LightBurn
  integration; exact-dimension export verification.
