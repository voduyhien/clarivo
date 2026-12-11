"""Unit tests for the safe frame around a measurement (task 2.6, CLAUDE.md §6, ADR-0017)."""

import dataclasses
import datetime

import numpy as np
import pytest
from numpy.typing import NDArray

from clarivo.adapters.memory_store.measurements import InMemoryMeasurementStore
from clarivo.adapters.sim.sim_dsp import SimDsp
from clarivo.application.errors import EmergencyStopActiveError
from clarivo.application.measurement_rig import (
    MASTER,
    MEASUREMENT_MASTER,
    MEASUREMENT_MUTE,
    MeasurementRig,
    measuring,
)
from clarivo.application.noise_floor import MeasureNoiseFloor
from clarivo.application.ramp import RampExecutor
from clarivo.application.safety import OutputPath, SafetyGuard
from clarivo.application.sweep_measurement import SweepSettings, measure_sweep
from clarivo.dsp.sweep import ExponentialSweep
from clarivo.ports.audio import DvsLayout
from clarivo.ports.cancellation import CancelToken, Progress, no_progress
from clarivo.ports.dsp_controller import MeasurementMuteLayout, MeasurementRoute, RouteTarget
from clarivo.ports.errors import (
    DeviceConnectionError,
    InvalidPortValueError,
    OperationCancelledError,
)
from clarivo.ports.placement import MicAtSeat
from port_fakes import FakeAudioIO, FakeClock, FakeDsp, FakeMicArray
from room_fixtures import valid_room

# valid_room's layout: 2 zones, outputs 1-4, so CL_MeasMute channels 1-7.
MUTE_LAYOUT = MeasurementMuteLayout(n_zones=2, n_outputs=4)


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
    with measuring(_rig(SafetyGuard(), dsp, (array,)), MUTE_LAYOUT, cancel=CancelToken()):
        inside = [name for name, _ in dsp.calls]
    names = [name for name, _ in dsp.calls]
    # Master, then every CL_MeasMute channel, muted before the snapshot: restoring it cannot
    # bring the voice lift back nor reopen a channel left open earlier (L12 review S2).
    snapshot_at = names.index("take_snapshot")
    assert _mutes(dsp)[0] == (MASTER, True)
    assert _meas_mute_calls(dsp) == [(ch, True) for ch in range(1, 8)]
    # CL_Master, CL_MeasMaster and the seven CL_MeasMute channels.
    assert names[:snapshot_at] == ["set_mute"] * 9
    # CL_MeasMaster muted before the snapshot, opened with the ramp after it, muted again on
    # the way out (ADR-0019).
    master_mutes = [m for p, m in _mutes(dsp) if p == MEASUREMENT_MASTER]
    assert master_mutes == [True, False, True]
    assert names[-1] == "restore_snapshot"
    assert "restore_snapshot" not in inside
    assert array.measurement_mode == [True, False]


def test_an_error_trips_restores_the_safe_preset_and_ends_measurement_mode() -> None:
    guard, dsp, array = SafetyGuard(), FakeDsp(), FakeMicArray()
    with (
        pytest.raises(DeviceConnectionError),
        measuring(_rig(guard, dsp, (array,)), MUTE_LAYOUT, cancel=CancelToken()),
    ):
        raise DeviceConnectionError("lost")
    assert guard.is_tripped()
    assert dsp.calls[-1][0] == "restore_safe_state"
    assert array.measurement_mode == [True, False]


def test_a_cancel_restores_the_safe_preset_without_tripping() -> None:
    guard, dsp = SafetyGuard(), FakeDsp()
    with (
        pytest.raises(OperationCancelledError),
        measuring(_rig(guard, dsp, ()), MUTE_LAYOUT, cancel=CancelToken()),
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
        measuring(_rig(SafetyGuard(), dsp, (_Broken(),)), MUTE_LAYOUT, cancel=CancelToken()),
    ):
        raise ValueError("original")
    assert dsp.calls[-1][0] == "restore_safe_state"


def test_a_tripped_guard_refuses_and_touches_nothing() -> None:
    guard, dsp, array = SafetyGuard(), FakeDsp(), FakeMicArray()
    guard.trip("test")
    with (
        pytest.raises(EmergencyStopActiveError),
        measuring(_rig(guard, dsp, (array,)), MUTE_LAYOUT, cancel=CancelToken()),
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
        measuring(_rig(guard, dsp, (_Broken(), healthy)), MUTE_LAYOUT, cancel=CancelToken()),
    ):
        pass
    assert healthy.measurement_mode == [True, False]
    assert guard.is_tripped()
    assert dsp.calls[-1][0] == "restore_safe_state"


def test_a_trip_during_the_block_recalls_the_safe_preset_not_the_snapshot() -> None:
    guard, dsp, array = SafetyGuard(), FakeDsp(), FakeMicArray()
    with (
        pytest.raises(EmergencyStopActiveError),
        measuring(_rig(guard, dsp, (array,)), MUTE_LAYOUT, cancel=CancelToken()),
    ):
        guard.trip("E-STOP pressed")
    names = [name for name, _ in dsp.calls]
    assert "restore_snapshot" not in names
    assert names[-1] == "restore_safe_state"
    assert array.measurement_mode == [True, False]


SHORT_SWEEP = SweepSettings(
    sweep=ExponentialSweep(100.0, 10_000.0, 0.5, 48_000.0),
    level_dbfs=-20.0,
    path=OutputPath.ZONE_STIMULUS,
    tail_s=0.2,
    ir_length_s=0.2,
    noise_window_s=0.05,
)


def _meas_mute_calls(dsp: FakeDsp) -> list[tuple[int, bool]]:
    return [
        (value[1], value[2])  # type: ignore[index]
        for name, value in dsp.calls
        if name == "set_mute" and value[0] == MEASUREMENT_MUTE  # type: ignore[index]
    ]


def test_a_sweep_opens_only_its_own_channel_and_closes_it_after() -> None:
    dsp = FakeDsp()
    rig = _rig(SafetyGuard(), dsp, ())
    route = MeasurementRoute(RouteTarget.OUTPUT, 3)  # channel 2 zones + 3 = 5
    result = measure_sweep(
        rig,
        SHORT_SWEEP,
        route,
        (1,),
        mute_layout=MUTE_LAYOUT,
        cancel=CancelToken(),
        progress=no_progress,
    )
    assert result.ir.samples.shape[1] == 1
    assert _meas_mute_calls(dsp) == [(5, False), (5, True)]
    names = [name for name, _ in dsp.calls]
    assert names.index("route_measurement") < names.index("set_mute")
    # The ramp ends fully open (0 dB), not part-way (L12 review T3).
    last_level = [v for n, v in dsp.calls if n == "set_level" and v[1] == 5][-1]  # type: ignore[index]
    assert last_level == (MEASUREMENT_MUTE, 5, 0.0)


def test_a_failed_sweep_closes_its_channel_itself() -> None:
    # Even without measuring() around it (L12 review S1).
    dsp = FakeDsp()
    rig = dataclasses.replace(_rig(SafetyGuard(), dsp, ()), audio=FakeAudioIO(fail_after_blocks=3))
    with pytest.raises(DeviceConnectionError):
        measure_sweep(
            rig,
            SHORT_SWEEP,
            MeasurementRoute(RouteTarget.ZONE, 2),
            (1,),
            mute_layout=MUTE_LAYOUT,
            cancel=CancelToken(),
            progress=no_progress,
        )
    assert _meas_mute_calls(dsp)[-1] == (2, True)


def test_an_error_mid_sweep_leaves_every_channel_of_the_simulated_tesira_muted() -> None:
    # Composition on SimDsp (L12 review T2): the sweep fails after its channel opened.
    room = valid_room()
    dsp = SimDsp(room)
    guard = SafetyGuard()
    rig = dataclasses.replace(
        _rig(guard, FakeDsp(), ()), dsp=dsp, audio=FakeAudioIO(fail_after_blocks=3)
    )
    layout = MeasurementMuteLayout.for_room(room)
    with pytest.raises(DeviceConnectionError), measuring(rig, layout, cancel=CancelToken()):
        measure_sweep(
            rig,
            SHORT_SWEEP,
            MeasurementRoute(RouteTarget.OUTPUT, 2),
            (1,),
            mute_layout=layout,
            cancel=CancelToken(),
            progress=no_progress,
        )
    assert guard.is_tripped()
    assert all(dsp.is_muted(MEASUREMENT_MUTE, ch) for ch in range(1, layout.n_channels + 1))
    assert dsp.is_muted(MEASUREMENT_MASTER, 1)
    assert dsp.is_muted(MASTER, 1)


def test_a_cancel_during_the_ramp_plays_nothing() -> None:
    dsp, audio = FakeDsp(), FakeAudioIO()
    rig = dataclasses.replace(_rig(SafetyGuard(), dsp, ()), audio=audio)
    cancel = CancelToken()
    cancel.cancel("engineer stopped")
    with pytest.raises(OperationCancelledError):
        measure_sweep(
            rig,
            SHORT_SWEEP,
            MeasurementRoute(RouteTarget.ZONE, 1),
            (1,),
            mute_layout=MUTE_LAYOUT,
            cancel=cancel,
            progress=no_progress,
        )
    # The ramp may have unmuted at the silence floor before it saw the cancel; nothing played.
    assert audio.requests == []


def test_a_route_without_a_mute_channel_is_refused_before_routing() -> None:
    dsp = FakeDsp()
    with pytest.raises(InvalidPortValueError):
        measure_sweep(
            _rig(SafetyGuard(), dsp, ()),
            SHORT_SWEEP,
            MeasurementRoute(RouteTarget.ZONE, 3),
            (1,),
            mute_layout=MUTE_LAYOUT,
            cancel=CancelToken(),
            progress=no_progress,
        )
    assert dsp.calls == []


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


def test_a_measurement_master_left_open_is_muted_before_the_snapshot() -> None:
    # Review of ADR-0019, M-a: restoring the snapshot must not reopen CL_MeasMaster.
    room = valid_room()
    dsp = SimDsp(room)
    dsp.set_mute(MEASUREMENT_MASTER, 1, muted=False)  # left open, e.g. by a failed preset
    rig = dataclasses.replace(_rig(SafetyGuard(), FakeDsp(), ()), dsp=dsp)
    with measuring(rig, MeasurementMuteLayout.for_room(room), cancel=CancelToken()):
        assert not dsp.is_muted(MEASUREMENT_MASTER, 1)
    assert dsp.is_muted(MEASUREMENT_MASTER, 1)


def test_a_noise_recording_leaves_the_measurement_path_closed() -> None:
    dsp = FakeDsp()
    with measuring(
        _rig(SafetyGuard(), dsp, ()), MUTE_LAYOUT, cancel=CancelToken(), open_measurement_path=False
    ):
        pass
    assert False not in [m for p, m in _mutes(dsp) if p == MEASUREMENT_MASTER]


def test_an_error_mutes_the_measurement_master_even_if_the_preset_fails() -> None:
    dsp = FakeDsp(fail_on="restore_safe_state")
    with (
        pytest.raises(ValueError, match="original"),
        measuring(_rig(SafetyGuard(), dsp, ()), MUTE_LAYOUT, cancel=CancelToken()),
    ):
        raise ValueError("original")
    assert [m for p, m in _mutes(dsp) if p == MEASUREMENT_MASTER][-1] is True
