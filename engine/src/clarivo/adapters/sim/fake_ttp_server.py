"""A fake Tesira TTP server on 127.0.0.1, for the safety connection (ADR-0018 "Hệ quả").

The simulated safety process talks to it over TCP exactly as to a real Tesira, so the transport
(Telnet negotiation, line framing, "+OK"/"-ERR") is tested too. It understands only the mute
command of ``adapters/tesira_ttp/commands.py`` and hands every accepted mute to ``on_mute``,
for example ``sim_dsp_mute_handler`` to mute a ``SimDsp``.

``FakeTtpServerProcess`` runs it in its own process, like a real Tesira that never waits for the
engine's GIL; the E-STOP timing test uses it.
"""

from __future__ import annotations

import contextlib
import multiprocessing
import re
import socket
import socketserver
import threading
import time
from collections.abc import Callable
from multiprocessing.connection import Connection
from typing import Final

from clarivo.adapters.sim.sim_dsp import SimDsp
from clarivo.adapters.tesira_ttp.commands import (
    ERROR_PREFIX,
    MASTER_TAG,
    MEASUREMENT_MASTER_TAG,
    OK_PREFIX,
)
from clarivo.adapters.tesira_ttp.telnet import DO, IAC, WILL, TelnetFilter
from clarivo.ports.dsp_controller import LevelPoint, LevelRole

MuteHandler = Callable[[str, int], None]

_MUTE_LINE: Final = re.compile(r"^(\S+) set mute (\d+) true$")
_KNOWN_TAGS: Final = frozenset({MASTER_TAG, MEASUREMENT_MASTER_TAG})
# Sent on connect so that every client copes with negotiation: WILL ECHO (1), DO SUPPRESS-GO-AHEAD
# (3) and a greeting line. The simulator's own choice, not a copy of a real Tesira's.
_GREETING: Final = bytes((IAC, WILL, 1, IAC, DO, 3)) + b"Clarivo fake TTP server\r\n"
_START_TIMEOUT_S: Final = 10.0
_READ_SIZE: Final = 4096


def sim_dsp_mute_handler(dsp: SimDsp) -> MuteHandler:
    """Mute ``dsp``'s block for every accepted TTP mute."""
    roles = {MASTER_TAG: LevelRole.MASTER, MEASUREMENT_MASTER_TAG: LevelRole.MEASUREMENT_MASTER}

    def handle(tag: str, _channel: int) -> None:
        dsp.mute_from_safety_connection(LevelPoint(roles[tag]))

    return handle


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, on_mute: MuteHandler | None) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.on_mute = on_mute
        self.lock = threading.Lock()
        self.received: list[tuple[str, float]] = []
        self.clients: list[socket.socket] = []


class _Handler(socketserver.BaseRequestHandler):
    server: _Server

    def handle(self) -> None:
        sock = self.request
        # Small answers in quick succession: without this, Nagle holds the second "+OK" until
        # the first is acknowledged, and delayed ACKs make that about 40 ms.
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        with self.server.lock:
            self.server.clients.append(sock)
        try:
            self._serve(sock)
        except OSError:
            return  # the client went away, or drop_sessions() closed it

    def _serve(self, sock: socket.socket) -> None:
        sock.sendall(_GREETING)
        telnet, text = TelnetFilter(), ""
        while True:
            data = sock.recv(_READ_SIZE)
            if not data:
                return
            received_s = time.perf_counter()
            plain, _ = telnet.feed(data)
            text += plain.decode("ascii", errors="replace")
            while "\n" in text:
                raw, text = text.split("\n", 1)
                line = raw.strip()
                if line:
                    sock.sendall((self._answer(line, received_s) + "\r\n").encode("ascii"))

    def _answer(self, line: str, received_s: float) -> str:
        server = self.server
        with server.lock:
            server.received.append((line, received_s))
        match = _MUTE_LINE.match(line)
        if match is None or match.group(1) not in _KNOWN_TAGS:
            return f"{ERROR_PREFIX} address not found"
        if server.on_mute is not None:
            server.on_mute(match.group(1), int(match.group(2)))
        return OK_PREFIX


class FakeTtpServer:
    """The fake server on a thread of this process."""

    def __init__(self, on_mute: MuteHandler | None = None) -> None:
        """Bind to a free port on 127.0.0.1; ``start()`` serves."""
        self._server = _Server(on_mute)
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="clarivo-fake-ttp", daemon=True
        )

    @property
    def address(self) -> tuple[str, int]:
        """Host and port to connect to."""
        host, port = self._server.server_address[:2]
        return str(host), int(port)

    @property
    def received(self) -> list[tuple[str, float]]:
        """Every command line received, with its arrival time (``estop_clock_s``)."""
        with self._server.lock:
            return list(self._server.received)

    def drop_sessions(self) -> None:
        """Close every open session, as a rebooting Tesira would; new ones are accepted."""
        with self._server.lock:
            clients, self._server.clients = self._server.clients, []
        for client in clients:
            with contextlib.suppress(OSError):
                client.shutdown(socket.SHUT_RDWR)
            client.close()

    def start(self) -> FakeTtpServer:
        """Serve on a background thread; returns self."""
        self._thread.start()
        return self

    def close(self) -> None:
        """Stop serving and close the socket."""
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()

    def __enter__(self) -> FakeTtpServer:
        return self.start()

    def __exit__(self, *_: object) -> None:
        self.close()


_RECEIVED: Final = "received"
_STOP: Final = "stop"


def _serve_in_child(conn: Connection) -> None:
    """Child process: serve, send the address, answer "received" requests, stop on request.

    Lines are kept here and sent only on request: forwarding each one would block the server
    once the pipe's buffer is full (a small socketpair on macOS).
    """
    server = FakeTtpServer().start()
    conn.send(server.address)
    try:
        with contextlib.suppress(EOFError):
            while conn.recv() == _RECEIVED:
                conn.send(server.received)
    finally:
        server.close()


class FakeTtpServerProcess:
    """The fake server in its own process: it answers without waiting for this process's GIL."""

    def __init__(self) -> None:
        """Prepare the process; ``start()`` runs it."""
        context = multiprocessing.get_context("spawn")
        self._conn, child = context.Pipe()
        self._process = context.Process(
            target=_serve_in_child, args=(child,), name="clarivo-fake-ttp", daemon=True
        )
        self._child = child
        self._address: tuple[str, int] | None = None

    @property
    def address(self) -> tuple[str, int]:
        """Host and port to connect to."""
        if self._address is None:
            msg = "the fake TTP server process is not started"
            raise RuntimeError(msg)
        return self._address

    def start(self) -> FakeTtpServerProcess:
        """Start the process and wait for its address; returns self."""
        self._process.start()
        self._child.close()
        if not self._conn.poll(_START_TIMEOUT_S):
            msg = "the fake TTP server process did not start"
            raise RuntimeError(msg)
        host, port = self._conn.recv()
        self._address = (str(host), int(port))
        return self

    def received(self) -> list[tuple[str, float]]:
        """Every command line received so far, with its arrival time (``estop_clock_s``)."""
        self._conn.send(_RECEIVED)
        return [(str(line), float(at_s)) for line, at_s in self._conn.recv()]

    def close(self) -> None:
        """Stop the process."""
        with contextlib.suppress(OSError):
            self._conn.send(_STOP)
        self._process.join(_START_TIMEOUT_S)
        if self._process.is_alive():
            self._process.kill()
        self._conn.close()

    def __enter__(self) -> FakeTtpServerProcess:
        return self.start()

    def __exit__(self, *_: object) -> None:
        self.close()
