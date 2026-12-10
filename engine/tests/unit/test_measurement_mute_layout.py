"""Unit tests for the channel layout of CL_MeasMute (decision L12 of task 2.6, ADR-0017)."""

import pytest

from clarivo.ports.dsp_controller import MeasurementMuteLayout, MeasurementRoute, RouteTarget
from clarivo.ports.errors import InvalidPortValueError
from room_fixtures import valid_room

LAYOUT = MeasurementMuteLayout(n_zones=4, n_outputs=8)


def test_zones_then_outputs_then_the_talker_simulator() -> None:
    assert LAYOUT.n_channels == 13
    assert LAYOUT.channel_for(MeasurementRoute(RouteTarget.ZONE, 1)) == 1
    assert LAYOUT.channel_for(MeasurementRoute(RouteTarget.ZONE, 4)) == 4
    assert LAYOUT.channel_for(MeasurementRoute(RouteTarget.OUTPUT, 1)) == 5
    assert LAYOUT.channel_for(MeasurementRoute(RouteTarget.OUTPUT, 8)) == 12
    assert LAYOUT.channel_for(MeasurementRoute(RouteTarget.TALKER_SIMULATOR)) == 13


def test_every_channel_is_used_once() -> None:
    routes = [
        *(MeasurementRoute(RouteTarget.ZONE, k) for k in range(1, 5)),
        *(MeasurementRoute(RouteTarget.OUTPUT, j) for j in range(1, 9)),
        MeasurementRoute(RouteTarget.TALKER_SIMULATOR),
    ]
    assert sorted(LAYOUT.channel_for(r) for r in routes) == list(range(1, 14))


@pytest.mark.parametrize(
    "route",
    [
        MeasurementRoute(RouteTarget.NONE),
        MeasurementRoute(RouteTarget.ZONE, 5),
        MeasurementRoute(RouteTarget.OUTPUT, 9),
    ],
)
def test_a_route_without_a_channel_is_refused(route: MeasurementRoute) -> None:
    with pytest.raises(InvalidPortValueError):
        LAYOUT.channel_for(route)


def test_the_layout_of_a_room() -> None:
    # valid_room: two zones on Tesira outputs 1-4.
    assert MeasurementMuteLayout.for_room(valid_room()) == MeasurementMuteLayout(2, 4)


@pytest.mark.parametrize(("zones", "outputs"), [(0, 4), (2, 0), (-1, 4)])
def test_counts_must_be_positive(zones: int, outputs: int) -> None:
    with pytest.raises(InvalidPortValueError):
        MeasurementMuteLayout(zones, outputs)
