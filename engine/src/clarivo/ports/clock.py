"""Clock port: monotonic time and cancellable waiting, replaceable in tests."""

from __future__ import annotations

from typing import Protocol

from clarivo.ports.cancellation import CancelToken


class Clock(Protocol):
    """Monotonic time source."""

    def monotonic_s(self) -> float:
        """Seconds on a monotonic clock (only differences are meaningful)."""
        ...

    def sleep_s(self, duration_s: float, cancel: CancelToken) -> None:
        """Wait ``duration_s`` seconds, or less if ``cancel`` is cancelled.

        Raises:
            OperationCancelledError: If ``cancel`` was cancelled before or during the wait.
        """
        ...
