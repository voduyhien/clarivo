"""E-STOP on the DSP side: the two Tesira mutes and their report (ADR-0016 to ADR-0019).

``SafetyGuard.trip()`` sets a flag and signals the safety process (``EstopSignal``, ADR-0018). That
separate OS process, which shares no GIL with measuring and analysis, calls ``send_mutes`` on the
``EmergencyMute`` port (the safety connection, never the normal command queue):

1. ``mute_voice_lift()``: ``CL_Master``, the voice-lift branch and the G test path;
2. ``mute_measurement()``: ``CL_MeasMaster``, every measurement path (ADR-0019).

ADR-0017 fixes this order and the budget: both sent at most 100 ms after the press. Both are
sent once, in that order, before any retry; then only the failed ones are retried (decision P2
of task 2.3), so a failing first mute never delays the second. The report says whether the DSP
confirmed both, so the UI can tell the engineer to switch the amplifiers off. A reset unmutes
nothing; unmuting is a separate, explicit, ramped step (P5).

Times are wall-clock (``estop_clock_s``, ``time.perf_counter``) on purpose: the budget is about
real time, and the ``Clock`` port exists for logic that tests drive with a fake clock.
``time.perf_counter`` is one system-wide clock on macOS (``mach_absolute_time``) and Windows
(``QueryPerformanceCounter``), so times taken in the safety process compare with the press in the
engine. ``time.monotonic`` is not used: on Windows, Python 3.12 reads it from a 15.6 ms tick
(review of the safety process B8).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from clarivo.ports.emergency import EmergencyMute

_LOGGER = logging.getLogger(__name__)

# ADR-0016 and ADR-0017: both Tesira mutes sent at most 100 ms after the press.
ESTOP_MUTE_BUDGET_S: Final = 0.100
# Decision P2 of task 2.3: three attempts per mute, 100 ms apart.
MUTE_ATTEMPTS: Final = 3
MUTE_RETRY_INTERVAL_S: Final = 0.100

# The E-STOP timing clock (see the module docstring).
estop_clock_s: Final = time.perf_counter

_VOICE_LIFT: Final = "voice_lift"
_MEASUREMENT: Final = "measurement"


@dataclass(frozen=True, slots=True)
class EstopReport:
    """What the DSP side of one E-STOP did.

    Attributes:
        reason: Reason of the trip.
        noticed_at_s: Time (``estop_clock_s``) the safety process started sending.
        voice_lift_muted_at_s: Time the DSP confirmed the ``CL_Master`` mute; None if it
            never did.
        measurement_muted_at_s: Same for ``CL_MeasMaster`` (ADR-0019).
        errors: One message per failed attempt.
        voice_lift_sent_at_s: Time the confirmed ``CL_Master`` mute left the safety process;
            None if none was confirmed.
        measurement_sent_at_s: Same for ``CL_MeasMaster``; the 100 ms budget ends here (ADR-0018
            §6).
    """

    reason: str
    noticed_at_s: float
    voice_lift_muted_at_s: float | None
    measurement_muted_at_s: float | None
    errors: tuple[str, ...]
    voice_lift_sent_at_s: float | None = None
    measurement_sent_at_s: float | None = None

    @property
    def confirmed(self) -> bool:
        """True if the DSP accepted both mutes."""
        return self.voice_lift_muted_at_s is not None and self.measurement_muted_at_s is not None


ReportListener = Callable[[EstopReport], None]


def send_mutes(
    muter: EmergencyMute,
    *,
    reason: str,
    retry_interval_s: float = MUTE_RETRY_INTERVAL_S,
    wait: Callable[[float], object] = time.sleep,
) -> EstopReport:
    """Send both E-STOP mutes in ADR-0017's order, retrying only the failed ones (P2).

    Args:
        muter: The safety connection.
        reason: Why the E-STOP tripped, for the report.
        retry_interval_s: Pause between rounds of retries.
        wait: Sleeps between rounds; a stop event's ``wait`` ends the pause early.

    Returns:
        The report; ``confirmed`` is False if a mute failed every attempt.
    """
    noticed_at_s = estop_clock_s()
    errors: list[str] = []
    mutes: dict[str, Callable[[], None]] = {
        _VOICE_LIFT: muter.mute_voice_lift,
        _MEASUREMENT: muter.mute_measurement,
    }
    sent_at: dict[str, float] = {}
    confirmed_at: dict[str, float] = {}
    for attempt in range(1, MUTE_ATTEMPTS + 1):
        if attempt > 1:
            wait(retry_interval_s)
        for name, mute in mutes.items():
            if name in confirmed_at:
                continue
            started_s = estop_clock_s()
            try:
                mute()
            except Exception as error:
                message = f"mute {name}, attempt {attempt}: {error!r}"
                _LOGGER.warning("E-STOP %s", message, exc_info=attempt == MUTE_ATTEMPTS)
                errors.append(message)
            else:
                sent_at[name] = started_s
                confirmed_at[name] = estop_clock_s()
        if len(confirmed_at) == len(mutes):
            break
    report = EstopReport(
        reason=reason,
        noticed_at_s=noticed_at_s,
        voice_lift_muted_at_s=confirmed_at.get(_VOICE_LIFT),
        measurement_muted_at_s=confirmed_at.get(_MEASUREMENT),
        errors=tuple(errors),
        voice_lift_sent_at_s=sent_at.get(_VOICE_LIFT),
        measurement_sent_at_s=sent_at.get(_MEASUREMENT),
    )
    if not report.confirmed:
        _LOGGER.error(
            "E-STOP: the DSP did not confirm every mute (%s); switch the amplifiers off",
            "; ".join(errors),
        )
    return report


class EstopReports:
    """The latest E-STOP report, for the UI: a listener and a blocking wait.

    Thread-safe; ``publish`` is called by whatever receives reports from the safety process.
    """

    def __init__(self, on_report: ReportListener | None = None) -> None:
        """Create an empty box; ``on_report`` is called on every report and must return quickly."""
        self._listeners: list[ReportListener] = [] if on_report is None else [on_report]
        self._lock = threading.Lock()
        self._report: EstopReport | None = None
        self._ready = threading.Event()

    def add_listener(self, listener: ReportListener) -> Callable[[], None]:
        """Call ``listener`` on every later report too; it must return quickly.

        Returns:
            A function that removes the listener again; calling it twice is harmless.
        """
        with self._lock:
            self._listeners.append(listener)

        def remove() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return remove

    def publish(self, report: EstopReport) -> None:
        """Keep ``report`` as the latest and call each listener; a failing listener is logged."""
        with self._lock:
            self._report = report
            self._ready.set()
            listeners = tuple(self._listeners)
        for listener in listeners:
            try:
                listener(report)
            except Exception:  # reason: a broken UI listener must not stop E-STOP reports
                _LOGGER.exception("E-STOP report listener failed")

    def wait_for_report(self, timeout_s: float) -> EstopReport | None:
        """Wait for the next (or a just published) report and consume it.

        Returns:
            The report, or None if none arrived within ``timeout_s``.
        """
        if not self._ready.wait(timeout_s):
            return None
        with self._lock:
            self._ready.clear()
            return self._report
