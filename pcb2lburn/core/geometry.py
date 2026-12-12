"""Internal geometry model for PCB2LBurn Studio.

All coordinates are physical millimetres in LightBurn's convention (y-up).
Shapes map 1:1 to LightBurn .lbrn2 shape types:

* PathShape  -> <Shape Type="Path">  (lines + cubic beziers, multiple subpaths)
* EllipseShape -> <Shape Type="Ellipse">
* RectShape  -> <Shape Type="Rect">
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Sequence, Tuple

Point = Tuple[float, float]


# ---------------------------------------------------------------------------
# Affine transform (row form:  x' = a*x + c*y + e ;  y' = b*x + d*y + f)
# Matches SVG matrix(a b c d e f) and LightBurn <XForm>a b c d e f</XForm>.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Affine:
    a: float = 1.0
    b: float = 0.0
    c: float = 0.0
    d: float = 1.0
    e: float = 0.0
    f: float = 0.0

    @staticmethod
    def identity() -> "Affine":
        return Affine()

    @staticmethod
    def translate(tx: float, ty: float) -> "Affine":
        return Affine(1, 0, 0, 1, tx, ty)

    @staticmethod
    def scale(sx: float, sy: Optional[float] = None) -> "Affine":
        if sy is None:
            sy = sx
        return Affine(sx, 0, 0, sy, 0, 0)

    @staticmethod
    def rotate_deg(angle: float, cx: float = 0.0, cy: float = 0.0) -> "Affine":
        rad = math.radians(angle)
        cos, sin = math.cos(rad), math.sin(rad)
        rot = Affine(cos, sin, -sin, cos, 0, 0)
        if cx or cy:
            return Affine.translate(cx, cy) @ rot @ Affine.translate(-cx, -cy)
        return rot

    @staticmethod
    def skew_x_deg(angle: float) -> "Affine":
        return Affine(1, 0, math.tan(math.radians(angle)), 1, 0, 0)

    @staticmethod
    def skew_y_deg(angle: float) -> "Affine":
        return Affine(1, math.tan(math.radians(angle)), 0, 1, 0, 0)

    def __matmul__(self, o: "Affine") -> "Affine":
        """self @ other  ==  apply *other* first, then self."""
        return Affine(
            self.a * o.a + self.c * o.b,
            self.b * o.a + self.d * o.b,
            self.a * o.c + self.c * o.d,
            self.b * o.c + self.d * o.d,
            self.a * o.e + self.c * o.f + self.e,
            self.b * o.e + self.d * o.f + self.f,
        )

    def apply(self, x: float, y: float) -> Point:
        return (self.a * x + self.c * y + self.e,
                self.b * x + self.d * y + self.f)

    def apply_vector(self, x: float, y: float) -> Point:
        return (self.a * x + self.c * y, self.b * x + self.d * y)

    def is_identity(self, tol: float = 1e-12) -> bool:
        return (abs(self.a - 1) < tol and abs(self.b) < tol and abs(self.c) < tol
                and abs(self.d - 1) < tol and abs(self.e) < tol and abs(self.f) < tol)

    def determinant(self) -> float:
        return self.a * self.d - self.b * self.c


# ---------------------------------------------------------------------------
# Path model
# ---------------------------------------------------------------------------
@dataclass
class Vertex:
    """Anchor point with optional cubic control handles.

    c_out: control point of the segment leaving this vertex (LightBurn c0).
    c_in:  control point of the segment arriving at this vertex (LightBurn c1).
    """
    pt: Point
    c_out: Optional[Point] = None
    c_in: Optional[Point] = None


@dataclass
class SubPath:
    vertices: List[Vertex] = field(default_factory=list)
    closed: bool = False

    def segment_count(self) -> int:
        n = len(self.vertices)
        if n < 2:
            return 0
        return n if self.closed else n - 1

    def segments(self) -> Iterable[Tuple[Vertex, Vertex]]:
        n = len(self.vertices)
        for i in range(self.segment_count()):
            yield self.vertices[i], self.vertices[(i + 1) % n]


def _bezier_axis_extrema(p0: float, p1: float, p2: float, p3: float) -> List[float]:
    """Interior parameter values where a cubic bezier's axis coordinate peaks."""
    # derivative: 3[(p1-p0) + 2t(p2-2p1+p0) + t^2(p3-3p2+3p1-p0)]
    a = p3 - 3 * p2 + 3 * p1 - p0
    b = 2 * (p2 - 2 * p1 + p0)
    c = p1 - p0
    ts: List[float] = []
    if abs(a) < 1e-14:
        if abs(b) > 1e-14:
            t = -c / b
            if 0 < t < 1:
                ts.append(t)
    else:
        disc = b * b - 4 * a * c
        if disc >= 0:
            sq = math.sqrt(disc)
            for t in ((-b + sq) / (2 * a), (-b - sq) / (2 * a)):
                if 0 < t < 1:
                    ts.append(t)
    return ts


def _bezier_point(p0: Point, p1: Point, p2: Point, p3: Point, t: float) -> Point:
    mt = 1 - t
    return (
        mt ** 3 * p0[0] + 3 * mt * mt * t * p1[0] + 3 * mt * t * t * p2[0] + t ** 3 * p3[0],
        mt ** 3 * p0[1] + 3 * mt * mt * t * p1[1] + 3 * mt * t * t * p2[1] + t ** 3 * p3[1],
    )


class BBox:
    """Mutable axis-aligned bounding box accumulator."""

    def __init__(self) -> None:
        self.min_x = math.inf
        self.min_y = math.inf
        self.max_x = -math.inf
        self.max_y = -math.inf

    def add(self, x: float, y: float) -> None:
        self.min_x = min(self.min_x, x)
        self.min_y = min(self.min_y, y)
        self.max_x = max(self.max_x, x)
        self.max_y = max(self.max_y, y)

    def add_bbox(self, other: "BBox") -> None:
        if other.valid():
            self.add(other.min_x, other.min_y)
            self.add(other.max_x, other.max_y)

    def valid(self) -> bool:
        return self.min_x <= self.max_x

    @property
    def width(self) -> float:
        return self.max_x - self.min_x if self.valid() else 0.0

    @property
    def height(self) -> float:
        return self.max_y - self.min_y if self.valid() else 0.0

    def __repr__(self) -> str:
        return f"BBox({self.min_x:.4f},{self.min_y:.4f} .. {self.max_x:.4f},{self.max_y:.4f})"


# ---------------------------------------------------------------------------
# Shapes
# ---------------------------------------------------------------------------
_next_shape_id = [1]


class Shape:
    """Base class. cut_index is the LightBurn CutSetting index this shape targets."""

    def __init__(self, cut_index: int, role: str = "", source_layer: str = "") -> None:
        self.id: int = _next_shape_id[0]
        _next_shape_id[0] += 1
        self.cut_index = cut_index
        self.role = role                  # trace / pad / hole / outline / mech_hole / ...
        self.source_layer = source_layer  # human-readable origin (e.g. "EasyEDA layer 2")

    # -- interface -----------------------------------------------------------
    def transform(self, m: Affine) -> None:
        raise NotImplementedError

    def bbox(self) -> BBox:
        raise NotImplementedError

    def clone(self) -> "Shape":
        raise NotImplementedError

    # -- shared edit helpers (all exact, no resampling) -----------------------
    def translate(self, dx: float, dy: float) -> None:
        self.transform(Affine.translate(dx, dy))

    def rotate_deg(self, angle: float, cx: float, cy: float) -> None:
        self.transform(Affine.rotate_deg(angle, cx, cy))

    def scale_about(self, sx: float, sy: float, cx: float, cy: float) -> None:
        m = Affine.translate(cx, cy) @ Affine.scale(sx, sy) @ Affine.translate(-cx, -cy)
        self.transform(m)

    def mirror_x(self, cx: float) -> None:
        """Mirror horizontally (flip left-right) about vertical axis x=cx."""
        self.scale_about(-1.0, 1.0, cx, 0.0)

    def mirror_y(self, cy: float) -> None:
        """Mirror vertically (flip top-bottom) about horizontal axis y=cy."""
        self.scale_about(1.0, -1.0, 0.0, cy)


class PathShape(Shape):
    def __init__(self, subpaths: Optional[List[SubPath]] = None, cut_index: int = 0,
                 role: str = "", source_layer: str = "", stroke_width_mm: float = 0.0,
                 filled: bool = False) -> None:
        super().__init__(cut_index, role, source_layer)
        self.subpaths: List[SubPath] = subpaths or []
        # Display-only hints (input preview); never affect exported geometry.
        self.stroke_width_mm = stroke_width_mm
        self.filled = filled

    def transform(self, m: Affine) -> None:
        for sp in self.subpaths:
            for v in sp.vertices:
                v.pt = m.apply(*v.pt)
                if v.c_out is not None:
                    v.c_out = m.apply(*v.c_out)
                if v.c_in is not None:
                    v.c_in = m.apply(*v.c_in)
        # Uniform-ish scale of the display stroke width
        sx = math.hypot(m.a, m.b)
        sy = math.hypot(m.c, m.d)
        self.stroke_width_mm *= (sx + sy) / 2.0

    def bbox(self) -> BBox:
        bb = BBox()
        for sp in self.subpaths:
            n = len(sp.vertices)
            if n == 0:
                continue
            if n == 1:
                bb.add(*sp.vertices[0].pt)
                continue
            for v0, v1 in sp.segments():
                p0, p3 = v0.pt, v1.pt
                bb.add(*p0)
                bb.add(*p3)
                if v0.c_out is not None or v1.c_in is not None:
                    p1 = v0.c_out if v0.c_out is not None else p0
                    p2 = v1.c_in if v1.c_in is not None else p3
                    for axis in (0, 1):
                        for t in _bezier_axis_extrema(p0[axis], p1[axis], p2[axis], p3[axis]):
                            pt = _bezier_point(p0, p1, p2, p3, t)
                            bb.add(*pt)
        return bb

    def clone(self) -> "PathShape":
        sps = [SubPath([Vertex(v.pt, v.c_out, v.c_in) for v in sp.vertices], sp.closed)
               for sp in self.subpaths]
        s = PathShape(sps, self.cut_index, self.role, self.source_layer,
                      self.stroke_width_mm, self.filled)
        return s

    @staticmethod
    def from_points(points: Sequence[Point], closed: bool, **kw) -> "PathShape":
        sp = SubPath([Vertex((float(x), float(y))) for x, y in points], closed)
        return PathShape([sp], **kw)


class EllipseShape(Shape):
    """Ellipse with centre, radii and rotation (degrees, CCW)."""

    def __init__(self, cx: float, cy: float, rx: float, ry: float,
                 rotation: float = 0.0, cut_index: int = 0,
                 role: str = "", source_layer: str = "") -> None:
        super().__init__(cut_index, role, source_layer)
        self.cx, self.cy, self.rx, self.ry = cx, cy, rx, ry
        self.rotation = rotation

    def transform(self, m: Affine) -> None:
        # Transform centre and the two semi-axis vectors.
        self.cx, self.cy = m.apply(self.cx, self.cy)
        rad = math.radians(self.rotation)
        ax = m.apply_vector(self.rx * math.cos(rad), self.rx * math.sin(rad))
        ay = m.apply_vector(-self.ry * math.sin(rad), self.ry * math.cos(rad))
        new_rx = math.hypot(*ax)
        new_ry = math.hypot(*ay)
        # Only exact if the transform keeps the axes perpendicular (rigid,
        # uniform/axis-aligned scale, mirror) — true for every edit the app offers.
        self.rx, self.ry = new_rx, new_ry
        self.rotation = math.degrees(math.atan2(ax[1], ax[0]))

    def bbox(self) -> BBox:
        rad = math.radians(self.rotation)
        cos, sin = math.cos(rad), math.sin(rad)
        ex = math.sqrt((self.rx * cos) ** 2 + (self.ry * sin) ** 2)
        ey = math.sqrt((self.rx * sin) ** 2 + (self.ry * cos) ** 2)
        bb = BBox()
        bb.add(self.cx - ex, self.cy - ey)
        bb.add(self.cx + ex, self.cy + ey)
        return bb

    def clone(self) -> "EllipseShape":
        return EllipseShape(self.cx, self.cy, self.rx, self.ry, self.rotation,
                            self.cut_index, self.role, self.source_layer)


class RectShape(Shape):
    """Axis-aligned rectangle (optionally rotated), centre-based like LightBurn."""

    def __init__(self, cx: float, cy: float, w: float, h: float,
                 rotation: float = 0.0, corner_radius: float = 0.0,
                 cut_index: int = 0, role: str = "", source_layer: str = "") -> None:
        super().__init__(cut_index, role, source_layer)
        self.cx, self.cy, self.w, self.h = cx, cy, w, h
        self.rotation = rotation
        self.corner_radius = corner_radius

    def corners(self) -> List[Point]:
        hw, hh = self.w / 2.0, self.h / 2.0
        rad = math.radians(self.rotation)
        cos, sin = math.cos(rad), math.sin(rad)
        pts = []
        for dx, dy in ((-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)):
            pts.append((self.cx + dx * cos - dy * sin, self.cy + dx * sin + dy * cos))
        return pts

    def transform(self, m: Affine) -> None:
        self.cx, self.cy = m.apply(self.cx, self.cy)
        rad = math.radians(self.rotation)
        ax = m.apply_vector(math.cos(rad), math.sin(rad))
        ay = m.apply_vector(-math.sin(rad), math.cos(rad))
        self.w *= math.hypot(*ax)
        self.h *= math.hypot(*ay)
        self.corner_radius *= math.hypot(*ax)
        self.rotation = math.degrees(math.atan2(ax[1], ax[0]))

    def bbox(self) -> BBox:
        bb = BBox()
        for p in self.corners():
            bb.add(*p)
        return bb

    def clone(self) -> "RectShape":
        return RectShape(self.cx, self.cy, self.w, self.h, self.rotation,
                         self.corner_radius, self.cut_index, self.role, self.source_layer)

    def to_path(self) -> PathShape:
        p = PathShape.from_points(self.corners(), True, cut_index=self.cut_index,
                                  role=self.role, source_layer=self.source_layer)
        p.filled = True
        return p


# ---------------------------------------------------------------------------
# Document
# ---------------------------------------------------------------------------
class Document:
    def __init__(self) -> None:
        self.shapes: List[Shape] = []
        self.source_path: str = ""
        self.warnings: List[str] = []
        # Raw parsed geometry for the input preview when the importer
        # post-processes shapes (e.g. copper-layer inversion); None = same.
        self.preview_shapes: Optional[List[Shape]] = None
        # Double-sided boards: second-side geometry (unmirrored, import
        # coordinates) and the board centre at import time, used to mirror
        # the top side precisely about the board when exporting side B.
        self.top_shapes: List[Shape] = []
        self.board_center_at_import: Optional[Point] = None

    def bbox(self) -> BBox:
        bb = BBox()
        for s in self.shapes:
            bb.add_bbox(s.bbox())
        return bb

    def shapes_by_id(self) -> dict:
        return {s.id: s for s in self.shapes}
