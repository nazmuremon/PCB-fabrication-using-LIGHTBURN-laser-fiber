# PCB2LBurn Studio

**Turn any PCB design into a ready-to-burn LightBurn file for laser PCB
fabrication.**

PCB2LBurn Studio is a desktop app (Windows, Linux, macOS) that converts a PCB
design — a KiCad board or the Gerber + drill files of **any** EDA tool — into
a LightBurn `.lbrn2` project with every layer of the job already on the
right LightBurn layer: inverted copper etch region, pads, plated and
non-plated holes, board cut-out, outline check and alignment marks for
double-sided boards. Dimensions are exact to 0.001 mm and verified on every
export.

```
KiCad / Altium / Eagle / EasyEDA / ...  ──►  PCB2LBurn Studio  ──►  LightBurn  ──►  laser
```

## Features

- **Opens what you already have**
  - KiCad `.kicad_pcb` boards directly (KiCad 5 – 10), with or without KiCad
    installed
  - Gerber RS-274X + Excellon drill sets from KiCad, Altium Designer,
    Eagle / Fusion 360, EasyEDA Std & Pro, DipTrace, Proteus, OrCAD /
    Allegro, PADS, CircuitMaker, LibrePCB, Horizon EDA, gEDA, Fritzing, … —
    as a folder, a `.zip` or a multi-file selection
  - EasyEDA SVG (full layer semantics), DXF, vector PDF, PNG/BMP/JPG (traced)
- **Automatic layer detection** — Gerber X2 attributes, the layer names
  inside the files and the naming conventions of every major tool;
  silkscreen, mask, paste and drawings are recognised and skipped
- **Correct etch polarity** — the copper layer is the board minus traces,
  pads and pours, so the laser removes only what must go
- **Exact geometry** — arcs stay arcs (beziers), pads keep their true shape
  (round, rect, oval, rounded, chamfered, trapezoid, custom, aperture
  macros), clear-polarity Gerber layers are composed correctly, units are
  read from the files; no scaling, fitting or re-centring
- **Double-sided boards** — side-B file pre-mirrored about the board centre,
  shared bed-fixed alignment marks
- **LightBurn-ready** — cut settings copied verbatim from a reference
  project; open-shape problems on fill layers are impossible by design;
  "Export & Open in LightBurn"
- **Editor** — two synchronized previews (input / output), move, rotate,
  mirror, scale, delete, reassign layers, measure, add missing pads/holes,
  full undo/redo
- **Command line** — batch-convert without opening the window

## Install

### Portable edition (no installation, recommended)

Download from the **[Releases](https://github.com/nazmuremon/PCB-fabrication-using-LIGHTBURN-laser-fiber/releases)**
page — Python, Qt and every library are included:

| System | Download | Start |
|---|---|---|
| Windows 10/11 (64-bit) | `PCB2LBurnStudio-<version>-windows-portable.zip` | unzip, double-click `PCB2LBurnStudio.exe` |
| Linux (x86_64) | `PCB2LBurnStudio-<version>-linux-x86_64.tar.gz` | extract, double-click `PCB2LBurnStudio` (`./install-shortcut.sh` adds a menu entry) |

The folder also contains `pcb2lburn-cli` for command-line conversion.
Windows SmartScreen may warn about an unsigned program: *More info → Run
anyway*.

### One-click start from source

Needs Python 3.10+ (and internet on the first start). Clone or download the
repository, then:

- **Windows:** double-click **`run_windows.bat`**
- **Linux:** double-click **`run_linux.sh`** (or `./run_linux.sh`)

The first start creates a private `.venv`, installs all dependencies and
starts the app; later starts open it directly. On Linux it also adds
*PCB2LBurn Studio* to the application menu and tells you which Qt system
packages to install if any are missing.

Manual setup, if you prefer:

```bash
git clone https://github.com/nazmuremon/PCB-fabrication-using-LIGHTBURN-laser-fiber.git
cd PCB-fabrication-using-LIGHTBURN-laser-fiber
python -m venv .venv
# Windows: .venv\Scripts\activate      Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
python -m pcb2lburn
```

### Building the portable edition yourself

- **Windows:** double-click **`build_windows.bat`** →
  `dist\PCB2LBurnStudio\` and `dist\PCB2LBurnStudio-<version>-windows-portable.zip`
- **Linux:** `./build_linux.sh` →
  `dist/PCB2LBurnStudio/` and `dist/PCB2LBurnStudio-<version>-linux-x86_64.tar.gz`
  (build on the oldest distribution you want to support)

Both scripts make their own build environment, install everything, build
with PyInstaller (`pcb2lburn.spec`) and self-test the result. Pushing a tag
`v<version>` builds both editions on GitHub Actions and attaches them to a
release (`.github/workflows/release.yml`).

## Quick start

1. Export your board from your EDA tool — see **[docs/EXPORTING.md](docs/EXPORTING.md)**
   (KiCad users can skip this and open the `.kicad_pcb`).
2. In PCB2LBurn Studio:
   - **File → Open…** — a `.kicad_pcb`, a Gerber `.zip`, or *select all*
     Gerber + drill files at once
   - **File → Open Gerber Folder…** — the folder your EDA tool wrote
3. Check the import report (which file became which layer, board size,
   warnings) and the output preview.
4. **File → Export .lbrn2** (or *Export & Open in LightBurn*). Double-sided
   board? **File → Export Double-Sided**.
5. In LightBurn, enable the layer for the step you are doing and burn — see
   **[docs/LASER_WORKFLOW.md](docs/LASER_WORKFLOW.md)**.

### Command line

```bash
python -m pcb2lburn convert board.kicad_pcb -o board.lbrn2
python -m pcb2lburn convert gerber_output/ -o board.lbrn2
python -m pcb2lburn convert fab.zip -o board.lbrn2 --double-sided
python -m pcb2lburn convert top.gtl bottom.gbl outline.gko drill.drl -o board.lbrn2
python -m pcb2lburn board.kicad_pcb          # open in the app
```

## What goes where

| PCB element | LightBurn layer |
|---|---|
| Etch region (board − copper), per side | 9 — Copper Trace Cut (Scan) |
| Pads, via rings | 6 — Solder Pad Mask Remove (Scan) |
| Plated holes, vias, slots | 27 — Hole Cut (Offset) |
| Non-plated / mounting holes | 4 — screw cut (Cut) |
| Board outline | 17 — Board Cut OUT (Cut) |
| Board outline (copy) | 29 — Outline Check (Cut) |
| Alignment ticks (generated) | 2 — mark (Cut) |

Change it per shape in the Layers dock or for all imports in
Tools → Layer Mapping. Details and the burn order:
[docs/LASER_WORKFLOW.md](docs/LASER_WORKFLOW.md).

## Supported inputs

| Input | Notes |
|---|---|
| KiCad `.kicad_pcb` | Plotted with `kicad-cli` when KiCad 7+ is installed; otherwise read natively (tracks, arcs, vias, all pad shapes incl. custom, zones, graphic copper, Edge.Cuts). Text on copper needs kicad-cli or Gerbers |
| Gerber + Excellon set | Folder, `.zip` or several files. Copper top/bottom, outline, PTH/NPTH drills (incl. slots). Inner layers, mask, silk, paste, drawings skipped |
| Single Gerber / drill file | Imported as that layer only (no inversion) |
| EasyEDA SVG | Traces, pads, holes, vias, outline from EasyEDA's layer attributes |
| Other SVG | KiCad/Altium/Inkscape SVG as plain geometry; mm from width/height/viewBox |
| DXF | `$INSUNITS` honoured; circles stay circles |
| Vector PDF | 1 pt = 25.4/72 mm |
| PNG/BMP/JPG | Vector trace (threshold / invert / DPI) |

Native project files of closed tools (`.PcbDoc`, `.brd`, `.epro`) cannot be
read — export Gerbers from them.

## Accuracy guarantees

- Input dimensions = output dimensions. Every export re-reads the written
  file, recomputes the bounding box and refuses to save if it deviates from
  the design by more than 0.001 mm.
- No automatic scaling, fitting or centring. The only automatic move is a
  pure translation when an EDA origin puts the board at negative
  coordinates (reported in the import dialog).
- Arcs are exact cubic beziers (error < 0.03 % of the radius).
- Copper polarity is verified by tests on real trace centre-lines.

## Keyboard shortcuts

Ctrl+O open · Ctrl+Shift+O open Gerber folder · Ctrl+E export ·
Ctrl+Shift+E export & open in LightBurn · Ctrl+Z / Ctrl+Y undo / redo ·
Del delete · F zoom to fit · M measure · arrows move 1 mm
(Shift = 0.1 mm) · middle-drag or Alt+drag pan · wheel zoom.

## Troubleshooting

| Problem | Fix |
|---|---|
| "No top or bottom copper layer found" | The set has no copper Gerber, or it uses unusual names. Rename to e.g. `board-F_Cu.gbr` / `board-B_Cu.gbr`, or export with Gerber X2 attributes |
| "No board outline found — NOT inverted" | Include the outline layer (Edge.Cuts / GKO / GM1 / profile) in the export |
| Holes outside the board | Drill file in different units / number format than the Gerbers — re-export the drill in mm, decimal |
| Board appears mirrored | See *Mirroring* in [docs/LASER_WORKFLOW.md](docs/LASER_WORKFLOW.md) |
| Copper text missing (KiCad) | Install KiCad 7+ (kicad-cli) or open the Gerbers instead |
| Zone/pour missing (KiCad) | Refill zones (B) and save the board before importing |

## Development

```bash
pip install -r requirements-dev.txt
python -m pytest tests
```

- [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) — architecture, invariants,
  how the importers work
- [docs/ANALYSIS.md](docs/ANALYSIS.md) — the `.lbrn2` format and the
  reference-file analysis
- [CHANGELOG.md](CHANGELOG.md)

Project layout:

```
pcb2lburn/
  core/        geometry model, arcs, booleans (etch region), stroker,
               .lbrn2 writer + verification, template, double-sided logic
  importers/   kicad_importer, gerber_set + layer_detect, svg, dxf, pdf,
               image, pcb_finalize (inversion, outline check, marks)
  gui/         PySide6 main window, canvas, docks, dialogs
  resources/   reference_output.lbrn2 (LightBurn template)
  cli.py       command-line conversion
tests/         pytest suite
docs/          user and developer documentation
```
