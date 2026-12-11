"""The safety process (ADR-0018): the only sender of the two E-STOP mutes.

A separate OS process shares no GIL with measuring, analysis or the API, so the 100 ms budget of
ADR-0016/0017 holds however busy the engine is. It keeps the TTP safety connection open and waits
on two one-way pipes from the engine:

- **signals**: ``SafetyGuard.trip()`` writes ``T`` (``EstopSignal``, ADR-0018 §2); a clean
  shutdown writes ``Q``.
- **heartbeats**: ``H`` every ``HEARTBEAT_INTERVAL_S`` from a thread of the engine.

It sends both mutes (``send_mutes``, ADR-0017 order, decision P2 retries) when

1. a ``T`` arrives;
2. either pipe closes without a ``Q`` (the engine exited or crashed), ADR-0018 §3;
3. no heartbeat came for ``HEARTBEAT_TIMEOUT_S`` (the engine hangs), ADR-0018 §3, decision E1.

After 2 or 3 it reports and exits (decision E2): the engine must start a new one. Reports go back
on a third pipe; the engine trips its guard if that pipe closes (decision E3). A clean ``close()``
mutes nothing: the room's voice lift keeps running when Clarivo is closed.

The two pipes are separate so that ``trip()`` never waits for a lock the heartbeat thread holds
while it waits for the GIL. Processes are started with ``spawn`` on every OS (macOS, Windows);
a frozen app must call ``multiprocessing.freeze_support()`` first (ADR-0003, Phase 7).
"""

from __future__ import annotations

import contextlib
import dataclasses
import logging
import multiprocessing
import threading
import time
from dataclasses import dataclass
from multiprocessing.connection import Connection, wait
from typing import Final

from clarivo.adapters.tesira_ttp.safety_connection import TTP_TELNET_PORT, TesiraSafetyConnection
from clarivo.application.estop import (
    MUTE_RETRY_INTERVAL_S,
    EstopReport,
    EstopReports,
    send_mutes,
)
from clarivo.application.safety import SafetyGuard
from clarivo.ports.errors import DeviceConnectionError

_LOGGER = logging.getLogger(__name__)

# Decision E1 (ADR-0018 §3): a heartbeat every 100 ms; three missed mute.
HEARTBEAT_INTERVAL_S: Final = 0.100
MISSED_HEARTBEATS: Final = 3
HEARTBEAT_TIMEOUT_S: Final = HEARTBEAT_INTERVAL_S * MISSED_HEARTBEATS
# Starting the process and opening the safety session; a Tesira on the LAN answers far sooner.
START_TIMEOUT_S: Final = 10.0
CONNECT_TIMEOUT_S: Final = 2.0
# How long close() waits for the process and the engine's threads.
JOIN_TIMEOUT_S: Final = 2.0

TRIP: Final = b"T"
QUIT: Final = b"Q"
HEARTBEAT: Final = b"H"

# Reasons the safety process gives; a signalled trip takes the guard's own reason in the engine.
SIGNALLED_REASON: Final = "E-STOP"
ENGINE_LOST_REASON: Final = "engine lost: its pipe to the safety process closed"
ENGINE_SILENT_REASON: Final = "engine lost: no heartbeat"
PROCESS_LOST_REASON: Final = "safety process lost"

_READY: Final = "ready"
_FAILED: Final = "failed"
_REPORT: Final = "report"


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
    """

    host: str
    port: int = TTP_TELNET_PORT
    heartbeat_timeout_s: float = HEARTBEAT_TIMEOUT_S
    retry_interval_s: float = MUTE_RETRY_INTERVAL_S


def run_safety_process(
    config: SafetyProcessConfig, signals: Connection, heartbeats: Connection, reports: Connection
) -> None:
    """Entry point of the safety process (see the module docstring)."""
    connection = TesiraSafetyConnection(config.host, config.port)
    try:
        connection.connect(CONNECT_TIMEOUT_S)
    except DeviceConnectionError as error:
        reports.send((_FAILED, str(error)))
        return
    reports.send((_READY, None))
    try:
        _serve(config, connection, signals, heartbeats, reports)
    finally:
        connection.close()


def _serve(
    config: SafetyProcessConfig,
    connection: TesiraSafetyConnection,
    signals: Connection,
    heartbeats: Connection,
    reports: Connection,
) -> None:
    def mute(reason: str) -> None:
        report = send_mutes(connection, reason=reason, retry_interval_s=config.retry_interval_s)
        with contextlib.suppress(OSError):
            reports.send((_REPORT, report))

    last_heartbeat_s = time.monotonic()
    while True:
        left_s = last_heartbeat_s + config.heartbeat_timeout_s - time.monotonic()
        ready = wait([signals, heartbeats], timeout=max(left_s, 0.0))
        if not ready:
            mute(ENGINE_SILENT_REASON)
            return
        try:
            if heartbeats in ready:
                _drain(heartbeats)
                last_heartbeat_s = time.monotonic()
            received = _drain(signals) if signals in ready else []
        except (EOFError, OSError):
            mute(ENGINE_LOST_REASON)
            return
        if TRIP in received:
            mute(SIGNALLED_REASON)
        if QUIT in received:
            return


def _drain(conn: Connection) -> list[bytes]:
    """Every message waiting on ``conn``: trips that arrive together get one round of mutes."""
    messages = [conn.recv_bytes()]
    while conn.poll():
        messages.append(conn.recv_bytes())
    return messages


class SafetyProcess:
    """The engine's side of the safety process: ``EstopSignal``, heartbeats and reports."""

    def __init__(self, config: SafetyProcessConfig) -> None:
        """Prepare the process; ``start()`` runs it."""
        self._config = config
        self._context = multiprocessing.get_context("spawn")
        self._process: multiprocessing.process.BaseProcess | None = None
        self._signals: Connection | None = None
        self._heartbeats: Connection | None = None
        self._reports: Connection | None = None
        self._signal_lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._guard: SafetyGuard | None = None
        self._box: EstopReports | None = None

    @property
    def is_alive(self) -> bool:
        """True while the safety process runs; sound is allowed only then (ADR-0018)."""
        return self._process is not None and self._process.is_alive()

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
        self._threads = [
            threading.Thread(target=self._beat, name="clarivo-safety-heartbeat", daemon=True),
            threading.Thread(target=self._receive, name="clarivo-safety-reports", daemon=True),
        ]
        for thread in self._threads:
            thread.start()

    def signal(self) -> None:
        """``EstopSignal``: tell the process to mute now. Called inside ``SafetyGuard.trip()``.

        Raises:
            SafetyProcessError: If the process was never started or is closed.
            OSError: If the pipe is broken (the process is gone).
        """
        with self._signal_lock:
            if self._signals is None:
                msg = "the safety process is not running: the Tesira mutes cannot be sent"
                raise SafetyProcessError(msg)
            self._signals.send_bytes(TRIP)

    def close(self) -> None:
        """Stop the process without muting anything; repeatable."""
        self._stop.set()
        with self._signal_lock:
            if self._signals is not None:
                with contextlib.suppress(OSError):
                    self._signals.send_bytes(QUIT)
        if self._process is not None:
            self._process.join(JOIN_TIMEOUT_S)
            if self._process.is_alive():
                _LOGGER.error("the safety process did not stop; killing it")
                self._process.kill()
                self._process.join(JOIN_TIMEOUT_S)
        with self._signal_lock:
            for conn in (self._signals, self._heartbeats):
                if conn is not None:
                    conn.close()
            self._signals = self._heartbeats = None
        for thread in self._threads:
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
            self.close()
            msg = f"the safety process did not get ready within {timeout_s:g} s: {detail}"
            raise SafetyProcessError(msg)

    def _beat(self) -> None:
        heartbeats = self._heartbeats
        while heartbeats is not None and not self._stop.wait(HEARTBEAT_INTERVAL_S):
            try:
                heartbeats.send_bytes(HEARTBEAT)
            except OSError:
                return

    def _receive(self) -> None:
        reports, guard, box = self._reports, self._guard, self._box
        if reports is None or guard is None or box is None:
            return
        while True:
            try:
                kind, report = reports.recv()
            except (EOFError, OSError):
                if not self._stop.is_set():
                    _LOGGER.critical("E-STOP: %s; tripping", PROCESS_LOST_REASON)
                    guard.trip(PROCESS_LOST_REASON)
                return
            if kind == _REPORT and isinstance(report, EstopReport):
                if report.reason == SIGNALLED_REASON:
                    report = dataclasses.replace(report, reason=guard.trip_reason or report.reason)
                box.publish(report)
