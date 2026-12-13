"""How API methods are declared: name, parameter and result types, who may call them.

A method's parameters and result are frozen dataclasses, converted by the same code as the
project file (``application.serialization``), so the JSON Schema the UI is built from comes
from the same type hints (task 3.2).

Access follows CLAUDE.md §6: an iPad may press E-STOP, trigger a measurement and view results;
it may not change levels, apply a design or run a ring-out. Every method is ``LOCAL`` (the
laptop only) unless it is one of those, and a test checks the full list of ``REMOTE`` methods.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from clarivo.ports.cancellation import CancelToken, ProgressCallback


class Access(Enum):
    """Who may call a method."""

    LOCAL = "local"  # the laptop's own UI only
    REMOTE = "remote"  # also a paired iPad (CLAUDE.md §6)
    AUTHENTICATION = "authentication"  # the first message of a connection, before it is known


class ClientKind(Enum):
    """What a connection proved it is."""

    LOCAL = "local"
    REMOTE = "remote"


@dataclass(frozen=True, slots=True)
class Empty:
    """No parameters, or no result."""


@dataclass(frozen=True, slots=True)
class MethodSpec[P, R]:
    """What a method takes and gives, without its code; enough for the JSON Schema.

    Attributes:
        name: ``group.action``, such as ``estop.trip``.
        params: Dataclass of the named parameters.
        result: Dataclass of the result.
        access: Who may call it.
        summary: One line for the schema and the UI developers.
    """

    name: str
    params: type[P]
    result: type[R]
    access: Access
    summary: str


@dataclass(frozen=True, slots=True)
class CallContext:
    """What a method's code gets besides its parameters.

    Attributes:
        cancel: Cancelled by ``request.cancel``, a dropped connection or the server stopping.
        progress: Sends ``progress`` notifications to the caller; call from any thread.
        client: Who called.
        device_id: The paired iPad, for a remote caller; None for the laptop.
    """

    cancel: CancelToken
    progress: ProgressCallback
    client: ClientKind
    device_id: str | None = None


@dataclass(frozen=True, slots=True)
class Method[P, R]:
    """A method with its code. The code runs in a worker thread and may block.

    Attributes:
        spec: Its declaration.
        handler: Called with the decoded parameters; its result is encoded for the caller.
    """

    spec: MethodSpec[P, R]
    handler: Callable[[P, CallContext], R]
