"""Unit tests for the safe frame around a measurement (task 2.6, CLAUDE.md §6, ADR-0017)."""

import datetime

import numpy as np
import pytest
from numpy.typing import NDArray

from clarivo.adapters.memory_store.measurements import InMemoryMeasurementStore
from clarivo.application.errors import EmergencyStopActiveError
from clarivo.application.measurement_rig import (
    MASTER,
    MEASUREMENT_MUTE,
    MeasurementRig,
    measuring,
)
from clarivo.application.noise_floor import MeasureNoiseFloor
from clarivo.application.ramp import RampExecutor
from clarivo.application.safety import SafetyGuard
from clarivo.ports.audio import DvsLayout
from clarivo.ports.cancellation import CancelToken, Progress, no_progress
from clarivo.ports.errors import DeviceConnectionError, OperationCancelledError
from clarivo.ports.placement import MicAtSeat
from port_fakes import FakeAudioIO, FakeClock, FakeDsp, FakeMicArray
from room_fixtures import valid_room


class _NoOperator:
    def request_placement(self, placement: object, *, cancel: CancelToken) -> None:
        raise AssertionError("not used here")


def _rig(guard: SafetyGuard, dsp: FakeDsp, arrays: tuple[FakeMicArray, ...]) -> MeasurementRig:
    return MeasurementRig(
        guard=guard,
        dsp=dsp,
        audio=FakeAudioIO(),
        mic_arrays=arrays,
        ramp=RampExecutor(guard, FakeClock()),
        operator=_NoOperator(),
        store=InMemoryMeasurementStore(),
        layout=DvsLayout({}),
        extra_latency_s=0.005,
        now=lambda: datetime.datetime(2026, 12, 10, tzinfo=datetime.UTC),
    )


def _mutes(dsp: FakeDsp) -> list[tuple[object, bool]]:
    return [
        (value[0], value[2])  # type: ignore[index]
        for name, value in dsp.calls
        if name == "set_mute"
    ]


def test_the_bench_goes_into_measurement_state_and_back_in_order() -> None:
    dsp, array = FakeDsp(), FakeMicArray()
    with measuring(_rig(SafetyGuard(), dsp, (array,)), cancel=CancelToken()):
        inside = [name for name, _ in dsp.calls]
    names = [name for name, _ in dsp.calls]
    # Master muted before the snapshot, so restoring it cannot bring the voice lift back.
    assert names[:2] == ["set_mute", "take_snapshot"]
    assert _mutes(dsp)[0] == (MASTER, True)
    # CL_MeasMute opened with the ramp (P5), closed again before the snapshot comes back.
    assert (MEASUREMENT_MUTE, False) in _mutes(dsp)
    assert _mutes(dsp)[-1] == (MEASUREMENT_MUTE, True)
    assert names[-1] == "restore_snapshot"
    assert "restore_snapshot" not in inside
    assert array.measurement_mode == [True, False]


def test_an_error_trips_restores_the_safe_preset_and_ends_measurement_mode() -> None:
    guard, dsp, array = SafetyGuard(), FakeDsp(), FakeMicArray()
    with (
        pytest.raises(DeviceConnectionError),
        measuring(_rig(guard, dsp, (array,)), cancel=CancelToken()),
    ):
        raise DeviceConnectionError("lost")
    assert guard.is_tripped()
    assert dsp.calls[-1][0] == "restore_safe_state"
    assert array.measurement_mode == [True, False]


def test_a_cancel_restores_the_safe_preset_without_tripping() -> None:
    guard, dsp = SafetyGuard(), FakeDsp()
    with (
        pytest.raises(OperationCancelledError),
        measuring(_rig(guard, dsp, ()), cancel=CancelToken()),
    ):
        raise OperationCancelledError("stop")
    assert not guard.is_tripped()
    assert dsp.calls[-1][0] == "restore_safe_state"


def test_a_failing_array_does_not_hide_the_original_error() -> None:
    class _Broken(FakeMicArray):
        def set_measurement_mode(self, *, enabled: bool) -> None:
            super().set_measurement_mode(enabled=enabled)
            if not enabled:
                raise DeviceConnectionError("array gone")

    dsp = FakeDsp()
    with (
        pytest.raises(ValueError, match="original"),
        measuring(_rig(SafetyGuard(), dsp, (_Broken(),)), cancel=CancelToken()),
    ):
        raise ValueError("original")
    assert dsp.calls[-1][0] == "restore_safe_state"


def test_a_tripped_guard_refuses_and_touches_nothing() -> None:
    guard, dsp, array = SafetyGuard(), FakeDsp(), FakeMicArray()
    guard.trip("test")
    with (
        pytest.raises(EmergencyStopActiveError),
        measuring(_rig(guard, dsp, (array,)), cancel=CancelToken()),
    ):
        pass
    assert dsp.calls == []
    assert array.measurement_mode == []


def test_one_failing_array_on_exit_does_not_leave_the_others_in_measurement_mode() -> None:
    class _Broken(FakeMicArray):
        def set_measurement_mode(self, *, enabled: bool) -> None:
            super().set_measurement_mode(enabled=enabled)
            if not enabled:
                raise DeviceConnectionError("array gone")

    guard, dsp, healthy = SafetyGuard(), FakeDsp(), FakeMicArray()
    with (
        pytest.raises(DeviceConnectionError, match="array gone"),
        measuring(_rig(guard, dsp, (_Broken(), healthy)), cancel=CancelToken()),
    ):
        pass
    assert healthy.measurement_mode == [True, False]
    assert guard.is_tripped()
    assert dsp.calls[-1][0] == "restore_safe_state"


def test_a_trip_during_the_block_recalls_the_safe_preset_not_the_snapshot() -> None:
    guard, dsp, array = SafetyGuard(), FakeDsp(), FakeMicArray()
    with (
        pytest.raises(EmergencyStopActiveError),
        measuring(_rig(guard, dsp, (array,)), cancel=CancelToken()),
    ):
        guard.trip("E-STOP pressed")
    names = [name for name, _ in dsp.calls]
    assert "restore_snapshot" not in names
    assert names[-1] == "restore_safe_state"
    assert array.measurement_mode == [True, False]


def test_a_noise_recording_keeps_the_stimulus_muted() -> None:
    dsp = FakeDsp()
    with measuring(_rig(SafetyGuard(), dsp, ()), cancel=CancelToken(), open_stimulus=False):
        pass
    assert (MEASUREMENT_MUTE, False) not in _mutes(dsp)
    assert [name for name, _ in dsp.calls][-1] == "restore_snapshot"


def test_a_cancel_during_the_ramp_does_not_trip() -> None:
    guard, dsp, array = SafetyGuard(), FakeDsp(), FakeMicArray()
    cancel = CancelToken()
    cancel.cancel("engineer stopped")
    with (
        pytest.raises(OperationCancelledError),
        measuring(_rig(guard, dsp, (array,)), cancel=cancel),
    ):
        pytest.fail("the block must not run")
    assert not guard.is_tripped()
    assert array.measurement_mode == [True, False]
    assert dsp.calls[-1][0] == "restore_safe_state"


class _Operator:
    def __init__(self) -> None:
        self.asked = 0

    def request_placement(self, placement: object, *, cancel: CancelToken) -> None:
        self.asked += 1


def _noise_rig(
    guard: SafetyGuard, audio: FakeAudioIO, store: InMemoryMeasurementStore, operator: _Operator
) -> MeasurementRig:
    return MeasurementRig(
        guard=guard,
        dsp=FakeDsp(),
        audio=audio,
        mic_arrays=(),
        ramp=RampExecutor(guard, FakeClock()),
        operator=operator,
        store=store,
        layout=DvsLayout({}),
        extra_latency_s=0.005,
        now=lambda: datetime.datetime(2026, 12, 10, tzinfo=datetime.UTC),
    )


BLOCK = 256
NOISE_S = 1.0  # 48 000 samples = 187.5 blocks of 256


def _blocks(n: int) -> list[NDArray[np.float64]]:
    rng = np.random.default_rng(3)
    return [rng.standard_normal((BLOCK, 1)) * 1e-3 for _ in range(n)]


class TestNoiseRecording:
    def test_a_cancel_mid_recording_stops_within_a_block_and_stores_nothing(self) -> None:
        guard, store, operator = SafetyGuard(), InMemoryMeasurementStore(), _Operator()
        handed: list[int] = []
        cancel = CancelToken()

        class _Counting(FakeAudioIO):
            def monitor(self, channels, on_block, *, cancel):  # type: ignore[no-untyped-def]
                def counting(block: NDArray[np.float64]) -> None:
                    handed.append(1)
                    on_block(block)

                super().monitor(channels, counting, cancel=cancel)

        def progress(step: Progress) -> None:
            if step.fraction >= 0.1:
                cancel.cancel("engineer stopped")

        audio = _Counting(monitor_blocks=_blocks(400))
        rig = _noise_rig(guard, audio, store, operator)
        room = valid_room()
        with pytest.raises(OperationCancelledError):
            MeasureNoiseFloor(rig, duration_s=NOISE_S).run(
                room, MicAtSeat(room.seats[0].id), cancel=cancel, progress=progress
            )
        # 10 % is block 19; the next block sees the cancel and ends the recording.
        assert len(handed) <= 21
        assert not guard.is_tripped()
        assert store.list_records(room.id) == ()

    def test_a_short_recording_is_an_error_not_a_result(self) -> None:
        guard, store = SafetyGuard(), InMemoryMeasurementStore()
        rig = _noise_rig(guard, FakeAudioIO(monitor_blocks=_blocks(10)), store, _Operator())
        room = valid_room()
        with pytest.raises(DeviceConnectionError):
            MeasureNoiseFloor(rig, duration_s=NOISE_S).run(
                room, MicAtSeat(room.seats[0].id), cancel=CancelToken(), progress=no_progress
            )
        assert store.list_records(room.id) == ()

    def test_progress_is_throttled_and_ends_at_one(self) -> None:
        steps: list[Progress] = []
        rig = _noise_rig(
            SafetyGuard(),
            FakeAudioIO(monitor_blocks=_blocks(400)),
            InMemoryMeasurementStore(),
            _Operator(),
        )
        room = valid_room()
        MeasureNoiseFloor(rig, duration_s=NOISE_S).run(
            room, MicAtSeat(room.seats[0].id), cancel=CancelToken(), progress=steps.append
        )
        assert len(steps) <= 101
        assert steps[-1].fraction == 1.0

    def test_a_tripped_guard_is_refused_before_the_engineer_is_asked(self) -> None:
        guard, operator = SafetyGuard(), _Operator()
        guard.trip("test")
        rig = _noise_rig(guard, FakeAudioIO(), InMemoryMeasurementStore(), operator)
        room = valid_room()
        with pytest.raises(EmergencyStopActiveError):
            MeasureNoiseFloor(rig, duration_s=NOISE_S).run(
                room, MicAtSeat(room.seats[0].id), cancel=CancelToken(), progress=no_progress
            )
        assert operator.asked == 0
