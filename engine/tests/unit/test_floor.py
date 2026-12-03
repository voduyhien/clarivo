"""Unit tests for floor regions and floor height (ADR-0014), with hand-calculated answers."""

import uuid

import pytest

from clarivo.domain.errors import InvalidGeometryError
from clarivo.domain.floor import (
    FlatFloorRegion,
    FloorKind,
    FloorPlan,
    FloorRegionId,
    SlopedFloorRegion,
)
from clarivo.domain.geometry import Point3D
from clarivo.domain.plan import Point2D, Polygon2D
from clarivo.domain.units import Length

# Linear interpolation of a 1 m rise over 10 m: a few ulp of 1 m; 1e-12 m is a wide margin.
HEIGHT_TOLERANCE_M = 1e-12


def _id() -> FloorRegionId:
    return FloorRegionId(uuid.uuid4())


def _p(x_m: float, y_m: float) -> Point2D:
    return Point2D.from_m(x_m, y_m)


def _rect(x0: float, y0: float, x1: float, y1: float) -> Polygon2D:
    return Polygon2D((_p(x0, y0), _p(x1, y0), _p(x1, y1), _p(x0, y1)))


def _flat(outline: Polygon2D, height_m: float) -> FlatFloorRegion:
    return FlatFloorRegion(_id(), "flat", outline, Length.from_m(height_m))


# 10 x 10 m slope: edge 0 (y = 0) at 0 m, edge 2 (y = 10) at 1.0 m.
SLOPE = SlopedFloorRegion(
    _id(),
    "lecture slope",
    _rect(0, 0, 10, 10),
    low_edge_index=0,
    high_edge_index=2,
    low_height=Length.zero(),
    high_height=Length.from_m(1.0),
)


class TestSlopedRegion:
    @pytest.mark.parametrize(("y_m", "height_m"), [(0.0, 0.0), (5.0, 0.5), (8.0, 0.8), (10.0, 1.0)])
    def test_height_is_linear_between_edges(self, y_m: float, height_m: float) -> None:
        assert SLOPE.height_at(_p(3, y_m)).value_m == pytest.approx(
            height_m, abs=HEIGHT_TOLERANCE_M
        )

    def test_kind(self) -> None:
        assert SLOPE.kind is FloorKind.SLOPED
        assert _flat(_rect(0, 0, 1, 1), 0.2).kind is FloorKind.FLAT

    def test_ceiling_speaker_to_ear_on_slope_matches_hand_calculation(self) -> None:
        # Seat at (5, 8): floor 0.8 m (8/10 of the 1 m rise); ear 1.2 m above it -> z = 2.0 m.
        # Ceiling speaker at (5, 5, 6.0 m): dx = 0, dy = 3, dz = 4 -> exactly 5.000 m.
        floor = FloorPlan((SLOPE,))
        seat = _p(5, 8)
        ear = Point3D(seat.x, seat.y, floor.floor_height_at(seat) + Length.from_m(1.2))
        speaker = Point3D(Length.from_m(5), Length.from_m(5), Length.from_m(6.0))

        assert speaker.distance_to(ear).value_m == pytest.approx(5.0, abs=HEIGHT_TOLERANCE_M)

    @pytest.mark.parametrize(
        ("low", "high"),
        [(0, 0), (0, 4), (-1, 2)],  # same edge, index out of range, negative index
    )
    def test_rejects_bad_edge_indices(self, low: int, high: int) -> None:
        with pytest.raises(InvalidGeometryError):
            SlopedFloorRegion(
                _id(), "bad", _rect(0, 0, 10, 10), low, high, Length.zero(), Length.from_m(1)
            )

    def test_rejects_non_parallel_edges(self) -> None:
        # Edges 0 and 1 of a rectangle are perpendicular.
        with pytest.raises(InvalidGeometryError):
            SlopedFloorRegion(
                _id(), "bad", _rect(0, 0, 10, 10), 0, 1, Length.zero(), Length.from_m(1)
            )

    def test_trapezoid_with_parallel_sides(self) -> None:
        trapezoid = Polygon2D((_p(0, 0), _p(10, 0), _p(8, 4), _p(2, 4)))
        region = SlopedFloorRegion(_id(), "fan", trapezoid, 0, 2, Length.zero(), Length.from_m(0.4))

        assert region.height_at(_p(5, 2)).value_m == pytest.approx(0.2, abs=HEIGHT_TOLERANCE_M)


class TestFloorPlan:
    def test_outside_every_region_is_zero(self) -> None:
        floor = FloorPlan((_flat(_rect(0, 0, 2, 2), 0.6),))

        assert floor.floor_height_at(_p(5, 5)) == Length.zero()
        assert FloorPlan().floor_height_at(_p(0, 0)) == Length.zero()

    def test_inside_a_flat_region(self) -> None:
        floor = FloorPlan((_flat(_rect(0, 0, 2, 2), 0.6),))

        assert floor.floor_height_at(_p(1, 1)) == Length.from_m(0.6)

    def test_shared_edge_takes_the_higher_region(self) -> None:
        stage = _flat(_rect(0, 0, 2, 2), 0.6)
        step = _flat(_rect(2, 0, 3, 2), 0.3)
        floor = FloorPlan((step, stage))

        assert floor.floor_height_at(_p(2, 1)) == Length.from_m(0.6)

    def test_overlapping_pairs(self) -> None:
        a = _flat(_rect(0, 0, 2, 2), 0.1)
        b = _flat(_rect(1, 1, 3, 3), 0.2)
        c = _flat(_rect(2, 0, 3, 1), 0.3)  # shares an edge with a, overlaps nothing

        pairs = FloorPlan((a, b, c)).overlapping_pairs()

        assert pairs == ((a.id, b.id),)

    def test_with_region_returns_new_plan(self) -> None:
        empty = FloorPlan()
        region = _flat(_rect(0, 0, 1, 1), 0.2)

        updated = empty.with_region(region)

        assert updated.regions == (region,)
        assert empty.regions == ()
