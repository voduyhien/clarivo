"""Minimal Telnet option handling for TTP over TCP 23 (review 0.1 C22; no ``telnetlib``).

The Tesira opens a Telnet session with option negotiation (IAC sequences, RFC 854/855). Clarivo
needs no option: every DO is refused with WONT and every WILL with DONT, and subnegotiations
are skipped. What is left is the plain text of the TTP answers.
"""

from __future__ import annotations

from typing import Final

IAC: Final = 255  # "interpret as command", RFC 854
DONT: Final = 254
DO: Final = 253
WONT: Final = 252
WILL: Final = 251
SB: Final = 250  # subnegotiation begin, RFC 855
SE: Final = 240  # subnegotiation end
_REFUSAL: Final = {DO: WONT, WILL: DONT}
# An unfinished subnegotiation longer than this is dropped, so a broken peer cannot grow the
# buffer without limit. Clarivo accepts no option, so no real subnegotiation comes near it.
MAX_PENDING_BYTES: Final = 4096


class TelnetFilter:
    """Strips IAC sequences from received bytes and builds the refusals to send back.

    Keeps state between calls, so a sequence split across two reads is handled.
    """

    def __init__(self) -> None:
        """Start outside any sequence."""
        self._pending = b""

    def feed(self, data: bytes) -> tuple[bytes, bytes]:
        """Filter one read.

        Returns:
            The text bytes, and the bytes to send back (refusals; empty if none).
        """
        data = self._pending + data
        self._pending = b""
        text, reply = bytearray(), bytearray()
        i = 0
        while i < len(data):
            byte = data[i]
            if byte != IAC:
                text.append(byte)
                i += 1
                continue
            if i + 1 >= len(data):
                self._pending = data[i:]
                break
            command = data[i + 1]
            if command == IAC:  # an escaped 255 data byte
                text.append(IAC)
                i += 2
            elif command in (DO, DONT, WILL, WONT):
                if i + 2 >= len(data):
                    self._pending = data[i:]
                    break
                if command in _REFUSAL:
                    reply += bytes((IAC, _REFUSAL[command], data[i + 2]))
                i += 3
            elif command == SB:
                end = data.find(bytes((IAC, SE)), i + 2)
                if end < 0:
                    if len(data) - i <= MAX_PENDING_BYTES:
                        self._pending = data[i:]
                    break
                i = end + 2
            else:  # a two-byte command (NOP, GA ...): nothing to do
                i += 2
        return bytes(text), bytes(reply)
