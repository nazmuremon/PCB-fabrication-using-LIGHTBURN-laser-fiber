"""Unit helpers. Everything internal is millimetres."""
from __future__ import annotations

import re

MM_PER_INCH = 25.4
MM_PER_PX = 25.4 / 96.0  # CSS reference pixel (96 dpi)
MM_PER_PT = 25.4 / 72.0

_LENGTH_RE = re.compile(r"^\s*([+-]?[0-9]*\.?[0-9]+(?:[eE][+-]?[0-9]+)?)\s*"
                        r"(mm|cm|m|in|px|pt|pc|q)?\s*$", re.IGNORECASE)

_FACTORS = {
    None: None,  # unitless — caller decides
    "mm": 1.0,
    "cm": 10.0,
    "m": 1000.0,
    "in": MM_PER_INCH,
    "px": MM_PER_PX,
    "pt": MM_PER_PT,
    "pc": MM_PER_PT * 12.0,
    "q": 0.25,
}


class UnitError(ValueError):
    pass


def parse_svg_length(text: str, unitless_factor_mm: float = MM_PER_PX) -> float:
    """Parse an SVG/CSS length into mm.

    Unitless values use ``unitless_factor_mm`` (CSS px per spec = 25.4/96 mm).
    """
    m = _LENGTH_RE.match(text or "")
    if not m:
        raise UnitError(f"Cannot parse length: {text!r}")
    value = float(m.group(1))
    unit = m.group(2).lower() if m.group(2) else None
    if unit is None:
        return value * unitless_factor_mm
    if unit == "%":
        raise UnitError("Percentage lengths are not supported for document size")
    return value * _FACTORS[unit]


# DXF $INSUNITS code -> mm factor (ezdxf enum values)
DXF_INSUNITS_TO_MM = {
    0: 1.0,          # unitless: assume mm (reported to the user as a warning)
    1: MM_PER_INCH,  # inches
    2: MM_PER_INCH * 12,  # feet
    4: 1.0,          # millimeters
    5: 10.0,         # centimeters
    6: 1000.0,       # meters
    8: 0.0254,       # microinches
    9: MM_PER_INCH / 1000.0,  # mils
    10: 914.4,       # yards
    11: 1e-7,        # angstroms
    12: 1e-6,        # nanometers
    13: 0.001,       # microns
    14: 100.0,       # decimeters
}
