"""Identify what each file of a PCB fabrication output set contains.

Every EDA tool can export Gerber + Excellon, but each names the files its own
way. Detection uses, in order of reliability:

1. File content
   * Excellon drill files (``M48`` header) — plated / non-plated from the
     KiCad ``TF.FileFunction`` comment, Altium/EasyEDA ``;TYPE=`` lines or
     the file name.
   * Gerber X2 ``%TF.FileFunction`` attributes (KiCad 5+, Altium, EasyEDA
     Pro, Fusion 360, LibrePCB, Horizon EDA, ...) — exact, tool-independent.
   * Gerber X1 ``%IN<name>*%`` image names (Eagle) and ``G04 Layer: <name>``
     comments (EasyEDA Std) are matched like file names.
2. File-name conventions of KiCad, Altium / Protel, Eagle / Fusion 360,
   EasyEDA, DipTrace, Proteus, OrCAD / Allegro, PADS, gEDA/pcb-rnd,
   Fritzing and generic fab-house names.

Only the layers needed for laser PCB making are used: top/bottom copper,
board outline and drill files. Everything else (silkscreen, masks, paste,
inner layers, drawings, job files) is recognised so it can be reported and
skipped instead of being mistaken for copper.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Iterable, List, Optional

# layer kinds
TOP_COPPER = "top_copper"
BOTTOM_COPPER = "bottom_copper"
INNER_COPPER = "inner_copper"
OUTLINE = "outline"
DRILL_PTH = "drill_pth"
DRILL_NPTH = "drill_npth"
TOP_MASK = "top_mask"
BOTTOM_MASK = "bottom_mask"
TOP_SILK = "top_silk"
BOTTOM_SILK = "bottom_silk"
TOP_PASTE = "top_paste"
BOTTOM_PASTE = "bottom_paste"
OTHER = "other"          # drawings, fab/assembly, keep-out, job files, ...
UNKNOWN = "unknown"      # not a Gerber/Excellon file at all

KIND_LABELS = {
    TOP_COPPER: "top copper",
    BOTTOM_COPPER: "bottom copper",
    INNER_COPPER: "inner copper (ignored)",
    OUTLINE: "board outline",
    DRILL_PTH: "drill (plated)",
    DRILL_NPTH: "drill (non-plated)",
    TOP_MASK: "top solder mask (ignored)",
    BOTTOM_MASK: "bottom solder mask (ignored)",
    TOP_SILK: "top silkscreen (ignored)",
    BOTTOM_SILK: "bottom silkscreen (ignored)",
    TOP_PASTE: "top paste (ignored)",
    BOTTOM_PASTE: "bottom paste (ignored)",
    OTHER: "other (ignored)",
    UNKNOWN: "not a Gerber/drill file (ignored)",
}

USED_KINDS = (TOP_COPPER, BOTTOM_COPPER, OUTLINE, DRILL_PTH, DRILL_NPTH)

GERBER_EXTENSIONS = {
    ".gbr", ".ger", ".gbx", ".pho", ".art", ".gtl", ".gbl", ".gts", ".gbs",
    ".gto", ".gbo", ".gtp", ".gbp", ".gko", ".gm", ".gml", ".gd1", ".gg1",
    ".gpt", ".gpb", ".cmp", ".sol", ".stc", ".sts", ".plc", ".pls", ".crc",
    ".crs", ".dim", ".mil", ".top", ".bot", ".smt", ".smb", ".sst", ".ssb",
    ".spt", ".spb", ".oln", ".out", ".bor", ".gtm", ".gbm", ".gtg", ".gbg",
}
_GERBER_EXT_RE = re.compile(r"^\.(g\d{1,2}|gp\d{1,2}|gm\d{1,2}|g\d{1,2}l|gl\d{1,2})$")
DRILL_EXTENSIONS = {".drl", ".xln", ".exc", ".drd", ".tap", ".nc", ".txt",
                    ".drill", ".tx1", ".exl", ".dri"}
_IGNORED_EXTENSIONS = {".gbrjob", ".json", ".rep", ".rul", ".extrep", ".apr",
                       ".apr_lib", ".drr", ".ldp", ".zip", ".pdf", ".md",
                       ".html", ".csv", ".xls", ".xlsx", ".ipc", ".d356",
                       ".step", ".stp", ".png", ".jpg", ".svg", ".dxf",
                       ".kicad_pcb", ".kicad_pro", ".kicad_sch", ".kicad_prl",
                       ".pcbdoc", ".schdoc", ".brd", ".sch", ".lbrn2", ".lbrn"}


def is_candidate_file(path: str) -> bool:
    """Could this file belong to a Gerber/drill set (cheap, name-only)?"""
    ext = os.path.splitext(path)[1].lower()
    if ext in _IGNORED_EXTENSIONS:
        return False
    return (ext in GERBER_EXTENSIONS or ext in DRILL_EXTENSIONS
            or bool(_GERBER_EXT_RE.match(ext)))


@dataclass
class LayerFile:
    path: str
    kind: str
    reason: str            # how it was identified (shown in import warnings)
    priority: int = 0      # outline only: lower = better candidate

    @property
    def name(self) -> str:
        return os.path.basename(self.path)


# ---------------------------------------------------------------------------
# content sniffing
# ---------------------------------------------------------------------------
def _read_head(path: str, size: int = 16384) -> str:
    try:
        with open(path, "r", errors="ignore") as fh:
            return fh.read(size)
    except OSError:
        return ""


_EXCELLON_RE = re.compile(r"^\s*(M48|METRIC|INCH|;\s*DRILL|;FILE_FORMAT|T\d+C[\d.]+)",
                          re.MULTILINE | re.IGNORECASE)
_GERBER_RE = re.compile(r"%FS[LT]?[AI]X\d\dY\d\d|%MO(MM|IN)\*%|^G04 |^D\d+\*", re.MULTILINE)
_FILE_FUNCTION_RE = re.compile(r"TF\.FileFunction,([^*%\r\n]+)")
_IMAGE_NAME_RE = re.compile(r"%IN([^*%]*)\*%")
_EASYEDA_LAYER_RE = re.compile(r"^G04 Layer:\s*([^*\r\n]+)", re.MULTILINE)


def looks_like_excellon(head: str) -> bool:
    if _GERBER_RE.search(head) and "M48" not in head:
        return False
    return bool(_EXCELLON_RE.search(head))


def looks_like_gerber(head: str) -> bool:
    return bool(_GERBER_RE.search(head))


def _drill_plating(head: str, name: str) -> Optional[str]:
    h = head.lower()
    n = name.lower()
    m = _FILE_FUNCTION_RE.search(head)
    if m:
        f = m.group(1).lower()
        if f.startswith("nonplated"):
            return DRILL_NPTH
        if f.startswith("plated"):
            return DRILL_PTH
    if re.search(r";\s*type\s*=\s*non[_ -]?plated", h):
        return DRILL_NPTH
    if re.search(r"(^|[^a-z])(npth|non[_ -]?plated|unplated|nplated)", n):
        return DRILL_NPTH
    return DRILL_PTH


def _kind_from_file_function(func: str) -> Optional[str]:
    parts = [p.strip().lower() for p in func.split(",")]
    head = parts[0]
    if head == "copper":
        side = parts[2] if len(parts) > 2 else ""
        if side.startswith("top"):
            return TOP_COPPER
        if side.startswith("bot"):
            return BOTTOM_COPPER
        return INNER_COPPER
    if head == "profile":
        return OUTLINE
    side = parts[1] if len(parts) > 1 else ""
    top = side.startswith("top")
    if head == "soldermask":
        return TOP_MASK if top else BOTTOM_MASK
    if head == "legend":
        return TOP_SILK if top else BOTTOM_SILK
    if head == "paste":
        return TOP_PASTE if top else BOTTOM_PASTE
    if head == "plated":
        return DRILL_PTH
    if head == "nonplated":
        return DRILL_NPTH
    return OTHER


# ---------------------------------------------------------------------------
# name rules (applied to the file name, the Eagle %IN name and the EasyEDA
# "G04 Layer:" comment). Order matters: non-copper layers are tested first
# because their names often contain "top"/"bottom" too.
# ---------------------------------------------------------------------------
def _norm(text: str) -> str:
    return re.sub(r"[\s.\-]+", "_", text.lower())


_NAME_RULES = [
    # (kind, regex on normalised name) — first match wins
    (OTHER, r"drill_?map|drl_?map|drill_?draw|drill_?guide|drilldrawing|fab(rication)?_|"
            r"_fab$|courtyard|assembly|assy|documentlayer|document|drawing|"
            r"keep_?out|readme|job$|ref_?des|component_?outline|_crtyd|"
            r"adhesive|glue|_adh|user_|dwgs|cmts|eco\d|margin|board_?setup"),
    (TOP_PASTE, r"(f_|top_?|t_|front_?)paste|paste_?(top|front)|(top|front)_?cream|"
                r"cream_?(top|front)|toppaste|tcream"),
    (BOTTOM_PASTE, r"(b_|bottom_?|bot_?|back_?)paste|paste_?(bot|bottom|back)|"
                   r"(bottom|back|bot)_?cream|cream_?(bot|bottom|back)|bcream"),
    (TOP_MASK, r"(f_|top_?|t_|front_?)(solder_?)?mask|(solder_?)?mask_?(top|front)|"
               r"(top|front)_?(solder_?)?(stop|resist)|topsoldermask|tsm|f_mask"),
    (BOTTOM_MASK, r"(b_|bottom_?|bot_?|back_?)(solder_?)?mask|(solder_?)?mask_?(bot|bottom|back)|"
                  r"(bottom|back|bot)_?(solder_?)?(stop|resist)|bottomsoldermask|bsm|b_mask"),
    (TOP_SILK, r"(f_|top_?|t_|front_?)(silk|legend|overlay)|(silk|legend|overlay)\w*_?(top|front)|"
               r"topsilk|f_silks|tss"),
    (BOTTOM_SILK, r"(b_|bottom_?|bot_?|back_?)(silk|legend|overlay)|"
                  r"(silk|legend|overlay)\w*_?(bot|bottom|back)|bottomsilk|b_silks|bss"),
    (OUTLINE, r"edge_?cuts|edgecuts|board_?outline|boardoutline|outline|profile|"
              r"dimension|mill(ing)?|contour|border|board_?edge|_oln$|mechanical_?1$|mech1"),
    (INNER_COPPER, r"in\d+_cu|inner_?\d*|internal_?plane|mid_?layer|midlayer|"
                   r"inner_?layer|plane\d|^l[2-9]_|_l[2-9]$"),
    (TOP_COPPER, r"f_cu|top_?layer|toplayer|top_?copper|copper_?top|"
                 r"front_?copper|copper_?front|component_?side|^top$|_top$|^top_|"
                 r"layer_?1$|^l1_|_l1$|signal_?top|top_?signal|cu_?top|top_?cu"),
    (BOTTOM_COPPER, r"b_cu|bottom_?layer|bottomlayer|bot_?layer|bottom_?copper|"
                    r"copper_?bottom|back_?copper|copper_?back|solder_?side|"
                    r"^bottom$|_bottom$|^bottom_|^bot$|_bot$|signal_?bot|"
                    r"bot(tom)?_?signal|cu_?bot|bot_?cu"),
    (OTHER, r"silk|legend|overlay|mask|paste|drill_?draw"),
]
_NAME_RULES = [(k, re.compile(p)) for k, p in _NAME_RULES]

_EXT_RULES = {
    # Altium / Protel / most fab-house conventions
    ".gtl": TOP_COPPER, ".gbl": BOTTOM_COPPER,
    ".gts": TOP_MASK, ".gbs": BOTTOM_MASK,
    ".gto": TOP_SILK, ".gbo": BOTTOM_SILK,
    ".gtp": TOP_PASTE, ".gbp": BOTTOM_PASTE,
    ".gko": OUTLINE, ".gml": OUTLINE, ".gm": OUTLINE, ".gm1": OUTLINE,
    ".gd1": OTHER, ".gg1": OTHER, ".gpt": OTHER, ".gpb": OTHER,
    ".gtm": TOP_MASK, ".gbm": BOTTOM_MASK,
    # Eagle CAM processor (legacy)
    ".cmp": TOP_COPPER, ".sol": BOTTOM_COPPER,
    ".stc": TOP_MASK, ".sts": BOTTOM_MASK,
    ".plc": TOP_SILK, ".pls": BOTTOM_SILK,
    ".crc": TOP_PASTE, ".crs": BOTTOM_PASTE,
    ".dim": OUTLINE, ".mil": OUTLINE,
    # Proteus / OrCAD / misc
    ".top": TOP_COPPER, ".bot": BOTTOM_COPPER,
    ".smt": TOP_MASK, ".smb": BOTTOM_MASK,
    ".sst": TOP_SILK, ".ssb": BOTTOM_SILK,
    ".spt": TOP_PASTE, ".spb": BOTTOM_PASTE,
    ".oln": OUTLINE, ".out": OUTLINE, ".bor": OUTLINE,
}

# Outline-candidate ranking when several files could be the outline.
_OUTLINE_PRIORITY = {"x2": 0, "name": 1, ".gko": 3, ".gm1": 2, ".gml": 2,
                     ".gm": 2, ".dim": 2, ".mil": 4}


def _kind_from_name(text: str) -> Optional[str]:
    n = _norm(text)
    for kind, rx in _NAME_RULES:
        if rx.search(n):
            return kind
    return None


def classify_file(path: str) -> LayerFile:
    name = os.path.basename(path)
    stem, ext = os.path.splitext(name)
    ext = ext.lower()
    head = _read_head(path)

    if ext == ".gbrjob" or head.lstrip().startswith("{"):
        return LayerFile(path, OTHER, "Gerber job file")

    # --- drill files ---------------------------------------------------------
    if looks_like_excellon(head):
        kind = _drill_plating(head, name)
        return LayerFile(path, kind, "Excellon drill file")

    if not looks_like_gerber(head):
        return LayerFile(path, UNKNOWN, "no Gerber/Excellon header")

    # --- Gerber X2 attributes (exact) ----------------------------------------
    m = _FILE_FUNCTION_RE.search(head)
    if m:
        kind = _kind_from_file_function(m.group(1))
        if kind:
            return LayerFile(path, kind, f"Gerber X2 FileFunction '{m.group(1).strip()}'",
                             _OUTLINE_PRIORITY["x2"])

    # --- names embedded in the file (Eagle %IN, EasyEDA G04 Layer:) ---------
    for rx, label in ((_IMAGE_NAME_RE, "image name"), (_EASYEDA_LAYER_RE, "layer comment")):
        im = rx.search(head)
        if im and im.group(1).strip():
            kind = _kind_from_name(im.group(1).strip())
            if kind:
                return LayerFile(path, kind, f"{label} '{im.group(1).strip()}'",
                                 _OUTLINE_PRIORITY["name"])

    # --- file name -----------------------------------------------------------
    # A layer-specific extension (Altium .GTL, Eagle .cmp, ...) is more
    # reliable than words in the project name ("power-supply.GTL").
    if ext in _EXT_RULES:
        kind = _EXT_RULES[ext]
        return LayerFile(path, kind, f"extension {ext}", _OUTLINE_PRIORITY.get(ext, 5))
    kind = _kind_from_name(stem)
    if kind:
        return LayerFile(path, kind, "file name", _OUTLINE_PRIORITY["name"])
    if _GERBER_EXT_RE.match(ext):
        if ext.startswith(".gm"):
            return LayerFile(path, OTHER, f"mechanical layer {ext}")
        return LayerFile(path, INNER_COPPER, f"inner layer {ext}")
    return LayerFile(path, OTHER, "unrecognised Gerber layer")


@dataclass
class LayerSet:
    top_copper: Optional[LayerFile] = None
    bottom_copper: Optional[LayerFile] = None
    outline: Optional[LayerFile] = None
    drills: List[LayerFile] = None
    ignored: List[LayerFile] = None

    def summary(self) -> List[str]:
        lines = []
        for label, lf in (("Top copper", self.top_copper),
                          ("Bottom copper", self.bottom_copper),
                          ("Board outline", self.outline)):
            lines.append(f"{label}: {lf.name} ({lf.reason})" if lf
                         else f"{label}: — not found")
        if self.drills:
            for d in self.drills:
                lines.append(f"{KIND_LABELS[d.kind].capitalize()}: {d.name}")
        else:
            lines.append("Drill files: — not found")
        return lines


def build_layer_set(paths: Iterable[str]) -> LayerSet:
    """Classify every file and pick one file per used layer."""
    files = [classify_file(p) for p in paths]
    ls = LayerSet(drills=[], ignored=[])

    def pick(kind):
        cands = [f for f in files if f.kind == kind]
        if not cands:
            return None
        # prefer exact (X2) identification, then the shortest name — e.g.
        # 'board-F_Cu.gbr' over 'board-F_Cu-backup.gbr'
        cands.sort(key=lambda f: (f.priority, len(f.name)))
        for extra in cands[1:]:
            ls.ignored.append(LayerFile(extra.path, extra.kind,
                                        f"duplicate {KIND_LABELS[kind]}"))
        return cands[0]

    ls.top_copper = pick(TOP_COPPER)
    ls.bottom_copper = pick(BOTTOM_COPPER)
    ls.outline = pick(OUTLINE)
    ls.drills = [f for f in files if f.kind in (DRILL_PTH, DRILL_NPTH)]
    ls.ignored += [f for f in files if f.kind not in USED_KINDS]
    return ls
