"""Shared importer plumbing: errors, options, role -> LightBurn layer mapping."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict


class ImporterError(Exception):
    """Raised with a human-readable reason; shown verbatim in the error dialog."""


# Geometry roles recognised across importers.
ROLE_TRACE = "trace"
ROLE_TRACE_TOP = "trace_top"
ROLE_PAD = "pad"
ROLE_MASK = "mask"
ROLE_HOLE = "hole"
ROLE_MECH_HOLE = "mech_hole"
ROLE_OUTLINE = "outline"
ROLE_OUTLINE_CHECK = "outline_check"
ROLE_MARK = "mark"
ROLE_UNKNOWN = "unknown"

ROLE_LABELS = {
    ROLE_TRACE: "Copper traces (bottom)",
    ROLE_TRACE_TOP: "Copper traces (top side)",
    ROLE_PAD: "Pads",
    ROLE_MASK: "Solder mask openings",
    ROLE_HOLE: "Drill holes",
    ROLE_MECH_HOLE: "Mechanical / screw holes",
    ROLE_OUTLINE: "Board outline",
    ROLE_OUTLINE_CHECK: "Outline check (outline duplicate)",
    ROLE_MARK: "Alignment marks",
    ROLE_UNKNOWN: "Unclassified",
}

# Default mapping to the reference file's CutSetting indices (see ANALYSIS.md):
#   4  screw cut | 6 Solder Pad Mask Remove | 9 Copper Trace Cut
#   17 Board Cut OUT | 27 Hole Cut | 29 Outline Check
# The board outline is additionally duplicated onto "Outline Check" (29),
# exactly like the reference file, so all six reference layers are populated.
DEFAULT_ROLE_TO_CUTINDEX: Dict[str, int] = {
    ROLE_TRACE: 9,
    ROLE_TRACE_TOP: 9,   # top-side etch uses the same Copper Trace Cut settings
    ROLE_PAD: 6,
    ROLE_MASK: 6,
    ROLE_HOLE: 27,
    ROLE_MECH_HOLE: 4,
    ROLE_OUTLINE: 17,
    ROLE_OUTLINE_CHECK: 29,
    ROLE_MARK: 2,        # generated alignment-mark layer (see core.template)
    ROLE_UNKNOWN: 9,
}

# CutSetting indices whose mode fills (Scan/Offset) in the reference file.
# LightBurn silently removes OPEN shapes on these layers, so stroked open
# geometry destined for them is converted to closed outlines at import.
# The GUI overrides this from the actual template at import time.
DEFAULT_FILL_CUT_INDICES = frozenset({6, 9, 27})


@dataclass
class ImportOptions:
    role_map: Dict[str, int] = field(default_factory=lambda: dict(DEFAULT_ROLE_TO_CUTINDEX))
    # CutSetting indices with fill modes (Scan/Offset/Image) — see above.
    fill_cut_indices: frozenset = DEFAULT_FILL_CUT_INDICES
    # Bitmap tracing options (image importer)
    trace_threshold: int = 128        # 0..255 luminance cutoff
    trace_invert: bool = False
    image_dpi: float = 0.0            # 0 = use file metadata, else override
    valid_cut_indices: tuple = ()     # optional; used to validate role_map targets

    def cut_index_for(self, role: str) -> int:
        return self.role_map.get(role, self.role_map.get(ROLE_UNKNOWN, 0))

    def is_fill_layer(self, cut_index: int) -> bool:
        return cut_index in self.fill_cut_indices
