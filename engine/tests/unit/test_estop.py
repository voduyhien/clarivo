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


def test_a_failed_mute_is_retried(guard: SafetyGuard) -> None:
    muter = FakeMuter(failures=2)
    for estop in _started(guard, muter):
        guard.trip("operator")
        report = _wait_report(estop)
        assert report.confirmed
        assert [name for name, _ in muter.sent] == ["voice_lift", "measurement"]
        assert len(report.errors) == 2


def test_a_mute_that_never_succeeds_is_reported_and_the_other_is_still_sent(
    guard: SafetyGuard,
) -> None:
    # Voice-lift mute fails on every attempt; the measurement mute must still be sent.
    muter = FakeMuter(failures=MUTE_ATTEMPTS)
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


def test_both_mutes_are_sent_within_100_ms_of_a_trip() -> None:
    """ADR-0016/0017: both Tesira mutes sent at most 100 ms after the press.

    The fake safety connection answers in 2 ms per command (a LAN round trip), with another
    thread busy for 0.5 s meanwhile. Measured over 200 trips (task 2.3): the second mute sent
    5.0-5.2 ms after the press, i.e. the two round trips; with an instant fake, 0.01-0.03 ms.
    The budget itself is the assertion, never widened.
    """
    guard = SafetyGuard()
    muter = FakeMuter(delay_s=0.002)
    busy = threading.Thread(target=time.sleep, args=(0.5,), daemon=True)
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
