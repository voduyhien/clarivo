"""Unit tests for the safe frame around a measurement (task 2.6, CLAUDE.md §6, ADR-0017)."""

import datetime

import pytest

from clarivo.adapters.memory_store.measurements import InMemoryMeasurementStore
from clarivo.application.errors import EmergencyStopActiveError
from clarivo.application.measurement_rig import (
    MASTER,
    MEASUREMENT_MUTE,
    MeasurementRig,
    measuring,
)
from clarivo.application.ramp import RampExecutor
from clarivo.application.safety import SafetyGuard
from clarivo.ports.audio import DvsLayout
from clarivo.ports.cancellation import CancelToken
from clarivo.ports.errors import DeviceConnectionError, OperationCancelledError
from port_fakes import FakeAudioIO, FakeClock, FakeDsp, FakeMicArray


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
