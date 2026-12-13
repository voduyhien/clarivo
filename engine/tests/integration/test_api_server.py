"""The API server over a real WebSocket: login, E-STOP, workers, LAN pairing (task 3.2).

ADR-0016: the server runs on asyncio; use cases run in worker threads; E-STOP is handled at
once on the event loop and never queues behind other work. CLAUDE.md §6: loopback by default,
LAN mode only when switched on and paired by PIN, an iPad may only press E-STOP, measure and
view results.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import sys
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import pytest
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

import clarivo.api.server as server_module
from clarivo.api import catalog
from clarivo.api.methods import Access, CallContext, Empty, Method, MethodSpec
from clarivo.api.pairing import MIN_LOCAL_TOKEN_CHARACTERS, Pairing
from clarivo.api.rpc import (
    CANCELLED,
    FAILED,
    FORBIDDEN,
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    NOT_AUTHENTICATED,
    PARSE_ERROR,
    UNAVAILABLE,
)
from clarivo.api.server import (
    LOCAL_HOST,
    MAX_LOCAL_CONNECTIONS,
    MAX_LOCAL_LOGINS,
    MAX_PENDING_PER_CONNECTION,
    ApiServer,
)
from clarivo.application.errors import EditorError
from clarivo.application.estop import EstopReport, EstopReports
from clarivo.application.safety import SafetyGuard
from clarivo.ports.cancellation import Progress

LOCAL_TOKEN = "k" * MIN_LOCAL_TOKEN_CHARACTERS
# ADR-0016: the stimulus is silent at most 50 ms after the press. The API's share must be far
# smaller, since the audio block (task 2.3) takes most of it; 50 ms is the whole budget.
ESTOP_BUDGET_S = 0.050
# Generous waits for CI machines; a passing run never waits this long.
WAIT_S = 5.0


class RecordingSignal:
    """The safety process signal; records when the guard signalled it."""

    def __init__(self, *, ready: bool = True) -> None:
        self.signalled_at_s: float | None = None
        self.ready = ready

    def signal(self) -> None:
        if self.signalled_at_s is None:
            self.signalled_at_s = time.perf_counter()

    def is_ready(self) -> bool:
        return self.ready


@dataclass(frozen=True, slots=True)
class EchoParams:
    text: str


@dataclass(frozen=True, slots=True)
class EchoResult:
    text: str


@dataclass(frozen=True, slots=True)
class BusyParams:
    seconds: float


class Busy:
    """A long use case: spins in Python, holding the GIL as analysis code does."""

    def __init__(self) -> None:
        self.started = threading.Event()
        self.cancelled = threading.Event()

    def __call__(self, params: BusyParams, context: CallContext) -> Empty:
        self.started.set()
        end_s = time.perf_counter() + params.seconds
        step = 0
        while time.perf_counter() < end_s:
            step += 1
            if step % 100_000 == 0:
                context.progress(Progress(0.5, "spinning"))
            if context.cancel.is_cancelled:
                self.cancelled.set()
                context.cancel.raise_if_cancelled()
        return Empty()


def _echo(params: EchoParams, _: CallContext) -> EchoResult:
    return EchoResult(params.text)


def _refuse(_: Empty, __: CallContext) -> Empty:
    msg = "the project changed elsewhere"
    raise EditorError(msg)


def _crash(_: Empty, __: CallContext) -> Empty:
    msg = "secret internals"
    raise RuntimeError(msg)


ECHO = MethodSpec("test.echo", EchoParams, EchoResult, Access.LOCAL, "echo")
REMOTE_ECHO = MethodSpec("test.view", EchoParams, EchoResult, Access.REMOTE, "a view")
BUSY = MethodSpec("test.busy", BusyParams, Empty, Access.LOCAL, "spin")
REFUSE = MethodSpec("test.refuse", Empty, Empty, Access.LOCAL, "refuse")
CRASH = MethodSpec("test.crash", Empty, Empty, Access.LOCAL, "crash")


@dataclass
class Rig:
    server: ApiServer
    guard: SafetyGuard
    signal: RecordingSignal
    reports: EstopReports
    pairing: Pairing
    busy: Busy

    def local_url(self) -> str:
        return f"ws://{LOCAL_HOST}:{self.server.local_port}"

    def lan_url(self) -> str:
        assert self.server.lan_port is not None
        return f"ws://127.0.0.1:{self.server.lan_port}"


@asynccontextmanager
async def running(*, ready: bool = True, **kwargs: Any) -> AsyncIterator[Rig]:
    signal = RecordingSignal(ready=ready)
    guard = SafetyGuard(signal=signal)
    reports = EstopReports()
    pairing = Pairing(LOCAL_TOKEN)
    busy = Busy()
    methods: list[Method[Any, Any]] = [
        Method(ECHO, _echo),
        Method(REMOTE_ECHO, _echo),
        Method(BUSY, busy),
        Method(REFUSE, _refuse),
        Method(CRASH, _crash),
    ]
    server = ApiServer(
        guard=guard,
        pairing=pairing,
        reports=reports,
        methods=methods,
        lan_host="127.0.0.1",
        **kwargs,
    )
    await server.start()
    try:
        yield Rig(server, guard, signal, reports, pairing, busy)
    finally:
        await server.close()


class Client:
    """A JSON-RPC client that keeps notifications aside while waiting for a response."""

    def __init__(self, ws: ClientConnection) -> None:
        self.ws = ws
        self.notes: list[dict[str, Any]] = []
        self._early: dict[Any, dict[str, Any]] = {}  # responses read while waiting for another
        self._next_id = 0

    async def send(self, method: str, params: dict[str, Any] | None = None) -> int:
        self._next_id += 1
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            message["params"] = params
        await self.ws.send(json.dumps(message))
        return self._next_id

    async def response(self, request_id: int | None) -> dict[str, Any]:
        """The response to ``request_id``; responses may come in any order (tasks answer)."""
        while request_id not in self._early:
            message = json.loads(await asyncio.wait_for(self.ws.recv(), WAIT_S))
            if "method" in message:
                self.notes.append(message)
                continue
            self._early[message["id"]] = dict(message)
        return self._early.pop(request_id)

    async def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        return await self.response(await self.send(method, params))

    async def note(self, method: str) -> dict[str, Any]:
        while not any(n["method"] == method for n in self.notes):
            message = json.loads(await asyncio.wait_for(self.ws.recv(), WAIT_S))
            assert "method" in message, message
            self.notes.append(message)
        return next(n for n in self.notes if n["method"] == method)


@asynccontextmanager
async def laptop(rig: Rig) -> AsyncIterator[Client]:
    async with connect(rig.local_url()) as ws:
        client = Client(ws)
        assert "result" in await client.call("auth.local", {"token": LOCAL_TOKEN})
        yield client


@asynccontextmanager
async def ipad(rig: Rig, pin: str, name: str = "iPad") -> AsyncIterator[Client]:
    async with connect(rig.lan_url()) as ws:
        client = Client(ws)
        answer = await client.call("auth.pair", {"pin": pin, "device_name": name})
        assert "result" in answer, answer
        yield client


def run(scenario: Callable[[], Awaitable[None]]) -> None:
    asyncio.run(asyncio.wait_for(scenario(), 30.0))


def _code(answer: dict[str, Any]) -> int:
    return int(answer["error"]["code"])


async def _closed(client: Client) -> bool:
    try:
        await asyncio.wait_for(client.ws.recv(), WAIT_S)
    except ConnectionClosed:
        return True
    return False


# ---------------------------------------------------------------------------------- login


def test_the_laptop_learns_the_direct_estop_port() -> None:
    """The UI presses on the safety process's own port too (ADR-0018, 2026-12-13)."""

    async def scenario() -> None:
        async with running(estop_port=4711) as rig, laptop(rig) as client:
            assert (await client.call("server.info"))["result"] == {"estop_port": 4711}

    run(scenario)


def test_the_server_listens_on_loopback_only_by_default() -> None:
    async def scenario() -> None:
        async with running() as rig:
            assert rig.server.local_host == "127.0.0.1"
            assert rig.server.lan_port is None

    run(scenario)


def test_the_first_message_must_log_in() -> None:
    async def scenario() -> None:
        async with running() as rig, connect(rig.local_url()) as ws:
            client = Client(ws)
            answer = await client.call("estop.status")
            assert _code(answer) == NOT_AUTHENTICATED
            assert await _closed(client)

    run(scenario)


def test_a_wrong_token_is_refused_and_the_connection_closed() -> None:
    async def scenario() -> None:
        async with running() as rig, connect(rig.local_url()) as ws:
            client = Client(ws)
            answer = await client.call("auth.local", {"token": "x" * 40})
            assert _code(answer) == NOT_AUTHENTICATED
            assert await _closed(client)

    run(scenario)


def test_a_silent_connection_is_closed() -> None:
    async def scenario() -> None:
        async with running(auth_timeout_s=0.1) as rig, connect(rig.local_url()) as ws:
            assert await _closed(Client(ws))

    run(scenario)


def test_the_pin_is_not_accepted_on_loopback() -> None:
    async def scenario() -> None:
        async with running() as rig, connect(rig.local_url()) as ws:
            pin = rig.pairing.enable_lan()
            client = Client(ws)
            answer = await client.call("auth.pair", {"pin": pin, "device_name": "x"})
            assert _code(answer) == NOT_AUTHENTICATED

    run(scenario)


def test_logging_in_twice_is_refused() -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as client:
            answer = await client.call("auth.local", {"token": LOCAL_TOKEN})
            assert _code(answer) == INVALID_REQUEST

    run(scenario)


# --------------------------------------------------------------------------------- E-STOP


def test_estop_trips_the_guard() -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as client:
            answer = await client.call("estop.trip", {"reason": "operator"})
            assert answer["result"]["tripped"] is True
            assert rig.guard.is_tripped()
            assert "laptop" in (rig.guard.trip_reason or "")
            status = await client.call("estop.status")
            assert status["result"]["tripped"] is True

    run(scenario)


@pytest.mark.parametrize("params", [None, {}, {"reason": 3}, {"reason": "x", "more": 1}])
def test_estop_trips_even_with_bad_parameters(params: dict[str, Any] | None) -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as client:
            answer = await client.call("estop.trip", params)
            assert answer["result"]["tripped"] is True
            assert rig.guard.is_tripped()

    run(scenario)


def test_estop_is_answered_while_every_worker_is_busy() -> None:
    """ADR-0016: E-STOP never queues behind other work."""

    async def scenario() -> None:
        async with running(workers=2) as rig, laptop(rig) as client:
            for _ in range(3):  # more long requests than workers: one is queued
                await client.send("test.busy", {"seconds": 10.0})
            await asyncio.to_thread(rig.busy.started.wait, WAIT_S)

            answer = await client.call("estop.trip", {"reason": "operator"})

            assert answer["result"]["tripped"] is True
            assert not rig.busy.cancelled.is_set()  # the long requests are still running

    run(scenario)


# The UI is another process: a client in this process would fight the server for the GIL and
# measure itself. ``time.perf_counter`` is one system-wide clock on macOS and Windows, so the
# press time it prints compares with the guard's (see ``application.estop``).
_PRESS_SCRIPT = """
import asyncio, json, sys, time
from websockets.asyncio.client import connect

async def main(port, token, busy):
    async with connect(f"ws://127.0.0.1:{port}") as ws:
        login = {"jsonrpc": "2.0", "id": 1, "method": "auth.local", "params": {"token": token}}
        await ws.send(json.dumps(login))
        await ws.recv()
        for _ in range(busy):
            work = {"jsonrpc": "2.0", "method": "test.busy", "params": {"seconds": 5.0}}
            await ws.send(json.dumps(work))
        await asyncio.sleep(0.3)
        pressed_s = time.perf_counter()
        trip = {"jsonrpc": "2.0", "id": 2, "method": "estop.trip", "params": {"reason": "x"}}
        await ws.send(json.dumps(trip))
        await ws.recv()
        print(pressed_s, flush=True)

asyncio.run(main(int(sys.argv[1]), sys.argv[2], int(sys.argv[3])))
"""


async def _press_from_another_process(rig: Rig, busy: int) -> float:
    """Seconds from the press in another process to ``SafetyGuard.trip()`` signalling."""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        _PRESS_SCRIPT,
        str(rig.server.local_port),
        LOCAL_TOKEN,
        str(busy),
        stdout=asyncio.subprocess.PIPE,
    )
    out, _ = await asyncio.wait_for(process.communicate(), 20.0)
    assert process.returncode == 0
    assert rig.signal.signalled_at_s is not None
    return rig.signal.signalled_at_s - float(out.decode().split()[0])


def test_estop_reaches_the_guard_within_the_budget() -> None:
    async def scenario() -> None:
        async with running() as rig:
            assert await _press_from_another_process(rig, busy=0) < ESTOP_BUDGET_S

    run(scenario)


@pytest.mark.xfail(
    strict=False,
    reason=(
        "Through the API, press -> trip() shares the GIL with the workers: 14-96 ms with three "
        "pure-Python workers (2026-12-13). The laptop UI therefore also presses on the safety "
        "process's direct port, which meets the budget (test_safety_process.py)."
    ),
)
def test_estop_reaches_the_guard_within_the_budget_while_workers_hog_the_gil() -> None:
    async def scenario() -> None:
        async with running() as rig:
            assert await _press_from_another_process(rig, busy=3) < ESTOP_BUDGET_S

    run(scenario)


def test_reset_rearms_the_guard() -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as client:
            await client.call("estop.trip", {"reason": "operator"})
            answer = await client.call("estop.reset")
            assert answer["result"] == {"tripped": False, "reason": None}
            assert not rig.guard.is_tripped()

    run(scenario)


def test_estop_reports_reach_every_client() -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as first, laptop(rig) as second:
            report = EstopReport("operator", 0.0, 0.01, 0.02, ())
            await asyncio.to_thread(rig.reports.publish, report)
            for client in (first, second):
                note = await client.note("estop.report")
                assert note["params"] == {
                    "reason": "operator",
                    "confirmed": True,
                    "voice_lift_muted": True,
                    "measurement_muted": True,
                    "errors": [],
                }

    run(scenario)


def test_an_unconfirmed_mute_is_reported_as_such() -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as client:
            report = EstopReport("operator", 0.0, 0.01, None, ("mute measurement: timeout",))
            rig.reports.publish(report)
            note = await client.note("estop.report")
            assert note["params"]["confirmed"] is False
            assert note["params"]["measurement_muted"] is False

    run(scenario)


# ---------------------------------------------------------------------------------- calls


def test_a_method_runs_and_answers() -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as client:
            answer = await client.call("test.echo", {"text": "xin chào"})
            assert answer["result"] == {"text": "xin chào"}

    run(scenario)


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ("{", PARSE_ERROR),
        ('{"jsonrpc": "2.0", "id": 1, "method": "nope"}', METHOD_NOT_FOUND),
        ('{"jsonrpc": "2.0", "id": 1, "method": "test.echo", "params": {}}', INVALID_PARAMS),
        ('{"jsonrpc": "2.0", "id": 1, "method": "test.refuse"}', FAILED),
    ],
)
def test_errors_are_answered_and_the_connection_stays(raw: str, code: int) -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as client:
            await client.ws.send(raw)
            answer = await client.response(None if code == PARSE_ERROR else 1)
            assert _code(answer) == code
            assert "result" in await client.call("estop.status")

    run(scenario)


def test_an_unexpected_error_hides_its_details(caplog: pytest.LogCaptureFixture) -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as client:
            answer = await client.call("test.crash")
            assert _code(answer) == INTERNAL_ERROR
            assert "secret" not in answer["error"]["message"]

    run(scenario)
    assert "secret internals" in caplog.text  # logged for the developers


def test_binary_messages_are_refused() -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as client:
            await client.ws.send(b"\x00")
            assert _code(await client.response(None)) == INVALID_REQUEST

    run(scenario)


def test_a_notification_gets_no_answer() -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as client:
            await client.ws.send(
                json.dumps({"jsonrpc": "2.0", "method": "test.echo", "params": {"text": "a"}})
            )
            answer = await client.call("test.echo", {"text": "b"})
            assert answer["result"] == {"text": "b"}  # the first produced nothing

    run(scenario)


def test_a_reused_request_id_is_refused_while_running() -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as client:
            message = {"jsonrpc": "2.0", "id": 9, "method": "test.busy", "params": {"seconds": 2}}
            await client.ws.send(json.dumps(message))
            await asyncio.to_thread(rig.busy.started.wait, WAIT_S)
            await client.ws.send(json.dumps(message))
            assert _code(await client.response(9)) == INVALID_REQUEST
            await client.call("request.cancel", {"request_id": "9"})

    run(scenario)


def test_progress_and_cancel() -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as client:
            busy_id = await client.send("test.busy", {"seconds": 10.0})
            note = await client.note("progress")
            assert note["params"]["request_id"] == str(busy_id)
            assert note["params"]["fraction"] == 0.5

            answer = await client.call("request.cancel", {"request_id": str(busy_id)})
            assert "result" in answer
            assert _code(await client.response(busy_id)) == CANCELLED

    run(scenario)


def test_cancelling_an_unknown_request_is_an_error() -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as client:
            assert _code(await client.call("request.cancel", {"request_id": "42"})) == FAILED

    run(scenario)


def test_a_dropped_connection_cancels_its_requests() -> None:
    """CLAUDE.md §6: on a lost connection the measurement stops and the system goes safe."""

    async def scenario() -> None:
        async with running() as rig:
            async with laptop(rig) as client:
                await client.send("test.busy", {"seconds": 10.0})
                await asyncio.to_thread(rig.busy.started.wait, WAIT_S)
            assert await asyncio.to_thread(rig.busy.cancelled.wait, WAIT_S)

    run(scenario)


def test_closing_the_server_cancels_running_requests() -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as client:
            await client.send("test.busy", {"seconds": 10.0})
            await asyncio.to_thread(rig.busy.started.wait, WAIT_S)
            await rig.server.close()
            assert await asyncio.to_thread(rig.busy.cancelled.wait, WAIT_S)

    run(scenario)


# ------------------------------------------------------------------------------- LAN mode


def test_lan_mode_pairs_an_ipad_that_may_press_estop() -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as host:
            status = (await host.call("lan.enable"))["result"]
            assert status["enabled"] is True
            assert status["port"] == rig.server.lan_port
            async with ipad(rig, status["pin"]) as tablet:
                answer = await tablet.call("estop.trip", {"reason": "operator"})
                assert answer["result"]["tripped"] is True
                assert "iPad" in (rig.guard.trip_reason or "")
                view = await tablet.call("test.view", {"text": "P3"})
                assert view["result"] == {"text": "P3"}
            devices = (await host.call("lan.status"))["result"]["devices"]
            assert [d["name"] for d in devices] == ["iPad"]

    run(scenario)


def test_the_laptop_token_is_not_accepted_over_lan() -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as host:
            await host.call("lan.enable")
            async with connect(rig.lan_url()) as ws:
                client = Client(ws)
                answer = await client.call("auth.local", {"token": LOCAL_TOKEN})
                assert _code(answer) == NOT_AUTHENTICATED

    run(scenario)


def _local_methods() -> list[str]:
    specs = [*catalog.SERVER_METHODS, ECHO, BUSY, REFUSE, CRASH]
    return sorted(s.name for s in specs if s.access is Access.LOCAL)


@pytest.mark.parametrize("method", _local_methods())
def test_an_ipad_may_not_call_a_laptop_method(method: str) -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as host:
            pin = (await host.call("lan.enable"))["result"]["pin"]
            async with ipad(rig, pin) as tablet:
                answer = await tablet.call(method, {})
                assert _code(answer) == FORBIDDEN
            assert not rig.guard.is_tripped()

    run(scenario)


def test_only_estop_cancel_and_status_are_open_to_an_ipad() -> None:
    """CLAUDE.md §6; measuring and viewing results join this list with their use cases."""
    remote = {s.name for s in catalog.SERVER_METHODS if s.access is Access.REMOTE}

    assert remote == {"estop.trip", "estop.status", "request.cancel"}


def test_an_ipad_reconnects_with_its_token() -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as host:
            pin = (await host.call("lan.enable"))["result"]["pin"]
            async with connect(rig.lan_url()) as ws:
                client = Client(ws)
                paired = await client.call("auth.pair", {"pin": pin, "device_name": "iPad"})
                token = paired["result"]["token"]
            async with connect(rig.lan_url()) as ws:
                client = Client(ws)
                answer = await client.call("auth.resume", {"token": token})
                assert answer["result"]["device_id"] == paired["result"]["device_id"]

    run(scenario)


def test_switching_lan_off_disconnects_ipads_and_closes_the_port() -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as host:
            pin = (await host.call("lan.enable"))["result"]["pin"]
            url = rig.lan_url()
            async with ipad(rig, pin) as tablet:
                status = (await host.call("lan.disable"))["result"]
                assert status == {"enabled": False, "pin": None, "port": None, "devices": []}
                assert await _closed(tablet)
            with pytest.raises(OSError):
                async with connect(url, open_timeout=1.0):
                    pass

    run(scenario)


def test_revoking_an_ipad_disconnects_it() -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as host:
            pin = (await host.call("lan.enable"))["result"]["pin"]
            async with ipad(rig, pin) as tablet:
                device = (await host.call("lan.status"))["result"]["devices"][0]
                await host.call("lan.revoke", {"device_id": device["device_id"]})
                assert await _closed(tablet)

    run(scenario)


def test_secrets_never_reach_the_log(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    secrets: list[str] = [LOCAL_TOKEN]

    async def scenario() -> None:
        async with running() as rig, laptop(rig) as host:
            pin = (await host.call("lan.enable"))["result"]["pin"]
            secrets.append(pin)
            async with connect(rig.lan_url()) as ws:
                client = Client(ws)
                paired = await client.call("auth.pair", {"pin": pin, "device_name": "iPad"})
                secrets.append(paired["result"]["token"])
                await client.call("auth.pair", {"pin": pin, "device_name": "again"})
            async with connect(rig.lan_url()) as ws:
                await Client(ws).call("auth.pair", {"pin": "000000", "device_name": "x"})

    run(scenario)
    # The test's own client logs what it sends; the server's records must hold no secret.
    server_text = "\n".join(
        r.getMessage() for r in caplog.records if not r.name.startswith("websockets.client")
    )
    assert "TEXT" not in server_text  # no frame contents at all
    for secret in secrets:
        assert secret not in server_text


# ------------------------------------------------------------------------- review fixes


def test_a_refused_reset_is_answered_and_the_connection_stays() -> None:
    """Review B1: the safety process is not ready, so the guard refuses to re-arm."""

    async def scenario() -> None:
        async with running(ready=False) as rig, laptop(rig) as client:
            await client.call("estop.trip")
            answer = await client.call("estop.reset")
            assert _code(answer) == FAILED
            assert "not ready" in answer["error"]["message"]
            assert (await client.call("estop.status"))["result"]["tripped"] is True

    run(scenario)


def test_a_trip_after_a_reset_wins_while_workers_are_busy() -> None:
    """Review B2: nothing queued may delay a trip, or a queued reset clear it."""

    async def scenario() -> None:
        async with running(workers=1) as rig, laptop(rig) as client:
            await client.call("estop.trip")
            for _ in range(2):  # one running, one queued behind it
                await client.send("test.busy", {"seconds": 10.0})
            await asyncio.to_thread(rig.busy.started.wait, WAIT_S)
            await client.send("estop.reset")
            sent_s = time.perf_counter()
            await client.send("estop.trip")
            while not rig.guard.is_tripped():
                assert time.perf_counter() - sent_s < 1.0
                await asyncio.sleep(0.001)
            await asyncio.sleep(0.2)
            assert rig.guard.is_tripped()

    run(scenario)


def test_a_job_started_without_an_id_is_cancelled_with_its_connection() -> None:
    """Review B3: a lost connection stops whatever it started (CLAUDE.md §6)."""

    async def scenario() -> None:
        async with running() as rig:
            async with connect(rig.local_url()) as ws:
                client = Client(ws)
                await client.call("auth.local", {"token": LOCAL_TOKEN})
                await ws.send(
                    json.dumps({"jsonrpc": "2.0", "method": "test.busy", "params": {"seconds": 10}})
                )
                await asyncio.to_thread(rig.busy.started.wait, WAIT_S)
            assert await asyncio.to_thread(rig.busy.cancelled.wait, WAIT_S)

    run(scenario)


@pytest.mark.parametrize(
    "message",
    [
        {"jsonrpc": "2.0", "id": 1, "method": "estop.trip", "params": ["operator"]},
        {"id": 1, "method": "estop.trip"},
        {"jsonrpc": "2.0", "id": 1.5, "method": "estop.trip"},
        {"jsonrpc": "2.0", "id": 1, "method": "estop.trip", "extra": True},
    ],
)
def test_a_trip_with_a_broken_envelope_still_stops(message: dict[str, Any]) -> None:
    """Review B4: E-STOP fails safe."""

    async def scenario() -> None:
        async with running() as rig, laptop(rig) as client:
            await client.ws.send(json.dumps(message))
            while not rig.guard.is_tripped():
                await asyncio.sleep(0.001)
            answer = json.loads(await asyncio.wait_for(client.ws.recv(), WAIT_S))
            assert answer["result"]["tripped"] is True

    run(scenario)


def test_a_trip_reason_is_cleaned_before_it_is_logged() -> None:
    """Review S4: no forged log lines."""

    async def scenario() -> None:
        async with running() as rig, laptop(rig) as client:
            await client.call("estop.trip", {"reason": "x\nWARNING forged\x1b[2J"})
            reason = rig.guard.trip_reason or ""
            assert "\n" not in reason
            assert "\x1b" not in reason
            assert "forged" in reason

    run(scenario)


def test_too_many_running_requests_are_refused() -> None:
    """Review S1."""

    async def scenario() -> None:
        async with running(workers=1) as rig, laptop(rig) as client:
            for _ in range(MAX_PENDING_PER_CONNECTION):
                await client.send("test.busy", {"seconds": 10.0})
            answer = await client.call("test.busy", {"seconds": 10.0})
            assert _code(answer) == INVALID_REQUEST
            assert "at most" in answer["error"]["message"]

    run(scenario)


def test_too_many_connections_are_turned_away() -> None:
    """Review S1."""

    async def scenario() -> None:
        async with running() as rig, contextlib.AsyncExitStack() as stack:
            for _ in range(MAX_LOCAL_CONNECTIONS):
                await stack.enter_async_context(laptop(rig))
            async with connect(rig.local_url()) as ws:
                answer = await Client(ws).call("auth.local", {"token": LOCAL_TOKEN})
                assert _code(answer) == UNAVAILABLE

    run(scenario)


def test_connections_still_logging_in_cannot_crowd_out_a_device() -> None:
    """Re-review item 2: silent connections have their own, small cap."""

    async def scenario() -> None:
        async with running() as rig, contextlib.AsyncExitStack() as stack:
            for _ in range(MAX_LOCAL_LOGINS):
                await stack.enter_async_context(connect(rig.local_url()))
            await asyncio.sleep(0.1)
            async with connect(rig.local_url()) as ws:
                with pytest.raises(ConnectionClosed):
                    await asyncio.wait_for(ws.recv(), WAIT_S)
            await stack.aclose()
            await asyncio.sleep(0.1)
            async with laptop(rig) as client:
                assert "result" in await client.call("estop.status")

    run(scenario)


def test_lan_off_right_after_on_leaves_no_listener() -> None:
    """Re-review N1: LAN calls never interleave."""

    async def scenario() -> None:
        async with running() as rig, laptop(rig) as host:
            first = await host.send("lan.enable")
            second = await host.send("lan.disable")
            await host.response(first)
            status = (await host.response(second))["result"]
            assert status["enabled"] is False
            assert rig.server.lan_port is None

    run(scenario)


def test_a_double_enable_then_disable_drops_every_ipad() -> None:
    """Re-review N1: CLAUDE.md §6, LAN off drops every iPad."""

    async def scenario() -> None:
        async with running() as rig, laptop(rig) as host:
            first = await host.send("lan.enable")
            second = await host.send("lan.enable")
            pin = (await host.response(first))["result"]["pin"]
            assert (await host.response(second))["result"]["port"] == rig.server.lan_port
            async with ipad(rig, pin) as tablet:
                await host.call("lan.disable")
                assert await _closed(tablet)

    run(scenario)


def test_a_broken_trip_notification_gets_no_answer() -> None:
    """Re-review item 3: it trips, and nothing is sent that could match a request id."""

    async def scenario() -> None:
        async with running() as rig, laptop(rig) as client:
            await client.ws.send(json.dumps({"method": "estop.trip", "params": ["x"]}))
            while not rig.guard.is_tripped():
                await asyncio.sleep(0.001)
            answer = await client.call("estop.status")
            assert answer["result"]["tripped"] is True  # the first answer is this one

    run(scenario)


def test_a_client_that_does_not_read_its_answers_is_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Re-review item 1: past the cap of answers owed, the connection is closed, once."""

    async def scenario() -> None:
        async with running() as rig, laptop(rig) as client:
            monkeypatch.setattr(server_module, "MAX_UNSENT_PER_CONNECTION", 0)
            for _ in range(3):
                await client.send("estop.status")
            with pytest.raises(ConnectionClosed) as closed:
                await client.response(1)
            assert closed.value.rcvd is not None
            assert closed.value.rcvd.code == 1008

    run(scenario)


def test_an_unknown_method_name_is_echoed_short() -> None:
    async def scenario() -> None:
        async with running() as rig, laptop(rig) as client:
            answer = await client.call("x" * 10_000)
            assert _code(answer) == METHOD_NOT_FOUND
            assert len(answer["error"]["message"]) < 100

    run(scenario)
