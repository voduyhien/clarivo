"""Unit tests for the minimal SafetyGuard (task 1.0, ADR-0016, CLAUDE.md §6)."""

import math
import threading
import time

import pytest

from clarivo.application import SafetyGuard
from clarivo.application.errors import (
    EmergencyStopActiveError,
    InvalidLevelError,
    LevelAboveCeilingError,
    SafetyError,
    SafetyProcessNotReadyError,
)
from clarivo.application.safety import (
    DEFAULT_OUTPUT_CEILINGS,
    MAX_GAIN_STEP_DB,
    SILENCE_FLOOR_DBFS,
    OutputCeilings,
    OutputPath,
)

ZONE_CEILING = DEFAULT_OUTPUT_CEILINGS.ceiling_dbfs(OutputPath.ZONE_STIMULUS)
TALKER_CEILING = DEFAULT_OUTPUT_CEILINGS.ceiling_dbfs(OutputPath.TALKER_SIMULATOR)


class TestAuthoriseLevel:
    def test_level_at_ceiling_is_accepted_unchanged(self) -> None:
        guard = SafetyGuard()
        assert guard.authorise_level(OutputPath.ZONE_STIMULUS, ZONE_CEILING) == ZONE_CEILING

    def test_level_below_ceiling_is_accepted_unchanged(self) -> None:
        guard = SafetyGuard()
        assert guard.authorise_level(OutputPath.ZONE_STIMULUS, -30.0) == -30.0

    def test_level_above_ceiling_is_refused_not_lowered(self) -> None:
        guard = SafetyGuard()
        with pytest.raises(LevelAboveCeilingError, match="zone_stimulus"):
            guard.authorise_level(OutputPath.ZONE_STIMULUS, ZONE_CEILING + 0.1)

    def test_each_path_uses_its_own_ceiling(self) -> None:
        # A level allowed on the zone path is refused on the stricter talker path (B15).
        level = (ZONE_CEILING + TALKER_CEILING) / 2
        guard = SafetyGuard()

        assert guard.authorise_level(OutputPath.ZONE_STIMULUS, level) == level
        with pytest.raises(LevelAboveCeilingError):
            guard.authorise_level(OutputPath.TALKER_SIMULATOR, level)

    def test_injected_ceilings_are_used(self) -> None:
        ceilings = OutputCeilings(
            zone_stimulus_dbfs=-30.0, talker_simulator_dbfs=-30.0, g_test_dbfs=-30.0
        )
        guard = SafetyGuard(ceilings)

        with pytest.raises(LevelAboveCeilingError):
            guard.authorise_level(OutputPath.ZONE_STIMULUS, -29.0)
        assert guard.ceilings is ceilings

    def test_a_talker_calibration_tightens_the_guard_s_talker_ceiling(self) -> None:
        # B15, 1.0-Q2: 115 dBA at 1 m per 0 dBFS -> 85 dBA is reached at -30 dBFS.
        guard = SafetyGuard()

        ceilings = guard.apply_talker_sensitivity(115.0)

        assert guard.ceilings is ceilings
        assert ceilings.ceiling_dbfs(OutputPath.TALKER_SIMULATOR) == -30.0
        assert ceilings.ceiling_dbfs(OutputPath.ZONE_STIMULUS) == ZONE_CEILING
        with pytest.raises(LevelAboveCeilingError):
            guard.authorise_level(OutputPath.TALKER_SIMULATOR, -29.0)

    def test_a_later_less_sensitive_calibration_does_not_loosen_it(self) -> None:
        guard = SafetyGuard()
        guard.apply_talker_sensitivity(115.0)

        guard.apply_talker_sensitivity(95.0)

        assert guard.ceilings.ceiling_dbfs(OutputPath.TALKER_SIMULATOR) == -30.0

    @pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, SILENCE_FLOOR_DBFS - 1.0])
    def test_invalid_level_is_refused(self, bad: float) -> None:
        with pytest.raises(InvalidLevelError):
            SafetyGuard().authorise_level(OutputPath.ZONE_STIMULUS, bad)


class TestPlanLevelChange:
    def test_change_is_ramped_in_steps_of_at_most_3_db(self) -> None:
        levels = SafetyGuard().plan_level_change(OutputPath.ZONE_STIMULUS, -40.0, -20.0)

        assert len(levels) == 7
        assert levels[-1] == -20.0
        previous = -40.0
        for level in levels:
            assert abs(level - previous) <= MAX_GAIN_STEP_DB
            previous = level

    def test_ramp_up_from_mute_starts_at_silence_floor(self) -> None:
        levels = SafetyGuard().plan_level_change(
            OutputPath.ZONE_STIMULUS, SILENCE_FLOOR_DBFS, -20.0
        )
        assert levels[-1] == -20.0

    def test_target_above_ceiling_is_refused(self) -> None:
        with pytest.raises(LevelAboveCeilingError):
            SafetyGuard().plan_level_change(OutputPath.TALKER_SIMULATOR, -40.0, TALKER_CEILING + 1)

    def test_current_level_above_ceiling_is_refused(self) -> None:
        # Task 1.0 acceptance: every level the guard returns is <= the ceiling. A ramp down from
        # above the ceiling would return such levels, so it is refused.
        # Decision 1.0-B1 (2026-12-03): refuse.
        with pytest.raises(LevelAboveCeilingError, match="current"):
            SafetyGuard().plan_level_change(OutputPath.TALKER_SIMULATOR, -10.0, -30.0)

    def test_invalid_current_level_is_refused(self) -> None:
        with pytest.raises(InvalidLevelError):
            SafetyGuard().plan_level_change(OutputPath.ZONE_STIMULUS, math.nan, -20.0)


class TestEmergencyStop:
    def test_new_guard_is_not_tripped(self) -> None:
        guard = SafetyGuard()
        assert guard.is_tripped() is False
        assert guard.trip_reason is None

    def test_trip_refuses_every_authorisation(self) -> None:
        guard = SafetyGuard()
        guard.trip("operator pressed E-STOP")

        assert guard.is_tripped() is True
        assert guard.trip_reason == "operator pressed E-STOP"
        with pytest.raises(EmergencyStopActiveError):
            guard.authorise_level(OutputPath.ZONE_STIMULUS, -30.0)
        with pytest.raises(EmergencyStopActiveError):
            guard.plan_level_change(OutputPath.ZONE_STIMULUS, -30.0, -40.0)

    def test_second_trip_keeps_first_reason(self) -> None:
        guard = SafetyGuard()
        guard.trip("first")
        guard.trip("second")
        assert guard.trip_reason == "first"

    def test_only_explicit_reset_reopens(self) -> None:
        guard = SafetyGuard()
        guard.trip("test")

        guard.reset()

        assert guard.is_tripped() is False
        assert guard.trip_reason is None
        assert guard.authorise_level(OutputPath.ZONE_STIMULUS, -30.0) == -30.0

    def test_trip_from_another_thread_is_seen_at_next_check(self) -> None:
        guard = SafetyGuard()
        tripped_by_worker = threading.Event()

        def worker() -> None:
            guard.trip("tripped by worker")
            tripped_by_worker.set()

        thread = threading.Thread(target=worker)
        thread.start()
        # Poll like an audio adapter checking every block, without join(): the flag must become
        # visible to this thread no later than the worker's own completion signal.
        # 5 s only bounds a broken implementation; a correct one finishes in microseconds.
        assert tripped_by_worker.wait(timeout=5.0)
        assert guard.is_tripped() is True
        thread.join()
        assert guard.trip_reason == "tripped by worker"

    def test_concurrent_trips_record_exactly_one_of_the_reasons(self) -> None:
        guard = SafetyGuard()
        reasons = [f"worker {i}" for i in range(16)]
        start = threading.Barrier(len(reasons))

        def trip(reason: str) -> None:
            start.wait()
            guard.trip(reason)

        workers = [threading.Thread(target=trip, args=(r,)) for r in reasons]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()

        assert guard.is_tripped() is True
        assert guard.trip_reason in reasons

    def test_trip_is_logged(self, caplog: pytest.LogCaptureFixture) -> None:
        guard = SafetyGuard()
        with caplog.at_level("WARNING", logger="clarivo.application.safety"):
            guard.trip("logged reason")
        assert "logged reason" in caplog.text

    def test_trip_while_tripped_is_logged_not_lost(self, caplog: pytest.LogCaptureFixture) -> None:
        guard = SafetyGuard()
        guard.trip("operator")
        with caplog.at_level("WARNING", logger="clarivo.application.safety"):
            guard.trip("feedback detector")
        assert "feedback detector" in caplog.text
        assert guard.trip_reason == "operator"

    def test_reset_is_logged_with_cleared_reason(self, caplog: pytest.LogCaptureFixture) -> None:
        guard = SafetyGuard()
        guard.trip("operator")
        with caplog.at_level("WARNING", logger="clarivo.application.safety"):
            guard.reset()
        assert "operator" in caplog.text

    def test_reset_when_not_tripped_is_a_quiet_no_op(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        guard = SafetyGuard()
        with caplog.at_level("WARNING", logger="clarivo.application.safety"):
            guard.reset()
        assert caplog.records == []
        assert guard.is_tripped() is False

    def test_trip_inside_a_held_lock_does_not_deadlock(self) -> None:
        # Simulates a signal handler running on a thread that is inside a guarded section.
        guard = SafetyGuard()
        with guard._lock:
            guard.trip("signal handler")
        assert guard.is_tripped() is True
        assert guard.trip_reason == "signal handler"

    def test_errors_share_the_safety_base_class(self) -> None:
        for error in (EmergencyStopActiveError, LevelAboveCeilingError, InvalidLevelError):
            assert issubclass(error, SafetyError)


class _RecordingSignal:
    """``EstopSignal`` that records its calls, or fails like a broken pipe."""

    def __init__(self, *, fail: bool = False, ready: bool = True) -> None:
        self.calls = 0
        self.fail = fail
        self.ready = ready

    def is_ready(self) -> bool:
        return self.ready

    def signal(self) -> None:
        self.calls += 1
        if self.fail:
            msg = "pipe to the safety process is broken"
            raise BrokenPipeError(msg)


class TestEstopSignal:
    """ADR-0018 §2: trip() tells the safety process at once, on the calling thread."""

    def test_every_trip_signals_the_safety_process(self) -> None:
        signal = _RecordingSignal()
        guard = SafetyGuard(signal=signal)

        guard.trip("operator")
        guard.trip("again")
        guard.reset()
        guard.trip("after reset")

        assert signal.calls == 3

    def test_the_signal_does_not_wait_for_the_guard_s_lock(self) -> None:
        # Another thread holds the lock (a long reset); the safety process is told anyway.
        signal = _RecordingSignal()
        guard = SafetyGuard(signal=signal)
        held, release = threading.Event(), threading.Event()

        def hold_the_lock() -> None:
            with guard._lock:
                held.set()
                release.wait(5.0)

        holder = threading.Thread(target=hold_the_lock)
        holder.start()
        held.wait(5.0)
        tripper = threading.Thread(target=guard.trip, args=("operator",))
        tripper.start()
        deadline = time.monotonic() + 5.0
        while signal.calls == 0 and time.monotonic() < deadline:
            time.sleep(0.001)
        try:
            assert signal.calls == 1
            assert tripper.is_alive()  # still waiting for the lock, after signalling
        finally:
            release.set()
            holder.join()
            tripper.join()
        assert guard.trip_reason == "operator"

    def test_a_failing_signal_does_not_stop_the_trip(self) -> None:
        guard = SafetyGuard(signal=_RecordingSignal(fail=True))

        guard.trip("operator")

        assert guard.is_tripped()
        assert guard.trip_reason == "operator"

    def test_no_reset_while_the_safety_process_is_not_ready(self) -> None:
        # Review B1: after the process is lost, a reset must not re-arm a guard whose E-STOP
        # can no longer mute the Tesira.
        signal = _RecordingSignal()
        guard = SafetyGuard(signal=signal)
        guard.trip("safety process lost")
        signal.ready = False

        with pytest.raises(SafetyProcessNotReadyError):
            guard.reset()

        assert guard.is_tripped()
        assert guard.trip_reason == "safety process lost"
        signal.ready = True
        guard.reset()
        assert not guard.is_tripped()
