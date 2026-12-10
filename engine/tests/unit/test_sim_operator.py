"""Unit tests for the simulated operator (task 2.6)."""

import uuid
from typing import Any
from unittest.mock import create_autospec

import pytest

from clarivo.adapters.sim.sim_audio import SimAudioIO
from clarivo.adapters.sim.sim_operator import SimOperator
from clarivo.domain.people import MeasurementPointId, SeatId, TalkerPositionId
from clarivo.ports.cancellation import CancelToken
from clarivo.ports.errors import OperationCancelledError
from clarivo.ports.placement import MicAtPoint, MicAtSeat, MicAtTalkerReference, TalkerAt

SEAT = SeatId(uuid.uuid4())
POINT = MeasurementPointId(uuid.uuid4())
TALKER = TalkerPositionId(uuid.uuid4())


def _operator() -> tuple[SimOperator, Any]:
    audio = create_autospec(SimAudioIO, instance=True)
    return SimOperator(audio), audio


def test_each_placement_moves_its_device() -> None:
    operator, audio = _operator()
    cancel = CancelToken()
    for placement in (
        MicAtSeat(SEAT),
        MicAtPoint(POINT),
        MicAtTalkerReference(TALKER),
        TalkerAt(TALKER),
    ):
        operator.request_placement(placement, cancel=cancel)
    audio.place_measurement_mic_at_seat.assert_called_once_with(SEAT)
    audio.place_measurement_mic_at_point.assert_called_once_with(POINT)
    audio.place_measurement_mic_at_talker_reference.assert_called_once_with(TALKER)
    audio.place_talker_simulator.assert_called_once_with(TALKER)
    assert operator.placements == [
        MicAtSeat(SEAT),
        MicAtPoint(POINT),
        MicAtTalkerReference(TALKER),
        TalkerAt(TALKER),
    ]


def test_a_cancelled_request_moves_nothing() -> None:
    operator, audio = _operator()
    cancel = CancelToken()
    cancel.cancel("stop")
    with pytest.raises(OperationCancelledError):
        operator.request_placement(MicAtSeat(SEAT), cancel=cancel)
    audio.place_measurement_mic_at_seat.assert_not_called()
    assert operator.placements == []
