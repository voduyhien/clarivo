"""SafetyGuard additions of task 2.3: applied-level tracking and waiting for a trip."""

import threading
import time

import pytest

from clarivo.application import SafetyGuard
from clarivo.application.errors import (
    EmergencyStopActiveError,
    InvalidLevelError,
    LevelAboveCeilingError,
)
from clarivo.application.safety import (
    DEFAULT_OUTPUT_CEILINGS,
    SILENCE_FLOOR_DBFS,
    OutputPath,
)

ZONE_CEILING = DEFAULT_OUTPUT_CEILINGS.ceiling_dbfs(OutputPath.ZONE_STIMULUS)


class TestAppliedLevel:
    @pytest.mark.parametrize("path", list(OutputPath))
    def test_every_path_starts_silent(self, path: OutputPath) -> None:
        assert SafetyGuard().applied_dbfs(path) == SILENCE_FLOOR_DBFS

    def test_recorded_level_is_kept_per_path(self) -> None:
        guard = SafetyGuard()
        guard.record_applied(OutputPath.ZONE_STIMULUS, -30.0)
        assert guard.applied_dbfs(OutputPath.ZONE_STIMULUS) == -30.0
        assert guard.applied_dbfs(OutputPath.G_TEST) == SILENCE_FLOOR_DBFS

    def test_a_level_above_the_ceiling_cannot_be_recorded(self) -> None:
        with pytest.raises(LevelAboveCeilingError):
            SafetyGuard().record_applied(OutputPath.ZONE_STIMULUS, ZONE_CEILING + 1.0)

    def test_an_invalid_level_cannot_be_recorded(self) -> None:
        with pytest.raises(InvalidLevelError):
            SafetyGuard().record_applied(OutputPath.ZONE_STIMULUS, float("nan"))

    def test_trip_returns_every_path_to_silence(self) -> None:
        # The audio adapters output silence from the next block on (ADR-0016).
        guard = SafetyGuard()
        guard.record_applied(OutputPath.ZONE_STIMULUS, -30.0)
        guard.trip("test")
        assert guard.applied_dbfs(OutputPath.ZONE_STIMULUS) == SILENCE_FLOOR_DBFS

    def test_silence_may_be_recorded_while_tripped(self) -> None:
        guard = SafetyGuard()
        guard.trip("test")
        guard.record_applied(OutputPath.ZONE_STIMULUS, SILENCE_FLOOR_DBFS)
        with pytest.raises(EmergencyStopActiveError):
            guard.record_applied(OutputPath.ZONE_STIMULUS, -30.0)


class TestPlanChangeTo:
    def test_plans_from_the_tracked_level(self) -> None:
        guard = SafetyGuard()
        guard.record_applied(OutputPath.ZONE_STIMULUS, -30.0)
        assert guard.plan_change_to(OutputPath.ZONE_STIMULUS, -24.0) == (-27.0, -24.0)

    def test_from_silence_the_plan_starts_at_the_floor(self) -> None:
        # 9 dB from the floor (-100 dBFS) in equal steps of 3 dB.
        plan = SafetyGuard().plan_change_to(OutputPath.ZONE_STIMULUS, -91.0)
        assert plan == (-97.0, -94.0, -91.0)

    def test_refused_while_tripped(self) -> None:
        guard = SafetyGuard()
        guard.trip("test")
        with pytest.raises(EmergencyStopActiveError):
            guard.plan_change_to(OutputPath.ZONE_STIMULUS, -30.0)


class TestWaitUntilTripped:
    def test_times_out_when_not_tripped(self) -> None:
        assert not SafetyGuard().wait_until_tripped(0.0)

    def test_wakes_on_a_trip_from_another_thread(self) -> None:
        guard = SafetyGuard()
        timer = threading.Timer(0.01, guard.trip, args=("operator",))
        timer.start()
        start = time.monotonic()
        assert guard.wait_until_tripped(5.0)
        # Woken by the event, not by the 5 s timeout.
        assert time.monotonic() - start < 1.0
        timer.join()


class TestWaitUntilReset:
    def test_returns_at_once_when_not_tripped(self) -> None:
        assert SafetyGuard().wait_until_reset(0.0)

    def test_times_out_while_tripped(self) -> None:
        guard = SafetyGuard()
        guard.trip("operator")
        assert not guard.wait_until_reset(0.0)

    def test_wakes_on_a_reset(self) -> None:
        guard = SafetyGuard()
        guard.trip("operator")
        timer = threading.Timer(0.01, guard.reset)
        timer.start()
        assert guard.wait_until_reset(5.0)
        timer.join()


class TestTripEpisode:
    def test_none_while_not_tripped(self) -> None:
        assert SafetyGuard().current_trip_episode() is None

    def test_one_episode_per_reset_cycle(self) -> None:
        guard = SafetyGuard()
        guard.trip("a")
        first = guard.current_trip_episode()
        guard.trip("b")
        assert guard.current_trip_episode() == first
        guard.reset()
        assert guard.current_trip_episode() is None
        guard.trip("c")
        second = guard.current_trip_episode()
        assert first is not None and second is not None and second != first


class TestTripRacingReset:
    """Review of task 2.3, B1: a trip that races a reset must win, with consistent flags."""

    def test_a_trip_that_starts_during_a_reset_survives_it(self) -> None:
        guard = SafetyGuard()
        guard.trip("first")
        # Hold the lock as a reset in progress would; the trip sets its flag and waits.
        guard._lock.acquire()
        tripper = threading.Thread(target=guard.trip, args=("during reset",))
        tripper.start()
        while not tripper.is_alive():
            pass
        time.sleep(0.05)  # let the trip reach the lock (it cannot pass it)
        guard.reset()  # re-entrant: runs while this thread holds the lock
        guard._lock.release()
        tripper.join(5.0)
        assert guard.is_tripped()
        assert not guard.wait_until_reset(0.0)
        assert guard.trip_reason == "during reset"
        assert guard.current_trip_episode() is not None

    def test_flags_stay_consistent_under_many_races(self) -> None:
        guard = SafetyGuard()
        stop = threading.Event()

        def resetter() -> None:
            while not stop.is_set():
                guard.reset()

        thread = threading.Thread(target=resetter)
        thread.start()
        try:
            for _ in range(2_000):
                guard.trip("race")
        finally:
            stop.set()
            thread.join()
        # Quiet now: the two flags must agree whichever call came last.
        assert guard.is_tripped() != guard.wait_until_reset(0.0)


def test_a_trip_between_the_check_and_the_write_keeps_the_path_silent() -> None:
    # Review D7: authorise_level passed, then a trip came before the level was written.
    class TripAfterCheck(SafetyGuard):
        def authorise_level(self, path: OutputPath, level_dbfs: float) -> float:
            result = super().authorise_level(path, level_dbfs)
            self.trip("between check and write")
            return result

    guard = TripAfterCheck()
    with pytest.raises(EmergencyStopActiveError):
        guard.record_applied(OutputPath.ZONE_STIMULUS, -30.0)
    assert guard.applied_dbfs(OutputPath.ZONE_STIMULUS) == SILENCE_FLOOR_DBFS


def test_a_trip_inside_reset_on_the_same_thread_survives_it() -> None:
    # Review N2: a signal handler runs on the thread it interrupts, also inside reset().
    guard = SafetyGuard()
    guard.trip("first")

    class Interrupted(threading.Event):
        fired = False

        def clear(self) -> None:
            if not Interrupted.fired:
                Interrupted.fired = True
                guard.trip("signal during reset")
            super().clear()

    interrupted = Interrupted()
    interrupted.set()
    guard._tripped = interrupted
    guard.reset()
    assert guard.is_tripped()
    assert guard.trip_reason == "signal during reset"
    assert not guard.wait_until_reset(0.0)


def test_last_tripped_episode_survives_a_reset() -> None:
    guard = SafetyGuard()
    assert guard.last_tripped_episode is None
    guard.trip("a")
    first = guard.last_tripped_episode
    guard.reset()
    assert guard.last_tripped_episode == first
    guard.trip("b")
    assert guard.last_tripped_episode != first
