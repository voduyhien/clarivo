"""Leaves the system safe when a measurement ends abnormally (CLAUDE.md §6).

Wrap every measurement that touches the DSP or plays sound::

    with SafeMeasurementSession(guard, dsp):
        ...

- An unhandled error or a lost connection trips the E-STOP (stimulus silent, both Tesira mutes
  sent by the safety process, ADR-0018) and recalls the safe preset (decision P3 of task 2.3).
  The engineer resets the E-STOP before measuring again.
- A cancel is not a fault: the safe preset is recalled without a trip.
- A clean exit changes nothing; the use case leaves the DSP as it should be.

The original error is always re-raised; a failed recall is logged and noted on it, never hidden.
"""

from __future__ import annotations

import logging
from types import TracebackType

from clarivo.application.safety import SafetyGuard
from clarivo.ports.dsp_controller import DspSafeState
from clarivo.ports.errors import OperationCancelledError

_LOGGER = logging.getLogger(__name__)


class SafeMeasurementSession:
    """Context manager that trips and restores the safe DSP state on an abnormal exit."""

    def __init__(self, guard: SafetyGuard, dsp: DspSafeState) -> None:
        """Create a session.

        Args:
            guard: The session's safety guard.
            dsp: Recalls the safe preset.
        """
        self._guard = guard
        self._dsp = dsp

    def __enter__(self) -> SafeMeasurementSession:
        """Enter the session."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Trip on an error (not on a cancel) and recall the safe preset; never suppress."""
        if exc is None:
            return
        if not isinstance(exc, OperationCancelledError):
            self._guard.trip(f"measurement failed: {type(exc).__name__}: {exc}")
        try:
            self._dsp.restore_safe_state()
        except Exception as restore_error:  # reason: logged and noted on the original error
            _LOGGER.exception("could not restore the safe DSP state after %r", exc)
            exc.add_note(f"restoring the safe state also failed: {restore_error!r}")
