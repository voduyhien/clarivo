"""What every measurement use case needs, and the safe frame around a measurement (task 2.6).

``measuring`` brings the bench into measurement state and back, in this order:

1. ``CL_Master`` muted first, so nothing of the voice lift runs while measuring and no snapshot
   restore can bring it back unmuted (unmuting it is a separate, ramped step, decision P5),
   then every ``CL_MeasMute`` channel;
2. snapshot of the DSP (decision P9 of task 2.3);
3. every MXA920 in measurement mode (B19: IntelliMix off on the voice-lift lobes);
4. ``CL_MeasMaster`` opened with a ramp (ADR-0019). Nothing passes yet: each sweep opens only
   its own ``CL_MeasMute`` channel, with a ramp, and mutes it again after
   (``sweep_measurement``, decision L12 of task 2.6).

On the way out it mutes ``CL_MeasMaster``, ends measurement mode and restores the snapshot
(taken with every channel muted). An
error or a cancel goes through ``SafeMeasurementSession`` instead: trip (not for a cancel) and
the safe preset. Measurement mode is ended on every array on every path, even if one fails
(the first failure is raised on a normal exit, logged otherwise). A trip during the block with
no exception is treated as an error: the safe preset, not the snapshot, is recalled.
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
from clarivo.domain.geometry import Point3D
from clarivo.domain.room import Room
from clarivo.ports.audio import AudioIO, DvsLayout
from clarivo.ports.cancellation import CancelToken
from clarivo.ports.dsp_controller import (
    DspController,
    LevelPoint,
    LevelRole,
    MeasurementMuteLayout,
)
from clarivo.ports.errors import InvalidPortValueError
from clarivo.ports.measurement_store import MeasurementStore
from clarivo.ports.mic_array import MicArrayController
from clarivo.ports.operator import OperatorPrompts
from clarivo.ports.placement import MicAtPoint, MicAtSeat

_LOGGER = logging.getLogger(__name__)

MASTER = LevelPoint(LevelRole.MASTER)
MEASUREMENT_MASTER = LevelPoint(LevelRole.MEASUREMENT_MASTER)
MEASUREMENT_MUTE = LevelPoint(LevelRole.MEASUREMENT_MUTE)
MEASUREMENT_INPUT = LevelPoint(LevelRole.MEASUREMENT_INPUT)
LOOPBACK_REFERENCE = LevelPoint(LevelRole.LOOPBACK_REFERENCE)
TALKER_OUTPUT = LevelPoint(LevelRole.TALKER_OUTPUT)
# CL_Master, CL_MeasMaster, CL_MeasIn, CL_LoopbackRef and CL_TalkerOut are single-channel blocks.
FIRST_CHANNEL = 1
# CL_MeasMaster and CL_MeasMute are gates, not gains: open means 0 dB.
MEASUREMENT_GATE_OPEN_DB = 0.0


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
    rig: MeasurementRig,
    mute_layout: MeasurementMuteLayout,
    *,
    cancel: CancelToken,
    open_measurement_path: bool = True,
) -> Iterator[None]:
    """Hold the bench in measurement state for the ``with`` block (see the module docstring).

    Args:
        rig: The bench.
        mute_layout: The channels of ``CL_MeasMute``, all muted before the snapshot.
        cancel: Stops the ramp of ``CL_MeasMaster``.
        open_measurement_path: False to leave ``CL_MeasMaster`` muted (a noise recording plays
            nothing and need not wait for the ramp).

    Raises:
        EmergencyStopActiveError: If the guard is tripped; nothing is changed.
    """
    require_not_tripped(rig.guard)
    with SafeMeasurementSession(rig.guard, rig.dsp):
        rig.dsp.set_mute(MASTER, FIRST_CHANNEL, muted=True)
        # A block left open by an earlier failure must not be saved in the snapshot and
        # reopened by its restore (reviews of L12 S2 and of ADR-0019).
        rig.dsp.set_mute(MEASUREMENT_MASTER, FIRST_CHANNEL, muted=True)
        for channel in range(1, mute_layout.n_channels + 1):
            rig.dsp.set_mute(MEASUREMENT_MUTE, channel, muted=True)
        snapshot = rig.dsp.take_snapshot()
        try:
            for array in rig.mic_arrays:
                array.set_measurement_mode(enabled=True)
            # Every CL_MeasMute channel is muted, so this opens nothing yet (ADR-0019).
            if open_measurement_path:
                rig.ramp.unmute_ramped(
                    rig.dsp,
                    MEASUREMENT_MASTER,
                    FIRST_CHANNEL,
                    target_db=MEASUREMENT_GATE_OPEN_DB,
                    cancel=cancel,
                )
            yield
            # A trip without an exception (E-STOP pressed during the last step) is an error too:
            # the session recalls the safe preset instead of restoring the snapshot.
            require_not_tripped(rig.guard)
            rig.dsp.set_mute(MEASUREMENT_MASTER, FIRST_CHANNEL, muted=True)
        except BaseException:
            # Best effort before the session's safe preset, in case the preset fails too.
            _mute_quietly(rig.dsp, MEASUREMENT_MASTER)
            raise
        finally:
            ended = _end_measurement_mode(rig.mic_arrays)
        if ended is not None:
            raise ended
        rig.dsp.restore_snapshot(snapshot)


def require_not_tripped(guard: SafetyGuard) -> None:
    """Refuse to start or finish a measurement while the E-STOP is tripped.

    Raises:
        EmergencyStopActiveError: If the guard is tripped.
    """
    if guard.is_tripped():
        msg = f"E-STOP is tripped ({guard.trip_reason}); reset it before measuring"
        raise EmergencyStopActiveError(msg)


def _end_measurement_mode(arrays: tuple[MicArrayController, ...]) -> Exception | None:
    """Try every array, even after one fails; return the first failure, others are logged."""
    first: Exception | None = None
    for array in arrays:
        try:
            array.set_measurement_mode(enabled=False)
        except Exception as error:  # reason: every array must be tried; the first is raised
            _LOGGER.exception("could not end measurement mode on an MXA920")
            first = first or error
    return first


def _mute_quietly(dsp: DspController, point: LevelPoint) -> None:
    try:
        dsp.set_mute(point, FIRST_CHANNEL, muted=True)
    except Exception:  # reason: the original error is re-raised; the safe preset follows
        _LOGGER.exception("could not mute %s after a failed measurement", point)


def measured_mic_position(room: Room, mic: MicAtSeat | MicAtPoint) -> Point3D:
    """Where the M23 is for a seat or measurement point of ``room``.

    Raises:
        InvalidPortValueError: If the seat or point is not in the room.
    """
    floor = room.floor
    if isinstance(mic, MicAtSeat):
        seat = next((s for s in room.seats if s.id == mic.seat_id), None)
        if seat is not None:
            return seat.ear_point(floor)
    else:
        point = next((p for p in room.measurement_points if p.id == mic.point_id), None)
        if point is not None:
            return point.mic_point(floor)
    msg = f"{mic!r} is not in room {room.name!r}"
    raise InvalidPortValueError(msg)
