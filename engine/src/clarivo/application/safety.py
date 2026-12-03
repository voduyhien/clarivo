"""Minimal SafetyGuard: per-output level ceilings, gain ramps and a thread-safe E-STOP.

Phase 1 task 1.0 (ADR-0016, review 0.1 decision A1). Pure, synchronous logic with no ports and no
I/O: it authorises levels and plans ramps, it never emits sound itself. Phase 2.3 adds the
feedback detector and the integration with ports.

Levels are **peak** dBFS of the digital stimulus sent from the PC (DVS). The guard does not see
the gain stages after that point (Tesira ``CL_MeasRouter``, ``CL_SpkLevel``, amplifiers), so these
ceilings are the first line of protection, not a guarantee of acoustic level.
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
)

_LOGGER = logging.getLogger(__name__)

# CLAUDE.md §6: no gain step larger than 3 dB without a ramp.
MAX_GAIN_STEP_DB: Final = 3.0

# Lowest level treated as a real signal; ramps up from mute start here. Proposed in the task 1.0
# plan (Q4) as the minimum of a Tesira Level block; not yet verified against Biamp documentation.
SILENCE_FLOOR_DBFS: Final = -100.0

# Digital full scale; no ceiling may be above it.
FULL_SCALE_DBFS: Final = 0.0

# Default peak ceilings per output path, proposed in the task 1.0 plan (Q1), pending Hiển's
# confirmation. Zone stimulus goes through the real speaker chain; the electrical G test path still
# reaches the speakers via CL_ZoneSum; the talker simulator is a small single driver (B15).
DEFAULT_ZONE_STIMULUS_CEILING_DBFS: Final = -12.0
DEFAULT_G_TEST_CEILING_DBFS: Final = -20.0
DEFAULT_TALKER_SIMULATOR_CEILING_DBFS: Final = -20.0

# Acoustic ceiling of the talker simulator, 10 dB above the default sweep level of 75 dBA at 1 m
# (B15). Proposed in the task 1.0 plan (Q2), pending Hiển's confirmation. Applies only once the
# simulator's sensitivity is calibrated.
MAX_TALKER_LEVEL_DBA_AT_1M: Final = 85.0

# Suggested pause between ramp steps for whoever executes a ramp plan (task 1.0 plan, Q4).
# 50 ms per 3 dB keeps a 20 dB change under half a second.
RAMP_STEP_INTERVAL_MS: Final = 50.0


def require_valid_level_dbfs(level_dbfs: float, what: str) -> None:
    """Check that a level is finite and inside (SILENCE_FLOOR_DBFS, FULL_SCALE_DBFS].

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
    pausing ``RAMP_STEP_INTERVAL_MS`` between them. Works for any dB quantity (stimulus dBFS or a
    DSP gain in dB), so it does not check ceilings; ``SafetyGuard.plan_level_change`` does.

    The number of steps is ``ceil(|delta| / MAX_GAIN_STEP_DB)``, raised by one only if
    floating-point rounding would make a step exceed the limit, so the bound holds exactly.

    Args:
        start_db: Current level in dB.
        target_db: Wanted level in dB.

    Returns:
        Levels to apply after ``start_db``, the last one exactly ``target_db``; empty if equal.

    Raises:
        InvalidLevelError: If either level is non-finite.
    """
    for value, what in ((start_db, "start level"), (target_db, "target level")):
        if not math.isfinite(value):
            msg = f"{what} must be finite, got {value!r}"
            raise InvalidLevelError(msg)
    delta_db = target_db - start_db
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
            sensitivity_dba_at_1m_per_dbfs: Level in dBA at 1 m on axis produced by a 0 dBFS
                stimulus, so that ``level_dba_at_1m = sensitivity + level_dbfs``.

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
    Audio adapters poll ``is_tripped()`` on every block and output silence when it is True.
    The E-STOP itself is never ramped: silence is immediate (ADR-0016, at most 50 ms).
    """

    def __init__(self, ceilings: OutputCeilings = DEFAULT_OUTPUT_CEILINGS) -> None:
        """Create a guard that is not tripped.

        Args:
            ceilings: Level ceiling of each output path.
        """
        self._ceilings = ceilings
        self._tripped = threading.Event()
        self._lock = threading.Lock()
        self._trip_reason: str | None = None

    @property
    def ceilings(self) -> OutputCeilings:
        """The ceilings this guard enforces."""
        return self._ceilings

    @property
    def trip_reason(self) -> str | None:
        """Reason given by the first ``trip()`` since the last reset, or None if not tripped."""
        with self._lock:
            return self._trip_reason

    def is_tripped(self) -> bool:
        """Return True while the E-STOP is tripped. Cheap enough to call on every audio block."""
        return self._tripped.is_set()

    def trip(self, reason: str) -> None:
        """Trip the E-STOP. Thread-safe and idempotent; the first reason is kept.

        Args:
            reason: Why the stop was triggered (operator, feedback detector, lost connection).
        """
        with self._lock:
            if self._tripped.is_set():
                return
            self._trip_reason = reason
            self._tripped.set()
        _LOGGER.warning("E-STOP tripped: %s", reason)

    def reset(self) -> None:
        """Clear the E-STOP. The only way to reopen the guard after a trip."""
        with self._lock:
            reason = self._trip_reason
            self._trip_reason = None
            self._tripped.clear()
        _LOGGER.warning("E-STOP reset (was tripped: %s)", reason)

    def authorise_level(self, path: OutputPath, level_dbfs: float) -> float:
        """Check that a peak output level may be played on a path.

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

        Only the target is checked against the ceiling: a current level above it (after the
        ceilings were tightened) may always be ramped down. Ramps up from mute start at
        ``SILENCE_FLOOR_DBFS``.

        Args:
            path: Output path whose level changes.
            current_dbfs: Level now applied, in dBFS.
            target_dbfs: Wanted level, in dBFS.

        Returns:
            Levels to apply in order (see ``plan_ramp``); empty if nothing changes.

        Raises:
            EmergencyStopActiveError: If the E-STOP is tripped.
            InvalidLevelError: If a level is non-finite or outside the valid range.
            LevelAboveCeilingError: If the target is above the path's ceiling.
        """
        self._require_not_tripped()
        require_valid_level_dbfs(current_dbfs, "current level")
        self.authorise_level(path, target_dbfs)
        return plan_ramp(current_dbfs, target_dbfs)

    def _require_not_tripped(self) -> None:
        if self._tripped.is_set():
            msg = f"E-STOP is tripped ({self.trip_reason}); reset it explicitly first"
            raise EmergencyStopActiveError(msg)
