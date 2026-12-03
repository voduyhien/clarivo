"""Unit tests for plan geometry: Point2D, Pose2D, Polygon2D (known answers)."""

import math

import pytest
from tolerances import ROUNDING_TOLERANCE

from clarivo.domain.errors import InvalidGeometryError
from clarivo.domain.geometry import Angle
from clarivo.domain.plan import CURVE_SEGMENTS, Point2D, Polygon2D, Pose2D
from clarivo.domain.units import Length

# Rotations go through sin/cos of float angles; results are exact to a few ulp of 10 m.
COORD_TOLERANCE_M = 1e-12


def _p(x_m: float, y_m: float) -> Point2D:
    return Point2D.from_m(x_m, y_m)


def _assert_point(point: Point2D, x_m: float, y_m: float) -> None:
    assert point.x.value_m == pytest.approx(x_m, abs=COORD_TOLERANCE_M)
    assert point.y.value_m == pytest.approx(y_m, abs=COORD_TOLERANCE_M)


SQUARE = Polygon2D((_p(0, 0), _p(2, 0), _p(2, 2), _p(0, 2)))


class TestPoint2D:
    def test_distance(self) -> None:
        assert _p(0, 0).distance_to(_p(3, 4)) == Length.from_m(5.0)

    def test_from_m(self) -> None:
        assert _p(1.5, -2.0) == Point2D(Length.from_m(1.5), Length.from_m(-2.0))


class TestPose2D:
    def test_apply_rotates_then_translates(self) -> None:
        pose = Pose2D(_p(10, 0), Angle.from_deg(90.0))

        _assert_point(pose.apply(_p(1, 0)), 10.0, 1.0)

    def test_inverse_undoes_apply(self) -> None:
        pose = Pose2D(_p(3, -1), Angle.from_deg(30.0))

        _assert_point(pose.inverse().apply(pose.apply(_p(2, 5))), 2.0, 5.0)

    def test_compose(self) -> None:
        first = Pose2D(_p(1, 0), Angle.from_deg(90.0))
        second = Pose2D(_p(0, 2), Angle.from_deg(90.0))

        composed = second.compose(first)  # apply first, then second

        # (1, 0) -> first -> (1, 1) -> second -> (-1, 3).
        _assert_point(composed.apply(_p(1, 0)), -1.0, 3.0)
        assert composed.rotation.deg == pytest.approx(180.0, abs=ROUNDING_TOLERANCE)

    def test_identity(self) -> None:
        assert Pose2D.identity().apply(_p(4, 5)) == _p(4, 5)


class TestPolygonBasics:
    def test_area_and_centroid(self) -> None:
        assert SQUARE.area_m2 == 4.0
        _assert_point(SQUARE.centroid, 1.0, 1.0)

    def test_area_is_independent_of_orientation(self) -> None:
        clockwise = Polygon2D(tuple(reversed(SQUARE.vertices)))

        assert clockwise.area_m2 == 4.0
        assert SQUARE.is_counter_clockwise
        assert not clockwise.is_counter_clockwise

    def test_edges_wrap_around(self) -> None:
        edges = SQUARE.edges

        assert len(edges) == 4
        assert edges[3] == (_p(0, 2), _p(0, 0))

    @pytest.mark.parametrize(
        ("point", "inside"),
        [
            (_p(1, 1), True),
            (_p(0, 1), True),  # on an edge: boundary counts as inside
            (_p(2, 2), True),  # on a vertex
            (_p(3, 1), False),
            (_p(-0.001, 1), False),
        ],
    )
    def test_contains(self, point: Point2D, inside: bool) -> None:
        assert SQUARE.contains(point) is inside

    def test_contains_concave(self) -> None:
        l_shape = Polygon2D((_p(0, 0), _p(4, 0), _p(4, 1), _p(1, 1), _p(1, 4), _p(0, 4)))

        assert l_shape.contains(_p(0.5, 3))
        assert not l_shape.contains(_p(3, 3))

    def test_distance_to_boundary(self) -> None:
        assert SQUARE.distance_to_boundary(_p(1, 0.25)).value_m == pytest.approx(
            0.25, abs=ROUNDING_TOLERANCE
        )
        assert SQUARE.distance_to_boundary(_p(5, 1)).value_m == pytest.approx(
            3.0, abs=ROUNDING_TOLERANCE
        )

    def test_outward_normal_for_both_orientations(self) -> None:
        clockwise = Polygon2D(tuple(reversed(SQUARE.vertices)))

        # Bottom edge (y = 0) points outward along -y in both orientations.
        assert SQUARE.outward_normal(0).y == pytest.approx(-1.0, abs=ROUNDING_TOLERANCE)
        bottom_cw = next(
            i for i, (a, b) in enumerate(clockwise.edges) if a.y == b.y == Length.zero()
        )
        assert clockwise.outward_normal(bottom_cw).y == pytest.approx(-1.0, abs=ROUNDING_TOLERANCE)

    def test_transformed(self) -> None:
        moved = SQUARE.transformed(Pose2D(_p(10, 0), Angle.from_deg(90.0)))

        _assert_point(moved.vertices[1], 10.0, 2.0)
        assert moved.area_m2 == pytest.approx(4.0, abs=ROUNDING_TOLERANCE)


class TestPolygonOverlap:
    @pytest.mark.parametrize(
        ("other", "overlaps"),
        [
            (Polygon2D((_p(1, 1), _p(3, 1), _p(3, 3), _p(1, 3))), True),  # corners cross
            (Polygon2D((_p(2, 0), _p(4, 0), _p(4, 2), _p(2, 2))), False),  # shared edge only
            (Polygon2D((_p(2, 2), _p(4, 2), _p(4, 4), _p(2, 4))), False),  # shared vertex only
            (Polygon2D((_p(5, 5), _p(6, 5), _p(6, 6))), False),  # far away
            (Polygon2D((_p(0.5, 0.5), _p(1.5, 0.5), _p(1.5, 1.5), _p(0.5, 1.5))), True),  # inside
            (SQUARE, True),  # identical
        ],
    )
    def test_overlaps(self, other: Polygon2D, overlaps: bool) -> None:
        assert SQUARE.overlaps(other) is overlaps
        assert other.overlaps(SQUARE) is overlaps

    def test_cross_shape_overlaps_without_vertices_inside(self) -> None:
        horizontal = Polygon2D((_p(-1, 0.5), _p(3, 0.5), _p(3, 1.5), _p(-1, 1.5)))

        assert SQUARE.overlaps(horizontal)

    def test_box_in_the_gap_of_a_u_does_not_overlap_it(self) -> None:
        # U outline 3 x 3 m with a 1 x 2 m gap; its centroid (1.5, 1.357) lies in the gap.
        u_shape = Polygon2D(
            (_p(0, 0), _p(3, 0), _p(3, 3), _p(2, 3), _p(2, 1), _p(1, 1), _p(1, 3), _p(0, 3))
        )
        in_gap = Polygon2D((_p(1.2, 1.5), _p(1.8, 1.5), _p(1.8, 2.5), _p(1.2, 2.5)))

        assert not u_shape.overlaps(in_gap)
        assert not in_gap.overlaps(u_shape)


class TestPolygonFactories:
    def test_rectangle_is_centred(self) -> None:
        rectangle = Polygon2D.rectangle(Length.from_m(4.0), Length.from_m(2.0))

        assert rectangle.area_m2 == pytest.approx(8.0, abs=ROUNDING_TOLERANCE)
        _assert_point(rectangle.centroid, 0.0, 0.0)

    def test_circle_approximation(self) -> None:
        circle = Polygon2D.circle(Length.from_m(0.75))

        assert len(circle.vertices) == CURVE_SEGMENTS
        # Inscribed regular polygon: area = (n/2) r^2 sin(2 pi / n).
        expected = CURVE_SEGMENTS / 2 * 0.75**2 * math.sin(2 * math.pi / CURVE_SEGMENTS)
        assert circle.area_m2 == pytest.approx(expected, rel=1e-12)

    def test_ellipse(self) -> None:
        ellipse = Polygon2D.ellipse(Length.from_m(2.0), Length.from_m(1.0))

        _assert_point(ellipse.vertices[0], 2.0, 0.0)
        assert ellipse.contains(_p(1.9, 0.0))
        assert not ellipse.contains(_p(0.0, 1.01))


class TestPolygonValidation:
    def test_needs_three_vertices(self) -> None:
        with pytest.raises(InvalidGeometryError):
            Polygon2D((_p(0, 0), _p(1, 0)))

    def test_rejects_zero_area(self) -> None:
        with pytest.raises(InvalidGeometryError):
            Polygon2D((_p(0, 0), _p(1, 0), _p(2, 0)))

    def test_rejects_self_intersection(self) -> None:
        # Edges 1 and 3 cross at (2, 2); area 3 m^2, so only the crossing check can reject it.
        bow_tie = (_p(0, 0), _p(4, 0), _p(1, 3), _p(3, 3))

        with pytest.raises(InvalidGeometryError):
            Polygon2D(bow_tie)

    def test_rejects_repeated_vertex(self) -> None:
        with pytest.raises(InvalidGeometryError):
            Polygon2D((_p(0, 0), _p(1, 0), _p(1, 0), _p(0, 1)))

    def test_rejects_bad_curve_segments(self) -> None:
        with pytest.raises(InvalidGeometryError):
            Polygon2D.circle(Length.from_m(1.0), segments=2)

    def test_rejects_non_positive_size(self) -> None:
        with pytest.raises(InvalidGeometryError):
            Polygon2D.rectangle(Length.from_m(0.0), Length.from_m(1.0))
