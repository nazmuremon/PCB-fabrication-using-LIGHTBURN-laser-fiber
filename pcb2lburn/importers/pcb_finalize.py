"""Shared post-processing for every importer that knows the PCB's roles
(EasyEDA SVG, Gerber sets, KiCad boards):

1. optional move into positive coordinates (KiCad/Gerber boards often sit at
   negative Y — LightBurn's bed is the positive quadrant). Translation only:
   dimensions and relative positions are untouched;
2. board outline duplicated onto "Outline Check" (like the reference file);
3. copper inversion: etch = board outline − (traces ∪ pads), per side;
4. alignment marks crossing the board edges, placed clear of copper.

Without a board outline there is nothing to invert against: the copper is
then kept as direct fills, merged per side so overlapping traces do not
cancel under LightBurn's even-odd fill.
"""
from __future__ import annotations

from ..core.geometry import BBox, Document
from .base import (ImportOptions, ROLE_MARK, ROLE_OUTLINE, ROLE_OUTLINE_CHECK,
                   ROLE_PAD, ROLE_TRACE, ROLE_TRACE_TOP)

# Distance kept between the bed origin and the design after a move, leaving
# room for the alignment marks that stick out of the board edge.
POSITIVE_MARGIN_MM = 5.0

NO_OUTLINE_WARNING = (
    "No board outline found — the copper layer keeps direct trace fills "
    "(NOT inverted) and no alignment marks are added. Include the outline "
    "layer (Edge.Cuts / GKO / GM1 / profile) for a ready-to-burn file.")


def move_to_positive(doc: Document, margin: float = POSITIVE_MARGIN_MM) -> None:
    bb = BBox()
    for s in doc.shapes:
        bb.add_bbox(s.bbox())
    if not bb.valid() or (bb.min_x >= 0 and bb.min_y >= 0):
        return
    dx = (margin - bb.min_x) if bb.min_x < 0 else 0.0
    dy = (margin - bb.min_y) if bb.min_y < 0 else 0.0
    for s in doc.shapes:
        s.translate(dx, dy)
    doc.warnings.append(
        f"Design moved by ({dx:+.3f}, {dy:+.3f}) mm into positive bed coordinates "
        "(the EDA origin was below/left of the board). Sizes and spacing are "
        "unchanged.")


def merge_copper_fills(doc: Document) -> None:
    """Union the trace/pour shapes of each copper role into one shape."""
    from ..core.boolean import compose_polarity
    for role in (ROLE_TRACE, ROLE_TRACE_TOP):
        group = [s for s in doc.shapes if s.role == role]
        if len(group) < 2:
            continue
        merged = compose_polarity([(s, True) for s in group])
        if merged is None:
            continue
        first = group[0]
        merged.role = role
        merged.cut_index = first.cut_index
        merged.source_layer = first.source_layer
        merged.side = getattr(first, "side", "")
        doc.preview_shapes = doc.preview_shapes or [s.clone() for s in doc.shapes]
        doc.shapes = [s for s in doc.shapes if s.role != role] + [merged]


def merge_overlapping_pads(shapes: list) -> list:
    """Pads of ONE output file that overlap (via-in-pad, thermal-pad via
    arrays, stacked footprints) are unioned: LightBurn fills a layer
    even-odd, so the overlap of two pads would otherwise stay unburned.
    Returns the new shape list."""
    from ..core.boolean import compose_polarity
    pads = [s for s in shapes if s.role == ROLE_PAD]
    if len(pads) < 2:
        return shapes
    boxes = [s.bbox() for s in pads]
    parent = list(range(len(pads)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    order = sorted(range(len(pads)), key=lambda i: boxes[i].min_x)
    active = []
    for i in order:
        bi = boxes[i]
        active = [j for j in active if boxes[j].max_x >= bi.min_x]
        for j in active:
            bj = boxes[j]
            if bj.min_y <= bi.max_y and bi.min_y <= bj.max_y:
                parent[find(i)] = find(j)
        active.append(i)
    groups = {}
    for i in range(len(pads)):
        groups.setdefault(find(i), []).append(i)
    replace = {}
    for members in groups.values():
        if len(members) < 2:
            continue
        group = [pads[i] for i in members]
        merged = compose_polarity([(s, True) for s in group])
        if merged is None:
            continue
        first = group[0]
        merged.role = ROLE_PAD
        merged.cut_index = first.cut_index
        merged.source_layer = first.source_layer
        sides = {getattr(s, "side", "") for s in group}
        merged.side = sides.pop() if len(sides) == 1 else "both"
        for s in group:
            replace[id(s)] = None
        replace[id(first)] = merged
    if not replace:
        return shapes
    out = []
    for s in shapes:
        if id(s) in replace:
            if replace[id(s)] is not None:
                out.append(replace[id(s)])
        else:
            out.append(s)
    return out


def finalize_board(doc: Document, options: ImportOptions,
                   positive: bool = True) -> Document:
    from .svg_importer import _add_alignment_marks, _invert_copper_layer

    if positive:
        move_to_positive(doc)

    if not any(s.role == ROLE_OUTLINE for s in doc.shapes):
        if any(s.role in (ROLE_TRACE, ROLE_TRACE_TOP, ROLE_PAD) for s in doc.shapes):
            doc.warnings.insert(0, NO_OUTLINE_WARNING)
        merge_copper_fills(doc)
        doc.shapes = merge_overlapping_pads(doc.shapes)
        return doc

    check_ci = options.cut_index_for(ROLE_OUTLINE_CHECK)
    for s in [s for s in doc.shapes if s.role == ROLE_OUTLINE]:
        dup = s.clone()
        dup.role = ROLE_OUTLINE_CHECK
        dup.cut_index = check_ci
        doc.shapes.append(dup)

    result = _invert_copper_layer(doc, options)
    copper_b, copper_t = result if result else ([], [])
    if not any(s.role == ROLE_MARK for s in doc.shapes):
        _add_alignment_marks(doc, options, copper_b, copper_t)
    # after the per-side split, so a through-hole pad merges with the
    # top-only pad it overlaps in the top file and stays whole in the bottom
    doc.shapes = merge_overlapping_pads(doc.shapes)
    if doc.top_shapes:
        doc.top_shapes = merge_overlapping_pads(doc.top_shapes)
    return doc
