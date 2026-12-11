"""First reflection path from the room's surfaces (decision L15 of task 2.6)."""

import math

import pytest

from clarivo.domain.geometry import Point3D
from clarivo.model.reflections import first_reflection_path
from classroom_fixture import classroom
from room_fixtures import m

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
