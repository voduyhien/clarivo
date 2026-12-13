"""The safety process end to end: spawned, over TCP to a fake Tesira (ADR-0018, task 2.3).

Every test starts a real OS process (``spawn``), so these take about a second each.
"""

import multiprocessing
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from clarivo.adapters.safety_process.process import (
    DIRECT_REASON,
    ENGINE_LOST_REASON,
    ENGINE_SILENT_REASON,
    HEARTBEAT_TIMEOUT_S,
    PROCESS_LOST_REASON,
    QUIT,
    SESSION_LOST_REASON,
    TRIP,
    SafetyProcessConfig,
    SafetyProcessError,
    _drain,
)
from clarivo.adapters.sim.fake_ttp_server import (
    FakeTtpServer,
    FakeTtpServerProcess,
    sim_dsp_mute_handler,
)
from clarivo.adapters.sim.sim_dsp import SimDsp
from clarivo.application.errors import SafetyProcessNotReadyError
from clarivo.application.estop import ESTOP_MUTE_BUDGET_S, EstopReport, estop_clock_s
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


def _config(
    server: FakeTtpServer | FakeTtpServerProcess,
    *,
    heartbeat_timeout_s: float = HEARTBEAT_TIMEOUT_S,
) -> SafetyProcessConfig:
    host, port = server.address
    return SafetyProcessConfig(host, port, heartbeat_timeout_s=heartbeat_timeout_s)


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


# A loaded CI runner times out an odd mute now and then (CI of #44: one in 400).
MAX_RETRIED_COMMANDS = 20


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
                pressed_s = estop_clock_s()
                system.guard.trip("timing test")
                report = _report(system)
                assert report.confirmed
                assert report.measurement_sent_at_s is not None
                delays_s.append(report.measurement_sent_at_s - pressed_s)
                system.guard.reset()
            # A mute that times out on a loaded runner is sent again (decision P2), so a few
            # more commands than two per trip are fine (CI of #44, 2026-12-13).
            # Bounded too, so a runaway re-mute loop still fails (re-review item 6).
            sent = len(server.received())
            assert 2 * len(delays_s) <= sent <= 2 * len(delays_s) + MAX_RETRIED_COMMANDS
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


class TestReviewFixes:
    """Review of the safety process, 2026-12-12 (B1 to B7, M8, M10)."""

    def test_a_lost_process_keeps_the_guard_tripped(self, system: SafetySystem) -> None:
        # B1: reset() must not re-arm a guard whose E-STOP can no longer mute the Tesira.
        system.process._process.kill()  # type: ignore[union-attr]
        report = _report(system)

        assert not report.confirmed  # the UI tells the engineer to switch the amplifiers off
        assert system.guard.trip_reason == PROCESS_LOST_REASON
        assert not system.process.is_ready()
        with pytest.raises(SafetyProcessNotReadyError):
            system.guard.reset()
        assert system.guard.is_tripped()

    def test_a_dropped_session_trips_and_is_reopened(
        self, system: SafetySystem, server: FakeTtpServer, dsp: SimDsp
    ) -> None:
        # B3: a rebooting Tesira closes the session while idle. The engine is told at once,
        # the session is reopened, and the next E-STOP is in order and in time.
        server.drop_sessions()
        _wait_until(system.guard.is_tripped)
        assert system.guard.trip_reason == SESSION_LOST_REASON
        _wait_until(system.process.is_ready)
        system.guard.reset()

        pressed_s = estop_clock_s()
        system.guard.trip("operator")
        report = _report(system)

        assert report.confirmed
        assert report.measurement_sent_at_s is not None
        assert report.measurement_sent_at_s - pressed_s <= ESTOP_MUTE_BUDGET_S
        assert _lines(server) == [VOICE_LIFT_MUTE, MEASUREMENT_MUTE]
        assert dsp.is_muted(MASTER, 1)

    def test_a_live_idle_engine_is_not_muted(
        self, system: SafetySystem, server: FakeTtpServer
    ) -> None:
        # M10: heartbeats keep resetting the timeout; idling past it mutes nothing.
        time.sleep(1.5 * HEARTBEAT_TIMEOUT_S)

        assert system.reports.wait_for_report(0.0) is None
        assert not system.guard.is_tripped()
        assert system.process.is_ready()
        assert _lines(server) == []

    def test_a_trip_right_after_the_quit_still_mutes(
        self, server: FakeTtpServer, dsp: SimDsp
    ) -> None:
        # B6: a trip that races close() sends T after Q; the process still mutes.
        system = start_safety_system(_config(server))
        signals = system.process._signals
        assert signals is not None
        signals.send_bytes(QUIT)
        signals.send_bytes(TRIP)
        system.close()

        assert _lines(server) == [VOICE_LIFT_MUTE, MEASUREMENT_MUTE]
        assert dsp.is_muted(MEAS_MASTER, 1)

    @pytest.mark.parametrize("ending", ["raise RuntimeError('engine bug')", "sys.exit(3)"])
    def test_an_engine_that_exits_without_close_mutes(
        self, server: FakeTtpServer, tmp_path: Path, ending: str
    ) -> None:
        # B2: multiprocessing terminates daemon children at exit; the exit hook mutes first.
        script = tmp_path / "engine.py"
        host, port = server.address
        script.write_text(
            "import sys\n"
            "from clarivo.adapters.safety_process.process import SafetyProcessConfig\n"
            "from clarivo.bootstrap import start_safety_system\n"
            "if __name__ == '__main__':\n"
            f"    start_safety_system(SafetyProcessConfig({host!r}, {port}))\n"
            f"    {ending}\n"
        )
        finished = subprocess.run(
            [sys.executable, str(script)], capture_output=True, timeout=60, check=False
        )

        assert finished.returncode != 0
        _wait_until(lambda: len(_lines(server)) >= 2)
        assert _lines(server) == [VOICE_LIFT_MUTE, MEASUREMENT_MUTE]

    @pytest.mark.skipif(sys.platform == "win32", reason="SIGSTOP is POSIX only")
    def test_a_hung_process_never_blocks_trip_and_is_noticed(self, system: SafetySystem) -> None:
        # B5: with the process stopped, 20 000 trips used to fill the pipe and block trip().
        process = system.process._process
        assert process is not None and process.pid is not None
        os.kill(process.pid, signal.Signals["SIGSTOP"])  # by name: Windows has none
        try:

            def trip_many() -> None:
                for _ in range(20_000):
                    system.guard.trip("operator")

            tripper = threading.Thread(target=trip_many)
            tripper.start()
            tripper.join(WAIT_S)
            assert not tripper.is_alive(), "trip() blocked on the pipe"
            # Silent for ALIVE_TIMEOUT_S: the engine stops trusting it.
            _wait_until(lambda: not system.process.is_ready())
            assert not system.process.is_ready()
            with pytest.raises(SafetyProcessNotReadyError):
                system.guard.reset()
        finally:
            os.kill(process.pid, signal.Signals["SIGCONT"])


def test_draining_returns_every_waiting_message() -> None:
    # M8: trips that arrive together are read together, so they get one round of mutes.
    receiver, sender = multiprocessing.Pipe(duplex=False)
    for _ in range(3):
        sender.send_bytes(TRIP)
    sender.send_bytes(QUIT)

    assert _drain(receiver) == ([TRIP, TRIP, TRIP, QUIT], False)
    sender.close()
    assert _drain(receiver) == ([], True)


# ------------------------------------------------- direct E-STOP from the UI (ADR-0018, 3.2)

LOCAL_TOKEN = "d" * 32

# The UI's side, in its own process as in the app: a press on each "go" line from stdin, the
# press time (``time.perf_counter``, one system-wide clock) printed back.
_UI_SCRIPT = """
import json, sys, time
from websockets.sync.client import connect

with connect(f"ws://127.0.0.1:{sys.argv[1]}") as ws:
    login = {"jsonrpc": "2.0", "id": 0, "method": "auth.local", "params": {"token": sys.argv[2]}}
    ws.send(json.dumps(login))
    print(ws.recv(), flush=True)
    for n, line in enumerate(sys.stdin, 1):
        pressed_s = time.perf_counter()
        ws.send(json.dumps({"jsonrpc": "2.0", "id": n, "method": "estop.trip", "params": {}}))
        print(pressed_s, ws.recv(), flush=True)
"""


class DirectUi:
    """The UI pressing E-STOP on the safety process's own port."""

    def __init__(self, port: int, token: str = LOCAL_TOKEN) -> None:
        self.process = subprocess.Popen(
            [sys.executable, "-c", _UI_SCRIPT, str(port), token],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        assert self.process.stdout is not None
        self.login = self.process.stdout.readline()

    def press(self) -> tuple[float, str]:
        assert self.process.stdin is not None and self.process.stdout is not None
        self.process.stdin.write("go\n")
        self.process.stdin.flush()
        pressed, answer = self.process.stdout.readline().split(" ", 1)
        return float(pressed), answer

    def close(self) -> None:
        if self.process.stdin is not None:
            self.process.stdin.close()
        self.process.wait(WAIT_S)


@pytest.fixture
def direct_system(server: FakeTtpServer) -> Iterator[SafetySystem]:
    host, port = server.address
    system = start_safety_system(SafetyProcessConfig(host, port, local_token=LOCAL_TOKEN))
    yield system
    system.close()


def _direct_port(system: SafetySystem) -> int:
    port = system.process.estop_port
    assert port is not None
    return port


def test_without_a_token_there_is_no_direct_port(system: SafetySystem) -> None:
    assert system.process.estop_port is None


def test_the_token_is_never_shown() -> None:
    assert LOCAL_TOKEN not in repr(SafetyProcessConfig("h", 1, local_token=LOCAL_TOKEN))


def test_a_direct_press_mutes_and_trips_the_engine(
    direct_system: SafetySystem, server: FakeTtpServer, dsp: SimDsp
) -> None:
    ui = DirectUi(_direct_port(direct_system))
    try:
        assert '"result"' in ui.login
        _, answer = ui.press()
        assert '"tripped":true' in answer.replace(" ", "")
        report = _report(direct_system)
    finally:
        ui.close()

    assert report.confirmed
    assert dsp.is_muted(MASTER, 1)
    assert dsp.is_muted(MEAS_MASTER, 1)
    assert direct_system.guard.is_tripped()  # the engine silences its audio too
    assert report.reason == DIRECT_REASON
    assert _lines(server) == [VOICE_LIFT_MUTE, MEASUREMENT_MUTE]  # one round, not two


def test_a_wrong_token_is_refused(direct_system: SafetySystem, server: FakeTtpServer) -> None:
    ui = DirectUi(_direct_port(direct_system), token="x" * 32)
    try:
        assert '"error"' in ui.login
    finally:
        ui.close()

    assert not direct_system.guard.is_tripped()
    assert _lines(server) == []


def test_direct_mutes_leave_within_100_ms_while_the_engine_is_busy() -> None:
    """ADR-0016/0017 budget from the press itself, with the engine holding the GIL (task 3.2).

    Through the API the press waits for the engine's GIL: 14-96 ms with three busy threads
    (2026-12-13). The safety process takes it straight from the UI (Hiển, 2026-12-13).
    """
    done = threading.Event()
    busy = [threading.Thread(target=_hold_the_gil, args=(done,), daemon=True) for _ in range(3)]
    with FakeTtpServerProcess() as server:
        host, port = server.address
        system = start_safety_system(SafetyProcessConfig(host, port, local_token=LOCAL_TOKEN))
        ui = DirectUi(_direct_port(system))
        for thread in busy:
            thread.start()
        delays_s: list[float] = []
        try:
            for _ in range(50):
                pressed_s, _ = ui.press()
                report = _report(system)
                assert report.confirmed
                assert report.measurement_sent_at_s is not None
                delays_s.append(report.measurement_sent_at_s - pressed_s)
                _wait_until(system.guard.is_tripped)
                system.guard.reset()
        finally:
            done.set()
            for thread in busy:
                thread.join()
            ui.close()
            system.close()
    worst_s = max(delays_s)
    assert worst_s <= ESTOP_MUTE_BUDGET_S, (
        f"worst {worst_s * 1e3:.1f} ms; slowest ten {sorted(d * 1e3 for d in delays_s)[-10:]}"
    )
