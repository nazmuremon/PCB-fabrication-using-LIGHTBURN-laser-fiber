"""Convert a stroked open centerline into a closed filled outline.

EasyEDA (and other EDA tools) export copper traces as *stroked* open polylines
whose ``stroke-width`` is the physical trace width. On a LightBurn fill/scan
layer the engraved geometry must be the copper *region*, i.e. the stroke
outline — not a zero-width centerline (which LightBurn deletes as an "open
shape set to fill").

This module offsets a polyline centerline by half its width on both sides and
returns a single closed contour, honouring round line caps and round joins
(EasyEDA uses ``stroke-linecap:round`` / ``stroke-linejoin:round``). Round
features are emitted as short line segments; the flattening tolerance keeps the
deviation far below the 0.001 mm export check.

Only polyline centerlines are outlined here (that is what EDA traces are).
Curved (bezier) stroked paths are left to the caller.
"""
from __future__ import annotations

import math
from typing import List, Tuple

from .geometry import PathShape, SubPath, Vertex

Point = Tuple[float, float]

# Max chord deviation when approximating round caps/joins with line segments.
_ARC_TOL_MM = 0.02


def _arc_points(cx: float, cy: float, r: float, a0: float, a1: float) -> List[Point]:
    """Points along an arc from angle a0 to a1 (CCW), excluding the start."""
    sweep = a1 - a0
    if abs(sweep) < 1e-12 or r <= 0:
        return []
    # segment count from chord-deviation tolerance
    max_step = 2.0 * math.acos(max(0.0, 1.0 - _ARC_TOL_MM / r)) if r > _ARC_TOL_MM else math.pi / 2
    n = max(1, int(math.ceil(abs(sweep) / max_step)))
    return [(cx + r * math.cos(a0 + sweep * k / n),
             cy + r * math.sin(a0 + sweep * k / n)) for k in range(1, n + 1)]


def _dedup(pts: List[Point], tol: float = 1e-9) -> List[Point]:
    out: List[Point] = []
    for p in pts:
        if not out or math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) > tol:
            out.append(p)
    if len(out) > 1 and math.hypot(out[0][0] - out[-1][0],
                                   out[0][1] - out[-1][1]) <= tol:
        out.pop()
    return out


def outline_polyline(points: List[Point], width: float, closed: bool) -> PathShape:
    """Return a closed PathShape outlining ``points`` stroked at ``width``.

    Round caps (open paths) and round joins are used, matching EasyEDA. For a
    closed centerline two concentric loops are produced (outer + inner) so the
    fill forms an annulus.
    """
    hw = width / 2.0
    # collapse duplicate consecutive vertices
    pts = _dedup(list(points))
    if len(pts) < 2:
        # a single point stroked with round cap is a filled disc
        if pts and hw > 0:
            cx, cy = pts[0]
            ring = [(cx + hw, cy)] + _arc_points(cx, cy, hw, 0.0, 2 * math.pi)
            return PathShape([SubPath([Vertex(p) for p in _dedup(ring)], True)],
                             filled=True)
        return PathShape([], filled=True)

    if closed:
        outer = _offset_ring(pts, hw)
        inner = _offset_ring(pts, -hw)
        inner.reverse()  # opposite winding so the annulus fills correctly
        subs = []
        if len(outer) >= 3:
            subs.append(SubPath([Vertex(p) for p in outer], True))
        if len(inner) >= 3:
            subs.append(SubPath([Vertex(p) for p in inner], True))
        return PathShape(subs, filled=True)

    # open centerline: left side forward, right side backward, round caps join them
    left = _offset_side(pts, hw)
    right = _offset_side(list(reversed(pts)), hw)
    ring: List[Point] = []
    ring.extend(left)
    # end cap: round from end of left side to start of right side, centred on last point
    ring.extend(_round_cap(pts[-1], left[-1], right[0], hw))
    ring.extend(right)
    ring.extend(_round_cap(pts[0], right[-1], left[0], hw))
    ring = _dedup(ring)
    if len(ring) < 3:
        return PathShape([], filled=True)
    return PathShape([SubPath([Vertex(p) for p in ring], True)], filled=True)


def _normal(a: Point, b: Point) -> Point:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    if length < 1e-12:
        return (0.0, 0.0)
    return (-dy / length, dx / length)  # left normal (CCW)


def _offset_side(pts: List[Point], hw: float) -> List[Point]:
    """Offset a polyline to its left by hw, with round joins at convex corners."""
    out: List[Point] = []
    n = len(pts)
    for i in range(n - 1):
        a, b = pts[i], pts[i + 1]
        nx, ny = _normal(a, b)
        oa = (a[0] + nx * hw, a[1] + ny * hw)
        ob = (b[0] + nx * hw, b[1] + ny * hw)
        if i == 0:
            out.append(oa)
        else:
            # round join between previous segment end and this segment start
            pa, pb = pts[i - 1], pts[i]
            pnx, pny = _normal(pa, pb)
            prev_end = (pts[i][0] + pnx * hw, pts[i][1] + pny * hw)
            a0 = math.atan2(prev_end[1] - a[1], prev_end[0] - a[0])
            a1 = math.atan2(oa[1] - a[1], oa[0] - a[0])
            # take the short CCW arc for convex (left-turning) corners
            while a1 - a0 > math.pi:
                a1 -= 2 * math.pi
            while a1 - a0 < -math.pi:
                a1 += 2 * math.pi
            if a1 > a0:  # convex on the left side -> round it
                out.extend(_arc_points(a[0], a[1], hw, a0, a1))
            else:
                out.append(oa)
        out.append(ob)
    return out


def _round_cap(center: Point, frm: Point, to: Point, r: float) -> List[Point]:
    a0 = math.atan2(frm[1] - center[1], frm[0] - center[0])
    a1 = math.atan2(to[1] - center[1], to[0] - center[0])
    # sweep CCW from frm to to (the outer half-turn around the cap)
    while a1 <= a0:
        a1 += 2 * math.pi
    if a1 - a0 > math.pi + 1e-6:
        a0 += 2 * math.pi
        a0, a1 = min(a0, a1), max(a0, a1)
    return _arc_points(center[0], center[1], r, a0, a1)


def _offset_ring(pts: List[Point], hw: float) -> List[Point]:
    """Offset a closed polyline by hw (signed) with round joins; returns a loop."""
    ring: List[Point] = []
    n = len(pts)
    for i in range(n):
        a = pts[i]
        b = pts[(i + 1) % n]
        prev = pts[(i - 1) % n]
        nx, ny = _normal(a, b)
        pnx, pny = _normal(prev, a)
        cur_start = (a[0] + nx * hw, a[1] + ny * hw)
        prev_end = (a[0] + pnx * hw, a[1] + pny * hw)
        a0 = math.atan2(prev_end[1] - a[1], prev_end[0] - a[0])
        a1 = math.atan2(cur_start[1] - a[1], cur_start[0] - a[0])
        d = a1 - a0
        while d > math.pi:
            d -= 2 * math.pi
        while d < -math.pi:
            d += 2 * math.pi
        if (hw > 0 and d > 1e-9) or (hw < 0 and d < -1e-9):
            ring.extend(_arc_points(a[0], a[1], abs(hw), a0, a0 + d))
        else:
            ring.append(prev_end)
            ring.append(cur_start)
        ring.append((b[0] + nx * hw, b[1] + ny * hw))
    return _dedup(ring)
