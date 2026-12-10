"""Cancellation and progress for long, blocking operations (ADR-0016).

Ports and use cases are synchronous and blocking; a long operation takes a ``CancelToken`` and
a ``ProgressCallback``. The token may be cancelled from any thread (the api worker, the E-STOP).
"""

from __future__ import annotations

import math
import threading
from collections.abc import Callable
from dataclasses import dataclass

from clarivo.ports.errors import InvalidPortValueError, OperationCancelledError


class CancelToken:
    """A thread-safe, one-way cancellation flag; the first reason is kept."""

    def __init__(self) -> None:
        """Create a token that is not cancelled."""
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._reason: str | None = None

    @property
    def is_cancelled(self) -> bool:
        """True once ``cancel`` has been called."""
        return self._event.is_set()

    @property
    def reason(self) -> str | None:
        """The reason given to the first ``cancel``, or None."""
        with self._lock:
            return self._reason

    def cancel(self, reason: str) -> None:
        """Cancel the operation. Thread-safe and idempotent.

        Args:
            reason: Why, for the log and the error message.
        """
        with self._lock:
            if self._reason is None:
                self._reason = reason
        self._event.set()

    def wait(self, timeout_s: float) -> bool:
        """Block until cancelled or ``timeout_s`` has passed; return ``is_cancelled``."""
        return self._event.wait(timeout_s)

    def raise_if_cancelled(self) -> None:
        """Raise if cancelled.

        Raises:
            OperationCancelledError: If ``cancel`` has been called.
        """
        if self._event.is_set():
            msg = f"operation cancelled: {self.reason}"
            raise OperationCancelledError(msg)


@dataclass(frozen=True, slots=True)
class Progress:
    """Progress of a long operation.

    Attributes:
        fraction: Done so far, 0..1.
        message: Short description of the current step.
    """

    fraction: float
    message: str

    def __post_init__(self) -> None:
        if not (math.isfinite(self.fraction) and 0.0 <= self.fraction <= 1.0):
            msg = f"progress fraction must be within [0, 1], got {self.fraction!r}"
            raise InvalidPortValueError(msg)


ProgressCallback = Callable[[Progress], None]
"""Called from the worker thread of the operation; must return quickly."""


def no_progress(_: Progress) -> None:
    """A progress callback that ignores progress."""
