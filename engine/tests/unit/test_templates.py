"""Unit tests for the room templates (task 0.4; dimensions approved in the 0.4 plan)."""

import itertools
import uuid
from collections.abc import Callable

import pytest
from tolerances import ROUNDING_TOLERANCE

from clarivo.domain.people import SeatRole
from clarivo.domain.room import Room
from clarivo.domain.templates import (
    CLASSROOM_ROW_SPACING,
    auditorium,
    classroom,
    group_training_room,
    long_table_meeting_room,
    round_table_room,
    u_table_room,
)
from clarivo.domain.validation import GEOMETRY_CODES, IssueCode, validate_room

TEMPLATES: list[Callable[[], Room]] = [
    classroom,
    long_table_meeting_room,
    u_table_room,
    round_table_room,
    auditorium,
    lambda: auditorium(tiered=True),
    group_training_room,
]


@pytest.mark.parametrize("make", TEMPLATES)
def test_template_has_no_geometry_issue(make: Callable[[], Room]) -> None:
    report = validate_room(make())

    assert not report.codes & GEOMETRY_CODES
    assert IssueCode.SEAT_OVERLAPS_FURNITURE in GEOMETRY_CODES


@pytest.mark.parametrize("make", TEMPLATES)
def test_template_places_no_devices(make: Callable[[], Room]) -> None:
    room = make()

    assert room.speakers == ()
    assert room.mic_arrays == ()
    assert room.zones == ()


@pytest.mark.parametrize("make", TEMPLATES)
def test_every_seat_is_inside_the_room(make: Callable[[], Room]) -> None:
    room = make()

    assert all(room.outline.contains_strictly(seat.position) for seat in room.seats)


@pytest.mark.parametrize(
    ("make", "seats", "role", "ceiling_m"),
    [
        (classroom, 121, SeatRole.LISTEN, 3.0),
        (long_table_meeting_room, 16, SeatRole.SPEAK_AND_LISTEN, 2.8),
        (u_table_room, 21, SeatRole.SPEAK_AND_LISTEN, 2.8),
        (round_table_room, 8, SeatRole.SPEAK_AND_LISTEN, 2.8),
        (auditorium, 12 * 16, SeatRole.LISTEN, 6.0),
        (group_training_room, 30, SeatRole.SPEAK_AND_LISTEN, 3.0),
    ],
)
def test_template_contents(
    make: Callable[[], Room], seats: int, role: SeatRole, ceiling_m: float
) -> None:
    room = make()

    assert len(room.seats) == seats
    assert {seat.role for seat in room.seats} == {role}
    assert room.ceiling_height.value_m == pytest.approx(ceiling_m, abs=ROUNDING_TOLERANCE)


def test_classroom_has_led_screen_lectern_and_teacher_area() -> None:
    room = classroom()

    xs = [v.x.value_m for v in room.outline.vertices]
    ys = [v.y.value_m for v in room.outline.vertices]
    assert (max(xs) - min(xs), max(ys) - min(ys)) == pytest.approx(
        (10.0, 10.0), abs=ROUNDING_TOLERANCE
    )
    (screen,) = room.boards
    (lectern,) = room.lecterns
    (area,) = room.talker_areas
    assert screen.name == "LED screen"
    assert lectern.facing.deg == pytest.approx(270.0, abs=ROUNDING_TOLERANCE)
    assert area.outline.contains(lectern.pose.position)
    positions = area.representative_positions(board=screen)
    assert all(p.facing.deg == pytest.approx(270.0, abs=ROUNDING_TOLERANCE) for p in positions)
    assert all(room.outline.contains(p.position) for p in positions)


def test_classroom_rows_of_tablet_arm_chairs() -> None:
    # 11 rows x 11 chairs, no desks; 0.78 m row spacing approved for this template only.
    seats = classroom().seats

    assert classroom().tables == ()
    assert [s.name for s in seats[:2]] == ["A1", "A2"]
    assert seats[-1].name == "K11"
    row_gap_m = seats[0].position.distance_to(seats[11].position).value_m
    assert (
        row_gap_m
        == pytest.approx(CLASSROOM_ROW_SPACING.value_m, abs=ROUNDING_TOLERANCE)
        == pytest.approx(0.78, abs=ROUNDING_TOLERANCE)
    )
    assert all(s.facing.deg == pytest.approx(90.0, abs=ROUNDING_TOLERANCE) for s in seats)


def test_auditorium_stage_raises_the_talker() -> None:
    room = auditorium()

    (area,) = room.talker_areas
    centre = area.representative_positions(1, board=room.boards[0])[0]
    assert room.floor.floor_height_at(centre.position).value_m == pytest.approx(
        0.6, abs=ROUNDING_TOLERANCE
    )


def test_tiered_auditorium_rises_row_by_row() -> None:
    room = auditorium(tiered=True)

    first_row, last_row = room.seats[0], room.seats[-1]
    assert room.floor.floor_height_at(first_row.position).value_m == pytest.approx(
        0.0, abs=ROUNDING_TOLERANCE
    )
    assert room.floor.floor_height_at(last_row.position).value_m == pytest.approx(
        11 * 0.15, abs=ROUNDING_TOLERANCE
    )


def test_templates_accept_deterministic_ids() -> None:
    counter = itertools.count(1)

    room = round_table_room(new_id=lambda: uuid.UUID(int=next(counter)))

    assert room.id.int == 1
    assert sorted(seat.id.int for seat in room.seats) == list(range(3, 11))
