"""Unit tests for RunLineCheck's input checks and its report codes (task 2.6)."""

import datetime
import uuid

import pytest

from clarivo.adapters.memory_store.measurements import InMemoryMeasurementStore
from clarivo.application.line_check import OutputCheck, RunLineCheck
from clarivo.application.measurement_rig import MeasurementRig
from clarivo.application.ramp import RampExecutor
from clarivo.application.safety import SafetyGuard
from clarivo.domain.devices import SpeakerId
from clarivo.domain.people import MeasurementPointId, SeatId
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
            OutputCheck(1, SPEAKER, has_signal=True, wiring=_wiring(WiringVerdict.UNVERIFIED)),
            ("wiring_unverified",),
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
