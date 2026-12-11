"""First reflection path from the room's surfaces (decision L15 of task 2.6)."""

import dataclasses
import math

import pytest

from clarivo.domain.geometry import Point3D
from clarivo.domain.plan import Polygon2D
from clarivo.domain.room import Room
from clarivo.model.reflections import first_reflection_path
from classroom_fixture import classroom
from room_fixtures import m, p

# Lengths built from metre floats: a few ulp.
PATH_TOLERANCE_M = 1e-9


def _pt(x_m: float, y_m: float, z_m: float) -> Point3D:
    return Point3D(m(x_m), m(y_m), m(z_m))


def test_in_the_middle_of_the_room_the_floor_reflects_first() -> None:
    # Mouth at 1.2 m, the M23 1 m ahead at the same height: the floor image is 2.4 m below.
    path = first_reflection_path(_pt(6.0, 4.5, 1.2), _pt(7.0, 4.5, 1.2), classroom())

    assert path.value_m == pytest.approx(math.hypot(1.0, 2.4), abs=PATH_TOLERANCE_M)


def test_near_a_wall_the_wall_reflects_first() -> None:
    # Facing away from the wall x = 12 m at 0.5 m: the image is 0.5 m behind the wall, so the
    # reflected path is 0.5 + 0.5 + 1 = 2 m, shorter than the floor's 2.6 m.
    path = first_reflection_path(_pt(11.5, 4.5, 1.2), _pt(10.5, 4.5, 1.2), classroom())

    assert path.value_m == pytest.approx(2.0, abs=PATH_TOLERANCE_M)


def test_under_a_low_ceiling_the_ceiling_reflects_first() -> None:
    # 3.2 m ceiling, source and receiver at 2.9 m: the ceiling image is 0.6 m above.
    path = first_reflection_path(_pt(6.0, 4.5, 2.9), _pt(7.0, 4.5, 2.9), classroom())

    assert path.value_m == pytest.approx(math.hypot(1.0, 0.6), abs=PATH_TOLERANCE_M)


def test_the_reflection_is_never_shorter_than_the_direct_path() -> None:
    source, receiver = _pt(2.0, 2.0, 1.2), _pt(9.0, 7.0, 1.5)

    path = first_reflection_path(source, receiver, classroom())

    assert path.value_m >= source.distance_to(receiver).value_m


def _l_shaped() -> Room:
    """The classroom cut to an L: the corner square x > 5, y > 5 is outside."""
    outline = Polygon2D((p(0, 0), p(12, 0), p(12, 5), p(5, 5), p(5, 9), p(0, 9)))
    room = classroom()
    return dataclasses.replace(room, outline=outline, seats=room.seats[:2], speakers=(), zones=())


def test_in_a_concave_room_no_reflection_is_shorter_than_the_direct_path() -> None:
    # Review S1: across the re-entrant corner at (5, 5) the extended wall lines gave 0.77 m
    # against 1 m direct.
    source, receiver = _pt(4.5, 5.5, 1.2), _pt(4.5 + 0.7071, 5.5 - 0.7071, 1.2)

    path = first_reflection_path(source, receiver, _l_shaped())

    assert path.value_m >= source.distance_to(receiver).value_m


def test_a_reflection_point_off_the_real_wall_does_not_count() -> None:
    # 0.3 m from the line of the wall x = 5 (which only runs from y = 5 to 9), below its end:
    # mirroring across the whole line would give 1.17 m; the floor's 2.6 m is the real first.
    source, receiver = _pt(4.7, 3.0, 1.2), _pt(4.7, 4.0, 1.2)

    path = first_reflection_path(source, receiver, _l_shaped())

    assert path.value_m == pytest.approx(math.hypot(1.0, 2.4), abs=PATH_TOLERANCE_M)
