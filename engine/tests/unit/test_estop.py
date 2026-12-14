"""send_mutes and EstopReports: the Tesira mutes of an E-STOP (task 2.3, ADR-0016 to ADR-0019).

The safety process that calls ``send_mutes`` on a trip is tested in
``tests/integration/test_safety_process.py``, together with the 100 ms budget.
"""

import threading

from clarivo.application.estop import (
    ESTOP_MUTE_BUDGET_S,
    MUTE_ATTEMPTS,
    EstopReport,
    EstopReports,
    send_mutes,
)
from clarivo.ports.emergency import EMERGENCY_MUTE_TIMEOUT_S
from port_fakes import FakeMuter

NO_WAIT = 0.0


def _send(muter: FakeMuter) -> EstopReport:
    return send_mutes(muter, reason="operator", retry_interval_s=NO_WAIT)


def test_voice_lift_is_muted_before_measurement() -> None:
    muter = FakeMuter()

    report = _send(muter)

    assert [name for name, _ in muter.sent] == ["voice_lift", "measurement"]
    assert report.confirmed
    assert report.reason == "operator"
    assert report.errors == ()


def test_both_mutes_go_out_once_in_order_before_any_retry() -> None:
    # Decision P2 of task 2.3: the first attempts follow ADR-0017's order; retries come after.
    muter = FakeMuter(failures=2)

    report = _send(muter)

    assert report.confirmed
    assert [name for name, _ in muter.attempts] == [
        "voice_lift",
        "measurement",
        "voice_lift",
        "measurement",
    ]
    assert len(report.errors) == 2


def test_a_mute_that_never_succeeds_is_reported_and_the_other_is_still_sent() -> None:
    muter = FakeMuter(always_fail=frozenset({"voice_lift"}))

    report = _send(muter)

    assert not report.confirmed
    assert report.voice_lift_muted_at_s is None
    assert report.voice_lift_sent_at_s is None
    assert report.measurement_muted_at_s is not None
    assert len(report.errors) == MUTE_ATTEMPTS


def test_retries_wait_the_retry_interval_between_rounds() -> None:
    waits: list[float] = []
    muter = FakeMuter(always_fail=frozenset({"measurement"}))

    send_mutes(muter, reason="operator", retry_interval_s=0.1, wait=waits.append)

    assert waits == [0.1] * (MUTE_ATTEMPTS - 1)


def test_no_wait_when_both_succeed_at_once() -> None:
    waits: list[float] = []

    send_mutes(FakeMuter(), reason="operator", wait=waits.append)

    assert waits == []


def test_the_sent_time_is_before_the_confirmation() -> None:
    # The budget ends when the command leaves (ADR-0018 §6), not when the DSP answers.
    muter = FakeMuter(delay_s=0.005)

    report = _send(muter)

    assert report.voice_lift_sent_at_s is not None
    assert report.voice_lift_muted_at_s is not None
    assert report.measurement_sent_at_s is not None
    assert report.voice_lift_sent_at_s < report.voice_lift_muted_at_s
    assert report.voice_lift_muted_at_s <= report.measurement_sent_at_s


def test_the_port_timeout_is_within_the_budget() -> None:
    assert 2 * EMERGENCY_MUTE_TIMEOUT_S < ESTOP_MUTE_BUDGET_S


class TestReports:
    def _report(self, reason: str = "operator") -> EstopReport:
        return EstopReport(reason, 0.0, 0.1, 0.2, ())

    def test_a_published_report_is_waited_for_once(self) -> None:
        reports = EstopReports()

        reports.publish(self._report())

        first = reports.wait_for_report(0.0)
        assert first is not None
        assert first.reason == "operator"
        assert reports.wait_for_report(0.0) is None

    def test_no_report_without_a_publish(self) -> None:
        assert EstopReports().wait_for_report(0.01) is None

    def test_reports_go_to_the_listener(self) -> None:
        received: list[EstopReport] = []
        reports = EstopReports(on_report=received.append)

        reports.publish(self._report("first"))
        reports.publish(self._report("second"))

        assert [r.reason for r in received] == ["first", "second"]

    def test_a_failing_listener_does_not_stop_the_reports(self) -> None:
        def listener(report: EstopReport) -> None:
            msg = "UI gone"
            raise RuntimeError(msg)

        reports = EstopReports(on_report=listener)
        reports.publish(self._report("first"))
        reports.publish(self._report("second"))

        latest = reports.wait_for_report(0.0)
        assert latest is not None
        assert latest.reason == "second"

    def test_a_waiting_thread_wakes_on_publish(self) -> None:
        reports = EstopReports()
        got: list[EstopReport | None] = []
        waiter = threading.Thread(target=lambda: got.append(reports.wait_for_report(5.0)))
        waiter.start()

        reports.publish(self._report())
        waiter.join(5.0)

        assert got and got[0] is not None

    def test_listeners_can_be_added_and_removed(self) -> None:
        """The API server subscribes once it runs, after the safety system started (task 3.2)."""
        first: list[str] = []
        added: list[str] = []
        reports = EstopReports(on_report=lambda r: first.append(r.reason))

        remove = reports.add_listener(lambda r: added.append(r.reason))
        reports.publish(self._report("a"))
        remove()
        remove()  # twice is harmless
        reports.publish(self._report("b"))

        assert first == ["a", "b"]
        assert added == ["a"]

    def test_a_failing_added_listener_does_not_stop_the_others(self) -> None:
        received: list[str] = []

        def broken(report: EstopReport) -> None:
            msg = "UI gone"
            raise RuntimeError(msg)

        reports = EstopReports()
        reports.add_listener(broken)
        reports.add_listener(lambda r: received.append(r.reason))
        reports.publish(self._report("a"))

        assert received == ["a"]
