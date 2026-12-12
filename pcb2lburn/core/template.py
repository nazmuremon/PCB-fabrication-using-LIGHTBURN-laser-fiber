"""Reference-template loader.

Reads the authoritative reference .lbrn2 and extracts everything that must be
reproduced verbatim in exported files: root attributes, VariableText, UIPrefs,
every CutSetting block (all children, in order), and the Notes element.

Shapes and the Thumbnail in the reference are intentionally ignored — the
reference geometry was hand-edited and must never be copied.
"""
from __future__ import annotations

import os
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class CutSetting:
    """One CutSetting block. children preserves order: [(tag, Value), ...]."""
    type: str
    children: List[Tuple[str, str]] = field(default_factory=list)

    def get(self, tag: str, default: str = "") -> str:
        for t, v in self.children:
            if t == tag:
                return v
        return default

    def set(self, tag: str, value: str) -> None:
        for i, (t, _v) in enumerate(self.children):
            if t == tag:
                self.children[i] = (tag, value)
                return
        self.children.append((tag, value))

    @property
    def index(self) -> int:
        return int(self.get("index", "0"))

    @property
    def name(self) -> str:
        return self.get("name", f"Layer {self.index}")

    def clone(self) -> "CutSetting":
        return CutSetting(self.type, list(self.children))


# LightBurn's standard 30-colour layer palette (index -> #RRGGBB).
# Not stored in .lbrn2 files; used for preview swatches only.
LIGHTBURN_PALETTE = [
    "#000000", "#0000FF", "#FF0000", "#00E000", "#D0D000", "#FF8000",
    "#00E0E0", "#FF00FF", "#B4B4B4", "#0000A0", "#A00000", "#00A000",
    "#A0A000", "#C08000", "#00A0A0", "#A000A0", "#808080", "#7D87B9",
    "#BB7784", "#4A6FE3", "#D33F6A", "#8CD78C", "#F0B98D", "#F6C4E1",
    "#FA9ED4", "#500A78", "#B45A00", "#004754", "#86FA88", "#FFDB66",
]


def layer_color(index: int) -> str:
    return LIGHTBURN_PALETTE[index % len(LIGHTBURN_PALETTE)]


@dataclass
class ReferenceTemplate:
    root_attrs: List[Tuple[str, str]] = field(default_factory=list)
    variable_text: List[Tuple[str, str]] = field(default_factory=list)
    ui_prefs: List[Tuple[str, str]] = field(default_factory=list)
    cut_settings: List[CutSetting] = field(default_factory=list)
    notes_attrs: List[Tuple[str, str]] = field(default_factory=list)
    source_path: str = ""

    def cut_setting_by_index(self, index: int) -> Optional[CutSetting]:
        for cs in self.cut_settings:
            if cs.index == index:
                return cs
        return None

    def indices(self) -> List[int]:
        return [cs.index for cs in self.cut_settings]

    def clone(self) -> "ReferenceTemplate":
        return ReferenceTemplate(
            root_attrs=list(self.root_attrs),
            variable_text=list(self.variable_text),
            ui_prefs=list(self.ui_prefs),
            cut_settings=[cs.clone() for cs in self.cut_settings],
            notes_attrs=list(self.notes_attrs),
            source_path=self.source_path,
        )


class TemplateError(Exception):
    pass


# Generated (non-reference) layer for board-repositioning alignment marks.
# Burned into the backing material around the board corners so the board can
# be taken out (e.g. for solder-mask spraying) and placed back precisely.
MARK_LAYER_INDEX = 2


def make_mark_cut_setting() -> CutSetting:
    # priority 6: AFTER all reference stages (0..5) — a colliding priority
    # makes LightBurn reshuffle its cut list, displacing "Outline Check"
    # from the top. doOutput=0 follows the reference convention (only the
    # framing layer 29 ships enabled; stages are switched on per burn).
    return CutSetting(type="Cut", children=[
        ("index", str(MARK_LAYER_INDEX)),
        ("name", "mark"),
        ("maxPower", "80"),
        ("maxPower2", "80"),
        ("speed", "800"),
        ("numPasses", "1"),
        ("priority", "6"),
        ("doOutput", "0"),
        ("tabCount", "1"),
        ("tabCountMax", "1"),
    ])


def ensure_mark_layer(template: "ReferenceTemplate") -> "ReferenceTemplate":
    """Append the 'mark' layer unless the template already has that index."""
    if template.cut_setting_by_index(MARK_LAYER_INDEX) is None:
        template.cut_settings.append(make_mark_cut_setting())
    return template


# User-requested deviations from the reference file (see README):
# "Solder Pad Mask Remove" (index 6) runs at 3000 lines per inch, power 15.
MASK_REMOVE_INDEX = 6
MASK_REMOVE_POWER = "15"
MASK_REMOVE_INTERVAL_MM = 25.4 / 3000.0   # 3000 LPI


def apply_workflow_overrides(template: "ReferenceTemplate") -> "ReferenceTemplate":
    """Deliberate user overrides on top of the verbatim reference settings."""
    mask = template.cut_setting_by_index(MASK_REMOVE_INDEX)
    if mask is not None:
        mask.set("maxPower", MASK_REMOVE_POWER)
        mask.set("interval", f"{MASK_REMOVE_INTERVAL_MM:.7f}".rstrip("0"))
    return ensure_mark_layer(template)


def _value_children(elem: ET.Element) -> List[Tuple[str, str]]:
    return [(child.tag, child.get("Value", "")) for child in elem]


def load_template(path: str) -> ReferenceTemplate:
    try:
        tree = ET.parse(path)
    except (ET.ParseError, OSError) as exc:
        raise TemplateError(f"Cannot read reference template '{path}': {exc}") from exc

    root = tree.getroot()
    if root.tag != "LightBurnProject":
        raise TemplateError(f"'{path}' is not a LightBurn project file "
                            f"(root element is <{root.tag}>)")

    tpl = ReferenceTemplate(source_path=path)
    tpl.root_attrs = list(root.attrib.items())

    for elem in root:
        if elem.tag == "VariableText":
            tpl.variable_text = _value_children(elem)
        elif elem.tag == "UIPrefs":
            tpl.ui_prefs = _value_children(elem)
        elif elem.tag == "CutSetting":
            cs = CutSetting(type=elem.get("type", "Cut"),
                            children=_value_children(elem))
            tpl.cut_settings.append(cs)
        elif elem.tag == "Notes":
            tpl.notes_attrs = list(elem.attrib.items())

    if not tpl.cut_settings:
        raise TemplateError(f"Reference template '{path}' contains no CutSetting blocks")
    return tpl


def default_template_path() -> str:
    """Bundled copy of the reference file (works from source and PyInstaller)."""
    if getattr(sys, "_MEIPASS", None):
        base = os.path.join(sys._MEIPASS, "pcb2lburn", "resources")  # type: ignore[attr-defined]
    else:
        base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "resources")
    return os.path.join(base, "reference_output.lbrn2")


def load_default_template() -> ReferenceTemplate:
    """Reference template + mark layer + user workflow overrides."""
    return apply_workflow_overrides(load_template(default_template_path()))
