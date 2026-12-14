"""The UI API: JSON-RPC 2.0 over WebSocket on asyncio (task 3.2, ADR-0016, CLAUDE.md §6).

- **Listening.** On ``127.0.0.1`` only. LAN mode, switched on from the laptop, opens a second
  listener for iPads; switching it off closes that listener and every iPad connection.
- **Login.** The first message of a connection logs it in: ``auth.local`` with the shell's
  token on loopback, ``auth.pair`` (PIN) or ``auth.resume`` (device token) on the LAN
  listener. Anything else, a wrong secret or silence for ``auth_timeout_s`` closes it.
- **E-STOP.** ``estop.trip`` is handled the moment its message is read, on the event loop:
  ``SafetyGuard.trip()`` sets a flag and writes to the safety process's pipe, so it never
  waits. It trips even if its parameters are malformed. Every other method runs in a worker
  thread, so the loop is always free to read the next message.
- **Workers.** A method's code may block; it gets a ``CancelToken`` and a progress callback.
  ``request.cancel``, a dropped connection and the server closing cancel it; a lost
  connection must stop a measurement (CLAUDE.md §6), and the use case then restores the safe
  state.
- **Access.** An iPad may call only ``Access.REMOTE`` methods.
- **Secrets.** Parameters are never logged, so PINs and tokens cannot reach the log.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import itertools
import json
import logging
import unicodedata
from collections.abc import Callable, Coroutine, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Final

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from clarivo.api import catalog
from clarivo.api.methods import Access, CallContext, ClientKind, Empty, Method, MethodSpec
from clarivo.api.pairing import MAX_REMOTE_DEVICES, Pairing, PairingError
from clarivo.api.rpc import (
    CANCELLED,
    FAILED,
    FORBIDDEN,
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    NOT_AUTHENTICATED,
    UNAVAILABLE,
    Request,
    RequestId,
    RpcError,
    error_message,
    notification,
    parse_request,
    result_message,
)
from clarivo.application.errors import ApplicationError, SerializationError
from clarivo.application.estop import EstopReport, EstopReports
from clarivo.application.safety import SafetyGuard
from clarivo.application.serialization import JsonObject, from_json, to_json
from clarivo.domain.errors import DomainError
from clarivo.ports.cancellation import CancelToken, Progress
from clarivo.ports.errors import OperationCancelledError, PortError

_LOGGER = logging.getLogger(__name__)
# The websockets library logs frame contents at DEBUG, and frames carry PINs and tokens
# (CLAUDE.md §6). Its logger for this server is held at INFO, whatever the app's level.
_WIRE_LOGGER = logging.getLogger(f"{__name__}.wire")
_WIRE_LOGGER.setLevel(logging.INFO)

LOCAL_HOST: Final = "127.0.0.1"
# Every interface: an iPad reaches the laptop over whichever network it is on.
LAN_HOST: Final = "0.0.0.0"
# A connection must log in within this time.
AUTH_TIMEOUT_S: Final = 5.0
# A project of a few rooms is a few hundred kB of JSON; 8 MiB leaves room and bounds memory.
MAX_MESSAGE_BYTES: Final = 8 * 1024 * 1024
# A lost iPad (Wi-Fi gone) is noticed within about ping interval + timeout, so a measurement it
# started stops within ~10 s (CLAUDE.md §6).
PING_INTERVAL_S: Final = 5.0
PING_TIMEOUT_S: Final = 5.0
# Worker threads; one measurement at a time is the use cases' rule, the rest are short.
DEFAULT_WORKERS: Final = 4
# Limits against a misbehaving client (review S1). An iPad sends small requests only.
MAX_LAN_MESSAGE_BYTES: Final = 64 * 1024
MAX_LAN_QUEUE: Final = 4
MAX_LOCAL_CONNECTIONS: Final = 8
MAX_LAN_CONNECTIONS: Final = MAX_REMOTE_DEVICES + 2  # room for a reconnect overlapping the old one
MAX_PENDING_PER_CONNECTION: Final = 16
# Connections still logging in have their own, smaller cap, so they can never fill the places
# of logged-in devices (and their E-STOP) (re-review item 2).
MAX_LOCAL_LOGINS: Final = 4
MAX_LAN_LOGINS: Final = 2
# Answers a client has not read yet; past this it is not reading and is dropped (item 1).
MAX_UNSENT_PER_CONNECTION: Final = 256
# Waiting for a closing handshake from a client gone off Wi-Fi (websockets' default is 10 s).
CLOSE_TIMEOUT_S: Final = 1.0
# A trip reason is shown and logged; a longer one is cut.
_MAX_REASON_CHARACTERS: Final = 120
_DEFAULT_REASON: Final = "operator"
# WebSocket close codes (RFC 6455 §7.4.1, IANA registry): policy violation, try again later.
_POLICY_VIOLATION: Final = 1008
_TRY_AGAIN_LATER: Final = 1013
# Control and format characters, removed from a trip reason before it is logged (review S4).
_HIDDEN_CATEGORIES: Final = frozenset({"Cc", "Cf"})
# How much of an unknown method name an error repeats.
_MAX_ECHOED_CHARACTERS: Final = 64

type _Builtin = Callable[[_Connection, Any], Any]


@dataclass(eq=False)
class _Connection:
    ws: ServerConnection
    on_lan: bool
    kind: ClientKind | None = None
    device_id: str | None = None
    device_name: str = ""
    pending: dict[str, CancelToken] = field(default_factory=dict)
    unsent: int = 0
    closing: bool = False

    @property
    def who(self) -> str:
        return "laptop" if self.kind is ClientKind.LOCAL else f"iPad {self.device_name}"


@dataclass(frozen=True, slots=True, eq=False)
class _Job:
    connection: _Connection
    request: Request
    method: Method[Any, Any]
    params: object
    token: CancelToken
    key: str


class ApiServer:
    """WebSocket JSON-RPC server for the laptop UI and paired iPads."""

    def __init__(
        self,
        *,
        guard: SafetyGuard,
        pairing: Pairing,
        reports: EstopReports | None = None,
        methods: Sequence[Method[Any, Any]] = (),
        local_port: int = 0,
        lan_host: str = LAN_HOST,
        lan_port: int = 0,
        workers: int = DEFAULT_WORKERS,
        auth_timeout_s: float = AUTH_TIMEOUT_S,
        estop_port: int | None = None,
    ) -> None:
        """Prepare the server; :meth:`start` opens the loopback listener.

        Args:
            guard: The session's ``SafetyGuard``; ``estop.trip`` trips it.
            pairing: The laptop token and LAN pairing.
            reports: E-STOP reports to forward as ``estop.report``; None for none.
            methods: The use case methods.
            local_port: Loopback port; 0 picks a free one (see :attr:`local_port`).
            lan_host: Interface of the LAN listener.
            lan_port: LAN port; 0 picks a free one.
            workers: Worker threads.
            auth_timeout_s: Time a new connection has to log in.
            estop_port: The safety process's direct E-STOP port, for ``server.info``.

        Raises:
            ValueError: If two methods share a name.
        """
        self._guard = guard
        self._pairing = pairing
        self._reports = reports
        self._local_port = local_port
        self._lan_host = lan_host
        self._lan_port = lan_port
        self._auth_timeout_s = auth_timeout_s
        self._estop_port = estop_port
        self._workers = workers
        self._methods: dict[str, Method[Any, Any]] = {}
        for method in methods:
            name = method.spec.name
            if name in self._methods or any(s.name == name for s in catalog.SERVER_METHODS):
                msg = f"two methods are named {name}"
                raise ValueError(msg)
            self._methods[name] = method
        self._builtins: dict[str, tuple[MethodSpec[Any, Any], _Builtin]] = {
            catalog.ESTOP_STATUS.name: (catalog.ESTOP_STATUS, self._estop_status),
            catalog.REQUEST_CANCEL.name: (catalog.REQUEST_CANCEL, self._cancel),
            catalog.SERVER_INFO.name: (catalog.SERVER_INFO, self._server_info),
            catalog.LAN_ENABLE.name: (catalog.LAN_ENABLE, self._lan_enable),
            catalog.LAN_DISABLE.name: (catalog.LAN_DISABLE, self._lan_disable),
            catalog.LAN_STATUS.name: (catalog.LAN_STATUS, self._lan_status),
            catalog.LAN_REVOKE.name: (catalog.LAN_REVOKE, self._lan_revoke),
        }
        self._executor: ThreadPoolExecutor | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._local: Server | None = None
        self._lan: Server | None = None
        self._connections: set[_Connection] = set()
        self._tasks: set[asyncio.Task[object]] = set()
        self._job_numbers = itertools.count(1)
        self._lan_lock = asyncio.Lock()
        self._unsubscribe: Callable[[], None] | None = None

    # ------------------------------------------------------------------------ lifecycle

    @property
    def local_host(self) -> str:
        """The loopback address the server listens on."""
        return LOCAL_HOST

    @property
    def local_port(self) -> int:
        """The loopback port.

        Raises:
            RuntimeError: Before :meth:`start`.
        """
        if self._local is None:
            raise RuntimeError("the server is not started")
        return _port(self._local)

    @property
    def lan_port(self) -> int | None:
        """The LAN port while LAN mode is on, else None."""
        return None if self._lan is None else _port(self._lan)

    async def start(self) -> None:
        """Open the loopback listener and start forwarding E-STOP reports."""
        self._loop = asyncio.get_running_loop()
        self._executor = ThreadPoolExecutor(self._workers, thread_name_prefix="clarivo-api")
        self._local = await self._listen(LOCAL_HOST, self._local_port, on_lan=False)
        if self._reports is not None:
            self._unsubscribe = self._reports.add_listener(self.publish_estop_report)
        _LOGGER.info("API listening on %s:%d", LOCAL_HOST, self.local_port)

    async def close(self) -> None:
        """Cancel every running request, close every connection and listener. Idempotent."""
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        for connection in list(self._connections):
            _cancel_all(connection, "the API server is closing")
        for server in (self._lan, self._local):
            if server is not None:
                server.close()
                await server.wait_closed()
        self._lan = None
        current = asyncio.current_task()
        pending = [t for t in self._tasks if t is not current]
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        if self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)

    async def serve_forever(self) -> None:
        """Start, then serve until cancelled."""
        await self.start()
        try:
            await asyncio.Future()
        finally:
            await self.close()

    def publish_estop_report(self, report: EstopReport) -> None:
        """Send ``estop.report`` to every logged-in client. Call from any thread."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        note = catalog.EstopReportNote(
            reason=report.reason,
            confirmed=report.confirmed,
            voice_lift_muted=report.voice_lift_muted_at_s is not None,
            measurement_muted=report.measurement_muted_at_s is not None,
            errors=report.errors,
        )
        text = notification("estop.report", _object(to_json(note)))
        loop.call_soon_threadsafe(self._broadcast, text)

    async def _listen(self, host: str, port: int, *, on_lan: bool) -> Server:
        return await serve(
            functools.partial(self._serve, on_lan=on_lan),
            host,
            port,
            max_size=MAX_LAN_MESSAGE_BYTES if on_lan else MAX_MESSAGE_BYTES,
            max_queue=MAX_LAN_QUEUE if on_lan else None,
            ping_interval=PING_INTERVAL_S,
            ping_timeout=PING_TIMEOUT_S,
            close_timeout=CLOSE_TIMEOUT_S,
            logger=_WIRE_LOGGER,
        )

    # ----------------------------------------------------------------------- connections

    async def _serve(self, ws: ServerConnection, *, on_lan: bool) -> None:
        connection = _Connection(ws, on_lan)
        cap = MAX_LAN_LOGINS if on_lan else MAX_LOCAL_LOGINS
        logging_in = (c for c in self._connections if c.on_lan == on_lan and c.kind is None)
        if sum(1 for _ in logging_in) >= cap:
            await ws.close(_TRY_AGAIN_LATER, "too many connections")
            return
        self._connections.add(connection)
        try:
            if not await self._log_in(connection):
                await ws.close(_POLICY_VIOLATION, "not logged in")
                return
            async for message in ws:
                await self._receive(connection, message)
        except ConnectionClosed:
            pass
        finally:
            self._connections.discard(connection)
            _cancel_all(connection, "the connection was lost")
            if connection.kind is not None:
                _LOGGER.info("%s disconnected", connection.who)

    async def _log_in(self, connection: _Connection) -> bool:
        try:
            message = await asyncio.wait_for(connection.ws.recv(), self._auth_timeout_s)
        except TimeoutError:
            return False
        if not isinstance(message, str):
            return False
        try:
            request = parse_request(message)
        except RpcError as error:
            await self._send(connection, error_message(error.request_id, error.code, error.message))
            return False
        try:
            result = self._authenticate(connection, request)
        except RpcError as error:
            text = error_message(request.request_id, error.code, error.message)
            await self._send(connection, text)
            return False
        if request.request_id is not None:
            await self._send(connection, result_message(request.request_id, to_json(result)))
        return True

    def _authenticate(self, connection: _Connection, request: Request) -> object:
        """Log the connection in, or raise ``NOT_AUTHENTICATED`` with a message free of secrets."""
        name = request.method
        cap = MAX_LAN_CONNECTIONS if connection.on_lan else MAX_LOCAL_CONNECTIONS
        logged_in = (c for c in self._connections if c.on_lan == connection.on_lan and c.kind)
        if sum(1 for _ in logged_in) >= cap:
            raise RpcError(UNAVAILABLE, "too many connections; close another one first")
        if connection.on_lan and name == catalog.AUTH_PAIR.name:
            pair = _params(catalog.AUTH_PAIR, request)
            device, token = _paired(lambda: self._pairing.pair(pair.pin, pair.device_name))
            self._logged_in(connection, ClientKind.REMOTE, device.device_id, device.name)
            return catalog.PairResult(device_id=device.device_id, token=token)
        if connection.on_lan and name == catalog.AUTH_RESUME.name:
            resume = _params(catalog.AUTH_RESUME, request)
            device = _paired(lambda: self._pairing.resume(resume.token))
            self._logged_in(connection, ClientKind.REMOTE, device.device_id, device.name)
            return catalog.DeviceInfo(device_id=device.device_id, name=device.name)
        if not connection.on_lan and name == catalog.AUTH_LOCAL.name:
            login = _params(catalog.AUTH_LOCAL, request)
            if not self._pairing.check_local(login.token):
                raise RpcError(NOT_AUTHENTICATED, "wrong token", request.request_id)
            self._logged_in(connection, ClientKind.LOCAL, None, "")
            return Empty()
        raise RpcError(NOT_AUTHENTICATED, "log in first", request.request_id)

    def _logged_in(
        self, connection: _Connection, kind: ClientKind, device_id: str | None, name: str
    ) -> None:
        connection.kind = kind
        connection.device_id = device_id
        connection.device_name = name
        _LOGGER.info("%s connected", connection.who)

    # -------------------------------------------------------------------------- requests

    async def _receive(self, connection: _Connection, message: str | bytes) -> None:
        """Read one message; never awaits other work (ADR-0016, review B2).

        So the next message, maybe an E-STOP, is read at once: a trip is done here, everything
        else in a task.
        """
        if not isinstance(message, str):
            self._reply(connection, error_message(None, INVALID_REQUEST, "text only"))
            return
        try:
            request = parse_request(message)
        except RpcError as error:
            if _names_estop(message):
                # Fail safe: a press with a broken envelope still stops (review B4). It is
                # answered (with the id if readable, else null) unless it was a notification.
                state = self._trip(connection, None)
                if _has_id(message):
                    self._reply(connection, result_message(error.request_id, to_json(state)))
                return
            self._reply(connection, error_message(error.request_id, error.code, error.message))
            return
        if request.method == catalog.ESTOP_TRIP.name:
            # First, before looking at anything else (ADR-0016).
            state = self._trip(connection, request.params.get("reason"))
            if request.request_id is not None:
                self._reply(connection, _result(request.request_id, state))
            return
        if request.method == catalog.ESTOP_RESET.name:
            # In order with trips: a reset run later could clear a trip read after it (B2).
            self._reset_now(connection, request)
            return
        if self._admit(connection):
            self._spawn(self._handled(connection, request))

    def _reset_now(self, connection: _Connection, request: Request) -> None:
        try:
            if connection.kind is not ClientKind.LOCAL:
                raise RpcError(FORBIDDEN, "estop.reset is for the laptop only")
            params = _params(catalog.ESTOP_RESET, request)
            text = _result_or_none(request.request_id, self._estop_reset(connection, params))
        except RpcError as error:
            text = _error(request.request_id, error.code, error.message)
        except (ApplicationError, PortError, DomainError) as error:
            text = _error(request.request_id, FAILED, str(error))
        except Exception:  # reason: a failing reset must not close the connection
            _LOGGER.exception("estop.reset failed")
            text = _error(request.request_id, INTERNAL_ERROR, "internal error; see the engine log")
        if text is not None:
            self._reply(connection, text)

    async def _handled(self, connection: _Connection, request: Request) -> None:
        try:
            await self._handle(connection, request)
        finally:
            connection.unsent -= 1

    async def _handle(self, connection: _Connection, request: Request) -> None:
        """Run one request; every failure is answered, none closes the connection (B1)."""
        try:
            await self._dispatch(connection, request)
        except RpcError as error:
            text = _error(request.request_id, error.code, error.message)
        except (ApplicationError, PortError, DomainError) as error:
            text = _error(request.request_id, FAILED, str(error))
        except Exception:  # reason: one failing call must not stop the connection
            _LOGGER.exception("%s failed", request.method)
            text = _error(request.request_id, INTERNAL_ERROR, "internal error; see the engine log")
        else:
            return
        if text is not None:
            await self._send(connection, text)

    async def _dispatch(self, connection: _Connection, request: Request) -> None:
        name = request.method
        builtin = self._builtins.get(name)
        method = self._methods.get(name)
        spec = builtin[0] if builtin is not None else None
        spec = method.spec if method is not None else spec
        if name in {s.name for s in catalog.SERVER_METHODS if s.access is Access.AUTHENTICATION}:
            raise RpcError(INVALID_REQUEST, "this connection is already logged in")
        if spec is None:
            raise RpcError(METHOD_NOT_FOUND, f"no method {name[:_MAX_ECHOED_CHARACTERS]}")
        if spec.access is not Access.REMOTE and connection.kind is not ClientKind.LOCAL:
            raise RpcError(FORBIDDEN, f"{name} is for the laptop only")
        params = _params(spec, request)
        if builtin is not None:
            result = builtin[1](connection, params)
            if asyncio.iscoroutine(result):
                result = await result
            await self._answer(connection, request.request_id, result)
            return
        assert method is not None
        self._start_worker(connection, request, method, params)

    def _start_worker(
        self, connection: _Connection, request: Request, method: Method[Any, Any], params: object
    ) -> None:
        if len(connection.pending) >= MAX_PENDING_PER_CONNECTION:
            msg = f"at most {MAX_PENDING_PER_CONNECTION} requests may run at once"
            raise RpcError(INVALID_REQUEST, msg)
        if request.request_id is None:
            # Tracked too, so a dropped connection cancels it (review B3); nobody can name it.
            key = f"\x00{next(self._job_numbers)}"
        else:
            key = str(request.request_id)
            if key in connection.pending:
                msg = f"request {key} is still running"
                raise RpcError(INVALID_REQUEST, msg)
        token = CancelToken()
        connection.pending[key] = token
        self._spawn(self._work(_Job(connection, request, method, params, token, key)))

    async def _work(self, job: _Job) -> None:
        connection, request, method, key = job.connection, job.request, job.method, job.key
        loop = asyncio.get_running_loop()

        def progress(update: Progress) -> None:
            if request.request_id is None or loop.is_closed():
                return
            note = catalog.ProgressNote(str(request.request_id), update.fraction, update.message)
            text = notification("progress", _object(to_json(note)))
            with contextlib.suppress(RuntimeError):  # the loop closed meanwhile (review S8)
                loop.call_soon_threadsafe(self._send_soon, connection, text)

        context = CallContext(job.token, progress, _kind(connection), connection.device_id)
        try:
            result = await loop.run_in_executor(self._executor, method.handler, job.params, context)
            text = None if request.request_id is None else _result(request.request_id, result)
        except OperationCancelledError as error:
            text = _error(request.request_id, CANCELLED, str(error))
        except (ApplicationError, PortError, DomainError) as error:
            text = _error(request.request_id, FAILED, str(error))
        except Exception:  # reason: one failing use case must not stop the server
            _LOGGER.exception("%s failed", method.spec.name)
            text = _error(request.request_id, INTERNAL_ERROR, "internal error; see the engine log")
        finally:
            connection.pending.pop(key, None)
        if text is not None:
            await self._send(connection, text)

    async def _answer(
        self, connection: _Connection, request_id: RequestId | None, result: object
    ) -> None:
        if request_id is not None:
            await self._send(connection, _result(request_id, result))

    # ------------------------------------------------------------------- built-in methods

    def _trip(self, connection: _Connection, reason: object) -> catalog.EstopState:
        text = _clean_reason(reason)
        self._guard.trip(f"E-STOP from the {connection.who}: {text}")
        return self._estop_status(connection, Empty())

    def _estop_status(self, _: _Connection, __: Empty) -> catalog.EstopState:
        return catalog.EstopState(tripped=self._guard.is_tripped(), reason=self._guard.trip_reason)

    def _estop_reset(self, connection: _Connection, params: Empty) -> catalog.EstopState:
        # Quick: a flag and the safety process's state, no I/O.
        self._guard.reset()
        return self._estop_status(connection, params)

    def _cancel(self, connection: _Connection, params: catalog.CancelRequest) -> Empty:
        token = connection.pending.get(params.request_id)
        if token is None:
            msg = f"no running request {params.request_id}"
            raise RpcError(FAILED, msg)
        token.cancel(f"cancelled by the {connection.who}")
        return Empty()

    def _server_info(self, _: _Connection, __: Empty) -> catalog.ServerInfo:
        return catalog.ServerInfo(estop_port=self._estop_port)

    async def _lan_enable(self, _: _Connection, __: Empty) -> catalog.LanStatus:
        async with self._lan_lock:  # LAN calls run as tasks; never two at once (re-review N1)
            return await self._lan_enable_locked()

    async def _lan_enable_locked(self) -> catalog.LanStatus:
        self._pairing.enable_lan()
        if self._lan is None:
            try:
                self._lan = await self._listen(self._lan_host, self._lan_port, on_lan=True)
            except OSError as error:
                self._pairing.disable_lan()
                msg = f"cannot open the LAN port {self._lan_port}: {error}"
                raise RpcError(FAILED, msg) from error
            _LOGGER.info("LAN listener on %s:%d", self._lan_host, self.lan_port)
        return self._lan_state()

    async def _lan_disable(self, _: _Connection, __: Empty) -> catalog.LanStatus:
        async with self._lan_lock:
            self._pairing.disable_lan()
            if self._lan is not None:
                server, self._lan = self._lan, None
                server.close()  # stops listening and closes the connections it accepted
                self._spawn(server.wait_closed())
            # Every LAN connection, whatever listener took it: none may outlive LAN mode.
            for connection in list(self._connections):
                if connection.on_lan:
                    self._spawn(connection.ws.close(_POLICY_VIOLATION, "LAN mode is off"))
            return self._lan_state()

    def _lan_status(self, _: _Connection, __: Empty) -> catalog.LanStatus:
        return self._lan_state()

    async def _lan_revoke(self, _: _Connection, params: catalog.RevokeRequest) -> catalog.LanStatus:
        async with self._lan_lock:
            _paired(lambda: self._pairing.revoke(params.device_id), code=FAILED)
            for connection in list(self._connections):
                if connection.device_id == params.device_id:
                    self._spawn(connection.ws.close(_POLICY_VIOLATION, "unpaired"))
            return self._lan_state()

    def _lan_state(self) -> catalog.LanStatus:
        devices = tuple(
            catalog.DeviceInfo(device_id=d.device_id, name=d.name) for d in self._pairing.devices()
        )
        return catalog.LanStatus(
            enabled=self._pairing.lan_enabled,
            pin=self._pairing.pin,
            port=self.lan_port,
            devices=devices,
        )

    # --------------------------------------------------------------------------- sending

    async def _send(self, connection: _Connection, text: str) -> None:
        with contextlib.suppress(ConnectionClosed):
            await connection.ws.send(text)

    async def _send_counted(self, connection: _Connection, text: str) -> None:
        try:
            await self._send(connection, text)
        finally:
            connection.unsent -= 1

    def _send_soon(self, connection: _Connection, text: str) -> None:
        if self._admit(connection):
            self._spawn(self._send_counted(connection, text))

    def _admit(self, connection: _Connection) -> bool:
        """Count one more answer owed to the client; past the cap, drop it, once (item 1).

        Requests being handled count too: their answers are owed.
        """
        if connection.unsent >= MAX_UNSENT_PER_CONNECTION:
            if not connection.closing:
                connection.closing = True
                _LOGGER.warning("%s does not read its answers; closing", connection.who)
                self._spawn(connection.ws.close(_POLICY_VIOLATION, "not reading its answers"))
            return False
        connection.unsent += 1
        return True

    def _reply(self, connection: _Connection, text: str) -> None:
        """Answer without waiting for the client to read (a slow one must not stall reading)."""
        self._send_soon(connection, text)

    def _spawn(self, work: Coroutine[Any, Any, object]) -> None:
        task: asyncio.Task[object] = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _broadcast(self, text: str) -> None:
        for connection in list(self._connections):
            if connection.kind is not None:
                self._send_soon(connection, text)


def _params[P](spec: MethodSpec[P, Any], request: Request) -> P:
    try:
        return from_json(spec.params, request.params)
    except SerializationError as error:
        raise RpcError(INVALID_PARAMS, str(error), request.request_id) from None


def _paired[T](action: Callable[[], T], code: int = NOT_AUTHENTICATED) -> T:
    try:
        return action()
    except PairingError as error:
        raise RpcError(code, str(error)) from None


def _result(request_id: RequestId, result: object) -> str:
    return result_message(request_id, to_json(result))


def _result_or_none(request_id: RequestId | None, result: object) -> str | None:
    return None if request_id is None else _result(request_id, result)


def _error(request_id: RequestId | None, code: int, message: str) -> str | None:
    return None if request_id is None else error_message(request_id, code, message)


def _object(data: object) -> JsonObject:
    assert isinstance(data, dict)
    return data


def _kind(connection: _Connection) -> ClientKind:
    assert connection.kind is not None
    return connection.kind


def _has_id(text: str) -> bool:
    """True if ``text`` is a JSON object with an ``id`` key (a call, not a notification)."""
    try:
        message = json.loads(text)
    except (ValueError, RecursionError):
        return False
    return isinstance(message, dict) and "id" in message


def _names_estop(text: str) -> bool:
    """True if ``text`` is a JSON object whose method is ``estop.trip``, however malformed."""
    try:
        message = json.loads(text)
    except (ValueError, RecursionError):
        return False
    return isinstance(message, dict) and message.get("method") == catalog.ESTOP_TRIP.name


def _clean_reason(reason: object) -> str:
    """A trip reason safe to log: visible characters only, short (review S4)."""
    if not isinstance(reason, str):
        return _DEFAULT_REASON
    cleaned = "".join(c for c in reason if unicodedata.category(c) not in _HIDDEN_CATEGORIES)
    cleaned = cleaned.strip()[:_MAX_REASON_CHARACTERS]
    return cleaned or _DEFAULT_REASON


def _cancel_all(connection: _Connection, reason: str) -> None:
    for token in connection.pending.values():
        token.cancel(reason)


def _port(server: Server) -> int:
    return int(next(iter(server.sockets)).getsockname()[1])
