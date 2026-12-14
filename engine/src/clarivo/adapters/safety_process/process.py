"""The safety process (ADR-0018): the only sender of the two E-STOP mutes.

A separate OS process shares no GIL with measuring, analysis or the API, so the 100 ms budget of
ADR-0016/0017 holds however busy the engine is. It keeps the TTP safety session open and waits
on the session's socket and on two one-way pipes from the engine:

- **signals**: ``SafetyGuard.trip()`` writes ``T`` (``EstopSignal``, ADR-0018 §2); ``close()``
  writes ``Q``, a clean shutdown that mutes nothing (decision E5).
- **heartbeats**: ``H`` every ``HEARTBEAT_INTERVAL_S`` from a thread of the engine.

It sends both mutes (``send_mutes``: ADR-0017 order, decision P2 retries) when

1. a ``T`` arrives, also one that follows a ``Q`` before the engine closes its pipe end;
2. a pipe closes without a ``Q`` (the engine exited or crashed), ADR-0018 §3;
3. no heartbeat came for ``HEARTBEAT_TIMEOUT_S`` (the engine hangs), ADR-0018 §3, decision E1;
4. it fails itself (review of the safety process B7);
5. the UI presses E-STOP on its direct port (``direct.DirectEstop``, decision of 2026-12-13):
   the process tells the engine first, so its guard trips and its audio goes silent, then
   mutes. Only when ``SafetyProcessConfig.local_token`` is set.

After 2 to 4 it reports and exits (decision E2). Reports go back on a third pipe, with an
``alive`` message on every heartbeat and the state of the safety session. The engine trips its
guard, and its guard refuses to reset, while the process is lost, silent for
``ALIVE_TIMEOUT_S`` or without a session (decision E3, review B1, B3, B5).

An engine that exits without ``close()`` (an unhandled exception, ``sys.exit``) closes its pipe
ends from an ``atexit`` hook and waits for the mutes, before ``multiprocessing`` terminates its
children (review B2). The process ignores Ctrl+C: the engine decides.

The two pipes are separate so that ``trip()`` never waits for the heartbeat thread. ``T`` is
written only when none is outstanding, so the pipe cannot fill and ``trip()`` cannot block
(review B5). Processes are started with ``spawn`` on every OS (macOS, Windows); a frozen app
must call ``multiprocessing.freeze_support()`` first (ADR-0003, Phase 7).
"""

from __future__ import annotations

import atexit
import contextlib
import dataclasses
import logging
import multiprocessing
import signal
import socket
import sys
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from multiprocessing.connection import wait
from typing import Final

from clarivo.adapters.safety_process.direct import DirectEstop
from clarivo.adapters.tesira_ttp.safety_connection import TTP_TELNET_PORT, TesiraSafetyConnection
from clarivo.application.estop import (
    MUTE_RETRY_INTERVAL_S,
    EstopReport,
    EstopReports,
    estop_clock_s,
    send_mutes,
)
from clarivo.application.safety import SafetyGuard
from clarivo.ports.errors import DeviceConnectionError

_LOGGER = logging.getLogger(__name__)

# multiprocessing.Pipe() gives a PipeConnection on Windows and a Connection elsewhere.
if sys.platform == "win32":
    from multiprocessing.connection import PipeConnection as PipeEnd
else:
    from multiprocessing.connection import Connection as PipeEnd

# Decision E1 (ADR-0018 §3): a heartbeat every 100 ms. Ten missed (1 s) mute: Hiển, 2026-12-12,
# after review B4 measured one C call holding the GIL for 237 ms (pow) to 860 ms (sorted), enough
# to falsely mute at the first proposal of three (300 ms). A hung engine starves PortAudio, which
# then plays silence, so the longer wait costs little safety.
HEARTBEAT_INTERVAL_S: Final = 0.100
MISSED_HEARTBEATS: Final = 10
HEARTBEAT_TIMEOUT_S: Final = HEARTBEAT_INTERVAL_S * MISSED_HEARTBEATS
# The process answers every heartbeat; this long without a word, it counts as hung (review B5).
# Longer than one full round of mutes with retries (3 x 40 ms + 2 x 100 ms).
ALIVE_TIMEOUT_S: Final = 1.0
# Starting the process and opening the safety session; a Tesira on the LAN answers far sooner.
START_TIMEOUT_S: Final = 10.0
CONNECT_TIMEOUT_S: Final = 2.0
# A lost session is reopened at once, then every RECONNECT_INTERVAL_S; each try is short so
# that a trip is never kept waiting long.
RECONNECT_TIMEOUT_S: Final = 0.2
RECONNECT_INTERVAL_S: Final = 0.5
# After a Q, a T sent by a trip that raced close() is still honoured for this long (review B6).
QUIT_GRACE_S: Final = 1.0
# How long close() and the exit hook wait for the process and the engine's threads.
JOIN_TIMEOUT_S: Final = 2.0

TRIP: Final = b"T"
QUIT: Final = b"Q"
HEARTBEAT: Final = b"H"

# Reasons the safety process gives; a signalled trip takes the guard's own reason in the engine.
SIGNALLED_REASON: Final = "E-STOP"
DIRECT_REASON: Final = "E-STOP from the laptop (direct)"
ENGINE_LOST_REASON: Final = "engine lost: its pipe to the safety process closed"
ENGINE_SILENT_REASON: Final = "engine lost: no heartbeat"
PROCESS_ERROR_REASON: Final = "safety process error"
PROCESS_LOST_REASON: Final = "safety process lost"
PROCESS_SILENT_REASON: Final = "safety process not responding"
SESSION_LOST_REASON: Final = "safety session to the Tesira lost"

_READY: Final = "ready"
_FAILED: Final = "failed"
_REPORT: Final = "report"
_ALIVE: Final = "alive"
_SESSION: Final = "session"
_DIRECT: Final = "direct"


class SafetyProcessError(RuntimeError):
    """The safety process could not start, or is not running."""


@dataclass(frozen=True, slots=True)
class SafetyProcessConfig:
    """Where the safety process connects, and its timing.

    Attributes:
        host: The Tesira (or the fake TTP server).
        port: Its TTP port.
        heartbeat_timeout_s: Silence after which the engine counts as lost.
        retry_interval_s: Between rounds of mute retries (decision P2).
        local_token: The laptop's token; with it, the process takes E-STOP presses straight
            from the UI on a loopback port. Never shown in ``repr``.
        estop_port: That port; 0 picks a free one (``SafetyProcess.estop_port``).
    """

    host: str
    port: int = TTP_TELNET_PORT
    heartbeat_timeout_s: float = HEARTBEAT_TIMEOUT_S
    retry_interval_s: float = MUTE_RETRY_INTERVAL_S
    local_token: str | None = field(default=None, repr=False)
    estop_port: int = 0


def run_safety_process(
    config: SafetyProcessConfig, signals: PipeEnd, heartbeats: PipeEnd, reports: PipeEnd
) -> None:
    """Entry point of the safety process (see the module docstring)."""
    # Ctrl+C reaches the whole process group; the engine decides what happens.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    connection = TesiraSafetyConnection(config.host, config.port)
    try:
        connection.connect(CONNECT_TIMEOUT_S)
    except DeviceConnectionError as error:
        reports.send((_FAILED, str(error)))
        return
    wake, woken = socket.socketpair()
    wake.setblocking(False)
    direct = None
    estop_port = None
    if config.local_token is not None:
        direct = DirectEstop(config.local_token, config.estop_port, wake)
        try:
            estop_port = direct.start()
        except OSError as error:
            connection.close()
            reports.send((_FAILED, f"cannot open the direct E-STOP port: {error}"))
            return
    reports.send((_READY, estop_port))
    safety = _SafetyLoop(config, connection, signals, heartbeats, reports, woken=woken)
    try:
        safety.serve()
    except BaseException as error:
        safety.mute(f"{PROCESS_ERROR_REASON}: {error!r}")
        raise
    finally:
        if direct is not None:
            direct.close()
        connection.close()
        wake.close()
        woken.close()


class _SafetyLoop:
    """The safety process's loop (see the module docstring)."""

    def __init__(
        self,
        config: SafetyProcessConfig,
        connection: TesiraSafetyConnection,
        signals: PipeEnd,
        heartbeats: PipeEnd,
        reports: PipeEnd,
        *,
        woken: socket.socket,
    ) -> None:
        self._config = config
        self._woken = woken
        self._connection = connection
        self._signals = signals
        self._heartbeats = heartbeats
        self._reports = reports
        self._session_open = connection.is_open
        self._next_reconnect_s = 0.0

    def mute(self, reason: str) -> None:
        report = send_mutes(
            self._connection, reason=reason, retry_interval_s=self._config.retry_interval_s
        )
        self._send((_REPORT, report))
        self._update_session()

    def serve(self) -> None:
        last_heartbeat_s = time.monotonic()
        quit_by_s: float | None = None
        while True:
            sock = self._connection.waitable()
            ready = wait(
                self._waitables(sock, quitting=quit_by_s is not None),  # type: ignore[arg-type]
                timeout=max(self._deadline_s(last_heartbeat_s, quit_by_s) - time.monotonic(), 0.0),
            )
            now_s = time.monotonic()
            if quit_by_s is not None and now_s >= quit_by_s:
                return  # clean shutdown: no trip raced it
            if quit_by_s is None and now_s >= last_heartbeat_s + self._config.heartbeat_timeout_s:
                self.mute(ENGINE_SILENT_REASON)
                return
            self._look_after_session(sock, ready, now_s)
            # Signals first: a Q must be seen before the EOF of a pipe the engine then closes.
            received, closed = _drain(self._signals) if self._signals in ready else ([], False)
            if self._woken in ready:
                _drain_socket(self._woken)
                self._send((_DIRECT, None))  # the engine trips its guard: audio silent
                self.mute(DIRECT_REASON)
            elif TRIP in received:
                self.mute(SIGNALLED_REASON)
            if QUIT in received and quit_by_s is None:
                quit_by_s = time.monotonic() + QUIT_GRACE_S
            if self._heartbeats in ready and quit_by_s is None:
                beats, beats_closed = _drain(self._heartbeats)
                closed = closed or beats_closed
                if beats:
                    last_heartbeat_s = time.monotonic()
                    self._send((_ALIVE, None))
            if closed:
                if quit_by_s is None:
                    self.mute(ENGINE_LOST_REASON)
                return  # after a Q, the engine closing its end is a clean shutdown

    def _waitables(self, sock: object | None, *, quitting: bool) -> list[object]:
        waitables: list[object] = [self._signals, self._woken]
        if not quitting:
            waitables.append(self._heartbeats)
        if sock is not None:
            waitables.append(sock)
        return waitables

    def _deadline_s(self, last_heartbeat_s: float, quit_by_s: float | None) -> float:
        if quit_by_s is not None:
            return quit_by_s
        deadline_s = last_heartbeat_s + self._config.heartbeat_timeout_s
        if not self._connection.is_open:
            deadline_s = min(deadline_s, self._next_reconnect_s)
        return deadline_s

    def _look_after_session(
        self, sock: object | None, ready: Sequence[object], now_s: float
    ) -> None:
        if sock is not None and sock in ready:
            self._connection.service()
            self._update_session()
        if not self._connection.is_open and now_s >= self._next_reconnect_s:
            self._reconnect()

    def _reconnect(self) -> None:
        try:
            self._connection.connect(RECONNECT_TIMEOUT_S)
        except DeviceConnectionError as error:
            _LOGGER.warning("safety session still down: %s", error)
        self._next_reconnect_s = time.monotonic() + RECONNECT_INTERVAL_S
        self._update_session()

    def _update_session(self) -> None:
        is_open = self._connection.is_open
        if is_open != self._session_open:
            self._session_open = is_open
            if not is_open:
                self._next_reconnect_s = time.monotonic()
            self._send((_SESSION, is_open))

    def _send(self, message: tuple[str, object]) -> None:
        with contextlib.suppress(OSError):
            self._reports.send(message)


def _drain_socket(sock: socket.socket) -> None:
    """Read every waiting wake byte; presses that arrive together get one round of mutes."""
    sock.setblocking(False)
    with contextlib.suppress(BlockingIOError):
        while sock.recv(4096):
            pass


def _drain(conn: PipeEnd) -> tuple[list[bytes], bool]:
    """Every message waiting on ``conn``, and whether it is closed (EOF or broken).

    Trips that arrive together get one round of mutes; messages read before a close are kept.
    """
    messages: list[bytes] = []
    try:
        messages.append(conn.recv_bytes())
        while conn.poll():
            messages.append(conn.recv_bytes())
    except (EOFError, OSError):
        return messages, True
    return messages, False


class SafetyProcess:
    """The engine's side of the safety process: ``EstopSignal``, heartbeats and reports."""

    def __init__(self, config: SafetyProcessConfig) -> None:
        """Prepare the process; ``start()`` runs it."""
        self._config = config
        self._context = multiprocessing.get_context("spawn")
        self._process: multiprocessing.process.BaseProcess | None = None
        self._signals: PipeEnd | None = None
        self._heartbeats: PipeEnd | None = None
        self._reports: PipeEnd | None = None
        self._signal_lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._guard: SafetyGuard | None = None
        self._box: EstopReports | None = None
        # Set while a T is on its way and its report has not come back (review B5).
        self._trip_outstanding = threading.Event()
        self._session_open = False
        self._lost = False
        self._estop_port: int | None = None

    @property
    def is_alive(self) -> bool:
        """True while the safety process runs."""
        return self._process is not None and self._process.is_alive()

    @property
    def estop_port(self) -> int | None:
        """The loopback port of the direct E-STOP line, or None without a ``local_token``."""
        return self._estop_port

    def is_ready(self) -> bool:
        """``EstopSignal``: running, answering and with its session to the Tesira open."""
        return self.is_alive and self._session_open and not self._lost and not self._stop.is_set()

    def start(
        self, guard: SafetyGuard, reports: EstopReports, *, start_timeout_s: float = START_TIMEOUT_S
    ) -> None:
        """Start the process and wait until its safety session is open.

        Args:
            guard: Tripped if the process is lost (decision E3); gives reports their reason.
            reports: Where E-STOP reports are published.
            start_timeout_s: How long to wait for the process to be ready.

        Raises:
            SafetyProcessError: If it is already running, or did not get ready in time.
        """
        if self._process is not None:
            msg = "the safety process is already started"
            raise SafetyProcessError(msg)
        self._guard, self._box = guard, reports
        signals_in, self._signals = self._context.Pipe(duplex=False)
        heartbeats_in, self._heartbeats = self._context.Pipe(duplex=False)
        self._reports, reports_out = self._context.Pipe(duplex=False)
        process = self._context.Process(
            target=run_safety_process,
            args=(self._config, signals_in, heartbeats_in, reports_out),
            name="clarivo-safety",
            daemon=True,
        )
        process.start()
        self._process = process
        for end in (signals_in, heartbeats_in, reports_out):
            end.close()
        self._await_ready(start_timeout_s)
        self._session_open = True
        # Registered after multiprocessing's own hook, so it runs first (atexit is LIFO).
        atexit.register(self._abandon_at_exit)
        self._threads = [
            threading.Thread(target=self._beat, name="clarivo-safety-heartbeat", daemon=True),
            threading.Thread(target=self._receive, name="clarivo-safety-reports", daemon=True),
        ]
        for thread in self._threads:
            thread.start()

    def signal(self) -> None:
        """``EstopSignal``: tell the process to mute now. Called inside ``SafetyGuard.trip()``.

        Writes ``T`` only if none is outstanding: the mutes are idempotent, and the pipe can
        then never fill, so this never blocks (review B5).

        Raises:
            SafetyProcessError: If the process was never started or is closed.
            OSError: If the pipe is broken (the process is gone).
        """
        if self._trip_outstanding.is_set():
            return
        with self._signal_lock:
            if self._signals is None:
                msg = "the safety process is not running: the Tesira mutes cannot be sent"
                raise SafetyProcessError(msg)
            self._trip_outstanding.set()
            self._signals.send_bytes(TRIP)

    def close(self) -> None:
        """Stop the process without muting anything (decision E5); repeatable.

        A trip that races this still gets its mutes: the process honours a ``T`` that follows
        the ``Q`` until the pipe end is closed (review B6).
        """
        with contextlib.suppress(ValueError):
            atexit.unregister(self._abandon_at_exit)
        self._stop.set()
        with self._signal_lock:
            if self._signals is not None:
                with contextlib.suppress(OSError):
                    self._signals.send_bytes(QUIT)
        self._shut_down()

    def _abandon_at_exit(self) -> None:
        """Exit hook: close the pipes without a ``Q`` and wait for the mutes (review B2)."""
        _LOGGER.critical("engine exiting without closing the safety process: muting the Tesira")
        self._stop.set()
        self._shut_down()

    def _shut_down(self) -> None:
        with self._signal_lock:
            for conn in (self._signals, self._heartbeats):
                if conn is not None:
                    conn.close()
            self._signals = self._heartbeats = None
        if self._process is not None:
            self._process.join(JOIN_TIMEOUT_S + QUIT_GRACE_S)
            if self._process.is_alive():
                _LOGGER.error("the safety process did not stop; killing it")
                self._process.kill()
                self._process.join(JOIN_TIMEOUT_S)
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(JOIN_TIMEOUT_S)
        if self._reports is not None:
            self._reports.close()
            self._reports = None

    def _await_ready(self, timeout_s: float) -> None:
        reports = self._reports
        if reports is None:
            msg = "the safety process is not started"
            raise SafetyProcessError(msg)
        try:
            ready = reports.poll(timeout_s)
            kind, detail = reports.recv() if ready else (None, "no answer")
        except (EOFError, OSError) as error:
            kind, detail = None, f"it exited ({error!r})"
        if kind != _READY:
            self._stop.set()
            self._shut_down()
            msg = f"the safety process did not get ready within {timeout_s:g} s: {detail}"
            raise SafetyProcessError(msg)
        self._estop_port = detail if isinstance(detail, int) else None

    def _beat(self) -> None:
        heartbeats = self._heartbeats
        # The first beat at once: the process starts its timeout when it is ready.
        while heartbeats is not None:
            try:
                heartbeats.send_bytes(HEARTBEAT)
            except OSError:
                return
            if self._stop.wait(HEARTBEAT_INTERVAL_S):
                return

    def _receive(self) -> None:
        reports, guard, box = self._reports, self._guard, self._box
        if reports is None or guard is None or box is None:
            return
        while True:
            try:
                if not reports.poll(ALIVE_TIMEOUT_S):
                    if self._stop.is_set():
                        return
                    self._lose(guard, box, PROCESS_SILENT_REASON)
                    return
                kind, detail = reports.recv()
            except (EOFError, OSError):
                if not self._stop.is_set():
                    self._lose(guard, box, PROCESS_LOST_REASON)
                return
            if kind == _REPORT and isinstance(detail, EstopReport):
                self._trip_outstanding.clear()
                if detail.reason == SIGNALLED_REASON:
                    detail = dataclasses.replace(detail, reason=guard.trip_reason or detail.reason)
                box.publish(detail)
            elif kind == _DIRECT:
                # Its mutes are on their way: the guard's signal must not ask for a second round.
                # The UI also presses through the API, and that trip may reach the guard first:
                # its T then gets a second, harmless round of mutes and a second report (review
                # S2). The pipe still cannot fill: a T is written only while none is outstanding
                # (``signal``), so at most about two are in flight with the direct line.
                self._trip_outstanding.set()
                guard.trip(DIRECT_REASON)
            elif kind == _SESSION:
                self._session_open = bool(detail)
                if not self._session_open:
                    _LOGGER.critical("E-STOP: %s; tripping", SESSION_LOST_REASON)
                    guard.trip(SESSION_LOST_REASON)

    def _lose(self, guard: SafetyGuard, box: EstopReports, reason: str) -> None:
        """The process is gone or hung: trip, and report that the Tesira may not be muted."""
        self._lost = True
        _LOGGER.critical("E-STOP: %s; tripping", reason)
        guard.trip(reason)
        now_s = estop_clock_s()
        box.publish(EstopReport(reason, now_s, None, None, (reason,)))
