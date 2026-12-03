"""Unit tests for the seating factories (seats around tables, rows, arcs)."""

import itertools
import uuid
from collections.abc import Callable

import pytest
from tolerances import ROUNDING_TOLERANCE

from clarivo.domain.errors import InvalidLayoutError
from clarivo.domain.furniture import Table
from clarivo.domain.geometry import Angle
from clarivo.domain.people import Seat, SeatRole
from clarivo.domain.plan import Point2D, Pose2D
from clarivo.domain.seating import (
    SEAT_OFFSET_FROM_TABLE_EDGE,
    move_table,
    seat_rows_arc,
    seat_rows_straight,
    seats_around_table,
)
from clarivo.domain.units import Length

# Rigid transforms and sums of a few metre-scale terms: a few ulp; 1e-9 m is far below drawing.
COORD_TOLERANCE_M = 1e-9


def _p(x_m: float, y_m: float) -> Point2D:
    return Point2D.from_m(x_m, y_m)


def _m(value_m: float) -> Length:
    return Length.from_m(value_m)


def _counter_ids() -> Callable[[], uuid.UUID]:
    counter = itertools.count(1)
    return lambda: uuid.UUID(int=next(counter))


def _xy(seat: Seat) -> tuple[float, float]:
    return (seat.position.x.value_m, seat.position.y.value_m)


class TestSeatsAroundRectangle:
    def test_hand_calculation_by_spacing(self) -> None:
        # 2.0 x 1.4 m table, 0.65 m spacing: floor(2.0 / 0.65) = 3 seats on the long sides,
        # floor(1.4 / 0.65) = 2 on the short sides; 0.40 m from the edge, facing the table.
        table = Table.rectangle(_m(2.0), _m(1.4), Pose2D.identity())

        seats = seats_around_table(table)

        expected = [
            # bottom edge, left to right, facing +y
            ((-2 / 3, -1.1), 90.0),
            ((0.0, -1.1), 90.0),
            ((2 / 3, -1.1), 90.0),
            # right edge, bottom to top, facing -x
            ((1.4, -0.35), 180.0),
            ((1.4, 0.35), 180.0),
            # top edge, right to left, facing -y
            ((2 / 3, 1.1), 270.0),
            ((0.0, 1.1), 270.0),
            ((-2 / 3, 1.1), 270.0),
            # left edge, top to bottom, facing +x
            ((-1.4, 0.35), 0.0),
            ((-1.4, -0.35), 0.0),
        ]
        assert len(seats) == len(expected)
        for seat, ((x_m, y_m), facing_deg) in zip(seats, expected, strict=True):
            assert seat.position.x.value_m == pytest.approx(x_m, abs=COORD_TOLERANCE_M)
            assert seat.position.y.value_m == pytest.approx(y_m, abs=COORD_TOLERANCE_M)
            assert seat.facing.is_close(Angle.from_deg(facing_deg), tolerance_deg=1e-9)
            assert seat.table_id == table.id
            assert seat.role is SeatRole.SPEAK_AND_LISTEN

    def test_explicit_count_per_side(self) -> None:
        table = Table.rectangle(_m(2.4), _m(1.8), Pose2D.identity())

        seats = seats_around_table(table, per_side=(2, 3, 2, 3), name_prefix="T1-")

        assert len(seats) == 10
        assert [s.name for s in seats[:3]] == ["T1-1", "T1-2", "T1-3"]
        assert _xy(seats[0]) == pytest.approx(
            (-0.6, -0.9 - SEAT_OFFSET_FROM_TABLE_EDGE.value_m), abs=ROUNDING_TOLERANCE
        )

    def test_rejects_wrong_number_of_sides(self) -> None:
        table = Table.rectangle(_m(2), _m(1), Pose2D.identity())

        with pytest.raises(InvalidLayoutError):
            seats_around_table(table, per_side=(1, 2, 3))

    def test_rejects_negative_count(self) -> None:
        table = Table.rectangle(_m(2), _m(1), Pose2D.identity())

        with pytest.raises(InvalidLayoutError):
            seats_around_table(table, per_side=(1, -1, 1, 1))

    def test_rejects_non_positive_spacing(self) -> None:
        table = Table.rectangle(_m(2), _m(1), Pose2D.identity())

        with pytest.raises(InvalidLayoutError):
            seats_around_table(table, spacing=Length.zero())

    def test_follows_the_table_pose(self) -> None:
        table = Table.rectangle(_m(2.0), _m(1.4), Pose2D(_p(10, 5), Angle.from_deg(90)))

        first = seats_around_table(table)[0]

        # Local (-2/3, -1.1) rotated by 90 deg -> (1.1, -2/3), then moved by (10, 5).
        assert _xy(first) == pytest.approx((11.1, 5 - 2 / 3), abs=ROUNDING_TOLERANCE)
        assert first.facing.deg == pytest.approx(180.0, abs=ROUNDING_TOLERANCE)

    def test_deterministic_ids(self) -> None:
        table = Table.rectangle(_m(2), _m(1), Pose2D.identity())

        seats = seats_around_table(table, per_side=(1, 1, 1, 1), new_id=_counter_ids())

        assert [s.id.int for s in seats] == [1, 2, 3, 4]


class TestSeatsAroundCurvedAndU:
    def test_round_table_spreads_seats_evenly(self) -> None:
        table = Table.round(_m(1.8), Pose2D.identity())

        seats = seats_around_table(table, per_side=(8,))

        radius_m = 0.9 + SEAT_OFFSET_FROM_TABLE_EDGE.value_m
        for k, seat in enumerate(seats):
            assert seat.position.distance_to(_p(0, 0)).value_m == pytest.approx(radius_m, abs=1e-3)
            # Facing the centre; neighbours 45 deg apart. Arc-length sampling: 0.1 deg.
            assert seat.facing.difference_deg(seats[0].facing + Angle.from_deg(45 * k)) < 0.1

    def test_round_table_count_from_spacing(self) -> None:
        # Perimeter of the seat circle: 2 * pi * 0.9 m = 5.65 m -> floor(5.65 / 0.65) = 8 seats.
        assert len(seats_around_table(Table.round(_m(1.8), Pose2D.identity()))) == 8

    def test_oval_needs_one_count(self) -> None:
        with pytest.raises(InvalidLayoutError):
            seats_around_table(Table.oval(_m(3), _m(1.2), Pose2D.identity()), per_side=(4, 4))

    def test_u_shape_only_outside(self) -> None:
        u = Table.u_shape(_m(6), _m(4.5), _m(0.8), Pose2D.identity())

        seats = seats_around_table(u)

        # Base 6 m -> 9 seats; each arm 4.5 m -> 6 seats. Nobody inside the U.
        assert len(seats) == 9 + 6 + 6
        assert all(abs(s.position.x.value_m) > 3.0 or s.position.y.value_m < -2.25 for s in seats)


class TestMoveTable:
    def test_moves_only_the_table_seats(self) -> None:
        table = Table.rectangle(_m(2.0), _m(1.4), Pose2D.identity())
        own = seats_around_table(table)
        other = Seat(uuid.uuid4(), "loose", _p(5, 5), Angle.from_deg(0))  # type: ignore[arg-type]

        seats, moved = move_table((*own, other), table, Pose2D(_p(3, 0), Angle.from_deg(90)))

        assert moved.id == table.id
        assert moved.pose.position == _p(3, 0)
        assert seats[-1] == other
        # Local (-2/3, -1.1) rotated 90 deg -> (1.1, -2/3), then shifted by (3, 0).
        assert _xy(seats[0]) == pytest.approx((4.1, -2 / 3), abs=ROUNDING_TOLERANCE)
        assert seats[0].facing.deg == pytest.approx(180.0, abs=ROUNDING_TOLERANCE)


class TestRows:
    def test_straight_rows_hand_calculation(self) -> None:
        block = seat_rows_straight(
            Pose2D(_p(10, 8), Angle.from_deg(0)), rows=3, seats_per_row=4, name_prefix=""
        )

        assert len(block.seats) == 12
        assert block.floor_regions == ()
        # Row A centred on the origin: pitch 0.55 m -> x = 10 +- 0.275, +- 0.825; faces +y.
        assert [s.name for s in block.seats[:4]] == ["A1", "A2", "A3", "A4"]
        assert _xy(block.seats[0]) == pytest.approx((10 - 0.825, 8.0), abs=ROUNDING_TOLERANCE)
        assert block.seats[0].facing.deg == pytest.approx(90.0, abs=ROUNDING_TOLERANCE)
        # Row C is 2 x 0.95 m behind (towards -y).
        assert block.seats[8].name == "C1"
        assert _xy(block.seats[8]) == pytest.approx((10 - 0.825, 8 - 1.9), abs=ROUNDING_TOLERANCE)

    def test_rows_with_rise_build_steps(self) -> None:
        block = seat_rows_straight(
            Pose2D.identity(), rows=3, seats_per_row=2, rise_per_row=_m(0.15), base_height=_m(0.1)
        )

        heights = [region.height.value_m for region in block.floor_regions]
        assert heights == pytest.approx([0.1, 0.25, 0.4], abs=ROUNDING_TOLERANCE)
        for row, region in enumerate(block.floor_regions):
            seat = block.seats[2 * row]
            assert region.outline.contains_strictly(seat.position)
        # Neighbouring steps share an edge but do not overlap.
        first, second, _ = block.floor_regions
        assert not first.outline.overlaps(second.outline)

    def test_many_rows_get_double_letters(self) -> None:
        block = seat_rows_straight(Pose2D.identity(), rows=28, seats_per_row=1)

        assert [s.name for s in block.seats[25:]] == ["Z1", "AA1", "AB1"]

    @pytest.mark.parametrize(("rows", "per_row"), [(0, 3), (3, 0)])
    def test_rejects_empty_block(self, rows: int, per_row: int) -> None:
        with pytest.raises(InvalidLayoutError):
            seat_rows_straight(Pose2D.identity(), rows=rows, seats_per_row=per_row)

    def test_rejects_negative_rise(self) -> None:
        with pytest.raises(InvalidLayoutError):
            seat_rows_straight(Pose2D.identity(), rows=2, seats_per_row=2, rise_per_row=_m(-0.1))

    def test_arc_rows_face_the_centre(self) -> None:
        block = seat_rows_arc(
            _p(0, 0),
            first_row_radius=_m(4.0),
            direction=Angle.from_deg(270),
            rows=2,
            seats_per_row=5,
        )

        assert len(block.seats) == 10
        for seat in block.seats[:5]:
            assert seat.position.distance_to(_p(0, 0)).value_m == pytest.approx(
                4.0, abs=ROUNDING_TOLERANCE
            )
        for seat in block.seats[5:]:
            assert seat.position.distance_to(_p(0, 0)).value_m == pytest.approx(
                4.95, abs=ROUNDING_TOLERANCE
            )
        middle = block.seats[2]
        assert _xy(middle) == pytest.approx((0.0, -4.0), abs=COORD_TOLERANCE_M)
        assert middle.facing.deg == pytest.approx(90.0, abs=ROUNDING_TOLERANCE)
        # Neighbours in a row are one pitch apart along the arc (chord slightly shorter).
        chord_m = block.seats[0].position.distance_to(block.seats[1].position).value_m
        assert chord_m == pytest.approx(0.55, abs=1e-3)

    def test_arc_rows_with_rise(self) -> None:
        block = seat_rows_arc(
            _p(0, 0),
            first_row_radius=_m(4.0),
            direction=Angle.from_deg(270),
            rows=3,
            seats_per_row=6,
            rise_per_row=_m(0.2),
        )

        assert len(block.floor_regions) == 3
        for row, region in enumerate(block.floor_regions):
            assert region.height.value_m == pytest.approx(0.2 * row, abs=ROUNDING_TOLERANCE)
            assert all(
                region.outline.contains_strictly(s.position) for s in block.seats[6 * row :][:6]
            )
        regions = block.floor_regions
        assert not any(
            regions[i].outline.overlaps(regions[j].outline)
            for i in range(3)
            for j in range(i + 1, 3)
        )

    def test_arc_rejects_non_positive_radius(self) -> None:
        with pytest.raises(InvalidLayoutError):
            seat_rows_arc(
                _p(0, 0),
                first_row_radius=Length.zero(),
                direction=Angle.from_deg(0),
                rows=1,
                seats_per_row=1,
            )


def test_arc_rejects_a_row_that_wraps_round() -> None:
    with pytest.raises(InvalidLayoutError):
        seat_rows_arc(
            _p(0, 0),
            first_row_radius=_m(1.0),
            direction=Angle.from_deg(0),
            rows=1,
            seats_per_row=12,
        )


def test_arc_rejects_first_step_reaching_the_centre() -> None:
    with pytest.raises(InvalidLayoutError):
        seat_rows_arc(
            _p(0, 0),
            first_row_radius=_m(0.4),
            direction=Angle.from_deg(0),
            rows=2,
            seats_per_row=1,
            rise_per_row=_m(0.15),
        )
