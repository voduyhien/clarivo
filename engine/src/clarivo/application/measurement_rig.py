"""What every measurement use case needs, and the safe frame around a measurement (task 2.6).

``measuring`` brings the bench into measurement state and back, in this order:

1. ``CL_Master`` muted first, so nothing of the voice lift runs while measuring and no snapshot
   restore can bring it back unmuted (unmuting it is a separate, ramped step, decision P5);
2. snapshot of the DSP (decision P9 of task 2.3);
3. every MXA920 in measurement mode (B19: IntelliMix off on the voice-lift lobes);
4. ``CL_MeasMute`` unmuted with a ramp (ADR-0017: muted except while measuring).

On the way out it mutes ``CL_MeasMute``, ends measurement mode and restores the snapshot. An
error or a cancel goes through ``SafeMeasurementSession`` instead: trip (not for a cancel) and
the safe preset; measurement mode is ended on a best-effort basis and a failure there is logged.

``CL_MeasMute`` is handled as one channel (channel 1): the template does not yet say how many
channels it has (question L12 of task 2.6); the Tesira adapter of task 2.5 gangs them.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime

from clarivo.application.errors import EmergencyStopActiveError
from clarivo.application.measurement_session import SafeMeasurementSession
from clarivo.application.ramp import RampExecutor
from clarivo.application.safety import SafetyGuard
from clarivo.ports.audio import AudioIO, DvsLayout
from clarivo.ports.cancellation import CancelToken
from clarivo.ports.dsp_controller import DspController, LevelPoint, LevelRole
from clarivo.ports.measurement_store import MeasurementStore
from clarivo.ports.mic_array import MicArrayController
from clarivo.ports.operator import OperatorPrompts

_LOGGER = logging.getLogger(__name__)

MASTER = LevelPoint(LevelRole.MASTER)
MEASUREMENT_MUTE = LevelPoint(LevelRole.MEASUREMENT_MUTE)
MEASUREMENT_INPUT = LevelPoint(LevelRole.MEASUREMENT_INPUT)
# The level blocks above are addressed on their first channel (question L12).
FIRST_CHANNEL = 1
# CL_MeasMute is a gate, not a gain: open means 0 dB.
_MEASUREMENT_MUTE_OPEN_DB = 0.0


@dataclass(frozen=True, slots=True)
class MeasurementRig:
    """The ports and settings a measurement use case runs on.

    Attributes:
        guard: The session's safety guard.
        dsp: The Tesira command connection.
        audio: The sound card (DVS).
        mic_arrays: Every MXA920 of the room.
        ramp: Ramps DSP levels and unmutes (decision P5).
        operator: Asks the engineer to place the M23 and the talker simulator.
        store: Where measurements are kept.
        layout: Which DVS channel carries what.
        extra_latency_s: Latency after the computer for the E-STOP budget (``play_guarded``).
        now: Wall-clock time for the records, timezone-aware.
    """

    guard: SafetyGuard
    dsp: DspController
    audio: AudioIO
    mic_arrays: tuple[MicArrayController, ...]
    ramp: RampExecutor
    operator: OperatorPrompts
    store: MeasurementStore
    layout: DvsLayout
    extra_latency_s: float
    now: Callable[[], datetime]


@contextmanager
def measuring(
    rig: MeasurementRig, *, cancel: CancelToken, open_stimulus: bool = True
) -> Iterator[None]:
    """Hold the bench in measurement state for the ``with`` block (see the module docstring).

    Args:
        rig: The bench.
        cancel: Stops the ramp of ``CL_MeasMute``.
        open_stimulus: False to keep ``CL_MeasMute`` muted (a noise recording plays nothing).

    Raises:
        EmergencyStopActiveError: If the guard is tripped; nothing is changed.
    """
    if rig.guard.is_tripped():
        msg = f"E-STOP is tripped ({rig.guard.trip_reason}); reset it before measuring"
        raise EmergencyStopActiveError(msg)
    with SafeMeasurementSession(rig.guard, rig.dsp):
        rig.dsp.set_mute(MASTER, FIRST_CHANNEL, muted=True)
        snapshot = rig.dsp.take_snapshot()
        try:
            for array in rig.mic_arrays:
                array.set_measurement_mode(enabled=True)
            if open_stimulus:
                rig.ramp.unmute_ramped(
                    rig.dsp,
                    MEASUREMENT_MUTE,
                    FIRST_CHANNEL,
                    target_db=_MEASUREMENT_MUTE_OPEN_DB,
                    cancel=cancel,
                )
            yield
        except BaseException:
            _end_measurement_mode_quietly(rig.mic_arrays)
            raise
        rig.dsp.set_mute(MEASUREMENT_MUTE, FIRST_CHANNEL, muted=True)
        for array in rig.mic_arrays:
            array.set_measurement_mode(enabled=False)
        rig.dsp.restore_snapshot(snapshot)


def _end_measurement_mode_quietly(arrays: tuple[MicArrayController, ...]) -> None:
    for array in arrays:
        try:
            array.set_measurement_mode(enabled=False)
        except Exception:  # reason: the original error is re-raised; this one is only logged
            _LOGGER.exception("could not end measurement mode on an MXA920")
