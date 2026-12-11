"""Use case: calibrate the talker simulator and measure its reference R (B15, ADR-0010).

The engineer puts the talker simulator at a talker position and the M23 1 m in front of it, on
its axis. Then:

1. a first sweep at ``FIRST_TALKER_LEVEL_DBFS``, a safe level before anything is known;
2. with a calibrated M23, the sensitivity: A-weighted Leq at 1 m of the Clarivo sweep at
   0 dBFS peak (decision 1.0-Q2), from the windowed R, so a free-field figure that does not
   depend on the room (decision L16). It tightens the guard's talker ceiling (85 dBA at 1 m);
3. a second sweep at the level that gives ``TARGET_TALKER_LEVEL_DBA_AT_1M`` (75 dBA, L5), or the
   ceiling if lower. That sweep is R; D and M are measured at the same level (ADR-0010: one R
   per talker simulator and per level).

Without an M23 calibration the first sweep is R and no sensitivity is given; the ceiling stays
the default dBFS one (L16).

R is the direct sound only: a window from 0.5 ms before the first arrival to 0.5 ms before the
first reflection of the room's floor, ceiling and walls, 2 to 5 ms long (decision L15). The
stored record keeps the whole IR; the window is applied here and can be applied again from it.

D and M are normalised by R (``normalise_talker_path``); S is referred to R's ``CL_MeasIn`` gain
(``refer_to_reference_gain``). Then ``T̂ = D̂ + Ŝ·(I - G·H)⁻¹·G·M̂`` is dimensionless, 1 being
the free field 1 m in front of the talker simulator (ADR-0010, ADR-0012).
"""

from __future__ import annotations

import logging
import math
import uuid
from dataclasses import dataclass
from typing import Final

import numpy as np

from clarivo.application.errors import MeasurementQualityError
from clarivo.application.measurement_rig import (
    FIRST_CHANNEL,
    MEASUREMENT_INPUT,
    TALKER_OUTPUT,
    MeasurementRig,
    measuring,
    require_not_tripped,
)
from clarivo.application.safety import OutputPath
from clarivo.application.sweep_measurement import SweepResult, SweepSettings, measure_sweep
from clarivo.domain.calibration import MicCalibration
from clarivo.domain.people import TALKER_REFERENCE_DISTANCE, TalkerPosition, TalkerPositionId
from clarivo.domain.plan import Point2D
from clarivo.domain.room import Room
from clarivo.dsp.arrival import first_arrival_s
from clarivo.dsp.errors import InsufficientDynamicRangeError
from clarivo.dsp.reference import (
    REFLECTION_GUARD_S,
    normalise_by_reference,
    reference_window_s,
    sweep_leq_db,
    window_direct_sound,
)
from clarivo.dsp.transfer import Regularisation
from clarivo.dsp.weighting import a_weighting_db
from clarivo.dsp.windowing import LinearIr
from clarivo.model.constants import SPEED_OF_SOUND_M_S
from clarivo.model.reflections import first_reflection_path
from clarivo.ports.cancellation import CancelToken, Progress, ProgressCallback
from clarivo.ports.dsp_controller import (
    MeasurementMuteLayout,
    MeasurementRoute,
    RouteTarget,
)
from clarivo.ports.errors import InvalidPortValueError
from clarivo.ports.measurement_store import (
    CalibrationId,
    MeasurementId,
    MeasurementKind,
    MeasurementRecord,
    TalkerSource,
)
from clarivo.ports.placement import MicAtTalkerReference, TalkerAt

_LOGGER = logging.getLogger(__name__)

# The first sweep, before the sensitivity is known: 10 dB under the default talker ceiling
# (-20 dBFS). A talker simulator of 105 dBA at 1 m per 0 dBFS, loud for a 100 mm driver, then
# plays 75 dBA (plan of task 2.6, step 2).
FIRST_TALKER_LEVEL_DBFS: Final = -30.0
# Decision L5 and the glossary: sweeps play at 75 dBA at 1 m by default.
TARGET_TALKER_LEVEL_DBA_AT_1M: Final = 75.0
# Decision L7: D and M are divided by R only in the voice-lift band, -60 dB regularisation
# inside it (1.1-Q3), with the 1/3-octave transitions of dsp.transfer.
NORMALISATION_BAND_HZ: Final = (125.0, 8_000.0)
NORMALISATION: Final = Regularisation(band_hz=NORMALISATION_BAND_HZ)
# Below this peak-to-noise ratio R has no usable direct sound (decision L2, as line check).
MIN_REFERENCE_PNR_DB: Final = 20.0
# R's 1 m propagation delay, kept in D̂ and M̂ (decisions V8, L8).
REFERENCE_DELAY_S: Final = TALKER_REFERENCE_DISTANCE.value_m / SPEED_OF_SOUND_M_S

_DB_AMPLITUDE: Final = 20.0


@dataclass(frozen=True, slots=True)
class TalkerReference:
    """The talker reference R of one talker simulator at one level (ADR-0010).

    Attributes:
        talker_id: Where the talker simulator stood.
        measurement_id: The stored R record.
        level_dbfs: Peak level R was measured at; D and M are measured at the same level.
        meas_in_gain_db: ``CL_MeasIn`` gain of R; other M23 paths are referred to it.
        talker_out_gain_db: ``CL_TalkerOut`` gain of R; the sensitivity holds it, so D and M are
            measured only at the same gain (PR 3 review S2).
        ir: The windowed R, one column, FS/FS against the DVS stimulus.
        arrival_s: First arrival of the direct sound after time 0.
        window_s: Length of the window after the arrival (L15).
        reflection_in_window: True when the room's first reflection falls inside the window
            (it was kept at its 2 ms minimum).
        sensitivity_dba_at_1m: A-weighted Leq at 1 m of the sweep at 0 dBFS peak (1.0-Q2);
            None without an M23 calibration.
        calibration_id: The M23 calibration used; None without one.
    """

    talker_id: TalkerPositionId
    measurement_id: MeasurementId
    level_dbfs: float
    meas_in_gain_db: float
    talker_out_gain_db: float
    ir: LinearIr
    arrival_s: float
    window_s: float
    reflection_in_window: bool
    sensitivity_dba_at_1m: float | None
    calibration_id: CalibrationId | None

    @property
    def level_dba_at_1m(self) -> float | None:
        """Sweep level at 1 m in dBA as played, if the sensitivity is known."""
        if self.sensitivity_dba_at_1m is None:
            return None
        return self.sensitivity_dba_at_1m + self.level_dbfs


class CalibrateTalkerSimulator:
    """Measures the talker reference R and, with a calibrated M23, the sensitivity."""

    def __init__(self, rig: MeasurementRig, *, ir_length_s: float) -> None:
        """Create the use case.

        Args:
            rig: The bench.
            ir_length_s: Causal IR kept, ``FeedbackPaths.ir_length_s`` (2 x RT60, L6), so the
                noise window at its end holds no reverberation.
        """
        self._rig = rig
        self._ir_length_s = ir_length_s
        SweepSettings.for_talker(rig.audio.fs_hz, FIRST_TALKER_LEVEL_DBFS).with_ir_length(
            ir_length_s
        )

    def run(
        self,
        room: Room,
        talker_id: TalkerPositionId,
        *,
        mic_calibration: MicCalibration | None,
        calibration_id: CalibrationId | None,
        cancel: CancelToken,
        progress: ProgressCallback,
    ) -> TalkerReference:
        """Calibrate the talker simulator at ``talker_id`` (see the module docstring).

        Args:
            room: The room, for the talker position and the first reflection.
            talker_id: Where the talker simulator stands.
            mic_calibration: The M23 calibration at the current ``CL_MeasIn`` gain, or None.
            calibration_id: Its identity; given exactly when ``mic_calibration`` is.
            cancel: Stops the measurement (the safe preset is recalled; nothing is stored).
            progress: One step per sweep.

        Returns:
            The talker reference, already stored.

        Raises:
            InvalidPortValueError: If the talker is not in the room, its point 1 m ahead is not
                inside the room, or the calibration and its id are not given together; checked
                before any sound.
            CalibrationMismatchError: If the M23 was calibrated at another gain; checked before
                any sound.
            MeasurementQualityError: If R has too little signal or no clear direct sound.
            EmergencyStopActiveError, OperationCancelledError, DeviceConnectionError: See
                ``measuring`` and ``play_guarded``.
        """
        rig = self._rig
        talker = _talker(room, talker_id)
        window_s, inside = _reference_window(room, talker)
        if (mic_calibration is None) != (calibration_id is None):
            msg = "give the M23 calibration and its id together, or neither"
            raise InvalidPortValueError(msg)
        require_not_tripped(rig.guard)
        meas_in_gain_db = rig.dsp.get_level(MEASUREMENT_INPUT, FIRST_CHANNEL)
        talker_out_gain_db = rig.dsp.get_level(TALKER_OUTPUT, FIRST_CHANNEL)
        if mic_calibration is not None:
            mic_calibration.offset_db(preamp_gain_db=meas_in_gain_db)
        rig.operator.request_placement(TalkerAt(talker_id), cancel=cancel)
        rig.operator.request_placement(MicAtTalkerReference(talker_id), cancel=cancel)
        mute_layout = MeasurementMuteLayout.for_room(room)
        first_level = min(
            FIRST_TALKER_LEVEL_DBFS, rig.guard.ceilings.ceiling_dbfs(OutputPath.TALKER_SIMULATOR)
        )
        n_sweeps = 1 if mic_calibration is None else 2

        def sweep(level_dbfs: float, step: int) -> SweepResult:
            progress(Progress(step / n_sweeps, f"talker simulator at {level_dbfs:.1f} dBFS"))
            return measure_sweep(
                rig,
                SweepSettings.for_talker(rig.audio.fs_hz, level_dbfs).with_ir_length(
                    self._ir_length_s
                ),
                MeasurementRoute(RouteTarget.TALKER_SIMULATOR),
                (rig.layout.mic_input,),
                mute_layout=mute_layout,
                cancel=cancel,
                progress=lambda _: None,
            )

        noise_window_s = SweepSettings.for_talker(rig.audio.fs_hz, first_level).noise_window_s
        with measuring(rig, mute_layout, cancel=cancel):
            result = sweep(first_level, 0)
            sensitivity: float | None = None
            if mic_calibration is not None:
                first, _ = _windowed(result, window_s, noise_window_s)
                sensitivity = _sensitivity_dba(
                    first, mic_calibration, meas_in_gain_db, rig.audio.fs_hz
                )
                ceilings = rig.guard.apply_talker_sensitivity(sensitivity)
                target_dbfs = min(
                    TARGET_TALKER_LEVEL_DBA_AT_1M - sensitivity,
                    ceilings.ceiling_dbfs(OutputPath.TALKER_SIMULATOR),
                )
                result = sweep(target_dbfs, 1)
            windowed, arrival_s = _windowed(result, window_s, noise_window_s)
        # The level R was really played at, not the one meant (PR 3 review S3).
        level_dbfs = result.level_dbfs
        record = MeasurementRecord(
            id=MeasurementId(uuid.uuid4()),
            room_id=room.id,
            kind=MeasurementKind.TALKER_REFERENCE,
            source=TalkerSource(talker_id),
            receivers=(MicAtTalkerReference(talker_id),),
            ir=result.ir,
            pnr_db=result.pnr_db,
            stimulus_level_dbfs=level_dbfs,
            measured_at=rig.now(),
            meas_in_gain_db=meas_in_gain_db,
            calibration_id=calibration_id,
        )
        rig.store.add(record)
        progress(Progress(1.0, "talker simulator calibrated"))
        if inside:
            _LOGGER.warning(
                "talker %s: the first reflection arrives inside R's 2 ms window", talker.name
            )
        return TalkerReference(
            talker_id=talker_id,
            measurement_id=record.id,
            level_dbfs=level_dbfs,
            meas_in_gain_db=meas_in_gain_db,
            talker_out_gain_db=talker_out_gain_db,
            ir=windowed,
            arrival_s=arrival_s,
            window_s=window_s,
            reflection_in_window=inside,
            sensitivity_dba_at_1m=sensitivity,
            calibration_id=calibration_id,
        )


def normalise_talker_path(record: MeasurementRecord, reference: TalkerReference) -> LinearIr:
    """D̂ or M̂: a talker path divided by its R (ADR-0010, decisions L7, L8).

    M23 paths (D) are first referred to R's ``CL_MeasIn`` gain:
    ``10^((g_R - g_D) / 20)`` times (ADR-0010). Lobe paths (M) carry no M23 gain.

    Args:
        record: A D or M record measured with ``reference``.
        reference: Its talker reference.

    Returns:
        The normalised paths, one column per receiver of the record.

    Raises:
        InvalidPortValueError: If the record is not a D or M record of this reference.
    """
    if record.talker_reference_id != reference.measurement_id:
        msg = (
            f"record {record.id} was not measured with talker reference {reference.measurement_id}"
        )
        raise InvalidPortValueError(msg)
    return normalise_by_reference(
        record.ir,
        reference.ir,
        keep_delay_s=REFERENCE_DELAY_S,
        gain_correction_db=_gain_to_reference_db(record, reference),
        regularisation=NORMALISATION,
    )


def refer_to_reference_gain(record: MeasurementRecord, reference: TalkerReference) -> LinearIr:
    """An M23 path (S) as if measured at R's ``CL_MeasIn`` gain (ADR-0010).

    Raises:
        InvalidPortValueError: If the record has no M23 receiver.
    """
    if record.meas_in_gain_db is None:
        msg = f"record {record.id} has no M23 receiver; it has no CL_MeasIn gain to refer"
        raise InvalidPortValueError(msg)
    gain = 10.0 ** (_gain_to_reference_db(record, reference) / _DB_AMPLITUDE)
    return LinearIr(
        record.ir.samples * gain,
        time_zero_sample=record.ir.time_zero_sample,
        fs_hz=record.ir.fs_hz,
    )


def _gain_to_reference_db(record: MeasurementRecord, reference: TalkerReference) -> float:
    if record.meas_in_gain_db is None:
        return 0.0
    return reference.meas_in_gain_db - record.meas_in_gain_db


def _talker(room: Room, talker_id: TalkerPositionId) -> TalkerPosition:
    talker = next((t for t in room.talker_positions if t.id == talker_id), None)
    if talker is None:
        msg = f"talker position {talker_id} is not in room {room.name!r}"
        raise InvalidPortValueError(msg)
    return talker


def _reference_window(room: Room, talker: TalkerPosition) -> tuple[float, bool]:
    """R's window after the arrival (L15), and whether the first reflection falls inside.

    Computed from the drawing before any sound (PR 3 review S1).

    Raises:
        InvalidPortValueError: If the point 1 m in front of the talker is not inside the room.
    """
    floor = room.floor
    mouth, point = talker.mouth_point(floor), talker.reference_point(floor)
    plan_point = Point2D(point.x, point.y)
    if not (
        room.outline.contains_strictly(plan_point)
        and floor.floor_height_at(plan_point).value_m < point.z.value_m
        and point.z.value_m < room.ceiling_height.value_m
    ):
        msg = (
            f"talker {talker.name or talker.id}: the point 1 m in front, where the M23 measures "
            "R, is not inside the room; turn the talker simulator or move it from the wall"
        )
        raise InvalidPortValueError(msg)
    reflection_m = first_reflection_path(mouth, point, room).value_m
    reflection_delay_s = (reflection_m - TALKER_REFERENCE_DISTANCE.value_m) / SPEED_OF_SOUND_M_S
    window_s = reference_window_s(reflection_delay_s)
    return window_s, reflection_delay_s - REFLECTION_GUARD_S < window_s


def _windowed(
    result: SweepResult, window_s: float, noise_window_s: float
) -> tuple[LinearIr, float]:
    """R's direct sound (L15): the windowed IR and its first arrival.

    Raises:
        MeasurementQualityError: If R has too little signal or no clear direct sound.
    """
    ir = result.ir
    if result.pnr_db[0] < MIN_REFERENCE_PNR_DB:
        msg = (
            f"the M23 hears the talker simulator only {result.pnr_db[0]:.1f} dB above the noise "
            f"(at least {MIN_REFERENCE_PNR_DB} dB needed): check the talker simulator and the M23"
        )
        raise MeasurementQualityError(msg)
    samples = ir.samples[:, 0]
    try:
        arrival_s = first_arrival_s(
            samples,
            fs_hz=ir.fs_hz,
            noise_window_s=noise_window_s,
            time_zero_sample=ir.time_zero_sample,
        )
    except InsufficientDynamicRangeError as error:
        msg = f"R has no clear direct sound: {error}"
        raise MeasurementQualityError(msg) from error
    windowed = window_direct_sound(
        samples,
        fs_hz=ir.fs_hz,
        time_zero_sample=ir.time_zero_sample,
        arrival_s=arrival_s,
        length_after_arrival_s=window_s,
    )
    return LinearIr(windowed[:, np.newaxis], ir.time_zero_sample, ir.fs_hz), arrival_s


def _sensitivity_dba(
    reference: LinearIr, calibration: MicCalibration, meas_in_gain_db: float, fs_hz: float
) -> float:
    """DBA at 1 m of the Clarivo sweep at 0 dBFS peak at the DVS output (1.0-Q2, L16).

    R is relative to the DVS stimulus (``measure_sweep`` takes the loopback gain out), the level
    the guard authorises.
    """
    sweep = SweepSettings.for_talker(fs_hz, FIRST_TALKER_LEVEL_DBFS).sweep
    causal = reference.samples[reference.time_zero_sample :, 0]
    level_db = sweep_leq_db(causal, sweep, a_weighting_db)
    sensitivity = level_db + calibration.offset_db(preamp_gain_db=meas_in_gain_db)
    if not math.isfinite(sensitivity):
        msg = "R is silent: no sensitivity can be computed"
        raise MeasurementQualityError(msg)
    return sensitivity
