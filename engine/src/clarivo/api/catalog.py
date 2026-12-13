"""The methods and notifications the API server itself provides (task 3.2).

Authentication, E-STOP, cancelling a request and LAN mode belong to the server; methods that
run use cases are declared next to their code and passed to the server by ``bootstrap``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from clarivo.api.methods import Access, Empty, MethodSpec

# ---------------------------------------------------------------------- parameters and results


@dataclass(frozen=True, slots=True)
class LocalLogin:
    """``auth.local``: the token the desktop shell gave the engine and its UI."""

    token: str


@dataclass(frozen=True, slots=True)
class PairRequest:
    """``auth.pair``: an iPad gives the PIN shown on the laptop, and its name."""

    pin: str
    device_name: str


@dataclass(frozen=True, slots=True)
class PairResult:
    """The device token, for the iPad to keep: it reconnects with it, without the PIN."""

    device_id: str
    token: str


@dataclass(frozen=True, slots=True)
class ResumeRequest:
    """``auth.resume``: a paired iPad reconnects with its device token."""

    token: str


@dataclass(frozen=True, slots=True)
class DeviceInfo:
    """A paired iPad."""

    device_id: str
    name: str


@dataclass(frozen=True, slots=True)
class TripRequest:
    """``estop.trip``: why, in a few words.

    Optional; any value is accepted, so a press never fails on its parameters.
    """

    reason: str = "operator"


@dataclass(frozen=True, slots=True)
class EstopState:
    """Whether the E-STOP is tripped, and the reason of its first trip."""

    tripped: bool
    reason: str | None


@dataclass(frozen=True, slots=True)
class CancelRequest:
    """``request.cancel``: the id of a running request of this connection, as a string.

    Ids are matched by their text, so ``1`` and ``"1"`` name the same request; the server
    refuses a second running request with the same text.
    """

    request_id: str


@dataclass(frozen=True, slots=True)
class RevokeRequest:
    """``lan.revoke``: the device to unpair."""

    device_id: str


@dataclass(frozen=True, slots=True)
class LanStatus:
    """LAN mode, for the laptop: the PIN to show, the port iPads connect to, the devices."""

    enabled: bool
    pin: str | None
    port: int | None
    devices: tuple[DeviceInfo, ...]


@dataclass(frozen=True, slots=True)
class ServerInfo:
    """What the laptop UI needs besides this connection.

    Attributes:
        estop_port: Loopback port of the safety process's direct E-STOP line; the UI sends
            each press there as well as to ``estop.trip`` (ADR-0018, 2026-12-13). None when
            the engine runs without a safety process.
    """

    estop_port: int | None


@dataclass(frozen=True, slots=True)
class ProgressNote:
    """``progress`` notification: how far a running request is."""

    request_id: str
    fraction: float
    message: str


@dataclass(frozen=True, slots=True)
class EstopReportNote:
    """``estop.report`` notification: what the Tesira confirmed after an E-STOP.

    Only what happened is reported (ui-design §2): ``confirmed`` is False until the Tesira
    accepted both mutes, and the UI then tells the engineer to switch the amplifiers off.
    """

    reason: str
    confirmed: bool
    voice_lift_muted: bool
    measurement_muted: bool
    errors: tuple[str, ...]


# --------------------------------------------------------------------------------- methods

AUTH_LOCAL: Final = MethodSpec(
    "auth.local", LocalLogin, Empty, Access.AUTHENTICATION, "Laptop UI: log in with its token."
)
AUTH_PAIR: Final = MethodSpec(
    "auth.pair", PairRequest, PairResult, Access.AUTHENTICATION, "iPad: pair with the PIN."
)
AUTH_RESUME: Final = MethodSpec(
    "auth.resume",
    ResumeRequest,
    DeviceInfo,
    Access.AUTHENTICATION,
    "iPad: reconnect with its device token.",
)
ESTOP_TRIP: Final = MethodSpec(
    "estop.trip",
    TripRequest,
    EstopState,
    Access.REMOTE,
    "Stop all sound now; handled before any other message.",
)
ESTOP_STATUS: Final = MethodSpec(
    "estop.status", Empty, EstopState, Access.REMOTE, "Whether the E-STOP is tripped."
)
ESTOP_RESET: Final = MethodSpec(
    "estop.reset",
    Empty,
    EstopState,
    Access.LOCAL,
    "Re-arm after an E-STOP; unmutes nothing (unmuting is a separate, ramped step).",
)
REQUEST_CANCEL: Final = MethodSpec(
    "request.cancel", CancelRequest, Empty, Access.REMOTE, "Cancel a running request."
)
SERVER_INFO: Final = MethodSpec(
    "server.info", Empty, ServerInfo, Access.LOCAL, "The direct E-STOP port, for the laptop UI."
)
LAN_ENABLE: Final = MethodSpec(
    "lan.enable", Empty, LanStatus, Access.LOCAL, "Switch LAN mode on; makes a PIN."
)
LAN_DISABLE: Final = MethodSpec(
    "lan.disable", Empty, LanStatus, Access.LOCAL, "Switch LAN mode off; unpairs every iPad."
)
LAN_STATUS: Final = MethodSpec("lan.status", Empty, LanStatus, Access.LOCAL, "LAN mode state.")
LAN_REVOKE: Final = MethodSpec(
    "lan.revoke", RevokeRequest, LanStatus, Access.LOCAL, "Unpair one iPad."
)

SERVER_METHODS: Final[tuple[MethodSpec[object, object], ...]] = (
    AUTH_LOCAL,
    AUTH_PAIR,
    AUTH_RESUME,
    ESTOP_TRIP,
    ESTOP_STATUS,
    ESTOP_RESET,
    REQUEST_CANCEL,
    SERVER_INFO,
    LAN_ENABLE,
    LAN_DISABLE,
    LAN_STATUS,
    LAN_REVOKE,
)

# Notifications the server sends, by method name.
NOTIFICATIONS: Final[dict[str, type]] = {
    "progress": ProgressNote,
    "estop.report": EstopReportNote,
}
