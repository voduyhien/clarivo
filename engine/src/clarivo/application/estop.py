"""E-STOP on the DSP side: mutes sent on the dedicated safety connection (ADR-0016, ADR-0017).

``SafetyGuard.trip()`` only sets a flag, so it never waits for the network. A background thread
of ``EmergencyStop`` wakes on that flag and sends, on the ``EmergencyMute`` port (the safety
connection, never the normal command queue):

1. ``mute_voice_lift()``: ``CL_Master``, the voice-lift branch and the G test path;
2. ``mute_measurement()``: ``CL_MeasMute``, every measurement path.

ADR-0017 fixes this order and the budget: both sent at most 100 ms after the press. A failed
mute is retried (decision P2 of task 2.3); if one never succeeds the other is still sent, and the
report says the DSP did not confirm, so the UI can tell the engineer to switch the amplifiers
off. The audio side is silent anyway from the next block (``guarded_audio``).

A reset of the guard unmutes nothing: unmuting is a separate, explicit, ramped step (P5).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from clarivo.application.safety import SafetyGuard
from clarivo.ports.emergency import EmergencyMute

_LOGGER = logging.getLogger(__name__)

# ADR-0016 and ADR-0017: both Tesira mutes sent at most 100 ms after the press.
ESTOP_MUTE_BUDGET_S: Final = 0.100
# Decision P2 of task 2.3 (proposal): three attempts per mute, 100 ms apart.
MUTE_ATTEMPTS: Final = 3
MUTE_RETRY_INTERVAL_S: Final = 0.100
# While idle the thread wakes on the trip itself; this timeout only bounds how fast close() ends.
_IDLE_TIMEOUT_S: Final = 0.1


@dataclass(frozen=True, slots=True)
class EstopReport:
    """What the DSP side of one E-STOP did.

    Attributes:
        reason: Reason of the trip.
        noticed_at_s: Monotonic time the thread woke on the trip.
        voice_lift_muted_at_s: Monotonic time ``CL_Master`` was muted; None if it never was.
        measurement_muted_at_s: Monotonic time ``CL_MeasMute`` was muted; None if never.
        errors: One message per failed attempt.
    """

    reason: str
    noticed_at_s: float
    voice_lift_muted_at_s: float | None
    measurement_muted_at_s: float | None
    errors: tuple[str, ...]

    @property
    def confirmed(self) -> bool:
        """True if the DSP accepted both mutes."""
        return self.voice_lift_muted_at_s is not None and self.measurement_muted_at_s is not None


ReportListener = Callable[[EstopReport], None]


class EmergencyStop:
    """Watches the guard and mutes the DSP on every trip."""

    def __init__(
        self,
        guard: SafetyGuard,
        muter: EmergencyMute,
        *,
        retry_interval_s: float = MUTE_RETRY_INTERVAL_S,
        on_report: ReportListener | None = None,
    ) -> None:
        """Create the watcher; ``start()`` runs it.

        Args:
            guard: The session's safety guard.
            muter: The safety connection to the DSP.
            retry_interval_s: Pause between attempts of a failed mute.
            on_report: Called on the watcher thread after each E-STOP; must return quickly.
        """
        self._guard = guard
        self._muter = muter
        self._retry_interval_s = retry_interval_s
        self._on_report = on_report
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._handled = 0
        self._lock = threading.Lock()
        self._report: EstopReport | None = None
        self._report_ready = threading.Event()

    def start(self) -> None:
        """Start the watcher thread; a second call does nothing."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="clarivo-estop", daemon=True)
        self._thread.start()

    def close(self) -> None:
        """Stop the watcher thread and wait for it; a second call does nothing."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None

    def wait_for_report(self, timeout_s: float) -> EstopReport | None:
        """Wait for the report of the next (or a just finished) E-STOP and consume it.

        Returns:
            The report, or None if none arrived within ``timeout_s``.
        """
        if not self._report_ready.wait(timeout_s):
            return None
        with self._lock:
            self._report_ready.clear()
            return self._report

    def _run(self) -> None:
        while not self._stop.is_set():
            if not self._guard.wait_until_tripped(_IDLE_TIMEOUT_S):
                continue
            count = self._guard.trip_count
            if count == self._handled:
                # The trip already handled: sleep until a reset. If the count of a new trip is
                # not visible yet, the guard is not armed either and this returns at once.
                self._guard.wait_until_reset(_IDLE_TIMEOUT_S)
                continue
            self._handled = count
            self._publish(self._mute_all())

    def _mute_all(self) -> EstopReport:
        noticed_at_s = time.monotonic()
        errors: list[str] = []
        voice_lift_at = self._send("CL_Master", self._muter.mute_voice_lift, errors)
        measurement_at = self._send("CL_MeasMute", self._muter.mute_measurement, errors)
        report = EstopReport(
            reason=self._guard.trip_reason or "unknown",
            noticed_at_s=noticed_at_s,
            voice_lift_muted_at_s=voice_lift_at,
            measurement_muted_at_s=measurement_at,
            errors=tuple(errors),
        )
        if not report.confirmed:
            _LOGGER.error(
                "E-STOP: the DSP did not confirm every mute (%s); switch the amplifiers off",
                "; ".join(errors),
            )
        return report

    def _send(self, what: str, mute: Callable[[], None], errors: list[str]) -> float | None:
        for attempt in range(1, MUTE_ATTEMPTS + 1):
            try:
                mute()
            except Exception as error:  # noqa: BLE001 - every failure is logged, reported, retried
                message = f"mute {what}, attempt {attempt}: {error}"
                _LOGGER.warning("E-STOP %s", message)
                errors.append(message)
                if attempt < MUTE_ATTEMPTS:
                    self._stop.wait(self._retry_interval_s)
            else:
                return time.monotonic()
        return None

    def _publish(self, report: EstopReport) -> None:
        with self._lock:
            self._report = report
            self._report_ready.set()
        if self._on_report is not None:
            try:
                self._on_report(report)
            except Exception:
                _LOGGER.exception("E-STOP report listener failed")
