"""The UI's direct E-STOP line into the safety process (ADR-0018, decision of 2026-12-13).

Through the API, a press waits for the engine's GIL: 14-96 ms with three busy analysis threads
(task 3.2), against a 50 ms budget. So the safety process, which shares no GIL with the
engine, also listens on its own loopback WebSocket. The laptop UI keeps a connection open and
sends each press both here and to the API; the Tesira mutes then leave within the 100 ms budget
however busy the engine is. The engine still trips its own guard (the process tells it), so
its audio goes silent too. iPads press through the API; their Wi-Fi gives no budget anyway.

Messages are JSON-RPC 2.0, like the API: first ``auth.local`` with the laptop's token, then
``estop.trip`` (parameters ignored). Nothing else is accepted. Frames are never logged: they
carry the token.

Runs in the safety process: the WebSocket server has its own threads and wakes the safety loop
by writing to a socket pair the loop waits on.
"""

from __future__ import annotations

import contextlib
import hmac
import json
import logging
import socket
import threading
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from websockets.sync.server import Server, ServerConnection

_LOGGER = logging.getLogger(__name__)
# websockets logs frame contents at DEBUG; frames carry the token (CLAUDE.md §6).
_WIRE_LOGGER = logging.getLogger(f"{__name__}.wire")
_WIRE_LOGGER.setLevel(logging.INFO)

HOST: Final = "127.0.0.1"
# A press is a few dozen bytes; anything much larger is not from the UI.
MAX_MESSAGE_BYTES: Final = 4096
# The UI logs in right after connecting.
AUTH_TIMEOUT_S: Final = 5.0
# A UI that vanished must not hold up the safety process's shutdown (websockets waits 10 s).
CLOSE_TIMEOUT_S: Final = 1.0
WAKE: Final = b"T"

# JSON-RPC 2.0 §5.1 and the API's own codes (``clarivo.api.rpc``; adapters may not import it).
_PARSE_ERROR: Final = -32700
_METHOD_NOT_FOUND: Final = -32601
_NOT_AUTHENTICATED: Final = -32001


class DirectEstop:
    """Loopback WebSocket for E-STOP presses; each press writes ``WAKE`` to ``wake``."""

    def __init__(self, token: str, port: int, wake: socket.socket) -> None:
        """Prepare the listener.

        Args:
            token: The laptop's token, shared with its UI.
            port: Loopback port; 0 picks a free one.
            wake: Written to on each press; the safety loop waits on its peer.
        """
        self._token = token.encode("utf-8")
        self._port = port
        self._wake = wake
        self._wake_lock = threading.Lock()
        self._server: Server | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> int:
        """Start listening; returns the port.

        Raises:
            OSError: If the port cannot be opened.
        """
        from websockets.sync.server import serve  # noqa: PLC0415 - only the safety process needs it

        server = serve(
            self._serve,
            HOST,
            self._port,
            max_size=MAX_MESSAGE_BYTES,
            close_timeout=CLOSE_TIMEOUT_S,
            logger=_WIRE_LOGGER,
        )
        self._server = server
        self._thread = threading.Thread(
            target=server.serve_forever, name="clarivo-direct-estop", daemon=True
        )
        self._thread.start()
        port = int(server.socket.getsockname()[1])
        _LOGGER.info("direct E-STOP listening on %s:%d", HOST, port)
        return port

    def close(self) -> None:
        """Stop listening."""
        if self._server is not None:
            self._server.shutdown()
        if self._thread is not None:
            self._thread.join(AUTH_TIMEOUT_S)

    def _serve(self, ws: ServerConnection) -> None:
        from websockets.exceptions import ConnectionClosed  # noqa: PLC0415 - see start()

        # A UI that reloads or quits just drops the connection; that is not an error (S6).
        with contextlib.suppress(ConnectionClosed, TimeoutError):
            self._talk(ws)

    def _talk(self, ws: ServerConnection) -> None:
        first = ws.recv(timeout=AUTH_TIMEOUT_S)
        login = _load(first)
        if login is None or not self._is_login(login):
            ws.send(_error(_id(login), _NOT_AUTHENTICATED, "log in with the laptop's token"))
            return
        ws.send(_result(_id(login), {}))
        for raw in ws:
            message = _load(raw)
            if message is None:
                ws.send(_error(None, _PARSE_ERROR, "not a JSON-RPC request"))
            elif message.get("method") == "estop.trip":
                self._press()
                ws.send(_result(_id(message), {"tripped": True}))
            else:
                ws.send(_error(_id(message), _METHOD_NOT_FOUND, "only estop.trip is accepted"))

    def _is_login(self, message: dict[str, object]) -> bool:
        params = message.get("params")
        token = params.get("token") if isinstance(params, dict) else None
        return (
            message.get("method") == "auth.local"
            and isinstance(token, str)
            and hmac.compare_digest(token.encode("utf-8", "surrogatepass"), self._token)
        )

    def _press(self) -> None:
        with self._wake_lock, contextlib.suppress(BlockingIOError):
            # Non-blocking: when the buffer is full, a press is already waiting.
            self._wake.send(WAKE)


def _load(raw: str | bytes) -> dict[str, object] | None:
    try:
        message = json.loads(raw)
    except ValueError:
        return None
    return message if isinstance(message, dict) else None


def _id(message: dict[str, object] | None) -> object:
    value = None if message is None else message.get("id")
    return value if isinstance(value, int | str) and not isinstance(value, bool) else None


def _result(request_id: object, result: dict[str, object]) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": request_id, "result": result})


def _error(request_id: object, code: int, message: str) -> str:
    error = {"code": code, "message": message}
    return json.dumps({"jsonrpc": "2.0", "id": request_id, "error": error})
