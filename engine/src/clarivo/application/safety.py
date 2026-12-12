"""SafetyGuard: per-output level ceilings, gain ramps, applied levels and a thread-safe E-STOP.

Phase 1 task 1.0 (ADR-0016, review 0.1 decision A1), extended in task 2.3. Pure, synchronous
logic with no ports and no I/O: it authorises levels, plans ramps and tracks applied levels; it
never emits sound itself. The modules around it connect it to the ports (task 2.3):
``guarded_audio`` (every stimulus block checks the E-STOP), ``ramp`` (applies ramps),
``estop`` (Tesira mutes on the safety connection), ``feedback_watch`` (runs the feedback
detector of task 1.5 on the recorded blocks) and ``measurement_session`` (safe state on error).

Levels are **peak** dBFS of the digital stimulus sent from the PC (DVS). The guard does not see
the gain stages after that point (Tesira ``CL_MeasRouter``, ``CL_SpkLevel``, amplifiers), so these
ceilings are the first line of protection, not a guarantee of acoustic level.

The default values were decided by the product owner on 2026-12-03 (questions 1.0-Q1..Q4 and
1.0-B1 in ``docs/decisions/2026-12-03-phase1-open-questions.md``). Starting playback from
silence is not ramped: the sweep's own fade-in does that (1.0-Q3); its level must still be within
the ceiling.
"""

from __future__ import annotations

import dataclasses
import logging
import math
import threading
from dataclasses import dataclass
from enum import Enum
from typing import Final

from clarivo.application.errors import (
    EmergencyStopActiveError,
    InvalidLevelError,
    LevelAboveCeilingError,
    SafetyProcessNotReadyError,
)
from clarivo.ports.emergency import EstopSignal

_LOGGER = logging.getLogger(__name__)

# CLAUDE.md §6: no gain step larger than 3 dB without a ramp.
MAX_GAIN_STEP_DB: Final = 3.0

# Lowest level treated as a real signal; ramps up from mute start here.
# Decision 1.0-Q4 (2026-12-03): the minimum of a Tesira Level block; to be checked against the Biamp
# documentation together with the TTP commands (docs/bench/device-commands-1.3.md).
SILENCE_FLOOR_DBFS: Final = -100.0

# Digital full scale; no ceiling may be above it.
FULL_SCALE_DBFS: Final = 0.0

# Default peak ceilings per output path.
# Decision 1.0-Q1 (2026-12-03).
# Zone stimulus goes through the real speaker chain; the electrical G test path still reaches the
# speakers via CL_ZoneSum; the talker simulator is a small single driver (B15).
DEFAULT_ZONE_STIMULUS_CEILING_DBFS: Final = -12.0
DEFAULT_G_TEST_CEILING_DBFS: Final = -20.0
DEFAULT_TALKER_SIMULATOR_CEILING_DBFS: Final = -20.0

# Acoustic ceiling of the talker simulator, 10 dB above the default sweep level of 75 dBA at 1 m
# (B15). Applies only once the simulator's sensitivity is calibrated.
# Decision 1.0-Q2 (2026-12-03): dBA; sensitivity is dBA Leq of the Clarivo sweep at 0 dBFS peak.
MAX_TALKER_LEVEL_DBA_AT_1M: Final = 85.0

# Pause between ramp steps, applied by ``application.ramp.RampExecutor`` (task 2.3).
# 50 ms per 3 dB keeps a 20 dB change under 0.5 s.
# Decision 1.0-Q4 (2026-12-03).
RAMP_STEP_INTERVAL_MS: Final = 50.0

# Largest change plan_ramp accepts. No physical gain or level change exceeds ~200 dB (the whole
# range from the silence floor to full scale is 100 dB); larger inputs are caller bugs and would
# otherwise produce huge plans or overflow.
MAX_RAMP_SPAN_DB: Final = 200.0


def require_valid_level_dbfs(level_dbfs: float, what: str) -> None:
    """Check that a level is finite and inside [SILENCE_FLOOR_DBFS, FULL_SCALE_DBFS].

    A level exactly at the floor is accepted as the start/end of a ramp from/to mute.

    Args:
        level_dbfs: Level in dBFS.
        what: Name of the value, used in the error message.

    Raises:
        InvalidLevelError: If the level is non-finite or outside the range.
    """
    if not math.isfinite(level_dbfs):
        msg = f"{what} must be finite, got {level_dbfs!r}"
        raise InvalidLevelError(msg)
    if not (SILENCE_FLOOR_DBFS <= level_dbfs <= FULL_SCALE_DBFS):
        msg = (
            f"{what} must be within [{SILENCE_FLOOR_DBFS}, {FULL_SCALE_DBFS}] dBFS, "
            f"got {level_dbfs}"
        )
        raise InvalidLevelError(msg)


def plan_ramp(start_db: float, target_db: float) -> tuple[float, ...]:
    """Split a gain or level change into equal steps of at most ``MAX_GAIN_STEP_DB``.

    Planning only: nothing is played and nothing waits. The executor applies the levels in order,
    pausing ``RAMP_STEP_INTERVAL_MS`` between them, and must check ``SafetyGuard.is_tripped()``
    before **every** step and abort when it is True: the plan is a snapshot.

    Works for any dB quantity (stimulus dBFS or a DSP gain in dB), so it does not check ceilings;
    ``SafetyGuard.plan_level_change`` does.

    The number of steps is ``ceil(|delta| / MAX_GAIN_STEP_DB)``, raised by one only if
    floating-point rounding would make a step exceed the limit, so the bound holds exactly.

    Args:
        start_db: Current level in dB.
        target_db: Wanted level in dB.

    Returns:
        Levels to apply after ``start_db``, the last one exactly ``target_db``; empty if equal.

    Raises:
        InvalidLevelError: If either level is non-finite, or the change exceeds
            ``MAX_RAMP_SPAN_DB``.
    """
    for value, what in ((start_db, "start level"), (target_db, "target level")):
        if not math.isfinite(value):
            msg = f"{what} must be finite, got {value!r}"
            raise InvalidLevelError(msg)
    delta_db = target_db - start_db
    if not abs(delta_db) <= MAX_RAMP_SPAN_DB:  # also catches an overflow to inf
        msg = f"ramp span {abs(delta_db)} dB exceeds {MAX_RAMP_SPAN_DB} dB"
        raise InvalidLevelError(msg)
    if delta_db == 0.0:
        return ()
    low_db, high_db = min(start_db, target_db), max(start_db, target_db)
    n_steps = math.ceil(abs(delta_db) / MAX_GAIN_STEP_DB)
    while True:
        # Clamp so that rounding can never overshoot the target or undershoot the start.
        intermediate = (
            min(max(start_db + delta_db * i / n_steps, low_db), high_db) for i in range(1, n_steps)
        )
        levels = (*intermediate, target_db)
        previous = (start_db, *levels[:-1])
        if all(abs(b - a) <= MAX_GAIN_STEP_DB for a, b in zip(previous, levels, strict=True)):
            return levels
        n_steps += 1


class OutputPath(Enum):
    """Where a stimulus leaves the PC; each path has its own level ceiling."""

    ZONE_STIMULUS = "zone_stimulus"
    """Stimulus to a zone or speaker through ``CL_MeasRouter`` and the real speaker chain."""
    TALKER_SIMULATOR = "talker_simulator"
    """Stimulus to the talker simulator through ``CL_TalkerOut`` (B15)."""
    G_TEST = "g_test"
    """Electrical test of G through ``CL_GTestIn`` (B17); it still reaches the speakers."""


@dataclass(frozen=True, slots=True)
class OutputCeilings:
    """Maximum peak level per output path, in dBFS.

    Attributes:
        zone_stimulus_dbfs: Ceiling of ``OutputPath.ZONE_STIMULUS``.
        talker_simulator_dbfs: Ceiling of ``OutputPath.TALKER_SIMULATOR``.
        g_test_dbfs: Ceiling of ``OutputPath.G_TEST``.
    """

    zone_stimulus_dbfs: float
    talker_simulator_dbfs: float
    g_test_dbfs: float

    def __post_init__(self) -> None:
        for path in OutputPath:
            ceiling = self.ceiling_dbfs(path)
            require_valid_level_dbfs(ceiling, f"ceiling of {path.value}")
            if ceiling <= SILENCE_FLOOR_DBFS:
                msg = f"ceiling of {path.value} must be above the silence floor, got {ceiling}"
                raise InvalidLevelError(msg)

    def ceiling_dbfs(self, path: OutputPath) -> float:
        """Return the ceiling of one output path in dBFS."""
        match path:
            case OutputPath.ZONE_STIMULUS:
                return self.zone_stimulus_dbfs
            case OutputPath.TALKER_SIMULATOR:
                return self.talker_simulator_dbfs
            case OutputPath.G_TEST:
                return self.g_test_dbfs

    def with_talker_sensitivity(self, sensitivity_dba_at_1m_per_dbfs: float) -> OutputCeilings:
        """Tighten the talker-simulator ceiling with its calibrated sensitivity (B15).

        The acoustic limit is ``MAX_TALKER_LEVEL_DBA_AT_1M - sensitivity``. The stricter of that
        and the current dBFS ceiling is kept; calibration never loosens a ceiling.

        Args:
            sensitivity_dba_at_1m_per_dbfs: A-weighted Leq in dBA at 1 m on axis, measured over
                the Clarivo sweep played at 0 dBFS **peak** (decision 1.0-Q2), so that
                ``level_dba_at_1m = sensitivity + level_dbfs`` for that same stimulus. Other
                signals differ by their crest factor and spectrum.

        Returns:
            New ceilings; the other paths are unchanged.

        Raises:
            InvalidLevelError: If the sensitivity is non-finite, or so high that no level above
                the silence floor stays under the acoustic limit.
        """
        if not math.isfinite(sensitivity_dba_at_1m_per_dbfs):
            msg = f"talker sensitivity must be finite, got {sensitivity_dba_at_1m_per_dbfs!r}"
            raise InvalidLevelError(msg)
        acoustic_ceiling_dbfs = MAX_TALKER_LEVEL_DBA_AT_1M - sensitivity_dba_at_1m_per_dbfs
        if acoustic_ceiling_dbfs <= SILENCE_FLOOR_DBFS:
            msg = (
                f"talker sensitivity {sensitivity_dba_at_1m_per_dbfs} dBA at 1 m per dBFS leaves "
                f"no level above the silence floor under {MAX_TALKER_LEVEL_DBA_AT_1M} dBA at 1 m"
            )
            raise InvalidLevelError(msg)
        return dataclasses.replace(
            self, talker_simulator_dbfs=min(self.talker_simulator_dbfs, acoustic_ceiling_dbfs)
        )


DEFAULT_OUTPUT_CEILINGS: Final = OutputCeilings(
    zone_stimulus_dbfs=DEFAULT_ZONE_STIMULUS_CEILING_DBFS,
    talker_simulator_dbfs=DEFAULT_TALKER_SIMULATOR_CEILING_DBFS,
    g_test_dbfs=DEFAULT_G_TEST_CEILING_DBFS,
)


class SafetyGuard:
    """Gatekeeper for every sound-emitting code path (CLAUDE.md §6, ADR-0016).

    Authorises output levels against per-path ceilings, plans ramps for level changes and holds
    the E-STOP flag. It refuses rather than corrects: a level above a ceiling is an error, never
    silently lowered. Once tripped, it refuses everything until ``reset()`` is called explicitly.

    Thread safety: ``trip()``, ``is_tripped()`` and ``reset()`` may be called from any thread.
    ``trip()`` sets the flag before taking any lock, so it never waits. Audio adapters poll
    ``is_tripped()`` on every block and output silence when it is True. The E-STOP itself is never
    ramped: silence is immediate (ADR-0016, at most 50 ms).

    Executor duties: a stimulus may start at an authorised level only if its onset is faded in
    (the sweep's own fade); any change of a set level goes through ``plan_level_change`` and its
    steps are applied with an E-STOP check before each one.

    Applied levels (task 2.3): the guard keeps the stimulus level last applied on each path,
    recorded by whoever applies it (``RampExecutor``, ``play_guarded``). Every path starts silent
    and returns to silence on a trip, since the audio adapters output silence from the next
    block. ``plan_change_to`` plans from that tracked level.
    """

    def __init__(
        self,
        ceilings: OutputCeilings = DEFAULT_OUTPUT_CEILINGS,
        *,
        signal: EstopSignal | None = None,
    ) -> None:
        """Create a guard that is not tripped.

        Args:
            ceilings: Level ceiling of each output path.
            signal: The safety process, told on every trip (ADR-0018); None without one
                (unit tests, bench scripts).
        """
        self._ceilings = ceilings
        self._signal = signal
        self._tripped = threading.Event()
        # Set while not tripped; lets a watcher sleep until a reset instead of polling.
        self._armed = threading.Event()
        self._armed.set()
        # Re-entrant: a signal handler (E-STOP key) runs on the thread it interrupts, which may
        # already hold this lock; a plain Lock would deadlock that thread inside trip(). A trip
        # that runs inside reset() this way is applied again when the reset ends.
        self._lock = threading.RLock()
        self._trip_reason: str | None = None
        self._applied_dbfs = dict.fromkeys(OutputPath, SILENCE_FLOOR_DBFS)
        # Incremented by every reset: one trip episode per reset cycle (see current_trip_episode).
        self._episode = 0
        # The episode of the latest trip, kept after a reset so a watcher never misses one.
        self._last_tripped_episode: int | None = None
        # Notified when a trip is recorded; shares the lock.
        self._trip_recorded = threading.Condition(self._lock)
        # Set while reset() clears the state; a trip that runs inside it (a signal handler on
        # this thread) is applied again when the reset ends.
        self._resetting = False
        self._trip_during_reset: str | None = None

    @property
    def ceilings(self) -> OutputCeilings:
        """The ceilings this guard enforces."""
        return self._ceilings

    def apply_talker_sensitivity(self, sensitivity_dba_at_1m_per_dbfs: float) -> OutputCeilings:
        """Tighten the talker-simulator ceiling with a calibrated sensitivity (B15, 1.0-Q2).

        See ``OutputCeilings.with_talker_sensitivity``: the ceiling only ever goes down, so a
        later calibration cannot loosen what an earlier one set.

        Args:
            sensitivity_dba_at_1m_per_dbfs: Sensitivity of the talker simulator now in use.

        Returns:
            The ceilings now enforced.

        Raises:
            InvalidLevelError: If the sensitivity is invalid; the ceilings are left unchanged.
        """
        with self._lock:
            self._ceilings = self._ceilings.with_talker_sensitivity(sensitivity_dba_at_1m_per_dbfs)
            ceilings = self._ceilings
        _LOGGER.info(
            "talker-simulator ceiling now %.1f dBFS (sensitivity %.1f dBA at 1 m per 0 dBFS)",
            ceilings.ceiling_dbfs(OutputPath.TALKER_SIMULATOR),
            sensitivity_dba_at_1m_per_dbfs,
        )
        return ceilings

    @property
    def trip_reason(self) -> str | None:
        """Reason given by the first ``trip()`` since the last reset, or None if not tripped.

        May briefly be None while ``is_tripped()`` is already True, because the flag is set first.
        """
        with self._lock:
            return self._trip_reason

    def is_tripped(self) -> bool:
        """Return True while the E-STOP is tripped. Cheap enough to call on every audio block."""
        return self._tripped.is_set()

    def trip(self, reason: str) -> None:
        """Trip the E-STOP. Thread-safe and idempotent; the first reason is kept.

        Ordering guarantee: a trip always wins over a reset that runs at the same time. The flag
        is set first, without the lock, so silencing never waits; it is set again under the
        lock, so a reset that cleared it in between cannot cancel this trip.

        Args:
            reason: Why the stop was triggered (operator, feedback detector, lost connection).
        """
        self._tripped.set()
        self._armed.clear()
        # Before the lock: the Tesira mutes must not wait for another thread (ADR-0018 §2).
        self._signal_safety_process()
        with self._lock:
            if self._resetting and self._trip_during_reset is None:
                self._trip_during_reset = reason
            first, kept = self._record_trip(reason)
        if first:
            _LOGGER.warning("E-STOP tripped: %s", reason)
        else:
            _LOGGER.warning("E-STOP trip while already tripped (%s): %s", kept, reason)

    def _signal_safety_process(self) -> None:
        if self._signal is None:
            return
        try:
            self._signal.signal()
        except Exception:  # reason: the trip must complete; losing the process trips anyway
            _LOGGER.critical("E-STOP: could not signal the safety process", exc_info=True)

    def _take_trip_during_reset(self) -> str | None:
        """Return and clear a trip recorded during reset(); a re-entrant trip may set it."""
        reason = self._trip_during_reset
        self._trip_during_reset = None
        return reason

    def _record_trip(self, reason: str) -> tuple[bool, str]:
        """Set the tripped state; call with the lock held. Returns (first, kept reason)."""
        self._tripped.set()
        self._armed.clear()
        first = self._trip_reason is None
        if first:
            self._trip_reason = reason
        self._applied_dbfs = dict.fromkeys(OutputPath, SILENCE_FLOOR_DBFS)
        self._last_tripped_episode = self._episode
        self._trip_recorded.notify_all()
        return first, self._trip_reason or reason

    @property
    def last_tripped_episode(self) -> int | None:
        """Episode of the latest trip, even after it was reset; None if never tripped."""
        with self._lock:
            return self._last_tripped_episode

    def wait_for_trip_other_than(self, handled: int | None, timeout_s: float) -> int | None:
        """Block until a trip of an episode other than ``handled`` is recorded.

        For a watcher thread: wakes when the trip is recorded under the lock (not on the bare
        flag, whose bookkeeping may lag), and sees a trip that was already reset.

        Returns:
            That episode, or None after ``timeout_s``.
        """
        with self._trip_recorded:
            self._trip_recorded.wait_for(
                lambda: self._last_tripped_episode not in (None, handled), timeout_s
            )
            episode = self._last_tripped_episode
            return None if episode == handled else episode

    def current_trip_episode(self) -> int | None:
        """The episode of the current trip, or None if not tripped.

        An episode runs from one reset to the next, so trips repeated before a reset share
        one. Read under the lock together with the flag, so a watcher that compares it with
        the episode it handled never mistakes an old trip for a new one, nor waits for a
        counter to catch up with the flag.
        """
        with self._lock:
            return self._episode if self._tripped.is_set() else None

    def wait_until_tripped(self, timeout_s: float) -> bool:
        """Block until the E-STOP trips or ``timeout_s`` passes; return ``is_tripped()``.

        For a watcher thread: it wakes on the trip itself, not on a poll.
        """
        return self._tripped.wait(timeout_s)

    def wait_until_reset(self, timeout_s: float) -> bool:
        """Block until the guard is not tripped or ``timeout_s`` passes; True if not tripped."""
        return self._armed.wait(timeout_s)

    def reset(self) -> None:
        """Clear the E-STOP. The only way to reopen the guard after a trip.

        Raises:
            SafetyProcessNotReadyError: If the safety process is lost or has no session to the
                DSP; the guard stays tripped (ADR-0018, review of the safety process B1).
        """
        if self._signal is not None and not self._signal.is_ready():
            msg = (
                "the safety process is not ready, so the Tesira cannot be muted: the E-STOP "
                "stays tripped until it runs again"
            )
            raise SafetyProcessNotReadyError(msg)
        with self._lock:
            self._resetting = True
            self._trip_during_reset = None
            was_tripped = self._tripped.is_set()
            reason = self._trip_reason
            self._trip_reason = None
            self._episode += 1
            self._tripped.clear()
            self._armed.set()
            self._resetting = False
            interrupted_by = self._take_trip_during_reset()
            if interrupted_by is not None:
                # A trip ran inside this reset (signal handler on this thread): it wins.
                self._record_trip(interrupted_by)
        if interrupted_by is not None:
            _LOGGER.warning("E-STOP tripped during the reset: %s", interrupted_by)
            return
        if was_tripped:
            _LOGGER.warning("E-STOP reset (was tripped: %s)", reason)
        else:
            _LOGGER.debug("E-STOP reset requested while not tripped")

    def authorise_level(self, path: OutputPath, level_dbfs: float) -> float:
        """Check that a peak output level may be played on a path.

        Starting a stimulus at this level is safe only if its onset is faded in; changing a level
        that is already playing must go through ``plan_level_change``.

        Args:
            path: Output path the stimulus goes to.
            level_dbfs: Requested peak level in dBFS.

        Returns:
            ``level_dbfs`` unchanged.

        Raises:
            EmergencyStopActiveError: If the E-STOP is tripped.
            InvalidLevelError: If the level is non-finite or outside the valid range.
            LevelAboveCeilingError: If the level is above the path's ceiling.
        """
        self._require_not_tripped()
        require_valid_level_dbfs(level_dbfs, "level")
        ceiling_dbfs = self._ceilings.ceiling_dbfs(path)
        if level_dbfs > ceiling_dbfs:
            msg = (
                f"level {level_dbfs} dBFS on {path.value} is above its ceiling "
                f"of {ceiling_dbfs} dBFS; refused, not lowered"
            )
            raise LevelAboveCeilingError(msg)
        return level_dbfs

    def plan_level_change(
        self, path: OutputPath, current_dbfs: float, target_dbfs: float
    ) -> tuple[float, ...]:
        """Authorise a level change on a path and plan its ramp.

        Both the current and the target level must be within the ceiling, so every returned level
        is too (task 1.0 acceptance). Ramping down from above the ceiling is therefore refused
        (decision 1.0-B1); the caller mutes or handles it separately. Ramps up from mute
        start at ``SILENCE_FLOOR_DBFS``. The executor checks ``is_tripped()`` before each step.

        Args:
            path: Output path whose level changes.
            current_dbfs: Level now applied, in dBFS.
            target_dbfs: Wanted level, in dBFS.

        Returns:
            Levels to apply in order (see ``plan_ramp``); empty if nothing changes.

        Raises:
            EmergencyStopActiveError: If the E-STOP is tripped.
            InvalidLevelError: If a level is non-finite or outside the valid range.
            LevelAboveCeilingError: If the current or target level is above the path's ceiling.
        """
        self._require_not_tripped()
        require_valid_level_dbfs(current_dbfs, "current level")
        ceiling_dbfs = self._ceilings.ceiling_dbfs(path)
        if current_dbfs > ceiling_dbfs:
            msg = (
                f"current level {current_dbfs} dBFS on {path.value} is above its ceiling "
                f"of {ceiling_dbfs} dBFS; no ramp is planned from there"
            )
            raise LevelAboveCeilingError(msg)
        self.authorise_level(path, target_dbfs)
        return plan_ramp(current_dbfs, target_dbfs)

    def applied_dbfs(self, path: OutputPath) -> float:
        """The stimulus level last applied on ``path``; ``SILENCE_FLOOR_DBFS`` when silent."""
        with self._lock:
            return self._applied_dbfs[path]

    def record_applied(self, path: OutputPath, level_dbfs: float) -> None:
        """Record the level just applied on ``path``.

        Silence (``SILENCE_FLOOR_DBFS``) may be recorded at any time, also while tripped; any
        other level must be authorised.

        Raises:
            InvalidLevelError: If the level is not valid.
            EmergencyStopActiveError: If tripped and the level is not silence.
            LevelAboveCeilingError: If the level is above the path's ceiling.
        """
        require_valid_level_dbfs(level_dbfs, "applied level")
        if level_dbfs > SILENCE_FLOOR_DBFS:
            self.authorise_level(path, level_dbfs)
        with self._lock:
            # A trip between the check above and here has returned every path to silence.
            if level_dbfs > SILENCE_FLOOR_DBFS and self._tripped.is_set():
                self._require_not_tripped()
            self._applied_dbfs[path] = level_dbfs

    def plan_change_to(self, path: OutputPath, target_dbfs: float) -> tuple[float, ...]:
        """Plan a ramp from the tracked applied level of ``path`` to ``target_dbfs``.

        Raises:
            See ``plan_level_change``.
        """
        return self.plan_level_change(path, self.applied_dbfs(path), target_dbfs)

    def _require_not_tripped(self) -> None:
        if self._tripped.is_set():
            msg = f"E-STOP is tripped ({self.trip_reason}); reset it explicitly first"
            raise EmergencyStopActiveError(msg)
