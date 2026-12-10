"""Operator port: the steps only the engineer can do, such as moving the M23 (task 2.6).

A use case asks for a placement and blocks until the engineer confirms it, or the operation is
cancelled. On the real bench this is a prompt in the UI (Phase 3); on the simulated bench the
adapter moves the virtual M23 or talker simulator at once.
"""

from __future__ import annotations

from typing import Protocol

from clarivo.ports.cancellation import CancelToken
from clarivo.ports.placement import Placement


class OperatorPrompts(Protocol):
    """Asks the engineer to do something in the room and waits for it."""

    def request_placement(self, placement: Placement, *, cancel: CancelToken) -> None:
        """Ask for the M23 or the talker simulator to be put somewhere; return once it is.

        Args:
            placement: Where to put which device.
            cancel: Cancels the wait.

        Raises:
            OperationCancelledError: If cancelled before the engineer confirmed.
        """
        ...
