# Reference File Analysis — PCB2LBurn Studio

Analysis performed before implementation, per project brief. The two reference files do
**not** correspond shape-for-shape (the .lbrn2 was manually edited in LightBurn); geometry
was therefore *not* matched between them. The SVG informed the input side; the .lbrn2 is
the authoritative template for everything LightBurn-side.

---

## 1. Input format — `reference_design.svg`

**Producer:** EasyEDA PCB export (identified by `c_partid`, `c_etype`, `layerid`,
`c_origin`, `net`, `gge*` ids and the EasyEDA layer CSS block).

**Units / coordinate system:**

| Property | Value |
|---|---|
| `width` / `height` | `154.94mm` × `95.758mm` |
| `viewBox` | `3962.1 3000.3 610 377` |
| mm per user unit | 154.94 / 610 = **0.254 mm exactly** (= 10 mil, EasyEDA's native unit) |
| Y axis | SVG standard: **y-down**, origin top-left of viewBox |
| Transforms | none in this export (`transform=` count: 0); no `<defs>`/`<use>`/`<text>`/`<image>` |

Both axes agree: 377 × 0.254 = 95.758 mm. The mm-per-unit factor is derived from
`width`/`viewBox`, never assumed.

**Geometry inventory (body elements by `layerid`):**

| layerid | EasyEDA meaning | Elements found |
|---|---|---|
| 2 | Bottom copper | 62 `polyline` (stroked traces), 47 `path` (solid copper regions, `type="solid"`), 31 `polygon` + 31 `circle` (pad shells inside pad groups), 31 `g` |
| 11 | Multi-layer (through-hole) | 133 `g` (pad groups), 117 `circle`, 112 `ellipse`, 27 `polyline`, 2 `polygon` |
| 10 | Board outline | 1 `polyline` (the board rectangle) |

**Role markers (EasyEDA attributes):**
- `c_partid="part_pad"` (176) — pad groups; children: `c_etype="pad_shell"` (copper pad, 160),
  `c_etype="pad_hole"` (drill circle, 160 — `r="0"` on SMD pads, `r>0` on through-hole),
  `c_etype="pad_outer"` (solder-mask expansion outline, 11)
- `c_partid="part_hole"` (5) — mechanical/screw holes
- `c_partid="part_via"` (2) — vias (outer ring + inner hole circle)

---

## 2. Output template — `reference_output.lbrn2`

**Root element:**

```xml
<LightBurnProject AppVersion="1.6.03" FormatVersion="1" MaterialHeight="0" MirrorX="False" MirrorY="False">
```

**Element order (top to bottom):**
`Thumbnail` → `VariableText` → `UIPrefs` → 6 × `CutSetting` → all `Shape` elements → `Notes` (`ShowOnLoad="0" Notes=""`).

**VariableText block:** Start=0, End=999, Current=0, Increment=1, AutoAdvance=0.
**UIPrefs block:** 14 `Optimize_*` values (ByLayer=0, ByGroup=-1, ByPriority=1,
WhichDirection=0, InnerToOuter=1, ByDirection=0, ReduceTravel=1, HideBacklash=0,
ReduceDirChanges=0, ChooseCorners=0, AllowReverse=1, RemoveOverlaps=0,
OptimalEntryPoint=0, OverlapDist=0.025). All copied verbatim.

**All CutSetting blocks (every attribute, verbatim):**

| # | type | index | name | Every child element |
|---|---|---|---|---|
| 1 | Cut | 4 | screw cut | maxPower=20, maxPower2=20, speed=100, priority=2, doOutput=0, tabCount=1, tabCountMax=1 |
| 2 | Scan | 6 | Solder Pad Mask Remove | maxPower=20, maxPower2=20, speed=1500, crossHatch=1, priority=4, doOutput=0, globalRepeat=2, tabCount=1, tabCountMax=1 |
| 3 | Scan | 9 | Copper Trace Cut | maxPower=100, maxPower2=20, speed=1500, crossHatch=1, dotWidth=0.005, interval=0.01, angle=90, autoRotate=1, priority=3, doOutput=0, tabCount=1, tabCountMax=1 |
| 4 | Cut | 17 | Board Cut OUT | maxPower=100, maxPower2=20, speed=1000, wobbleSize=0.08, wobbleEnable=1, numPasses=10, tabsEnabled=1, priority=5, doOutput=0, tabCount=1, tabCountMax=1 |
| 5 | Offset | 27 | Hole Cut | minPower=2, maxPower=70, maxPower2=20, speed=500, dotWidth=0.005, useDotCorrection=1, interval=0.01, priority=1, doOutput=0, globalRepeat=3, tabCount=1, tabCountMax=1 |
| 6 | Cut | 29 | Outline Check | maxPower=20, maxPower2=20, speed=1500, subname="Outline Check", priority=0, globalRepeat=2, tabCount=1, tabCountMax=1 |

Note: `doOutput=0` on 5 of 6 layers (all but "Outline Check") — the reference author keeps
output disabled by default. Copied verbatim, as required.

**Shape encoding conventions found:**
- Only two shape types are used: `Ellipse` (280) and `Path` (234). No Rect/Group/Image/Text.
- `Ellipse`: `<Shape Type="Ellipse" CutIndex="n" Rx=".." Ry=".."><XForm>a b c d e f</XForm></Shape>` —
  radii in local units, XForm carries scale/rotation/translation (reference uses scale −0.25399962,
  i.e. the 0.254 SVG factor with a 180° manual rotation).
- `Path`: `<Shape Type="Path" CutIndex="n" VertID=".." [PrimID=".."]>` with `<XForm>`,
  `<VertList>` and `<PrimList>`:
  - VertList: `V{x} {y}` per vertex followed by control tokens. Real controls:
    `c0x{X}c0y{Y}` (control *leaving* the vertex) and `c1x{X}c1y{Y}` (control *entering*).
    A bare `c0x1` / `c1x1` (x=1, **no y token**) is LightBurn's sentinel for "no control on
    this side". Pure line vertices are written `c0x1c1x1`.
  - PrimList: either the shorthand `LineClosed` (all-line closed loop) or explicit prims
    `L{i} {j}` / `B{i} {j}` concatenated (`B` = cubic bezier using vertex i's c0 and vertex
    j's c1). A closed contour's last prim connects back to its first vertex index.
  - LightBurn dedupes identical geometry: later shapes may carry `VertID`/`PrimID`
    referencing an earlier shape's lists with no inline `VertList`/`PrimList`.
    (Our writer always emits inline lists with unique IDs — equally valid, no dedup needed.)
- Units in the file are **mm**, y-up (LightBurn workspace convention).
- Number style: plain decimals, ~7-8 significant digits, no exponents.

---

## 3. Inferred layer mapping (SVG role → LightBurn CutIndex)

Corroborated by shape counts in the reference (e.g. exactly 4 ellipses on "screw cut" vs 5
`part_hole` in the SVG; 139 ellipses on "Hole Cut" vs ~160 drill circles; trace paths on
CutIndex 9):

| Input role (EasyEDA) | → LightBurn layer |
|---|---|
| Copper etch region — board outline − union(traces ∪ pads), inverted exactly like the reference's board-sized layer-9 boundary paths | **9 — Copper Trace Cut** (Scan) |
| Pad shells (`pad_shell`) and mask outlines (`pad_outer`), via outer rings | **6 — Solder Pad Mask Remove** (Scan) |
| Drill holes (`pad_hole` with r>0), via holes | **27 — Hole Cut** (Offset) |
| Mechanical holes (`part_hole`) | **4 — screw cut** (Cut) |
| Board outline (layerid 10) | **17 — Board Cut OUT** (Cut) |
| (nothing auto-assigned) | 29 — Outline Check (in the reference this holds a manual duplicate of the outline) |

The mapping is a default; it can be changed per-shape (Layers dock) or in bulk
(Tools → Layer Mapping).

## 4. Ambiguities found (and decisions taken)

1. **Reference files diverge numerically** (as warned): the .lbrn2 was rotated 180° and
   hand-edited (shape counts differ from the SVG). Only settings/structure/encoding were taken
   from it.
2. **Stroked traces**: EasyEDA exports traces as stroked open polylines (stroke-width =
   trace width) and round through-hole pads as zero-length thick strokes ("dots").
   LightBurn *removes* open shapes on fill-mode (Scan/Offset) layers, so stroked geometry
   destined for a fill layer is converted at import to its true closed outline (round
   caps/joins, native beziers); dots become exact circles (Ø = stroke width). This matches
   the closed trace outlines seen in the reference .lbrn2. Filled paths with unclosed
   subpaths are closed explicitly (SVG fill semantics). A final writer-side guard closes
   anything still open on a fill layer, so LightBurn's "open shapes removed" warning can
   never trigger.
3. **`pad_outer` (11 elements)**: solder-mask expansion outlines. Mapped to layer 6
   ("Solder Pad Mask Remove") alongside pad shells since that is mask-removal geometry;
   reassign/delete in the GUI if unwanted.
4. **"Outline Check" (29)**: exists in the reference as a duplicate of the board outline on a
   separate verification layer. The importer replicates this: the board outline is
   automatically duplicated onto layer 29, so all six reference layers are populated
   exactly like the reference file.
5. **Zero-radius `pad_hole` circles** (SMD pads): degenerate geometry, skipped on import.
6. **`doOutput=0`** on most reference layers means LightBurn will show those layers with
   Output off after loading an exported file. Faithful to the reference by requirement.
7. **Y-flip convention**: SVG is y-down, LightBurn y-up. We map the SVG *page* to the
   workspace: `x_mm = (x−viewBox.x)·s`, `y_mm = (viewBox.y+viewBox.h−y)·s`. This preserves
   dimensions and page position exactly and never mirrors the board; Mirror X/Y buttons are
   the only way to flip.
8. **Layer palette colors** are not stored in .lbrn2 (LightBurn derives them from the layer
   index); the GUI uses LightBurn's standard 30-color palette for preview swatches.
