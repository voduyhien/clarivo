"""E-STOP on the DSP side: mutes sent on the dedicated safety connection (ADR-0016, ADR-0017).

``SafetyGuard.trip()`` only sets a flag, so it never waits for the network. A background thread
of ``EmergencyStop`` wakes on that flag and sends, on the ``EmergencyMute`` port (the safety
connection, never the normal command queue):

1. ``mute_voice_lift()``: ``CL_Master``, the voice-lift branch and the G test path;
2. ``mute_measurement()``: ``CL_MeasMaster``, every measurement path (ADR-0019).

ADR-0017 fixes this order and the budget: both sent at most 100 ms after the press. Both are
sent once, in that order, before any retry; then only the failed ones are retried (decision P2
of task 2.3), so a failing first mute never delays the second. The report says whether the DSP
confirmed both, so the UI can tell the engineer to switch the amplifiers off.

Each trip episode (from one reset to the next) is handled once, also one that was reset before
the watcher ran (``SafetyGuard.wait_for_trip_other_than``). Several episodes that pass while the
watcher is busy sending are handled as one, by the next round of mutes; the DSP stays muted
anyway: a reset unmutes nothing; unmuting is a separate, explicit, ramped step (P5).

Times are wall-clock (``time.monotonic``) on purpose: the budget is about real time, and the
``Clock`` port exists for logic that tests drive with a fake clock.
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
# How long close() waits for the thread; longer than one round of mutes at the port timeout.
DEFAULT_JOIN_TIMEOUT_S: Final = 1.0
# Pause after an unexpected error in the loop, so a persistent fault cannot spin a CPU core.
_ERROR_BACKOFF_S: Final = 0.01

_VOICE_LIFT: Final = "voice_lift"
_MEASUREMENT: Final = "measurement"


@dataclass(frozen=True, slots=True)
class EstopReport:
    """What the DSP side of one E-STOP did.

    Attributes:
        reason: Reason of the trip.
        noticed_at_s: Monotonic time the thread woke on the trip.
        voice_lift_muted_at_s: Monotonic time ``CL_Master`` was muted; None if it never was.
        measurement_muted_at_s: Monotonic time ``CL_MeasMaster`` was muted (ADR-0019); None if
            never.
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
    """Watches the guard and mutes the DSP once per trip episode."""

    def __init__(
        self,
        guard: SafetyGuard,
        muter: EmergencyMute,
        *,
        retry_interval_s: float = MUTE_RETRY_INTERVAL_S,
        join_timeout_s: float = DEFAULT_JOIN_TIMEOUT_S,
        on_report: ReportListener | None = None,
    ) -> None:
        """Create the watcher; ``start()`` runs it.

        Args:
            guard: The session's safety guard.
            muter: The safety connection to the DSP.
            retry_interval_s: Pause between rounds of retries of failed mutes.
            join_timeout_s: How long ``close()`` waits for the thread.
            on_report: Called on the watcher thread after each E-STOP; must return quickly.
        """
        self._guard = guard
        self._muter = muter
        self._retry_interval_s = retry_interval_s
        self._join_timeout_s = join_timeout_s
        self._on_report = on_report
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._handled_episode: int | None = None
        self._lock = threading.Lock()
        self._report: EstopReport | None = None
        self._report_ready = threading.Event()

    @property
    def is_alive(self) -> bool:
        """True while the watcher thread runs; measure only while it does."""
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """Start the watcher thread; a second call does nothing."""
        if self.is_alive:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="clarivo-estop", daemon=True)
        self._thread.start()

    def close(self) -> None:
        """Stop the watcher thread, waiting at most ``join_timeout_s``; repeatable.

        If the thread is stuck in an adapter call past the timeout, it is left running and
        ``is_alive`` stays True, so a later ``start()`` does not create a second watcher.
        """
        self._stop.set()
        if self._thread is None:
            return
        self._thread.join(self._join_timeout_s)
        if self._thread.is_alive():
            _LOGGER.error(
                "E-STOP watcher did not stop within %.2f s: a mute call is stuck in the adapter",
                self._join_timeout_s,
            )
            return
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
            try:
                self._step()
            except Exception:
                # Never let E-STOP die silently for the rest of the session: log and go on.
                _LOGGER.critical("E-STOP watcher error; still watching", exc_info=True)
                self._stop.wait(_ERROR_BACKOFF_S)

    def _step(self) -> None:
        # Every trip episode is handled, also one that was already reset: sending the mutes
        # then is safe, a reset unmutes nothing (P5).
        episode = self._guard.wait_for_trip_other_than(self._handled_episode, _IDLE_TIMEOUT_S)
        if episode is None:
            return
        self._handled_episode = episode
        self._publish(self._mute_all())

    def _mute_all(self) -> EstopReport:
        noticed_at_s = time.monotonic()
        errors: list[str] = []
        mutes: dict[str, Callable[[], None]] = {
            _VOICE_LIFT: self._muter.mute_voice_lift,
            _MEASUREMENT: self._muter.mute_measurement,
        }
        sent_at: dict[str, float] = {}
        for attempt in range(1, MUTE_ATTEMPTS + 1):
            if attempt > 1:
                self._stop.wait(self._retry_interval_s)
            for name, mute in mutes.items():
                if name in sent_at:
                    continue
                try:
                    mute()
                except Exception as error:
                    message = f"mute {name}, attempt {attempt}: {error!r}"
                    _LOGGER.warning("E-STOP %s", message, exc_info=attempt == MUTE_ATTEMPTS)
                    errors.append(message)
                else:
                    sent_at[name] = time.monotonic()
            if len(sent_at) == len(mutes):
                break
        report = EstopReport(
            reason=self._guard.trip_reason or "unknown",
            noticed_at_s=noticed_at_s,
            voice_lift_muted_at_s=sent_at.get(_VOICE_LIFT),
            measurement_muted_at_s=sent_at.get(_MEASUREMENT),
            errors=tuple(errors),
        )
        if not report.confirmed:
            _LOGGER.error(
                "E-STOP: the DSP did not confirm every mute (%s); switch the amplifiers off",
                "; ".join(errors),
            )
        return report

    def _publish(self, report: EstopReport) -> None:
        with self._lock:
            self._report = report
            self._report_ready.set()
        if self._on_report is not None:
            try:
                self._on_report(report)
            except Exception:  # reason: a broken UI listener must not stop the E-STOP watcher
                _LOGGER.exception("E-STOP report listener failed")
