# Getting your board out of your EDA tool

PCB2LBurn Studio needs **copper + board outline + drill holes**. Every PCB
program can write these as **Gerber (RS-274X) + Excellon drill** files — the
same files you would send to a PCB fab. KiCad boards can also be opened
directly.

> **Rule of thumb:** export the normal fab output, then open the **folder** or
> the **.zip** (File → Open Gerber Folder…, or File → Open… and pick the zip),
> or select **all** the files at once in File → Open…. Silkscreen, solder
> mask, paste and drawing layers are recognised and skipped automatically.

What the app uses from the set:

| Layer | Used for |
|---|---|
| Top copper / bottom copper | Copper etch region (inverted), pads |
| Board outline (profile / edge cuts / keep-out / mechanical 1) | Board cut-out, outline check, copper inversion boundary, alignment marks |
| Plated drill (PTH, vias) | Hole Cut layer |
| Non-plated drill (NPTH, mounting holes) | Screw cut layer |

Layers are identified from Gerber X2 attributes when present (exact), from
the names written inside the file (Eagle `%IN`, EasyEDA `G04 Layer:`) and
from the file-name conventions of each tool listed below. The import dialog
lists which file was used for which layer — check it once for a new tool.

---

## KiCad (5, 6, 7, 8, 9, 10)

**Easiest:** File → Open… → pick the `.kicad_pcb` file.

* If KiCad 7+ is installed, `kicad-cli` plots the board to Gerber/drill
  automatically (identical to fab output).
* Without KiCad installed the board file is read natively: tracks, arcs,
  vias, all pad shapes (incl. custom), filled zones, graphic copper and the
  Edge.Cuts outline. Only **text on copper layers** is skipped (a warning
  says so) — export Gerbers if your board has copper text.
* Fill zones before saving (press **B** in the PCB editor) — unfilled zones
  have no copper in the file.

**Gerber route:** PCB Editor → File → Fabrication Outputs → **Gerbers**
(include F.Cu, B.Cu, Edge.Cuts) → **Generate Drill Files…** (Excellon,
*PTH and NPTH in separate files* recommended). Open the output folder.

## Altium Designer / CircuitMaker / CircuitStudio

File → Fabrication Outputs → **Gerber Files** and **NC Drill Files**. The
outline is taken from `.GKO` (keep-out) or `.GM1` / `.GM` (mechanical 1) —
put your board shape on one of them. Altium puts drill files in a separate
`NC Drill Files` folder: open the parent `Output Files\Fabrication` folder,
sub-folders are scanned.

## Autodesk Eagle / Fusion 360 Electronics

Fusion 360: Manufacturing → **Export Gerber, NC Drill…** (zip). Eagle: CAM
Processor → load the default CAM job → **Process Job** (zip). Legacy Eagle
names (`.cmp` top, `.sol` bottom, `.dim` / `.mil` outline, `.drd` drill) and
the newer `copper_top.gbr` / `profile.gbr` names are both recognised.

## EasyEDA Standard / EasyEDA Pro / LCEDA

**Fabrication → PCB Fabrication File (Gerber)** → *Generate Gerber* (zip).
Open the zip. EasyEDA's `Gerber_TopLayer.GTL`, `Gerber_BottomLayer.GBL`,
`Gerber_BoardOutlineLayer.GKO`, `Drill_PTH_Through.DRL` and
`Drill_NPTH_Through.DRL` are recognised.

EasyEDA **SVG export** also works (Document → Export → SVG) and carries the
full layer information — this was the original input format of the app.

## DipTrace

File → Export → **Gerber…** (select Top, Bottom, Board Outline) and
File → Export → **N/C Drill…**.

## Proteus (ARES / PCB Design)

Output → **Generate Gerber/Excellon Files…** — select Top Copper, Bottom
Copper, Board Edge and Drill.

## OrCAD / Allegro PCB Editor

Manufacture → Artwork (Gerber RS-274X, include the board outline film) and
Manufacture → NC → **NC Drill**. Name the films `TOP`, `BOTTOM`, `OUTLINE`
(or keep the defaults) — names containing top/bottom/outline are recognised.

## PADS / Xpedition

CAM Documents → Routing (Top / Bottom), Drill Drawing excluded, NC Drill.
Enable Gerber X2 attributes if available for exact layer identification.

## LibrePCB / Horizon EDA / gEDA pcb-rnd / Fritzing

All write Gerber with standard names (LibrePCB and Horizon also X2
attributes). Fritzing: File → Export → for Production → **Extended Gerber**.

---

## Formats that cannot be opened directly

Native project files of closed tools (`.PcbDoc`, `.brd`, `.epro`, `.pcb`)
cannot be read without their program — the app tells you to export Gerbers
instead. ODB++ and IPC-2581 are not supported; export Gerber instead.

## Units, origin and position

* Gerber `%MOMM` / `%MOIN` and Excellon `METRIC` / `INCH` are honoured;
  everything is converted to millimetres with no scaling or fitting.
* Gerber is a top-view format: the board is imported exactly as seen from
  the top in your EDA tool. Nothing is mirrored automatically (see the
  mirroring note in the [laser workflow](LASER_WORKFLOW.md)).
* Boards placed at negative coordinates (KiCad's default page origin) are
  moved — translation only — so they sit 5 mm from the bed origin. The
  import dialog reports the exact offset.
* If drill holes land outside the board, the import dialog warns: the drill
  file's units or number format were probably exported differently from the
  Gerbers (re-export drills in mm, decimal format).
