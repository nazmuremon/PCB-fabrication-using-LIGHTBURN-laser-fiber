"""Exact circular arcs as cubic beziers (LightBurn paths have no arc type).

A quarter-circle cubic deviates from the true circle by 0.027 % of the
radius — 0.3 µm on a 1 mm radius — so arcs stay well below laser kerf.
Segments are returned as (c1, c2, end) triples: c1 leaves the previous
point, c2 enters `end`.
"""
from __future__ import annotations

import math
from typing import List, Optional, Tuple

from .geometry import SubPath, Vertex

Point = Tuple[float, float]
Seg = Tuple[Optional[Point], Optional[Point], Point]

TWO_PI = 2.0 * math.pi


def arc_beziers(cx: float, cy: float, r: float, a0: float, sweep: float) -> List[Seg]:
    """Arc from angle a0 (radians, math orientation) by a signed sweep."""
    n = max(1, int(math.ceil(abs(sweep) / (math.pi / 2) - 1e-9)))
    d = sweep / n
    k = 4.0 / 3.0 * math.tan(d / 4.0)
    segs: List[Seg] = []
    a = a0
    for _ in range(n):
        b = a + d
        p0 = (cx + r * math.cos(a), cy + r * math.sin(a))
        p3 = (cx + r * math.cos(b), cy + r * math.sin(b))
        c1 = (p0[0] - k * r * math.sin(a), p0[1] + k * r * math.cos(a))
        c2 = (p3[0] + k * r * math.sin(b), p3[1] - k * r * math.cos(b))
        segs.append((c1, c2, p3))
        a = b
    return segs


def center_arc(p0: Point, p1: Point, center: Point, clockwise: bool) -> List[Seg]:
    """Arc p0 -> p1 around `center` (y-up frame). Equal end points = full
    circle. The last segment ends exactly on p1 (rounding in the source
    file is absorbed there)."""
    cx, cy = center
    r = math.hypot(p0[0] - cx, p0[1] - cy)
    if r < 1e-12:
        return [(None, None, p1)]
    a0 = math.atan2(p0[1] - cy, p0[0] - cx)
    a1 = math.atan2(p1[1] - cy, p1[0] - cx)
    if clockwise:
        sweep = -((a0 - a1) % TWO_PI)
        if abs(sweep) < 1e-9:
            sweep = -TWO_PI
    else:
        sweep = (a1 - a0) % TWO_PI
        if abs(sweep) < 1e-9:
            sweep = TWO_PI
    segs = arc_beziers(cx, cy, r, a0, sweep)
    c1, c2, _end = segs[-1]
    # shift the last control point with the snapped end point
    dx, dy = p1[0] - _end[0], p1[1] - _end[1]
    segs[-1] = (c1, (c2[0] + dx, c2[1] + dy), tuple(p1))
    return segs


def circle_through(p0: Point, pm: Point, p1: Point):
    """Centre and radius of the circle through three points (None if colinear)."""
    ax, ay = p0
    bx, by = pm
    cx, cy = p1
    d = 2.0 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return None
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay)
          + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx)
          + (cx * cx + cy * cy) * (bx - ax)) / d
    return (ux, uy), math.hypot(ax - ux, ay - uy)


def arc3(p0: Point, pm: Point, p1: Point) -> List[Seg]:
    """Arc through start / mid / end points (KiCad 6+ arcs)."""
    cr = circle_through(p0, pm, p1)
    if cr is None:
        return [(None, None, tuple(p1))]
    (ux, uy), _r = cr
    a0 = math.atan2(p0[1] - uy, p0[0] - ux)
    am = math.atan2(pm[1] - uy, pm[0] - ux)
    a1 = math.atan2(p1[1] - uy, p1[0] - ux)
    ccw_to_mid = (am - a0) % TWO_PI
    ccw_to_end = (a1 - a0) % TWO_PI
    if abs(ccw_to_end) < 1e-12:            # start == end: full circle
        clockwise = ccw_to_mid >= math.pi
    else:
        clockwise = ccw_to_mid > ccw_to_end
    return center_arc(p0, p1, (ux, uy), clockwise)


def subpath_from_segments(start: Point, segs: List[Seg], closed: bool = False) -> SubPath:
    verts = [Vertex(tuple(start))]
    for c1, c2, p in segs:
        if c1 is not None:
            verts[-1].c_out = c1
        verts.append(Vertex(tuple(p), c_in=c2))
    if closed:
        close_subpath(verts)
    return SubPath(verts, closed)


def close_subpath(verts: List[Vertex]) -> None:
    """Merge a duplicated closing vertex into the first one (in place)."""
    if len(verts) > 2:
        f, l = verts[0], verts[-1]
        if abs(f.pt[0] - l.pt[0]) < 1e-9 and abs(f.pt[1] - l.pt[1]) < 1e-9:
            f.c_in = l.c_in
            verts.pop()


def circle_subpath(cx: float, cy: float, r: float) -> SubPath:
    return subpath_from_segments((cx + r, cy), arc_beziers(cx, cy, r, 0.0, TWO_PI), True)
