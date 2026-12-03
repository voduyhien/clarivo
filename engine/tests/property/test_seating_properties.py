"""Property tests for the seating factories."""

import itertools
import math

from hypothesis import given
from hypothesis import strategies as st

from clarivo.domain.furniture import Table
from clarivo.domain.geometry import Angle
from clarivo.domain.plan import Point2D, Pose2D
from clarivo.domain.seating import (
    SEAT_OFFSET_FROM_TABLE_EDGE,
    move_table,
    seat_rows_straight,
    seats_around_table,
)
from clarivo.domain.units import Length

# Rigid transforms of room-scale coordinates (<= 100 m): a few ulp; 1e-9 m is far below drawing.
DISTANCE_TOLERANCE_M = 1e-9
# A point this far along the seat's facing must already be on the table: beyond the 0.40 m offset,
# but short enough to stay inside a 0.5 m deep table, an arm >= 0.5 m or the 32-gon of a curve.
LOOK_AHEAD_M = SEAT_OFFSET_FROM_TABLE_EDGE.value_m + 0.15

coords_m = st.floats(min_value=-50.0, max_value=50.0)
angles_deg = st.floats(min_value=0.0, max_value=359.0)
poses = st.builds(
    lambda x, y, r: Pose2D(Point2D.from_m(x, y), Angle.from_deg(r)), coords_m, coords_m, angles_deg
)
sizes_m = st.floats(min_value=1.0, max_value=6.0)


def _tables() -> st.SearchStrategy[Table]:
    rect = st.builds(
        lambda w, d, p: Table.rectangle(Length.from_m(w), Length.from_m(d), p),
        sizes_m,
        sizes_m,
        poses,
    )
    round_ = st.builds(lambda d, p: Table.round(Length.from_m(d), p), sizes_m, poses)
    oval = st.builds(
        lambda w, d, p: Table.oval(Length.from_m(w), Length.from_m(d), p), sizes_m, sizes_m, poses
    )
    u = st.builds(
        lambda w, d, p: Table.u_shape(
            Length.from_m(2 * w + 1), Length.from_m(d + 0.5), Length.from_m(0.5), p
        ),
        sizes_m,
        sizes_m,
        poses,
    )
    return st.one_of(rect, round_, oval, u)


def _ahead(position: Point2D, facing: Angle, distance_m: float) -> Point2D:
    return Point2D.from_m(
        position.x.value_m + distance_m * math.cos(facing.rad),
        position.y.value_m + distance_m * math.sin(facing.rad),
    )


@given(_tables())
def test_seats_are_outside_and_face_the_table(table: Table) -> None:
    footprint = table.footprint()

    for seat in seats_around_table(table):
        assert not footprint.contains(seat.position)
        assert footprint.contains(_ahead(seat.position, seat.facing, LOOK_AHEAD_M))


@given(_tables(), poses)
def test_move_table_keeps_seat_to_table_distances(table: Table, new_pose: Pose2D) -> None:
    seats = seats_around_table(table)

    moved_seats, moved_table = move_table(seats, table, new_pose)

    for before, after in zip(seats, moved_seats, strict=True):
        distance_before = before.position.distance_to(table.pose.position).value_m
        distance_after = after.position.distance_to(moved_table.pose.position).value_m
        assert abs(distance_before - distance_after) <= DISTANCE_TOLERANCE_M
        turn = after.facing - before.facing
        assert turn.is_close(new_pose.rotation - table.pose.rotation, tolerance_deg=1e-9)


@given(poses, st.integers(min_value=1, max_value=6), st.integers(min_value=1, max_value=8))
def test_rows_keep_their_spacing(origin: Pose2D, rows: int, per_row: int) -> None:
    seats = seat_rows_straight(origin, rows=rows, seats_per_row=per_row).seats

    for row in range(rows):
        row_seats = seats[row * per_row : (row + 1) * per_row]
        for a, b in itertools.pairwise(row_seats):
            assert abs(a.position.distance_to(b.position).value_m - 0.55) <= DISTANCE_TOLERANCE_M
        if row:
            behind = seats[(row - 1) * per_row]
            distance_m = behind.position.distance_to(row_seats[0].position).value_m
            assert abs(distance_m - 0.95) <= DISTANCE_TOLERANCE_M
