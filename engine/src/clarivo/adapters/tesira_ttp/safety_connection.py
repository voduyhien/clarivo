"""The dedicated TTP safety connection: the two E-STOP mutes only (ADR-0016, ADR-0017, ADR-0019).

Implements ``EmergencyMute``. Runs inside the safety process (ADR-0018), never shares the normal
command queue, and keeps every call within ``EMERGENCY_MUTE_TIMEOUT_S``: a call that cannot
connect, send or get an answer in time raises, and the caller (``send_mutes``) retries.

Between E-STOPs the safety process waits on the socket too (``waitable``) and calls ``service``
when it is readable, so Telnet negotiation and a session the Tesira closes are handled at once,
not inside the next E-STOP's 40 ms (review of the safety process B3, B9). TCP keepalive finds a
session that died without a word (a cable pulled) within ``KEEPALIVE_DETECT_S``.

Whether the Tesira accepts this second TTP session next to the normal one is TO VERIFY on the
bench (ADR-0016).
"""

from __future__ import annotations

import logging
import socket
import sys
import time
from typing import Final

from clarivo.adapters.tesira_ttp.commands import (
    ERROR_PREFIX,
    LINE_END,
    MASTER_TAG,
    MEASUREMENT_MASTER_TAG,
    OK_PREFIX,
    mute_command,
)
from clarivo.adapters.tesira_ttp.telnet import TelnetFilter
from clarivo.ports.emergency import EMERGENCY_MUTE_TIMEOUT_S
from clarivo.ports.errors import DeviceCommandError, DeviceConnectionError

_LOGGER = logging.getLogger(__name__)

# TTP listens on Telnet, TCP 23 (device-protocols.md).
TTP_TELNET_PORT: Final = 23
# After connecting, Telnet negotiation and the greeting are read for this long, so the first
# E-STOP does not have to (review B9). A Tesira on the LAN answers within milliseconds.
NEGOTIATION_SETTLE_S: Final = 0.2
# TCP keepalive: first probe after 1 s idle, then every 1 s, 3 unanswered = dead, so a session
# that died silently is found in about 4 s. Engineering choice; a TTP probe command would be
# better but needs one listed in device-protocols.md.
KEEPALIVE_IDLE_S: Final = 1
KEEPALIVE_INTERVAL_S: Final = 1
KEEPALIVE_PROBES: Final = 3
KEEPALIVE_DETECT_S: Final = KEEPALIVE_IDLE_S + KEEPALIVE_INTERVAL_S * KEEPALIVE_PROBES
_READ_SIZE: Final = 4096
_ENCODING: Final = "ascii"
_MS_PER_S: Final = 1000


class TesiraSafetyConnection:
    """``EmergencyMute`` over its own TTP session."""

    def __init__(
        self,
        host: str,
        port: int = TTP_TELNET_PORT,
        *,
        timeout_s: float = EMERGENCY_MUTE_TIMEOUT_S,
    ) -> None:
        """Describe the connection; ``connect()`` opens it (or the first mute does).

        Args:
            host: The Tesira's address.
            port: TTP port.
            timeout_s: Time allowed for one mute, connecting included.
        """
        self._address = (host, port)
        self._timeout_s = timeout_s
        self._socket: socket.socket | None = None
        self._telnet = TelnetFilter()
        self._text = ""

    @property
    def is_open(self) -> bool:
        """True while the session is open, as far as this side knows."""
        return self._socket is not None

    def waitable(self) -> socket.socket | None:
        """The open socket, to wait on between commands; None while closed."""
        return self._socket

    def connect(self, timeout_s: float | None = None) -> None:
        """Open the session now and read the Telnet negotiation and greeting.

        Args:
            timeout_s: Time to connect; default the mute timeout.

        Raises:
            DeviceConnectionError: If the Tesira cannot be reached in time.
        """
        connect_s = self._timeout_s if timeout_s is None else timeout_s
        sock = self._open(time.monotonic() + connect_s)
        settle_until_s = time.monotonic() + NEGOTIATION_SETTLE_S
        try:
            while (left_s := settle_until_s - time.monotonic()) > 0.0:
                sock.settimeout(left_s)
                try:
                    data = sock.recv(_READ_SIZE)
                except TimeoutError:
                    break
                if not data:
                    msg = "the Tesira closed the session right after connecting"
                    raise ConnectionResetError(msg)
                self._take(sock, data)
        except OSError as error:
            self.close()
            msg = f"safety connection to the Tesira at {self._address[0]} failed: {error}"
            raise DeviceConnectionError(msg) from error
        self._discard_unsolicited()

    def service(self) -> None:
        """Handle what arrived between commands; close the session if the Tesira did.

        Call when ``waitable()`` is readable. Never blocks.
        """
        sock = self._socket
        if sock is None:
            return
        try:
            sock.setblocking(False)
            data = sock.recv(_READ_SIZE)
            if not data:
                msg = "the Tesira closed the safety session"
                raise ConnectionResetError(msg)
            self._take(sock, data)
        except BlockingIOError:
            return
        except OSError as error:
            _LOGGER.warning("safety connection: %s", error)
            self.close()
            return
        self._discard_unsolicited()

    def close(self) -> None:
        """Close the session; a later mute or ``connect`` reopens it."""
        if self._socket is not None:
            try:
                self._socket.close()
            finally:
                self._socket = None
                self._telnet = TelnetFilter()
                self._text = ""

    def mute_voice_lift(self) -> None:
        """Mute ``CL_Master``."""
        self._command(mute_command(MASTER_TAG))

    def mute_measurement(self) -> None:
        """Mute ``CL_MeasMaster``: every measurement path, one command (ADR-0019)."""
        self._command(mute_command(MEASUREMENT_MASTER_TAG))

    def _open(self, deadline_s: float) -> socket.socket:
        if self._socket is not None:
            return self._socket
        try:
            sock = socket.create_connection(self._address, timeout=_left(deadline_s))
        except OSError as error:
            msg = f"safety connection to the Tesira at {self._address[0]} failed: {error}"
            raise DeviceConnectionError(msg) from error
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        _enable_keepalive(sock)
        self._socket = sock
        return sock

    def _command(self, line: str) -> None:
        deadline_s = time.monotonic() + self._timeout_s
        sock = self._open(deadline_s)
        try:
            sock.settimeout(_left(deadline_s))
            sock.sendall((line + LINE_END).encode(_ENCODING))
            answer = self._read_answer(sock, deadline_s)
        except OSError as error:  # includes TimeoutError: the mute's time ran out
            self.close()
            msg = f"safety connection lost while sending {line!r}: {error}"
            raise DeviceConnectionError(msg) from error
        if answer.startswith(ERROR_PREFIX):
            msg = f"Tesira refused {line!r}: {answer}"
            raise DeviceCommandError(msg)

    def _take(self, sock: socket.socket, data: bytes) -> None:
        text, reply = self._telnet.feed(data)
        if reply:
            sock.settimeout(self._timeout_s)
            sock.sendall(reply)
        self._text += text.decode(_ENCODING, errors="replace")

    def _discard_unsolicited(self) -> None:
        """Drop complete lines that arrived between commands (greeting, publish lines)."""
        while "\n" in self._text:
            raw, self._text = self._text.split("\n", 1)
            if line := _clean(raw):
                _LOGGER.debug("safety connection skipped %r", line)

    def _read_answer(self, sock: socket.socket, deadline_s: float) -> str:
        """The first "+OK" or "-ERR" line; echoes and publish lines are skipped."""
        while True:
            while "\n" in self._text:
                raw, self._text = self._text.split("\n", 1)
                answer = _clean(raw)
                if answer.startswith((OK_PREFIX, ERROR_PREFIX)):
                    return answer
                if answer:
                    _LOGGER.debug("safety connection skipped %r", answer)
            sock.settimeout(_left(deadline_s))
            data = sock.recv(_READ_SIZE)
            if not data:
                msg = "the Tesira closed the safety connection"
                raise ConnectionResetError(msg)
            self._take(sock, data)


def _clean(raw: str) -> str:
    """A line without CR, the NUL of a Telnet CR NUL, and surrounding spaces."""
    return raw.replace("\x00", "").strip()


def _enable_keepalive(sock: socket.socket) -> None:
    """TCP keepalive with the short timing above, where the OS lets us set it."""
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    if sys.platform == "win32":
        keepalive_vals = getattr(socket, "SIO_KEEPALIVE_VALS", None)
        if keepalive_vals is not None:
            sock.ioctl(  # type: ignore[attr-defined,unused-ignore]
                keepalive_vals,
                (1, KEEPALIVE_IDLE_S * _MS_PER_S, KEEPALIVE_INTERVAL_S * _MS_PER_S),
            )
    else:
        # macOS names the idle time TCP_KEEPALIVE, Linux TCP_KEEPIDLE.
        for name, value in (
            ("TCP_KEEPIDLE", KEEPALIVE_IDLE_S),
            ("TCP_KEEPALIVE", KEEPALIVE_IDLE_S),
            ("TCP_KEEPINTVL", KEEPALIVE_INTERVAL_S),
            ("TCP_KEEPCNT", KEEPALIVE_PROBES),
        ):
            option = getattr(socket, name, None)
            if option is not None:
                sock.setsockopt(socket.IPPROTO_TCP, option, value)


def _left(deadline_s: float) -> float:
    left = deadline_s - time.monotonic()
    if left <= 0.0:
        msg = "safety connection: no time left for this mute"
        raise TimeoutError(msg)
    return left
