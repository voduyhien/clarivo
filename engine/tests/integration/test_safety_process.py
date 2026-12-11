"""The safety process end to end: spawned, over TCP to a fake Tesira (ADR-0018, task 2.3).

Every test starts a real OS process (``spawn``), so these take about a second each.
"""

import threading
import time
from collections.abc import Callable, Iterator

import pytest

from clarivo.adapters.safety_process.process import (
    ENGINE_LOST_REASON,
    ENGINE_SILENT_REASON,
    PROCESS_LOST_REASON,
    SafetyProcessConfig,
    SafetyProcessError,
)
from clarivo.adapters.sim.fake_ttp_server import (
    FakeTtpServer,
    FakeTtpServerProcess,
    sim_dsp_mute_handler,
)
from clarivo.adapters.sim.sim_dsp import SimDsp
from clarivo.application.estop import ESTOP_MUTE_BUDGET_S, EstopReport
from clarivo.bootstrap import SafetySystem, start_safety_system
from clarivo.ports.dsp_controller import LevelPoint, LevelRole
from room_fixtures import valid_room

MASTER = LevelPoint(LevelRole.MASTER)
MEAS_MASTER = LevelPoint(LevelRole.MEASUREMENT_MASTER)
# Generous waits for a spawned process on a busy CI runner; timing is checked separately.
WAIT_S = 5.0
VOICE_LIFT_MUTE = "CL_Master set mute 1 true"
MEASUREMENT_MUTE = "CL_MeasMaster set mute 1 true"


@pytest.fixture
def dsp() -> SimDsp:
    dsp = SimDsp(valid_room())
    for point in (MASTER, MEAS_MASTER):
        dsp.set_mute(point, 1, muted=False)
    return dsp


@pytest.fixture
def server(dsp: SimDsp) -> Iterator[FakeTtpServer]:
    with FakeTtpServer(sim_dsp_mute_handler(dsp)) as server:
        yield server


def _config(server: FakeTtpServer | FakeTtpServerProcess, **kwargs: float) -> SafetyProcessConfig:
    host, port = server.address
    return SafetyProcessConfig(host, port, **kwargs)


@pytest.fixture
def system(server: FakeTtpServer) -> Iterator[SafetySystem]:
    system = start_safety_system(_config(server))
    yield system
    system.close()


def _report(system: SafetySystem) -> EstopReport:
    report = system.reports.wait_for_report(WAIT_S)
    assert report is not None, "no E-STOP report"
    return report


def _lines(server: FakeTtpServer) -> list[str]:
    return [line for line, _ in server.received]


def test_a_trip_mutes_both_blocks_of_the_dsp(system: SafetySystem, dsp: SimDsp) -> None:
    system.guard.trip("operator")

    report = _report(system)

    assert report.confirmed
    assert report.reason == "operator"
    assert dsp.is_muted(MASTER, 1)
    assert dsp.is_muted(MEAS_MASTER, 1)


def test_the_voice_lift_is_muted_first(system: SafetySystem, server: FakeTtpServer) -> None:
    system.guard.trip("operator")
    _report(system)

    assert _lines(server) == [VOICE_LIFT_MUTE, MEASUREMENT_MUTE]


def test_every_trip_reset_cycle_gets_its_mutes(system: SafetySystem, server: FakeTtpServer) -> None:
    # The old in-process watcher once missed a trip reset before it ran (task 2.3 review).
    for _ in range(10):
        system.guard.trip("operator")
        system.guard.reset()
        _report(system)

    assert _lines(server).count(MEASUREMENT_MUTE) == 10


def test_a_clean_close_mutes_nothing(server: FakeTtpServer, dsp: SimDsp) -> None:
    # Closing Clarivo after tuning leaves the room's voice lift running.
    system = start_safety_system(_config(server))
    system.close()

    assert _lines(server) == []
    assert not system.process.is_alive
    assert not dsp.is_muted(MASTER, 1)


def test_a_trip_after_close_is_still_a_trip(server: FakeTtpServer) -> None:
    system = start_safety_system(_config(server))
    system.close()

    system.guard.trip("operator")  # the signal fails and is logged; the guard still trips

    assert system.guard.is_tripped()


def test_a_silent_engine_is_muted(server: FakeTtpServer, dsp: SimDsp) -> None:
    # Decision E1: the heartbeat stops (engine hung). A timeout shorter than the heartbeat
    # interval stands in for three missed beats.
    system = start_safety_system(_config(server, heartbeat_timeout_s=0.02))
    try:
        report = _report(system)
        assert report.reason == ENGINE_SILENT_REASON
        assert dsp.is_muted(MASTER, 1)
        assert dsp.is_muted(MEAS_MASTER, 1)
        # Decision E2: it exits after muting; decision E3: the engine trips.
        _wait_until(system.guard.is_tripped)
        assert system.guard.trip_reason == PROCESS_LOST_REASON
    finally:
        system.close()


def test_an_engine_whose_pipes_close_is_muted(server: FakeTtpServer, dsp: SimDsp) -> None:
    # As if the engine crashed: its pipe ends close without the clean-shutdown byte.
    system = start_safety_system(_config(server))
    try:
        system.process._signals.close()  # type: ignore[union-attr]
        report = _report(system)
        assert report.reason == ENGINE_LOST_REASON
        assert dsp.is_muted(MASTER, 1)
        assert dsp.is_muted(MEAS_MASTER, 1)
    finally:
        system.process._signals = None
        system.close()


def test_a_killed_safety_process_trips_the_guard(system: SafetySystem) -> None:
    # Decision E3: without the process the Tesira cannot be muted, so the audio side stops.
    system.process._process.kill()  # type: ignore[union-attr]

    _wait_until(system.guard.is_tripped)

    assert system.guard.trip_reason == PROCESS_LOST_REASON


def test_no_tesira_no_safety_system() -> None:
    # Nothing may play before the E-STOP can mute (ADR-0018).
    with FakeTtpServer() as server:
        host, port = server.address
    with pytest.raises(SafetyProcessError, match="did not get ready"):
        start_safety_system(SafetyProcessConfig(host, port))


def _hold_the_gil(done: threading.Event) -> None:
    while not done.is_set():
        sum(range(10_000))


def test_both_mutes_leave_within_100_ms_while_the_engine_is_busy() -> None:
    """ADR-0016/0017/0018: both mutes sent at most 100 ms after ``trip()``, never widened.

    The engine holds the GIL in another thread (as analysis would), the case that failed on
    3-core macOS CI runners with the in-process watcher (P95 92-95 ms, worst 106-138 ms over
    200 trips, 2026-12-11). The fake Tesira runs in its own process, as a real one does, and
    the budget ends when the second command leaves the safety process (ADR-0018 §6).
    """
    done = threading.Event()
    busy = threading.Thread(target=_hold_the_gil, args=(done,), daemon=True)
    with FakeTtpServerProcess() as server:
        system = start_safety_system(_config(server))
        busy.start()
        delays_s: list[float] = []
        try:
            for _ in range(200):
                pressed_s = time.monotonic()
                system.guard.trip("timing test")
                report = _report(system)
                assert report.confirmed
                assert report.measurement_sent_at_s is not None
                delays_s.append(report.measurement_sent_at_s - pressed_s)
                system.guard.reset()
            assert len(server.received()) == 2 * len(delays_s)
        finally:
            done.set()
            busy.join()
            system.close()
    worst_s = max(delays_s)
    assert worst_s <= ESTOP_MUTE_BUDGET_S, (
        f"worst {worst_s * 1e3:.1f} ms; slowest ten {sorted(d * 1e3 for d in delays_s)[-10:]}"
    )


def _wait_until(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + WAIT_S
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
