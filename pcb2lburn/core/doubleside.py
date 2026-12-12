"""Double-sided board export logic.

Physical workflow this models:
  1. Burn the BOTTOM file. The alignment marks (layer "mark") are burned
     into the backing material along the board edges.
  2. Flip the board LEFT↔RIGHT and place it back flush into the same
     corner marks.
  3. Burn the TOP file.

Precision comes from two invariants:
  * The alignment marks are written with IDENTICAL machine coordinates in
    both files — they belong to the bed, not to the board, so they are
    never mirrored.
  * The top-side artwork is mirrored about the board's vertical centre
    axis. Mirroring about the board centre maps the board rectangle onto
    itself, so after the physical left↔right flip every top feature lands
    exactly over its intended position relative to the bottom side.
"""
from __future__ import annotations

from .geometry import BBox, Document
from ..importers.base import (ROLE_MARK, ROLE_MASK, ROLE_OUTLINE,
                              ROLE_OUTLINE_CHECK, ROLE_PAD, ROLE_TRACE,
                              ROLE_TRACE_TOP, ROLE_UNKNOWN)


class DoubleSideError(Exception):
    pass


def _board_center(doc: Document):
    shapes = [s for s in doc.shapes if getattr(s, "role", "") == ROLE_OUTLINE]
    bb = BBox()
    for s in shapes or doc.shapes:
        bb.add_bbox(s.bbox())
    if not bb.valid():
        raise DoubleSideError("Cannot determine the board position.")
    return ((bb.min_x + bb.max_x) / 2.0, (bb.min_y + bb.max_y) / 2.0)


def attach_top_document(bottom: Document, top: Document) -> int:
    """Two-file double-sided mode: use a separately imported design as the
    top side of `bottom`.

    Registration is by board outline: the top design is translated so its
    outline centre coincides with the bottom design's outline centre — both
    exports come from the same board, so this aligns them feature-exact.
    The top side is stored unmirrored; mirroring happens at export
    (build_top_document), about the same board centre.

    Returns the number of shapes attached.
    """
    if not bottom.shapes:
        raise DoubleSideError("Load the bottom design first.")
    cbx, cby = _board_center(bottom)
    try:
        ctx_, cty_ = _board_center(top)
    except DoubleSideError:
        raise DoubleSideError(
            "The top-side file has no geometry to register with.")
    if not any(getattr(s, "role", "") == ROLE_OUTLINE for s in top.shapes):
        top.warnings.append(
            "Top-side file has no board outline — registered by its overall "
            "bounding box instead. Export both sides from the same board for "
            "exact registration.")
    dx, dy = cbx - ctx_, cby - cty_

    copper_roles = {ROLE_TRACE, ROLE_TRACE_TOP, ROLE_UNKNOWN}
    keep = []
    for s in top.shapes:
        role = getattr(s, "role", "")
        if role in copper_roles:
            c = s.clone()
            c.role = ROLE_TRACE_TOP
            keep.append(c)
        elif role in (ROLE_PAD, ROLE_MASK):
            c = s.clone()
            keep.append(c)
        elif role == ROLE_OUTLINE_CHECK:
            keep.append(s.clone())
        # holes/screws/outline/marks: burned once from the bottom side
    if not keep:
        raise DoubleSideError("No copper/pad geometry found in the top-side file.")
    for s in keep:
        s.translate(dx, dy)

    bottom.top_shapes = keep
    bottom.board_center_at_import = (cbx, cby)
    return len(keep)


def build_top_document(doc: Document) -> Document:
    """Side-B document: mirrored top copper + top pads + outline check,
    plus the unmirrored alignment marks shared with the bottom file."""
    if not doc.top_shapes:
        raise DoubleSideError(
            "No top-side copper was detected in the imported design — this "
            "board is single-sided.")

    cx, cy = _board_center(doc)
    top = Document()
    top.source_path = doc.source_path

    # Top geometry is stored at import coordinates; if the design was moved
    # since import, follow it so both sides stay registered.
    dx = dy = 0.0
    if doc.board_center_at_import is not None:
        dx = cx - doc.board_center_at_import[0]
        dy = cy - doc.board_center_at_import[1]

    for s in doc.top_shapes:
        c = s.clone()
        c.role = getattr(s, "role", "")
        if dx or dy:
            c.translate(dx, dy)
        c.mirror_x(cx)          # left↔right about the board centre axis
        top.shapes.append(c)

    # Marks: identical coordinates in both files (bed-fixed, never mirrored).
    marks = [s for s in doc.shapes if getattr(s, "role", "") == ROLE_MARK]
    if not marks:
        raise DoubleSideError(
            "No alignment marks found — re-import the design (marks are "
            "generated automatically) before a double-sided export.")
    for m in marks:
        top.shapes.append(m.clone())

    top.warnings = []
    return top
