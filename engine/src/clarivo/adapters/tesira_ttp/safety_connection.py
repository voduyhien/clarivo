"""The dedicated TTP safety connection: the two E-STOP mutes only (ADR-0016, ADR-0017, ADR-0019).

Implements ``EmergencyMute``. Runs inside the safety process (ADR-0018), never shares the normal
command queue, and keeps every call within ``EMERGENCY_MUTE_TIMEOUT_S``: a call that cannot
connect, send or get an answer in time raises, and the caller (``send_mutes``) retries. A lost
socket is reopened on the next call, within that call's time.

Whether the Tesira accepts this second TTP session next to the normal one is TO VERIFY on the
bench (ADR-0016).
"""

from __future__ import annotations

import logging
import socket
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
_READ_SIZE: Final = 4096
_ENCODING: Final = "ascii"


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

    def connect(self, timeout_s: float | None = None) -> None:
        """Open the session now (at start-up, so the first E-STOP does not have to).

        Raises:
            DeviceConnectionError: If the Tesira cannot be reached within ``timeout_s``
                (default: the mute timeout).
        """
        self._open(time.monotonic() + (timeout_s or self._timeout_s))

    def close(self) -> None:
        """Close the session; a later mute reopens it."""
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

    def _read_answer(self, sock: socket.socket, deadline_s: float) -> str:
        """The first "+OK" or "-ERR" line; the banner, echoes and publish lines are skipped."""
        while True:
            while "\n" in self._text:
                raw, self._text = self._text.split("\n", 1)
                answer = raw.strip()
                if answer.startswith((OK_PREFIX, ERROR_PREFIX)):
                    return answer
                if answer:
                    _LOGGER.debug("safety connection skipped %r", answer)
            sock.settimeout(_left(deadline_s))
            data = sock.recv(_READ_SIZE)
            if not data:
                msg = "the Tesira closed the safety connection"
                raise ConnectionResetError(msg)
            text, reply = self._telnet.feed(data)
            if reply:
                sock.sendall(reply)
            self._text += text.decode(_ENCODING, errors="replace")


def _left(deadline_s: float) -> float:
    left = deadline_s - time.monotonic()
    if left <= 0.0:
        msg = "safety connection: no time left for this mute"
        raise TimeoutError(msg)
    return left
