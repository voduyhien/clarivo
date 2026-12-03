"""Heights above the local floor must be positive (review of gate 0)."""

import uuid
from collections.abc import Callable

import pytest

from clarivo.domain.devices import Lobe, LobeId
from clarivo.domain.errors import InvalidLayoutError
from clarivo.domain.geometry import Angle
from clarivo.domain.heights import require_above_floor
from clarivo.domain.people import (
    MeasurementPoint,
    MeasurementPointId,
    Seat,
    SeatId,
    TalkerArea,
    TalkerAreaId,
    TalkerPosition,
    TalkerPositionId,
)
from clarivo.domain.plan import Point2D, Polygon2D
from clarivo.domain.units import Length

_P = Point2D.from_m(1.0, 1.0)
_BOX = Polygon2D.rectangle(Length.from_m(1.0), Length.from_m(1.0))
_FACING = Angle.from_deg(90.0)

BUILDERS: dict[str, Callable[[Length], object]] = {
    "seat ear": lambda h: Seat(SeatId(uuid.uuid4()), "A1", _P, _FACING, ear_height_above_floor=h),
    "seat mouth": lambda h: Seat(
        SeatId(uuid.uuid4()), "A1", _P, _FACING, mouth_height_above_floor=h
    ),
    "talker position": lambda h: TalkerPosition(
        TalkerPositionId(uuid.uuid4()), _P, _FACING, mouth_height_above_floor=h
    ),
    "talker area": lambda h: TalkerArea(
        TalkerAreaId(uuid.uuid4()), "Teacher", _BOX, mouth_height_above_floor=h
    ),
    "measurement point": lambda h: MeasurementPoint(
        MeasurementPointId(uuid.uuid4()), "P1", _P, mic_height_above_floor=h
    ),
    "lobe aim": lambda h: Lobe(LobeId(uuid.uuid4()), "L1", _P, 40.0, aim_height_above_floor=h),
}


@pytest.mark.parametrize("build", BUILDERS.values(), ids=list(BUILDERS))
@pytest.mark.parametrize("height_m", [0.0, -0.1])
def test_rejects_height_not_above_floor(build: Callable[[Length], object], height_m: float) -> None:
    with pytest.raises(InvalidLayoutError, match="above the floor"):
        build(Length.from_m(height_m))


@pytest.mark.parametrize("build", BUILDERS.values(), ids=list(BUILDERS))
def test_accepts_positive_height(build: Callable[[Length], object]) -> None:
    build(Length.from_m(0.01))


def test_require_above_floor_names_the_field() -> None:
    with pytest.raises(InvalidLayoutError, match="ear_height_above_floor"):
        require_above_floor(Length.zero(), "ear_height_above_floor")
