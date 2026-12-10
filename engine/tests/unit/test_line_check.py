"""Unit tests for RunLineCheck's input checks and its report codes (task 2.6)."""

import datetime
import uuid
from collections.abc import Hashable

import numpy as np
import pytest
from numpy.typing import NDArray

from clarivo.adapters.memory_store.measurements import InMemoryMeasurementStore
from clarivo.application.errors import EmergencyStopActiveError
from clarivo.application.line_check import (
    M23_RECEIVER,
    OutputCheck,
    RunLineCheck,
    read_direct_sounds,
)
from clarivo.application.measurement_rig import MeasurementRig
from clarivo.application.ramp import RampExecutor
from clarivo.application.safety import SafetyGuard
from clarivo.domain.devices import SpeakerId
from clarivo.domain.people import MeasurementPointId, SeatId
from clarivo.dsp.windowing import LinearIr
from clarivo.model.wiring import LevelFinding, PolarityVerdict, WiringFinding, WiringVerdict
from clarivo.ports.audio import DvsLayout
from clarivo.ports.cancellation import CancelToken, no_progress
from clarivo.ports.errors import InvalidPortValueError
from clarivo.ports.placement import MicAtPoint, MicAtSeat
from port_fakes import FakeAudioIO, FakeClock, FakeDsp
from room_fixtures import valid_room

SPEAKER = (SpeakerId(uuid.UUID(int=1)),)


class _NoOperator:
    def request_placement(self, placement: object, *, cancel: CancelToken) -> None:
        raise AssertionError("must not be asked")


@pytest.mark.parametrize(
    "mic", [MicAtSeat(SeatId(uuid.uuid4())), MicAtPoint(MeasurementPointId(uuid.uuid4()))]
)
def test_a_mic_place_outside_the_room_is_refused_before_anything_moves(
    mic: MicAtSeat | MicAtPoint,
) -> None:
    guard, dsp = SafetyGuard(), FakeDsp()
    rig = MeasurementRig(
        guard=guard,
        dsp=dsp,
        audio=FakeAudioIO(),
        mic_arrays=(),
        ramp=RampExecutor(guard, FakeClock()),
        operator=_NoOperator(),
        store=InMemoryMeasurementStore(),
        layout=DvsLayout({}),
        extra_latency_s=0.005,
        now=lambda: datetime.datetime(2026, 12, 10, tzinfo=datetime.UTC),
    )
    with pytest.raises(InvalidPortValueError):
        RunLineCheck(rig).run(valid_room(), mic, cancel=CancelToken(), progress=no_progress)
    assert dsp.calls == []


def _wiring(verdict: WiringVerdict) -> WiringFinding:
    return WiringFinding(verdict, None, None, 3)


@pytest.mark.parametrize(
    ("check", "codes"),
    [
        (OutputCheck(1, SPEAKER, manual=True), ("manual_check",)),
        (OutputCheck(1, SPEAKER, has_signal=False), ("no_signal",)),
        (
            OutputCheck(
                1,
                SPEAKER,
                has_signal=True,
                wiring=_wiring(WiringVerdict.AS_DRAWN),
                polarity=PolarityVerdict.SAME,
                level=LevelFinding(1.0, out_of_tolerance=False),
            ),
            (),
        ),
        (
            OutputCheck(
                1,
                SPEAKER,
                has_signal=True,
                wiring=_wiring(WiringVerdict.UNVERIFIED),
                polarity=PolarityVerdict.UNVERIFIED,
            ),
            ("wiring_unverified", "polarity_unverified", "level_unverified"),
        ),
        (
            OutputCheck(
                1,
                SPEAKER,
                has_signal=True,
                wiring=_wiring(WiringVerdict.REACHES_OTHER),
                polarity=PolarityVerdict.INVERTED,
                level=LevelFinding(-8.0, out_of_tolerance=True),
            ),
            ("wrong_loudspeaker", "inverted", "level"),
        ),
    ],
)
def test_problem_codes(check: OutputCheck, codes: tuple[str, ...]) -> None:
    assert check.problems == codes


FS_HZ = 48_000.0
N = 24_000
ARRIVAL = 1000
NOISE_WINDOW_S = 0.1


def _ir(columns: list[NDArray[np.float64]]) -> LinearIr:
    return LinearIr(np.stack(columns, axis=1), time_zero_sample=0, fs_hz=FS_HZ)


def _impulse(shape: tuple[float, ...]) -> NDArray[np.float64]:
    column = np.zeros(N)
    column[ARRIVAL : ARRIVAL + len(shape)] = shape
    return column


class TestReadDirectSounds:
    def test_each_kind_of_column(self) -> None:
        noise = np.random.default_rng(1).standard_normal(N) * 1e-3
        ir = _ir(
            [
                _impulse((1.0,)),  # the M23: clean
                noise,  # loud enough by PNR, but no arrival stands out of the noise
                _impulse((1.0, 0.0, -1.0)),  # symmetric: no sign dominates (0 dB)
                _impulse((1.0,)),  # quiet by PNR: skipped
            ]
        )
        columns: dict[Hashable, int] = {M23_RECEIVER: 0, "noise": 1, "doublet": 2, "quiet": 3}
        arrivals, signs, level = read_direct_sounds(
            ir, (60.0, 30.0, 60.0, 10.0), columns, noise_window_s=NOISE_WINDOW_S
        )
        assert set(arrivals) == {M23_RECEIVER, "doublet"}
        assert arrivals[M23_RECEIVER] == pytest.approx(ARRIVAL / FS_HZ, abs=1 / FS_HZ)
        assert signs == {M23_RECEIVER: 1}
        assert level is not None

    def test_no_m23_arrival_means_no_level(self) -> None:
        ir = _ir([_impulse((1.0,))])
        _, _, level = read_direct_sounds(
            ir, (10.0,), {M23_RECEIVER: 0}, noise_window_s=NOISE_WINDOW_S
        )
        assert level is None


def test_a_tripped_guard_is_refused_before_the_engineer_is_asked() -> None:
    guard = SafetyGuard()
    guard.trip("test")
    room = valid_room()
    rig = MeasurementRig(
        guard=guard,
        dsp=FakeDsp(),
        audio=FakeAudioIO(),
        mic_arrays=(),
        ramp=RampExecutor(guard, FakeClock()),
        operator=_NoOperator(),
        store=InMemoryMeasurementStore(),
        layout=DvsLayout({}),
        extra_latency_s=0.005,
        now=lambda: datetime.datetime(2026, 12, 10, tzinfo=datetime.UTC),
    )
    with pytest.raises(EmergencyStopActiveError):
        RunLineCheck(rig).run(
            room, MicAtSeat(room.seats[0].id), cancel=CancelToken(), progress=no_progress
        )
