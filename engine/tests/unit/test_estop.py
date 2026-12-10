"""EmergencyStop: the Tesira mutes on the safety connection (task 2.3, ADR-0016, ADR-0017)."""

import threading
import time
from collections.abc import Iterator

import pytest

from clarivo.application import SafetyGuard
from clarivo.application.estop import (
    ESTOP_MUTE_BUDGET_S,
    MUTE_ATTEMPTS,
    EmergencyStop,
    EstopReport,
)
from clarivo.ports.emergency import EMERGENCY_MUTE_TIMEOUT_S
from port_fakes import FakeDsp, FakeMuter

# Generous wait for the background thread in functional tests; timing is checked separately.
WAIT_S = 2.0


@pytest.fixture
def guard() -> SafetyGuard:
    return SafetyGuard()


def _started(guard: SafetyGuard, muter: FakeMuter, **kwargs: object) -> Iterator[EmergencyStop]:
    estop = EmergencyStop(guard, muter, retry_interval_s=0.01, **kwargs)  # type: ignore[arg-type]
    estop.start()
    try:
        yield estop
    finally:
        estop.close()


def _wait_report(estop: EmergencyStop) -> EstopReport:
    report = estop.wait_for_report(WAIT_S)
    assert report is not None, "no E-STOP report"
    return report


def test_a_trip_mutes_voice_lift_then_measurement(guard: SafetyGuard) -> None:
    muter = FakeMuter()
    for estop in _started(guard, muter):
        guard.trip("operator")
        report = _wait_report(estop)
        assert [name for name, _ in muter.sent] == ["voice_lift", "measurement"]
        assert report.confirmed and report.reason == "operator"
        assert report.errors == ()


def test_both_mutes_go_out_once_in_order_before_any_retry(guard: SafetyGuard) -> None:
    # Review of task 2.3, B3: the first attempts follow ADR-0017's order; retries come after.
    muter = FakeMuter(failures=2)
    for estop in _started(guard, muter):
        guard.trip("operator")
        report = _wait_report(estop)
        assert report.confirmed
        assert [name for name, _ in muter.attempts] == [
            "voice_lift",
            "measurement",
            "voice_lift",
            "measurement",
        ]
        assert len(report.errors) == 2


def test_a_mute_that_never_succeeds_is_reported_and_the_other_is_still_sent(
    guard: SafetyGuard,
) -> None:
    # Voice-lift mute fails on every attempt; the measurement mute must still be sent.
    muter = FakeMuter(always_fail=frozenset({"voice_lift"}))
    for estop in _started(guard, muter):
        guard.trip("operator")
        report = _wait_report(estop)
        assert not report.confirmed
        assert report.voice_lift_muted_at_s is None
        assert report.measurement_muted_at_s is not None
        assert len(report.errors) == MUTE_ATTEMPTS


def test_one_trip_sends_one_round_and_a_reset_rearms(guard: SafetyGuard) -> None:
    muter = FakeMuter()
    for estop in _started(guard, muter):
        guard.trip("first")
        _wait_report(estop)
        guard.trip("second")
        time.sleep(0.05)
        assert len(muter.sent) == 2
        guard.reset()
        guard.trip("third")
        report = _wait_report(estop)
        assert report.reason == "third"
        assert len(muter.sent) == 4


def test_reset_does_not_unmute_anything(guard: SafetyGuard) -> None:
    # P5: unmuting after an E-STOP is a separate, explicit, ramped step.
    muter, dsp = FakeMuter(), FakeDsp()
    for estop in _started(guard, muter):
        guard.trip("operator")
        _wait_report(estop)
        guard.reset()
        time.sleep(0.05)
    assert dsp.calls == []
    assert [name for name, _ in muter.sent] == ["voice_lift", "measurement"]


def test_reports_go_to_the_listener(guard: SafetyGuard) -> None:
    reports: list[EstopReport] = []
    received = threading.Event()

    def listener(report: EstopReport) -> None:
        reports.append(report)
        received.set()

    for _ in _started(guard, FakeMuter(), on_report=listener):
        guard.trip("operator")
        assert received.wait(WAIT_S)
    assert reports[0].reason == "operator"


def test_start_twice_and_close_twice_are_harmless(guard: SafetyGuard) -> None:
    estop = EmergencyStop(guard, FakeMuter())
    estop.start()
    estop.start()
    estop.close()
    estop.close()


def test_a_trip_before_start_is_handled_at_start(guard: SafetyGuard) -> None:
    muter = FakeMuter()
    guard.trip("before start")
    for estop in _started(guard, muter):
        assert _wait_report(estop).confirmed


def _hold_the_gil(done: threading.Event) -> None:
    while not done.is_set():
        sum(range(10_000))


def test_both_mutes_are_sent_within_100_ms_of_a_trip() -> None:
    """ADR-0016/0017: both Tesira mutes sent at most 100 ms after the press.

    The fake safety connection answers in 2 ms per command (a LAN round trip), while another
    thread runs pure Python and so holds the GIL (as CPU-bound work would), handing it over only
    at the interpreter's 5 ms switch interval. Measured over 200 trips (task 2.3): both mutes
    sent 30.1-30.3 ms after the press with that thread, 5.0-5.4 ms without it.
    The budget itself is the assertion, never widened.
    """
    guard = SafetyGuard()
    muter = FakeMuter(delay_s=0.002)
    done = threading.Event()
    busy = threading.Thread(target=_hold_the_gil, args=(done,), daemon=True)
    busy.start()
    worst_s = 0.0
    for estop in _started(guard, muter):
        for _ in range(50):
            muter.sent.clear()
            pressed_at = time.monotonic()
            guard.trip("timing test")
            _wait_report(estop)
            assert [name for name, _ in muter.sent] == ["voice_lift", "measurement"]
            worst_s = max(worst_s, muter.sent[-1][1] - pressed_at)
            guard.reset()
    done.set()
    busy.join()
    assert worst_s <= ESTOP_MUTE_BUDGET_S, f"worst mute time {worst_s * 1e3:.1f} ms"


def test_a_failing_listener_does_not_stop_the_watcher(guard: SafetyGuard) -> None:
    def listener(report: EstopReport) -> None:
        msg = "UI gone"
        raise RuntimeError(msg)

    muter = FakeMuter()
    for estop in _started(guard, muter, on_report=listener):
        guard.trip("first")
        _wait_report(estop)
        guard.reset()
        guard.trip("second")
        assert _wait_report(estop).reason == "second"


def test_no_report_without_a_trip(guard: SafetyGuard) -> None:
    for estop in _started(guard, FakeMuter()):
        assert estop.wait_for_report(0.01) is None


def test_the_measurement_mute_is_sent_within_100_ms_when_the_first_always_fails() -> None:
    # Review of task 2.3, B3: retrying CL_Master first used to delay CL_MeasMute by >= 200 ms.
    guard = SafetyGuard()
    muter = FakeMuter(delay_s=0.002, always_fail=frozenset({"voice_lift"}))
    estop = EmergencyStop(guard, muter)
    estop.start()
    try:
        pressed_at = time.monotonic()
        guard.trip("operator")
        report = _wait_report(estop)
    finally:
        estop.close()
    assert not report.confirmed
    assert report.measurement_muted_at_s is not None
    assert report.measurement_muted_at_s - pressed_at <= ESTOP_MUTE_BUDGET_S


def test_a_trip_during_a_busy_watcher_is_handled_after_it(guard: SafetyGuard) -> None:
    # Review B2: a reset and a new trip while the watcher is still sending must be handled.
    muter = FakeMuter(delay_s=0.05)
    for estop in _started(guard, muter):
        guard.trip("first")
        time.sleep(0.01)
        guard.reset()
        guard.trip("second")
        reports = [_wait_report(estop)]
        while reports[-1].reason != "second":
            reports.append(_wait_report(estop))
        assert reports[-1].confirmed


def test_close_returns_even_if_a_mute_hangs(guard: SafetyGuard) -> None:
    # Review B4: an adapter that breaks the bounded-time contract must not hang shutdown.
    muter = FakeMuter()
    muter.hang.clear()
    estop = EmergencyStop(guard, muter, join_timeout_s=0.05)
    estop.start()
    guard.trip("operator")
    time.sleep(0.02)
    started = time.monotonic()
    estop.close()
    assert time.monotonic() - started < 1.0
    assert estop.is_alive  # still stuck in the adapter, and reported as such
    muter.hang.set()


def test_the_watcher_survives_an_unexpected_error(guard: SafetyGuard) -> None:
    # Review B4: an error outside the mute calls must not kill E-STOP for the session.
    class Broken(SafetyGuard):
        calls = 0

        def wait_for_trip_other_than(self, handled: int | None, timeout_s: float) -> int | None:
            Broken.calls += 1
            if Broken.calls == 1:
                msg = "unexpected"
                raise RuntimeError(msg)
            return super().wait_for_trip_other_than(handled, timeout_s)

    broken = Broken()
    muter = FakeMuter()
    for estop in _started(broken, muter):
        broken.trip("operator")
        assert _wait_report(estop).confirmed
        assert estop.is_alive


def test_the_port_timeout_is_within_the_budget() -> None:
    # Two mutes, each bounded, must fit the 100 ms budget.
    assert 2 * EMERGENCY_MUTE_TIMEOUT_S < ESTOP_MUTE_BUDGET_S


def test_a_trip_reset_at_once_still_gets_its_mutes(guard: SafetyGuard) -> None:
    # Review N1: a trip reset before the idle watcher runs must still be muted (ADR-0016/0017).
    muter = FakeMuter()
    for estop in _started(guard, muter):
        for _ in range(50):
            muter.sent.clear()
            guard.trip("quick")
            guard.reset()
            assert _wait_report(estop).confirmed
            assert [name for name, _ in muter.sent] == ["voice_lift", "measurement"]
