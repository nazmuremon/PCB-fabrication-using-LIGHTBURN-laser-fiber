"""Copper-etch region computation (board minus copper).

The reference .lbrn2's "Copper Trace Cut" layer holds board-sized boundary
paths with the traces/pads as interior holes: LightBurn's even-odd fill then
scans everything EXCEPT the copper, which is the correct polarity for laser
PCB etching (burn mask where copper must be removed).

This module reproduces that: etch = board outline − union(traces ∪ pads).
The boolean runs on 100×-scaled QPainterPaths so Qt's curve flattening error
stays in the low-micrometre range, far below the laser kerf.
"""
from __future__ import annotations

import math
from typing import List, Optional, Tuple

from .geometry import EllipseShape, PathShape, RectShape, Shape, SubPath, Vertex

BOOL_SCALE = 100.0  # 1 path unit = 10 µm during the boolean

# Largest gap bridged when stitching a board outline out of separate pieces.
# EDA tools round the ends of each drawn edge independently, so corners can
# miss each other by ~0.13 mm; real board features are never that close.
STITCH_TOL_MM = 0.3


# --- board-outline stitching ------------------------------------------------
# A segment is (start_pt, c_out, c_in, end_pt) — the control points are the
# ones belonging to the segment, so a reversed segment just swaps them.
Seg = Tuple[tuple, Optional[tuple], Optional[tuple], tuple]


def _seg_rev(s: Seg) -> Seg:
    return (s[3], s[2], s[1], s[0])


def _near(a, b, tol) -> bool:
    return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol


def _unit(p, q):
    dx, dy = q[0] - p[0], q[1] - p[1]
    n = math.hypot(dx, dy)
    return (dx / n, dy / n) if n > 1e-12 else (0.0, 0.0)


def _seg_out_dir(s: Seg):
    """Direction the segment leaves its start point in."""
    return _unit(s[0], s[1] or s[3])


def _seg_in_dir(s: Seg):
    """Direction the segment arrives at its end point in."""
    return _unit(s[2] or s[0], s[3])


def _subpath_segments(sp: SubPath) -> List[Seg]:
    vs = sp.vertices
    n = len(vs)
    if n < 2:
        return []
    segs = []
    for i in range(n if sp.closed else n - 1):
        v0, v1 = vs[i], vs[(i + 1) % n]
        if v0.c_out is None and v1.c_in is None and _near(v0.pt, v1.pt, 1e-12):
            continue  # zero-length
        segs.append((v0.pt, v0.c_out, v1.c_in, v1.pt))
    return segs


def _chain_to_subpath(chain: List[Seg], closed: bool) -> SubPath:
    verts = [Vertex(chain[0][0], c_out=chain[0][1])]
    for s in chain:
        if _near(verts[-1].pt, s[0], 1e-9):
            verts[-1].c_out = s[1]
        else:
            verts.append(Vertex(s[0], c_out=s[1]))  # bridge the rounding gap
        verts.append(Vertex(s[3], c_in=s[2]))
    if closed and len(verts) > 3 and _near(verts[0].pt, verts[-1].pt, 1e-9):
        verts[0].c_in = verts[-1].c_in
        verts.pop()
    return SubPath(verts, closed)


def _stitch_loops(subpaths: List[SubPath],
                  tol: float = STITCH_TOL_MM):
    """Chain open outline pieces end-to-end into closed loops.

    EDA exports rarely hand over one tidy closed outline: EasyEDA writes the
    board edge as several open polylines, in arbitrary order, and often with a
    duplicated edge doubling back on itself. Closing each polyline on its own
    turns such a run into a self-intersecting bowtie whose halves cancel under
    any fill rule, collapsing the board region — so join the pieces first.

    Returns (closed_loops, leftover_open_chains).
    """
    segs: List[Seg] = []
    closed_in: List[SubPath] = []
    for sp in subpaths:
        if sp.closed and len(sp.vertices) >= 3:
            closed_in.append(sp)          # already a loop; nothing to stitch
        else:
            segs.extend(_subpath_segments(sp))
    used = [False] * len(segs)

    def extend(chain: List[Seg]) -> bool:
        """Walk forward from the chain end; True once it bites its own tail."""
        while True:
            if len(chain) >= 3 and _near(chain[-1][3], chain[0][0], tol):
                return True
            end = chain[-1][3]
            in_dir = _seg_in_dir(chain[-1])
            best = None
            for j, s in enumerate(segs):
                if used[j]:
                    continue
                for cand in (s, _seg_rev(s)):
                    if not _near(cand[0], end, tol):
                        continue
                    d = _seg_out_dir(cand)
                    dot = in_dir[0] * d[0] + in_dir[1] * d[1]
                    gap = math.hypot(cand[0][0] - end[0], cand[0][1] - end[1])
                    # A candidate doubling straight back along the edge we just
                    # walked is a duplicated track, not a continuation: rank it
                    # last so a real corner elsewhere wins.
                    key = (1 if dot < -0.9 else 0, gap)
                    if best is None or key < best[0]:
                        best = (key, j, cand)
            if best is None:
                return False
            used[best[1]] = True
            chain.append(best[2])

    loops, opens = [], []
    for i in range(len(segs)):
        if used[i]:
            continue
        used[i] = True
        chain = [segs[i]]
        if not extend(chain):
            # try the other way round in case we started mid-run
            chain = [_seg_rev(x) for x in reversed(chain)]
            closed = extend(chain)
        else:
            closed = True
        if closed and len(chain) >= 3:
            loops.append(_chain_to_subpath(chain, True))
        else:
            opens.append(_chain_to_subpath(chain, False))
    return closed_in + loops, opens


def _loop_signature(sp: SubPath):
    """(area, centroid) key used to drop outlines drawn twice."""
    pts = [v.pt for v in sp.vertices]
    a = cx = cy = 0.0
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        cr = x1 * y2 - x2 * y1
        a += cr
        cx += (x1 + x2) * cr
        cy += (y1 + y2) * cr
    a *= 0.5
    if abs(a) < 1e-9:
        return None
    return (round(abs(a), 4), round(cx / (6 * a), 3), round(cy / (6 * a), 3))


def board_region_path(board_shapes: List[Shape]):
    """Filled board area from the outline shapes.

    Open pieces are stitched into loops first; the loops are then filled
    even-odd so an interior cutout stays a cutout. Duplicate loops are dropped
    because even-odd would otherwise cancel them away.
    """
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPainterPath

    from .stroker import _qpath_from_subpaths

    board = QPainterPath()
    board.setFillRule(Qt.OddEvenFill)
    subpaths: List[SubPath] = []
    for s in board_shapes:
        if isinstance(s, PathShape):
            subpaths.extend(s.subpaths)
        else:
            board.addPath(_shape_to_qpath(s))  # ellipse/rect: closed already

    # Widen the search before giving up: an outline left genuinely gappy by the
    # EDA tool still describes one board, and bridging a 1 mm hole beats losing
    # the region altogether.
    loops, opens = [], []
    for tol in (STITCH_TOL_MM, 4 * STITCH_TOL_MM, 20 * STITCH_TOL_MM):
        loops, opens = _stitch_loops(subpaths, tol)
        if loops:
            break
    if not loops:
        # nothing closed at any tolerance — fall back to closing what we have
        loops = [SubPath(sp.vertices, True) for sp in opens
                 if len(sp.vertices) >= 3]

    seen = set()
    unique = []
    for sp in loops:
        key = _loop_signature(sp)
        if key is not None and key in seen:
            continue
        if key is not None:
            seen.add(key)
        unique.append(sp)
    if unique:
        board.addPath(_qpath_from_subpaths(unique))
    return board


def _shape_to_qpath(shape: Shape):
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QPainterPath, QTransform

    from .stroker import _qpath_from_subpaths

    if isinstance(shape, PathShape):
        qp = _qpath_from_subpaths(shape.subpaths)
    elif isinstance(shape, EllipseShape):
        p = QPainterPath()
        p.addEllipse(QRectF(-shape.rx, -shape.ry, 2 * shape.rx, 2 * shape.ry))
        t = QTransform()
        t.translate(shape.cx, shape.cy)
        t.rotate(shape.rotation)
        qp = t.map(p)
    elif isinstance(shape, RectShape):
        p = QPainterPath()
        r = QRectF(-shape.w / 2, -shape.h / 2, shape.w, shape.h)
        if shape.corner_radius > 0:
            p.addRoundedRect(r, shape.corner_radius, shape.corner_radius)
        else:
            p.addRect(r)
        t = QTransform()
        t.translate(shape.cx, shape.cy)
        t.rotate(shape.rotation)
        qp = t.map(p)
    else:  # pragma: no cover
        qp = QPainterPath()
    qp.setFillRule(Qt.WindingFill)
    return qp


def _union_all(paths: List) -> Optional["QPainterPath"]:
    """Orientation-independent union via pairwise united(), tree-reduced.

    Merging subpaths into one WindingFill path is NOT safe here: stroke
    outlines are wound according to the direction the source polyline was
    drawn, and two overlapping outlines with opposite windings cancel in the
    overlap — which burned notches into the copper at trace junctions.
    united() treats each operand as an area, so orientation is irrelevant.
    """
    paths = [p for p in paths if not p.isEmpty()]
    if not paths:
        return None
    while len(paths) > 1:
        merged = []
        for i in range(0, len(paths) - 1, 2):
            merged.append(paths[i].united(paths[i + 1]))
        if len(paths) % 2:
            merged.append(paths[-1])
        paths = merged
    return paths[0]


def compose_polarity(items) -> Optional[PathShape]:
    """Gerber image composition: [(shape, dark), ...] in file order — dark
    shapes are added, clear shapes subtracted from everything before them.
    Returns one filled PathShape (even-odd) or None if nothing remains."""
    from PySide6.QtGui import QTransform

    from .stroker import _subpaths_from_qpath

    up = QTransform()
    up.scale(BOOL_SCALE, BOOL_SCALE)
    down = QTransform()
    down.scale(1.0 / BOOL_SCALE, 1.0 / BOOL_SCALE)

    acc = None
    run: List = []
    run_dark = True

    def flush():
        nonlocal acc, run
        if not run:
            return
        merged = _union_all(run)
        if merged is not None:
            if run_dark:
                acc = merged if acc is None else acc.united(merged)
            elif acc is not None:
                acc = acc.subtracted(merged)
        run = []

    for shape, dark in items:
        if dark != run_dark:
            flush()
            run_dark = dark
        run.append(up.map(_shape_to_qpath(shape)))
    flush()
    if acc is None or acc.isEmpty():
        return None
    sps = _subpaths_from_qpath(down.map(acc))
    if not sps:
        return None
    p = PathShape(sps)
    p.filled = True
    return p


def build_copper_union_scaled(shapes: List[Shape]):
    """Union of copper areas at BOOL_SCALE, for fast collision queries
    (e.g. keeping alignment marks off the copper). None if empty."""
    if not shapes:
        return None
    from PySide6.QtGui import QTransform

    up = QTransform()
    up.scale(BOOL_SCALE, BOOL_SCALE)
    return _union_all([up.map(_shape_to_qpath(s)) for s in shapes])


def rect_touches_copper(union_scaled, x0: float, y0: float,
                        x1: float, y1: float) -> bool:
    """Does the mm-rectangle intersect the scaled copper union?"""
    if union_scaled is None:
        return False
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QPainterPath

    r = QPainterPath()
    r.addRect(QRectF(min(x0, x1) * BOOL_SCALE, min(y0, y1) * BOOL_SCALE,
                     abs(x1 - x0) * BOOL_SCALE, abs(y1 - y0) * BOOL_SCALE))
    return union_scaled.intersects(r)


def compute_etch_region(board_shapes: List[Shape],
                        copper_shapes: List[Shape]) -> Optional[List[SubPath]]:
    """Subpaths of (board − union(copper)), all closed; None if empty."""
    from PySide6.QtGui import QTransform

    from .stroker import _subpaths_from_qpath

    up = QTransform()
    up.scale(BOOL_SCALE, BOOL_SCALE)
    down = QTransform()
    down.scale(1.0 / BOOL_SCALE, 1.0 / BOOL_SCALE)

    board = board_region_path(board_shapes)
    if board.isEmpty():
        return None

    copper = _union_all([up.map(_shape_to_qpath(s)) for s in copper_shapes])
    etch_scaled = (up.map(board).subtracted(copper) if copper is not None
                   else up.map(board))
    if etch_scaled.isEmpty():
        return None
    subpaths = _subpaths_from_qpath(down.map(etch_scaled))
    return subpaths or None
