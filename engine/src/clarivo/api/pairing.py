"""Who may use the API: the laptop's token, and iPads paired by PIN (CLAUDE.md §6, decision P5).

- **Laptop.** The desktop shell starts the engine with a random token and gives the same token
  to its own UI; a connection on the loopback address proves it knows the token. Another program
  on the laptop, or a web page, does not know it.
- **iPad (LAN mode).** Off until the engineer switches it on. Each switch-on makes a new 6-digit
  PIN; an iPad that gives it gets a device token, so it can reconnect after a Wi-Fi drop without
  the PIN. At most two iPads. Five wrong PINs lock pairing for one minute; the count is cleared
  only by that lock running out, so a paired device does not reset it. Switching LAN off
  forgets the PIN and every device.

PINs and tokens are never logged and never appear in error messages or ``repr``. Tokens are kept
as SHA-256 digests only. Thread-safe.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import threading
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

_LOGGER = logging.getLogger(__name__)

# Decision P5 (2026-12-13).
PIN_DIGITS: Final = 6
MAX_REMOTE_DEVICES: Final = 2
MAX_PIN_FAILURES: Final = 5
LOCKOUT_S: Final = 60.0
# 32 random bytes as URL-safe text: 43 characters, 256 bits.
_TOKEN_BYTES: Final = 32
# The shell's token must be at least 128 bits of hex.
MIN_LOCAL_TOKEN_CHARACTERS: Final = 32
MAX_DEVICE_NAME_CHARACTERS: Final = 40
_DEVICE_ID_BYTES: Final = 6

# Control and format characters, which could fake log lines or hide the name.
_HIDDEN_CATEGORIES: Final = frozenset({"Cc", "Cf"})


class PairingError(Exception):
    """A pairing or reconnection was refused; the message says why, never with a secret."""


@dataclass(frozen=True, slots=True)
class PairedDevice:
    """An iPad paired in LAN mode.

    Attributes:
        device_id: Short id, for the laptop to name or revoke it.
        name: The name the iPad gave, cleaned.
        paired_at_s: When it paired (the pairing clock).
    """

    device_id: str
    name: str
    paired_at_s: float


class Pairing:
    """The laptop's token and the LAN pairing state."""

    def __init__(self, local_token: str, *, clock: Callable[[], float] = time.monotonic) -> None:
        """Create the state with LAN mode off.

        Args:
            local_token: The token the desktop shell gave the engine and its UI.
            clock: Seconds, for the lock after wrong PINs.

        Raises:
            ValueError: If the token is shorter than ``MIN_LOCAL_TOKEN_CHARACTERS``.
        """
        if len(local_token) < MIN_LOCAL_TOKEN_CHARACTERS:
            msg = f"the local token must have at least {MIN_LOCAL_TOKEN_CHARACTERS} characters"
            raise ValueError(msg)
        self._local_digest = _digest(local_token)
        self._clock = clock
        self._lock = threading.Lock()
        self._pin: str | None = None
        self._devices: dict[bytes, PairedDevice] = {}
        self._failures = 0
        self._locked_until_s: float | None = None

    def __repr__(self) -> str:
        """Say what state pairing is in, without any secret."""
        return f"Pairing(lan_enabled={self.lan_enabled}, devices={len(self._devices)})"

    def check_local(self, token: str) -> bool:
        """True if ``token`` is the laptop's token (constant-time comparison)."""
        return hmac.compare_digest(_digest(token), self._local_digest)

    @property
    def lan_enabled(self) -> bool:
        """True while LAN mode is on."""
        with self._lock:
            return self._pin is not None

    @property
    def pin(self) -> str | None:
        """The PIN while LAN mode is on, for the laptop to show; None when off."""
        with self._lock:
            return self._pin

    def enable_lan(self) -> str:
        """Switch LAN mode on and return its PIN; when already on, the same PIN."""
        with self._lock:
            if self._pin is None:
                self._pin = f"{secrets.randbelow(10**PIN_DIGITS):0{PIN_DIGITS}d}"
                _LOGGER.info("LAN mode on")
            return self._pin

    def disable_lan(self) -> tuple[str, ...]:
        """Switch LAN mode off: the PIN and every device token stop working.

        Returns:
            The ids of the devices that were paired, so their connections can be closed.
        """
        with self._lock:
            revoked = tuple(device.device_id for device in self._devices.values())
            self._pin = None
            self._devices.clear()
            self._failures = 0
            self._locked_until_s = None
        _LOGGER.info("LAN mode off; %d device(s) unpaired", len(revoked))
        return revoked

    def pair(self, pin: str, device_name: str) -> tuple[PairedDevice, str]:
        """Pair an iPad that gives the PIN.

        Returns:
            The device and its token, to send to that iPad only.

        Raises:
            PairingError: If LAN mode is off, pairing is locked, the PIN is wrong, the name is
                unusable or two devices are already paired.
        """
        name = _clean_name(device_name)
        with self._lock:
            if self._pin is None:
                raise PairingError("LAN mode is off")
            now_s = self._clock()
            if self._locked_until_s is not None:
                if now_s < self._locked_until_s:
                    msg = f"pairing is locked after {MAX_PIN_FAILURES} wrong PINs; try later"
                    raise PairingError(msg)
                self._locked_until_s = None
                self._failures = 0
            if not hmac.compare_digest(_digest(pin), _digest(self._pin)):
                self._failures += 1
                if self._failures >= MAX_PIN_FAILURES:
                    self._locked_until_s = now_s + LOCKOUT_S
                    _LOGGER.warning("pairing locked for %.0f s after wrong PINs", LOCKOUT_S)
                raise PairingError("wrong PIN")
            if len(self._devices) >= MAX_REMOTE_DEVICES:
                msg = f"{MAX_REMOTE_DEVICES} devices are already paired; unpair one first"
                raise PairingError(msg)
            token = secrets.token_urlsafe(_TOKEN_BYTES)
            device = PairedDevice(
                device_id=secrets.token_hex(_DEVICE_ID_BYTES), name=name, paired_at_s=now_s
            )
            self._devices[_digest(token)] = device
        _LOGGER.info("device %s (%s) paired", device.device_id, device.name)
        return device, token

    def resume(self, token: str) -> PairedDevice:
        """The paired device that holds ``token``.

        Raises:
            PairingError: If no paired device holds it.
        """
        with self._lock:
            device = self._devices.get(_digest(token))
        if device is None:
            raise PairingError("this device is not paired; pair it again with the PIN")
        return device

    def is_paired(self, device_id: str) -> bool:
        """True while the device is paired."""
        with self._lock:
            return any(d.device_id == device_id for d in self._devices.values())

    def revoke(self, device_id: str) -> None:
        """Unpair a device; its token stops working.

        Raises:
            PairingError: If no device has that id.
        """
        with self._lock:
            for digest, device in self._devices.items():
                if device.device_id == device_id:
                    del self._devices[digest]
                    break
            else:
                raise PairingError("no paired device has that id")
        _LOGGER.info("device %s unpaired", device_id)

    def devices(self) -> tuple[PairedDevice, ...]:
        """The paired devices, oldest first."""
        with self._lock:
            return tuple(sorted(self._devices.values(), key=lambda d: d.paired_at_s))


def _digest(secret: str) -> bytes:
    return hashlib.sha256(secret.encode("utf-8", "surrogatepass")).digest()


def _clean_name(name: str) -> str:
    cleaned = "".join(c for c in name if unicodedata.category(c) not in _HIDDEN_CATEGORIES).strip()
    if not cleaned or len(cleaned) > MAX_DEVICE_NAME_CHARACTERS:
        msg = f"a device name has 1 to {MAX_DEVICE_NAME_CHARACTERS} visible characters"
        raise PairingError(msg)
    return cleaned
