"""TesiraSafetyConnection, its Telnet filter and the fake TTP server (ADR-0016, ADR-0018)."""

import contextlib
import socket
import threading
import time
from collections.abc import Iterator

import pytest

from clarivo.adapters.sim.fake_ttp_server import FakeTtpServer, sim_dsp_mute_handler
from clarivo.adapters.sim.sim_dsp import SimDsp
from clarivo.adapters.tesira_ttp.safety_connection import TesiraSafetyConnection
from clarivo.adapters.tesira_ttp.telnet import (
    DO,
    DONT,
    IAC,
    MAX_PENDING_BYTES,
    SB,
    SE,
    WILL,
    WONT,
    TelnetFilter,
)
from clarivo.ports.dsp_controller import LevelPoint, LevelRole
from clarivo.ports.errors import DeviceCommandError, DeviceConnectionError
from room_fixtures import valid_room

# Generous for a loopback socket on a busy CI runner; the 40 ms port timeout is checked in the
# contract test.
TEST_TIMEOUT_S = 1.0


class TestTelnetFilter:
    def test_plain_text_passes(self) -> None:
        assert TelnetFilter().feed(b"+OK\r\n") == (b"+OK\r\n", b"")

    def test_do_and_will_are_refused(self) -> None:
        text, reply = TelnetFilter().feed(bytes((IAC, DO, 1, IAC, WILL, 3)) + b"hi")
        assert text == b"hi"
        assert reply == bytes((IAC, WONT, 1, IAC, DONT, 3))

    def test_dont_and_wont_need_no_answer(self) -> None:
        assert TelnetFilter().feed(bytes((IAC, DONT, 1, IAC, WONT, 3))) == (b"", b"")

    def test_a_sequence_split_across_reads_is_kept(self) -> None:
        telnet = TelnetFilter()
        assert telnet.feed(bytes((IAC,))) == (b"", b"")
        assert telnet.feed(bytes((DO,))) == (b"", b"")
        assert telnet.feed(bytes((1,)) + b"x") == (b"x", bytes((IAC, WONT, 1)))

    def test_a_subnegotiation_is_skipped(self) -> None:
        data = b"a" + bytes((IAC, SB, 24, 1, IAC, SE)) + b"b"
        assert TelnetFilter().feed(data) == (b"ab", b"")

    def test_an_escaped_255_is_data(self) -> None:
        assert TelnetFilter().feed(bytes((IAC, IAC))) == (bytes((IAC,)), b"")

    def test_a_two_byte_command_is_dropped(self) -> None:
        nop = 241
        assert TelnetFilter().feed(bytes((IAC, nop)) + b"z") == (b"z", b"")


@pytest.fixture
def dsp() -> SimDsp:
    dsp = SimDsp(valid_room())
    for role in (LevelRole.MASTER, LevelRole.MEASUREMENT_MASTER):
        dsp.set_mute(LevelPoint(role), 1, muted=False)
    return dsp


@pytest.fixture
def server(dsp: SimDsp) -> Iterator[FakeTtpServer]:
    with FakeTtpServer(sim_dsp_mute_handler(dsp)) as server:
        yield server


def _connection(server: FakeTtpServer) -> TesiraSafetyConnection:
    host, port = server.address
    return TesiraSafetyConnection(host, port, timeout_s=TEST_TIMEOUT_S)


def test_the_mutes_reach_the_dsp_through_ttp(server: FakeTtpServer, dsp: SimDsp) -> None:
    connection = _connection(server)
    try:
        connection.mute_voice_lift()
        assert dsp.is_muted(LevelPoint(LevelRole.MASTER), 1)
        assert not dsp.is_muted(LevelPoint(LevelRole.MEASUREMENT_MASTER), 1)
        connection.mute_measurement()
        assert dsp.is_muted(LevelPoint(LevelRole.MEASUREMENT_MASTER), 1)
    finally:
        connection.close()
    assert [line for line, _ in server.received] == [
        "CL_Master set mute 1 true",
        "CL_MeasMaster set mute 1 true",
    ]


def test_connect_opens_the_session_before_any_mute(server: FakeTtpServer) -> None:
    connection = _connection(server)
    connection.connect(TEST_TIMEOUT_S)
    try:
        connection.mute_voice_lift()
    finally:
        connection.close()
    assert len(server.received) == 1


def test_an_unreachable_tesira_raises_a_connection_error() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    connection = TesiraSafetyConnection("127.0.0.1", port, timeout_s=TEST_TIMEOUT_S)
    with pytest.raises(DeviceConnectionError):
        connection.mute_voice_lift()


def test_an_err_answer_raises_a_command_error() -> None:
    answers = [b"-ERR address not found\r\n"]
    with _OneShotServer(answers) as address:
        connection = TesiraSafetyConnection(*address, timeout_s=TEST_TIMEOUT_S)
        try:
            with pytest.raises(DeviceCommandError, match="address not found"):
                connection.mute_voice_lift()
        finally:
            connection.close()


def test_echoes_and_publish_lines_before_the_answer_are_skipped() -> None:
    answers = [b"CL_Master set mute 1 true\r\n! publishToken\r\n", b"+OK\r\n"]
    with _OneShotServer(answers) as address:
        connection = TesiraSafetyConnection(*address, timeout_s=TEST_TIMEOUT_S)
        try:
            connection.mute_voice_lift()
        finally:
            connection.close()


def test_no_answer_in_time_raises_and_the_next_call_reconnects(server: FakeTtpServer) -> None:
    with _OneShotServer([]) as address:  # reads, never answers
        connection = TesiraSafetyConnection(*address, timeout_s=0.05)
        with pytest.raises(DeviceConnectionError):
            connection.mute_voice_lift()
    connection._address = server.address
    connection._timeout_s = TEST_TIMEOUT_S
    try:
        connection.mute_voice_lift()
    finally:
        connection.close()


def test_a_closed_session_is_reopened(server: FakeTtpServer) -> None:
    connection = _connection(server)
    try:
        connection.mute_voice_lift()
        connection.close()
        connection.mute_measurement()
    finally:
        connection.close()
    assert len(server.received) == 2


class _OneShotServer:
    """Accepts one client, reads one command, then sends ``answers`` one write each."""

    def __init__(self, answers: list[bytes]) -> None:
        self._answers = answers
        self._listener = socket.create_server(("127.0.0.1", 0))
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self) -> tuple[str, int]:
        self._thread.start()
        host, port = self._listener.getsockname()[:2]
        return str(host), int(port)

    def __exit__(self, *_: object) -> None:
        self._listener.close()
        self._thread.join(TEST_TIMEOUT_S)

    def _serve(self) -> None:
        try:
            client, _ = self._listener.accept()
        except OSError:
            return
        with client:
            client.recv(4096)
            for answer in self._answers:
                client.sendall(answer)
            client.settimeout(TEST_TIMEOUT_S)
            try:
                client.recv(4096)
            except OSError:
                return


def test_connect_answers_the_telnet_negotiation_before_any_mute() -> None:
    # Review M11 and B9: the refusals go back at connect time, not inside the first E-STOP.
    listener = socket.create_server(("127.0.0.1", 0))
    received = bytearray()
    done = threading.Event()

    def serve() -> None:
        client, _ = listener.accept()
        with client:
            client.sendall(bytes((IAC, WILL, 1, IAC, DO, 3)) + b"Welcome\r\n")
            client.settimeout(TEST_TIMEOUT_S)
            while len(received) < 6:
                data = client.recv(64)
                if not data:
                    break
                received.extend(data)
            done.set()
            with contextlib.suppress(OSError):
                client.recv(64)  # keep the session open until the client closes it

    server = threading.Thread(target=serve, daemon=True)
    server.start()
    host, port = listener.getsockname()[:2]
    connection = TesiraSafetyConnection(str(host), int(port), timeout_s=TEST_TIMEOUT_S)
    try:
        connection.connect(TEST_TIMEOUT_S)
        assert done.wait(TEST_TIMEOUT_S)
    finally:
        connection.close()
        listener.close()
        server.join(TEST_TIMEOUT_S)
    assert bytes(received) == bytes((IAC, DONT, 1, IAC, WONT, 3))


def test_a_session_the_tesira_closes_while_idle_is_noticed(server: FakeTtpServer) -> None:
    # Review B3: service() on the readable socket closes our side at once.
    connection = _connection(server)
    connection.connect(TEST_TIMEOUT_S)
    waitable = connection.waitable()
    assert waitable is not None
    server.drop_sessions()

    waitable.settimeout(TEST_TIMEOUT_S)
    deadline = time.monotonic() + TEST_TIMEOUT_S
    while connection.is_open and time.monotonic() < deadline:
        connection.service()
        time.sleep(0.005)

    assert not connection.is_open
    assert connection.waitable() is None


def test_service_without_data_keeps_the_session(server: FakeTtpServer) -> None:
    connection = _connection(server)
    connection.connect(TEST_TIMEOUT_S)
    try:
        connection.service()
        assert connection.is_open
    finally:
        connection.close()
    connection.service()  # closed: nothing to do


def test_a_nul_after_cr_does_not_hide_the_answer() -> None:
    with _OneShotServer([b"\x00+OK\r\n"]) as address:
        connection = TesiraSafetyConnection(*address, timeout_s=TEST_TIMEOUT_S)
        try:
            connection.mute_voice_lift()
        finally:
            connection.close()


def test_an_unfinished_subnegotiation_cannot_grow_without_limit() -> None:
    telnet = TelnetFilter()
    telnet.feed(bytes((IAC, SB)) + b"x" * (MAX_PENDING_BYTES + 10))
    assert telnet.feed(b"ok") == (b"ok", b"")
