"""Plan-view (2D) geometry: points, rigid poses and polygons (ADR-0014: draw in 2D, store 3D).

Axis convention as in :mod:`clarivo.domain.geometry`: x to the right, y up the drawing, angles
counter-clockwise from +x. Pure ``math``; no numpy (ADR-0001).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

from clarivo.domain.errors import InvalidGeometryError
from clarivo.domain.geometry import Angle, Direction3D
from clarivo.domain.units import Length

# Points closer than this are the same point and a point this close to an edge is on it.
# Far below drawing precision (mm), far above float rounding on room coordinates (~1e-13 m).
GEOMETRY_TOLERANCE_M: Final = 1e-9
# Nothing drawable is smaller than 1 mm^2; below that a polygon is degenerate.
MIN_POLYGON_AREA_M2: Final = 1e-6
# Round and oval tables are drawn as regular polygons with this many sides. Chord error
# r * (1 - cos(pi / n)) is 3.6 mm for a 1.5 m round table.
CURVE_SEGMENTS: Final = 32
MIN_POLYGON_VERTICES: Final = 3


@dataclass(frozen=True, slots=True)
class Point2D:
    """A point on the floor plan.

    Attributes:
        x: Coordinate to the right.
        y: Coordinate up the drawing.
    """

    x: Length
    y: Length

    @classmethod
    def from_m(cls, x_m: float, y_m: float) -> Point2D:
        """Create a point from coordinates in metres."""
        return cls(Length.from_m(x_m), Length.from_m(y_m))

    def distance_to(self, other: Point2D) -> Length:
        """Return the straight-line distance on the plan."""
        return Length.from_m(
            math.hypot(other.x.value_m - self.x.value_m, other.y.value_m - self.y.value_m)
        )


@dataclass(frozen=True, slots=True)
class Pose2D:
    """A rigid placement on the plan: rotate about the origin, then translate.

    Attributes:
        position: Where the local origin lands.
        rotation: Counter-clockwise rotation of the local axes.
    """

    position: Point2D
    rotation: Angle

    @classmethod
    def identity(cls) -> Pose2D:
        """Return the pose that leaves every point where it is."""
        return cls(Point2D.from_m(0.0, 0.0), Angle.from_deg(0.0))

    def apply(self, point: Point2D) -> Point2D:
        """Map a point from local coordinates to plan coordinates."""
        cos_r = math.cos(self.rotation.rad)
        sin_r = math.sin(self.rotation.rad)
        x_m = point.x.value_m
        y_m = point.y.value_m
        return Point2D.from_m(
            cos_r * x_m - sin_r * y_m + self.position.x.value_m,
            sin_r * x_m + cos_r * y_m + self.position.y.value_m,
        )

    def inverse(self) -> Pose2D:
        """Return the pose that undoes this one."""
        cos_r = math.cos(self.rotation.rad)
        sin_r = math.sin(self.rotation.rad)
        tx_m = self.position.x.value_m
        ty_m = self.position.y.value_m
        return Pose2D(
            Point2D.from_m(-(cos_r * tx_m + sin_r * ty_m), sin_r * tx_m - cos_r * ty_m),
            Angle.from_deg(-self.rotation.deg),
        )

    def compose(self, first: Pose2D) -> Pose2D:
        """Return the pose equal to applying ``first`` and then ``self``."""
        return Pose2D(self.apply(first.position), self.rotation + first.rotation)


def _cross_m2(origin: Point2D, a: Point2D, b: Point2D) -> float:
    """Return the z component of (a - origin) x (b - origin), in m^2."""
    return (a.x.value_m - origin.x.value_m) * (b.y.value_m - origin.y.value_m) - (
        a.y.value_m - origin.y.value_m
    ) * (b.x.value_m - origin.x.value_m)


def _side(a: Point2D, b: Point2D, point: Point2D) -> int:
    """Return +1 / -1 for left / right of line a->b, 0 within the geometry tolerance."""
    signed_distance_m = _cross_m2(a, b, point) / a.distance_to(b).value_m
    if abs(signed_distance_m) <= GEOMETRY_TOLERANCE_M:
        return 0
    return 1 if signed_distance_m > 0.0 else -1


def _distance_to_segment_m(point: Point2D, a: Point2D, b: Point2D) -> float:
    ax_m, ay_m = a.x.value_m, a.y.value_m
    dx_m = b.x.value_m - ax_m
    dy_m = b.y.value_m - ay_m
    length_sq = dx_m * dx_m + dy_m * dy_m
    t = ((point.x.value_m - ax_m) * dx_m + (point.y.value_m - ay_m) * dy_m) / length_sq
    t = min(1.0, max(0.0, t))
    return math.hypot(point.x.value_m - (ax_m + t * dx_m), point.y.value_m - (ay_m + t * dy_m))


def _segments_cross_properly(p1: Point2D, p2: Point2D, q1: Point2D, q2: Point2D) -> bool:
    """True if the segments cross at a single point interior to both."""
    return _side(p1, p2, q1) * _side(p1, p2, q2) < 0 and _side(q1, q2, p1) * _side(q1, q2, p2) < 0


def _segments_touch(p1: Point2D, p2: Point2D, q1: Point2D, q2: Point2D) -> bool:
    """True if the segments share any point (crossing or touching, within tolerance)."""
    if _segments_cross_properly(p1, p2, q1, q2):
        return True
    return any(
        _distance_to_segment_m(point, a, b) <= GEOMETRY_TOLERANCE_M
        for point, a, b in ((q1, p1, p2), (q2, p1, p2), (p1, q1, q2), (p2, q1, q2))
    )


def _midpoint(a: Point2D, b: Point2D) -> Point2D:
    return Point2D.from_m((a.x.value_m + b.x.value_m) / 2, (a.y.value_m + b.y.value_m) / 2)


@dataclass(frozen=True, slots=True)
class Polygon2D:
    """A simple (non-self-intersecting) polygon on the plan, in either orientation.

    Vertex order is kept as given, so edge indices stay stable (sloped floor regions refer to
    edges by index).

    Attributes:
        vertices: Corner points in order; the last connects back to the first.
    """

    vertices: tuple[Point2D, ...]

    def __post_init__(self) -> None:
        count = len(self.vertices)
        if count < MIN_POLYGON_VERTICES:
            msg = f"a polygon needs at least {MIN_POLYGON_VERTICES} vertices, got {count}"
            raise InvalidGeometryError(msg)
        for a, b in self.edges:
            if a.distance_to(b).value_m <= GEOMETRY_TOLERANCE_M:
                msg = f"polygon has a repeated vertex at {a}"
                raise InvalidGeometryError(msg)
        if self.area_m2 < MIN_POLYGON_AREA_M2:
            msg = f"polygon area {self.area_m2!r} m^2 is below {MIN_POLYGON_AREA_M2} m^2"
            raise InvalidGeometryError(msg)
        edges = self.edges
        for i in range(count):
            for j in range(i + 2, count):
                if i == 0 and j == count - 1:
                    continue  # adjacent through the closing edge
                if _segments_touch(*edges[i], *edges[j]):
                    msg = f"polygon edges {i} and {j} intersect"
                    raise InvalidGeometryError(msg)

    @classmethod
    def rectangle(cls, width: Length, depth: Length) -> Polygon2D:
        """Return a rectangle centred on the origin, ``width`` along x, ``depth`` along y.

        Raises:
            InvalidGeometryError: If a size is not positive.
        """
        _require_positive(width, "width")
        _require_positive(depth, "depth")
        half_w = width.value_m / 2
        half_d = depth.value_m / 2
        return cls(
            (
                Point2D.from_m(-half_w, -half_d),
                Point2D.from_m(half_w, -half_d),
                Point2D.from_m(half_w, half_d),
                Point2D.from_m(-half_w, half_d),
            )
        )

    @classmethod
    def circle(cls, radius: Length, segments: int = CURVE_SEGMENTS) -> Polygon2D:
        """Return a regular polygon inscribed in a circle centred on the origin."""
        return cls.ellipse(radius, radius, segments)

    @classmethod
    def ellipse(
        cls, semi_axis_x: Length, semi_axis_y: Length, segments: int = CURVE_SEGMENTS
    ) -> Polygon2D:
        """Return a polygon inscribed in an ellipse centred on the origin; vertex 0 on +x."""
        _require_positive(semi_axis_x, "semi_axis_x")
        _require_positive(semi_axis_y, "semi_axis_y")
        if segments < MIN_POLYGON_VERTICES:
            msg = f"segments must be >= {MIN_POLYGON_VERTICES}, got {segments}"
            raise InvalidGeometryError(msg)
        step_rad = 2 * math.pi / segments
        return cls(
            tuple(
                Point2D.from_m(
                    semi_axis_x.value_m * math.cos(k * step_rad),
                    semi_axis_y.value_m * math.sin(k * step_rad),
                )
                for k in range(segments)
            )
        )

    @property
    def edges(self) -> tuple[tuple[Point2D, Point2D], ...]:
        """Edges as (start, end) pairs; edge ``i`` runs from vertex ``i`` to vertex ``i + 1``."""
        vertices = self.vertices
        return tuple((vertices[i], vertices[(i + 1) % len(vertices)]) for i in range(len(vertices)))

    @property
    def _signed_area_m2(self) -> float:
        total = 0.0
        for a, b in self.edges:
            total += a.x.value_m * b.y.value_m - b.x.value_m * a.y.value_m
        return total / 2

    @property
    def area_m2(self) -> float:
        """Enclosed area in square metres."""
        return abs(self._signed_area_m2)

    @property
    def is_counter_clockwise(self) -> bool:
        """True if the vertices run counter-clockwise."""
        return self._signed_area_m2 > 0.0

    @property
    def centroid(self) -> Point2D:
        """Area centroid (may lie outside a concave polygon)."""
        signed_area = self._signed_area_m2
        cx = 0.0
        cy = 0.0
        for a, b in self.edges:
            cross = a.x.value_m * b.y.value_m - b.x.value_m * a.y.value_m
            cx += (a.x.value_m + b.x.value_m) * cross
            cy += (a.y.value_m + b.y.value_m) * cross
        return Point2D.from_m(cx / (6 * signed_area), cy / (6 * signed_area))

    def distance_to_boundary(self, point: Point2D) -> Length:
        """Return the shortest distance from ``point`` to any edge."""
        return Length.from_m(min(_distance_to_segment_m(point, a, b) for a, b in self.edges))

    def contains(self, point: Point2D) -> bool:
        """True if ``point`` is inside or on the boundary (within the geometry tolerance)."""
        if self.distance_to_boundary(point).value_m <= GEOMETRY_TOLERANCE_M:
            return True
        return self._strictly_inside(point)

    def _strictly_inside(self, point: Point2D) -> bool:
        """Crossing-number test; only valid for points not on the boundary."""
        px_m = point.x.value_m
        py_m = point.y.value_m
        inside = False
        for a, b in self.edges:
            ay_m, by_m = a.y.value_m, b.y.value_m
            if (ay_m > py_m) != (by_m > py_m):
                x_cross_m = a.x.value_m + (py_m - ay_m) * (b.x.value_m - a.x.value_m) / (
                    by_m - ay_m
                )
                if px_m < x_cross_m:
                    inside = not inside
        return inside

    def contains_strictly(self, point: Point2D) -> bool:
        """True if ``point`` is inside and farther than the tolerance from every edge."""
        if self.distance_to_boundary(point).value_m <= GEOMETRY_TOLERANCE_M:
            return False
        return self._strictly_inside(point)

    def outward_normal(self, edge_index: int) -> Direction3D:
        """Return the unit normal of an edge pointing out of the polygon (z = 0)."""
        a, b = self.edges[edge_index]
        dx_m = b.x.value_m - a.x.value_m
        dy_m = b.y.value_m - a.y.value_m
        if self.is_counter_clockwise:
            return Direction3D.from_components(dy_m, -dx_m, 0.0)
        return Direction3D.from_components(-dy_m, dx_m, 0.0)

    def transformed(self, pose: Pose2D) -> Polygon2D:
        """Return this polygon moved by a rigid pose."""
        return Polygon2D(tuple(pose.apply(v) for v in self.vertices))

    def overlaps(self, other: Polygon2D) -> bool:
        """True if the interiors intersect. Sharing an edge or a vertex is not an overlap."""
        for edge in self.edges:
            for other_edge in other.edges:
                if _segments_cross_properly(*edge, *other_edge):
                    return True
        return self._has_point_strictly_inside(other) or other._has_point_strictly_inside(self)

    def _has_point_strictly_inside(self, other: Polygon2D) -> bool:
        """True if a vertex, an edge midpoint or the centroid of self lies strictly in other."""
        candidates = [*self.vertices, *(_midpoint(a, b) for a, b in self.edges)]
        centroid = self.centroid
        if self.contains_strictly(centroid):
            candidates.append(centroid)
        return any(other.contains_strictly(point) for point in candidates)


def _require_positive(length: Length, what: str) -> None:
    if length.value_m <= 0.0:
        msg = f"{what} must be positive, got {length.value_m!r} m"
        raise InvalidGeometryError(msg)
