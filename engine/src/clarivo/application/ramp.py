"""Executes ramps: one step at a time, with an E-STOP check before each (CLAUDE.md §6).

``plan_ramp`` and ``SafetyGuard.plan_level_change`` only plan; this module applies the plan. A
level change of more than ``MAX_GAIN_STEP_DB`` never reaches a device in one step, and the
steps are ``RAMP_STEP_INTERVAL_MS`` apart (decision 1.0-Q4). A trip or a cancel between two
steps stops the ramp at once: no further step is applied.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from clarivo.application.errors import EmergencyStopActiveError
from clarivo.application.safety import (
    RAMP_STEP_INTERVAL_MS,
    SILENCE_FLOOR_DBFS,
    OutputPath,
    SafetyGuard,
    plan_ramp,
)
from clarivo.ports.cancellation import CancelToken
from clarivo.ports.clock import Clock
from clarivo.ports.dsp_controller import DspLevels, LevelPoint

_LOGGER = logging.getLogger(__name__)
_MS_PER_S = 1_000.0


class RampExecutor:
    """Applies ramp plans through a callback or the DSP port."""

    def __init__(self, guard: SafetyGuard, clock: Clock) -> None:
        """Create an executor.

        Args:
            guard: The session's safety guard, checked before every step.
            clock: Paces the steps.
        """
        self._guard = guard
        self._clock = clock

    def execute(
        self, levels: tuple[float, ...], apply: Callable[[float], None], *, cancel: CancelToken
    ) -> None:
        """Apply ``levels`` in order, pausing ``RAMP_STEP_INTERVAL_MS`` between steps.

        Args:
            levels: A plan from ``plan_ramp`` or the guard.
            apply: Applies one level; called once per step.
            cancel: Stops the ramp between steps.

        Raises:
            EmergencyStopActiveError: If the E-STOP trips before a step.
            OperationCancelledError: If ``cancel`` is cancelled before a step.
        """
        for index, level in enumerate(levels):
            if index:
                self._clock.sleep_s(RAMP_STEP_INTERVAL_MS / _MS_PER_S, cancel)
            if self._guard.is_tripped():
                msg = f"ramp stopped by the E-STOP before step {index + 1} of {len(levels)}"
                _LOGGER.warning(msg)
                raise EmergencyStopActiveError(msg)
            cancel.raise_if_cancelled()
            apply(level)

    def ramp_output_to(
        self,
        path: OutputPath,
        target_dbfs: float,
        apply: Callable[[float], None],
        *,
        cancel: CancelToken,
    ) -> tuple[float, ...]:
        """Ramp a stimulus output from its tracked level to ``target_dbfs``.

        Each level is recorded in the guard right after it is applied.

        Returns:
            The planned levels.

        Raises:
            LevelAboveCeilingError, InvalidLevelError: If the target is refused.
            EmergencyStopActiveError, OperationCancelledError: See ``execute``.
        """
        levels = self._guard.plan_change_to(path, target_dbfs)

        def apply_and_record(level: float) -> None:
            apply(level)
            # A trip during this step already returned the path to silence; the next step's
            # E-STOP check stops the ramp.
            if not self._guard.is_tripped():
                self._guard.record_applied(path, level)

        self.execute(levels, apply_and_record, cancel=cancel)
        return levels

    def ramp_dsp_level(
        self,
        dsp: DspLevels,
        point: LevelPoint,
        channel: int,
        *,
        target_db: float,
        cancel: CancelToken,
    ) -> tuple[float, ...]:
        """Ramp a DSP level block from the level read back from the DSP to ``target_db``.

        The start is read with ``get_level``, never taken from the caller: a wrong start would
        turn the first step into an unramped jump (CLAUDE.md §6).

        Returns:
            The planned levels.

        Raises:
            InvalidLevelError: If a level is non-finite or the span too large.
            EmergencyStopActiveError, OperationCancelledError: See ``execute``.
        """
        self._require_not_tripped("no DSP level is ramped")
        levels = plan_ramp(dsp.get_level(point, channel), target_db)
        self.execute(levels, lambda level: dsp.set_level(point, channel, level), cancel=cancel)
        return levels

    def unmute_ramped(
        self,
        dsp: DspLevels,
        point: LevelPoint,
        channel: int,
        *,
        target_db: float,
        cancel: CancelToken,
    ) -> tuple[float, ...]:
        """Unmute a level block without a step: floor, unmute, then ramp to ``target_db``.

        The only way the application unmutes (decision P5 of task 2.3): an unmute straight to
        the old level would be a step of any size.

        Returns:
            The planned levels after the unmute.

        Raises:
            InvalidLevelError: If ``target_db`` is non-finite or the span too large.
            EmergencyStopActiveError, OperationCancelledError: See ``execute``.
        """
        self._require_not_tripped("nothing is unmuted")
        levels = plan_ramp(SILENCE_FLOOR_DBFS, target_db)
        dsp.set_level(point, channel, SILENCE_FLOOR_DBFS)
        # The E-STOP mutes on its own connection: check again right before unmuting, and mute
        # again if it tripped meanwhile, so this unmute can never land after the E-STOP's mute.
        self._require_not_tripped("nothing is unmuted")
        dsp.set_mute(point, channel, muted=False)
        if self._guard.is_tripped():
            dsp.set_mute(point, channel, muted=True)
            self._require_not_tripped("the block was muted again")
        self.execute(levels, lambda level: dsp.set_level(point, channel, level), cancel=cancel)
        return levels

    def _require_not_tripped(self, what: str) -> None:
        if self._guard.is_tripped():
            msg = f"E-STOP is tripped; {what}"
            raise EmergencyStopActiveError(msg)
