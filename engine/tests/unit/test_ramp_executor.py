"""RampExecutor: applies a ramp step by step with an E-STOP check before each (task 2.3)."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from clarivo.application import SafetyGuard
from clarivo.application.errors import EmergencyStopActiveError
from clarivo.application.ramp import RampExecutor
from clarivo.application.safety import (
    MAX_GAIN_STEP_DB,
    RAMP_STEP_INTERVAL_MS,
    SILENCE_FLOOR_DBFS,
    OutputPath,
)
from clarivo.ports.cancellation import CancelToken
from clarivo.ports.dsp_controller import LevelPoint, LevelRole
from clarivo.ports.errors import OperationCancelledError
from port_fakes import FakeClock, FakeDsp

STEP_S = RAMP_STEP_INTERVAL_MS / 1_000.0


class TestOutputRamp:
    def test_steps_are_applied_in_order_with_the_pause_between(self) -> None:
        guard, clock = SafetyGuard(), FakeClock()
        applied: list[float] = []
        guard.record_applied(OutputPath.ZONE_STIMULUS, -30.0)
        levels = RampExecutor(guard, clock).ramp_output_to(
            OutputPath.ZONE_STIMULUS, -21.0, applied.append, cancel=CancelToken()
        )
        assert applied == list(levels) == [-27.0, -24.0, -21.0]
        # A pause after every step except the last.
        assert clock.sleeps_s == [STEP_S, STEP_S]
        assert guard.applied_dbfs(OutputPath.ZONE_STIMULUS) == -21.0

    def test_a_trip_stops_before_the_next_step(self) -> None:
        guard, clock = SafetyGuard(), FakeClock()
        guard.record_applied(OutputPath.ZONE_STIMULUS, -30.0)
        applied: list[float] = []

        def apply(level_db: float) -> None:
            applied.append(level_db)
            if len(applied) == 2:
                guard.trip("operator")

        with pytest.raises(EmergencyStopActiveError, match="before step 3 of 4"):
            RampExecutor(guard, clock).ramp_output_to(
                OutputPath.ZONE_STIMULUS, -18.0, apply, cancel=CancelToken()
            )
        assert applied == [-27.0, -24.0]
        assert guard.applied_dbfs(OutputPath.ZONE_STIMULUS) == SILENCE_FLOOR_DBFS

    def test_cancel_stops_before_the_next_step(self) -> None:
        guard, clock, token = SafetyGuard(), FakeClock(), CancelToken()
        applied: list[float] = []

        def apply(level_db: float) -> None:
            applied.append(level_db)
            token.cancel("user")

        with pytest.raises(OperationCancelledError):
            RampExecutor(guard, clock).ramp_output_to(
                OutputPath.ZONE_STIMULUS, -90.0, apply, cancel=token
            )
        # 10 dB in four equal steps of 2.5 dB; only the first was applied.
        assert applied == [SILENCE_FLOOR_DBFS + 2.5]
        assert guard.applied_dbfs(OutputPath.ZONE_STIMULUS) == applied[-1]

    def test_no_change_applies_nothing(self) -> None:
        applied: list[float] = []
        levels = RampExecutor(SafetyGuard(), FakeClock()).ramp_output_to(
            OutputPath.ZONE_STIMULUS, SILENCE_FLOOR_DBFS, applied.append, cancel=CancelToken()
        )
        assert levels == () and applied == []


class TestDspRamp:
    def test_dsp_level_is_read_back_then_ramped(self) -> None:
        # Review D2: the start is read from the DSP, never trusted from the caller.
        master = LevelPoint(LevelRole.MASTER)
        dsp, clock = FakeDsp(levels={(master, 1): -20.0}), FakeClock()
        RampExecutor(SafetyGuard(), clock).ramp_dsp_level(
            dsp, master, 1, target_db=-14.0, cancel=CancelToken()
        )
        assert dsp.calls == [
            ("get_level", (master, 1)),
            ("set_level", (master, 1, -17.0)),
            ("set_level", (master, 1, -14.0)),
        ]
        assert clock.sleeps_s == [STEP_S]

    def test_dsp_ramp_is_refused_while_tripped(self) -> None:
        guard, dsp = SafetyGuard(), FakeDsp()
        guard.trip("operator")
        with pytest.raises(EmergencyStopActiveError):
            RampExecutor(guard, FakeClock()).ramp_dsp_level(
                dsp, LevelPoint(LevelRole.MASTER), 1, target_db=-14.0, cancel=CancelToken()
            )
        assert dsp.calls == []


class TestUnmute:
    def test_unmute_starts_at_the_floor_and_ramps_up(self) -> None:
        # Review D3 / decision P5: an unmute is never a step to the old level.
        master = LevelPoint(LevelRole.MASTER)
        dsp = FakeDsp()
        RampExecutor(SafetyGuard(), FakeClock()).unmute_ramped(
            dsp, master, 1, target_db=-94.0, cancel=CancelToken()
        )
        assert dsp.calls == [
            ("set_level", (master, 1, SILENCE_FLOOR_DBFS)),
            ("set_mute", (master, 1, False)),
            ("set_level", (master, 1, -97.0)),
            ("set_level", (master, 1, -94.0)),
        ]

    def test_a_trip_before_the_unmute_leaves_the_block_muted(self) -> None:
        # Review N3: a trip between the first check and the unmute must stop the unmute.
        master = LevelPoint(LevelRole.MASTER)
        guard = SafetyGuard()

        class TripOnFloor(FakeDsp):
            def set_level(self, point: LevelPoint, channel: int, level_db: float) -> None:
                super().set_level(point, channel, level_db)
                guard.trip("operator")

        dsp = TripOnFloor()
        with pytest.raises(EmergencyStopActiveError):
            RampExecutor(guard, FakeClock()).unmute_ramped(
                dsp, master, 1, target_db=-20.0, cancel=CancelToken()
            )
        assert ("set_mute", (master, 1, False)) not in dsp.calls

    def test_a_trip_during_the_unmute_mutes_again(self) -> None:
        master = LevelPoint(LevelRole.MASTER)
        guard = SafetyGuard()

        class TripOnUnmute(FakeDsp):
            def set_mute(self, point: LevelPoint, channel: int, *, muted: bool) -> None:
                super().set_mute(point, channel, muted=muted)
                if not muted:
                    guard.trip("operator")

        dsp = TripOnUnmute()
        with pytest.raises(EmergencyStopActiveError):
            RampExecutor(guard, FakeClock()).unmute_ramped(
                dsp, master, 1, target_db=-20.0, cancel=CancelToken()
            )
        assert dsp.calls[-1] == ("set_mute", (master, 1, True))

    def test_unmute_is_refused_while_tripped(self) -> None:
        guard, dsp = SafetyGuard(), FakeDsp()
        guard.trip("operator")
        with pytest.raises(EmergencyStopActiveError):
            RampExecutor(guard, FakeClock()).unmute_ramped(
                dsp, LevelPoint(LevelRole.MASTER), 1, target_db=-20.0, cancel=CancelToken()
            )
        assert dsp.calls == []


@given(
    start=st.floats(min_value=SILENCE_FLOOR_DBFS, max_value=-12.0),
    target=st.floats(min_value=SILENCE_FLOOR_DBFS, max_value=-12.0),
)
def test_no_applied_step_exceeds_the_limit(start: float, target: float) -> None:
    guard = SafetyGuard()
    guard.record_applied(OutputPath.ZONE_STIMULUS, start)
    applied: list[float] = []
    RampExecutor(guard, FakeClock()).ramp_output_to(
        OutputPath.ZONE_STIMULUS, target, applied.append, cancel=CancelToken()
    )
    previous = start
    for level in applied:
        assert abs(level - previous) <= MAX_GAIN_STEP_DB
        previous = level
    assert previous == target
