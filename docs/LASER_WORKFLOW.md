# Laser workflow and LightBurn layers

Every exported `.lbrn2` uses the LightBurn layers (cut settings) of the
bundled reference file `pcb2lburn/resources/reference_output.lbrn2`,
byte-for-byte, plus one generated **mark** layer. Speeds and powers are
tuned for the reference machine (fiber laser) — tune them in LightBurn for
yours and save your own copy.

## Layers

| LightBurn layer | Mode | Priority | What lands on it |
|---|---|---|---|
| 29 — Outline Check | Cut (low power) | 0 | Copy of the board outline: dry-run / alignment check |
| 27 — Hole Cut | Offset fill | 1 | Plated holes and vias (PTH), slots |
| 4 — screw cut | Cut | 2 | Non-plated / mounting holes (NPTH) |
| 9 — Copper Trace Cut | Scan (fill) | 3 | **Etch region** = board outline − (traces ∪ pads ∪ pours). Everything that must *not* stay copper |
| 6 — Solder Pad Mask Remove | Scan (fill) | 4 | Pads and via rings — opens the solder mask over them |
| 17 — Board Cut OUT | Cut (10 passes, wobble) | 5 | The board outline |
| 2 — mark | Cut | 6 | Four alignment ticks crossing the board edges |

LightBurn runs layers in priority order. Most reference layers are saved
with **Output off** (as in the reference file) — switch on the layers for
the step you are doing.

### Why the copper layer is "inverted"

Layer 9 holds a single shape: the board area with every trace, pad and pour
cut out as a hole. LightBurn's fill burns the *inside* of that shape, i.e.
everywhere copper must be removed, and leaves the circuit untouched. The
tests check thousands of points on real trace centre-lines to guarantee no
trace is ever burned.

## Typical single-sided run

1. Fix the copper-clad board on the bed. Run **Outline Check** (29) to see
   where the board will be and align it.
2. **Copper Trace Cut** (9): removes copper / resist around the circuit.
3. **Hole Cut** (27) and **screw cut** (4): holes.
4. After applying solder mask (optional): **Solder Pad Mask Remove** (6).
5. **Board Cut OUT** (17).

Keep the board in place between steps — every file shares the same
coordinates, so the layers line up exactly.

## Double-sided boards

A design with copper on both sides is detected automatically (one EasyEDA
SVG with both layers, a Gerber set with top + bottom copper, or a KiCad
board with tracks on both sides). You can also load the top side from a
second file (Tools → Double-Sided Mode → File → Open Top Side).

**File → Export Double-Sided** writes:

* `<name>_bottom.lbrn2` — bottom etch, pads, holes, outline, marks
* `<name>_top.lbrn2` — top etch and pads **mirrored about the board centre**,
  plus the *same, unmirrored* marks

Burn the bottom file (the marks are burned into the backing material along
the board edges), flip the board **left ↔ right** into the same marks, burn
the top file. The marks belong to the bed, not the board, so they are
identical in both files.

## Mirroring — check once per setup

The app never mirrors the main exported side: the output preview shows the
board exactly as seen from the **top** in your EDA tool (Gerber and KiCad
coordinates are top-view; EasyEDA SVG too).

What the laser burns is what you see in the preview, looking down at the
bed. Before the first real board, check the orientation with something
asymmetric (copper text, an IC footprint):

* Copper burned with the **top** layer facing the laser must look like the
  EDA top view.
* Copper burned with the **bottom** layer facing the laser must look
  **mirrored** compared with the EDA top view (you are looking at the
  board from below).

If it does not, use **Mirror X** (select all, Edit → Transform) before export,
or mirror in LightBurn. For double-sided boards the top file is already
mirrored relative to the bottom file (see above) — verify the pair with a
test burn on scrap material.

## Alignment marks

Four short tick lines, one per board edge, perpendicular to the edge and
crossing it. Their size follows the board (1.5 % of the larger dimension,
0.8–2 mm per half). Each tick slides along its edge to a spot where its
inner half does not touch any trace or pad; if a ground pour reaches the
edge it may touch the pour (reported on import). The first burn splits each
tick across the edge — inner half on the board, outer half on the backing —
so the board can be put back in exactly the same place.

## Changing layers

* **Per shape:** select shapes → choose a layer in the Layers dock.
* **In bulk:** Tools → Layer Mapping (which role goes to which layer).
* Layer settings are read-only until "Unlock reference settings" is
  checked — exports then intentionally differ from the reference.
