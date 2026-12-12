"""Use case: measure S, and D and M, with the M23 at one seat or point (steps ⑤-⑥, task 2.6).

With the M23 at a seat or measurement point (ADR-0011):

- **S**: each zone in turn is excited at ``CL_ZoneSum_<k>`` and the M23 records;
- **D and M**, when a talker reference is given: the talker simulator, already calibrated at
  that talker position (``CalibrateTalkerSimulator``), plays at R's level; the M23 records D and
  every lobe records M in the same sweep (ADR-0010).

Each path is measured once by default; more repeats can be asked for and are averaged (decision
L4). The IR window is the one H set (2 x RT60, decision L6). Records are stored raw, FS/FS
against the DVS stimulus (ADR-0010); D and M name their R, and ``normalise_talker_path`` and
``refer_to_reference_gain`` give D̂, M̂ and S on R's scale.
"""

from __future__ import annotations

import dataclasses
import uuid
from dataclasses import dataclass
from typing import Final

import numpy as np

from clarivo.application.measurement_rig import (
    FIRST_CHANNEL,
    MEASUREMENT_INPUT,
    TALKER_OUTPUT,
    MeasurementRig,
    measured_mic_position,
    measuring,
    require_not_tripped,
)
from clarivo.application.sweep_measurement import (
    SweepResult,
    SweepSettings,
    measure_sweep,
)
from clarivo.application.talker_reference import TalkerReference
from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.domain.room import Room
from clarivo.dsp.windowing import LinearIr
from clarivo.ports.cancellation import CancelToken, Progress, ProgressCallback
from clarivo.ports.dsp_controller import MeasurementMuteLayout, MeasurementRoute, RouteTarget
from clarivo.ports.errors import InvalidPortValueError
from clarivo.ports.measurement_store import (
    LobeReceiver,
    MeasurementId,
    MeasurementKind,
    MeasurementRecord,
    TalkerSource,
    ZoneSource,
)
from clarivo.ports.placement import MicAtPoint, MicAtSeat, TalkerAt

# Two gains closer than this are the same setting (as PREAMP_GAIN_MATCH_TOLERANCE_DB: TTP gives
# decimals, any real change is far larger).
TALKER_GAIN_MATCH_TOLERANCE_DB: Final = 0.01


@dataclass(frozen=True, slots=True)
class PointMeasurement:
    """What was measured with the M23 at one place.

    Attributes:
        mic: Where the M23 was.
        zone_ids: The zones, one S column each, in Tesira order.
        s: S at the M23, one column per zone (mean of the repeats).
        talker: The talker reference D and M were measured with; None if not measured.
        lobe_ids: The lobes, one M column each.
        d: D, talker -> M23, one column; None without a talker.
        m: M, talker -> lobes; None without a talker.
        meas_in_gain_db: ``CL_MeasIn`` gain during the measurement.
        measurement_ids: Every stored record.
    """

    mic: MicAtSeat | MicAtPoint
    zone_ids: tuple[ZoneId, ...]
    s: LinearIr
    talker: TalkerReference | None
    lobe_ids: tuple[LobeId, ...]
    d: LinearIr | None
    m: LinearIr | None
    meas_in_gain_db: float
    measurement_ids: tuple[MeasurementId, ...]


class MeasureAtPoint:
    """Measures S at the M23's place, and D and M when a talker reference is given."""

    def __init__(self, rig: MeasurementRig, *, ir_length_s: float, repeats: int = 1) -> None:
        """Create the use case.

        Args:
            rig: The bench.
            ir_length_s: Causal IR kept, ``FeedbackPaths.ir_length_s`` (2 x RT60, L6);
                required, so no caller falls back to a window shorter than the room needs.
            repeats: Sweeps per path, averaged; 1 by default (L4).

        Raises:
            InvalidPortValueError: If ``repeats`` is under 1 or the length is not positive.
        """
        if repeats < 1:
            msg = f"repeats must be >= 1, got {repeats}"
            raise InvalidPortValueError(msg)
        self._rig = rig
        self._zones = SweepSettings.for_zones(rig.audio.fs_hz).with_ir_length(ir_length_s)
        self._ir_length_s = ir_length_s
        self._repeats = repeats

    def run(
        self,
        room: Room,
        mic: MicAtSeat | MicAtPoint,
        *,
        talker: TalkerReference | None,
        cancel: CancelToken,
        progress: ProgressCallback,
    ) -> PointMeasurement:
        """Measure at ``mic``.

        Args:
            room: The room: zones, lobes, seats and points.
            mic: Where the M23 goes.
            talker: The talker reference to measure D and M with, or None for S only.
            cancel: Stops the measurement (the safe preset is recalled; nothing is stored).
            progress: One step per sweep.

        Returns:
            S, and D and M with a talker.

        Raises:
            InvalidPortValueError: If ``mic`` is not in the room, the room has no zone, or the
                talker reference is not a stored R of this room.
            EmergencyStopActiveError, OperationCancelledError, DeviceConnectionError: See
                ``measuring`` and ``play_guarded``; ``LevelAboveCeilingError`` if R's level is
                above the talker ceiling now in force.
        """
        rig = self._rig
        measured_mic_position(room, mic)
        zone_ids = tuple(zone.id for zone in room.zones)
        if not zone_ids:
            msg = f"room {room.name!r} has no zone to measure S from"
            raise InvalidPortValueError(msg)
        if talker is not None:
            _require_stored_reference(rig, room, talker)
            _require_same_talker_gain(rig, talker)
        lobe_ids = tuple(lobe.id for _, lobe in room.lobes if lobe.id in rig.layout.lobe_inputs)
        mute_layout = MeasurementMuteLayout.for_room(room)
        n_paths = len(zone_ids) + (talker is not None)
        n_sweeps = n_paths * self._repeats
        done = 0

        def sweep(
            settings: SweepSettings, route: MeasurementRoute, inputs: tuple[int, ...]
        ) -> SweepResult:
            nonlocal done
            progress(Progress(done / n_sweeps, f"sweep {done + 1} of {n_sweeps}"))
            result = measure_sweep(
                rig,
                settings,
                route,
                inputs,
                mute_layout=mute_layout,
                cancel=cancel,
                progress=lambda _: None,
            )
            done += 1
            return result

        require_not_tripped(rig.guard)
        rig.operator.request_placement(mic, cancel=cancel)
        if talker is not None:
            rig.operator.request_placement(TalkerAt(talker.talker_id), cancel=cancel)
        zone_runs: list[list[SweepResult]] = [[] for _ in zone_ids]
        talker_runs: list[SweepResult] = []
        talker_settings = (
            SweepSettings.for_talker(rig.audio.fs_hz, talker.level_dbfs).with_ir_length(
                self._ir_length_s
            )
            if talker is not None
            else None
        )
        talker_inputs = (rig.layout.mic_input, *(rig.layout.lobe_inputs[i] for i in lobe_ids))
        with measuring(rig, mute_layout, cancel=cancel):
            meas_in_gain_db = rig.dsp.get_level(MEASUREMENT_INPUT, FIRST_CHANNEL)
            for _ in range(self._repeats):
                for k, runs in enumerate(zone_runs, start=1):
                    route = MeasurementRoute(RouteTarget.ZONE, k)
                    runs.append(sweep(self._zones, route, (rig.layout.mic_input,)))
                if talker_settings is not None:
                    route = MeasurementRoute(RouteTarget.TALKER_SIMULATOR)
                    talker_runs.append(sweep(talker_settings, route, talker_inputs))

        records = [
            self._record(
                room,
                MeasurementKind.ZONE_TO_SEAT,
                source=ZoneSource(zone_id),
                receivers=(mic,),
                result=run,
                repeat=repeat,
                meas_in_gain_db=meas_in_gain_db,
            )
            for zone_id, runs in zip(zone_ids, zone_runs, strict=True)
            for repeat, run in enumerate(runs)
        ]
        d = m = None
        if talker is not None:
            source = TalkerSource(talker.talker_id)
            for repeat, run in enumerate(talker_runs):
                d_part, m_part = _split(run, 1)
                records.append(
                    self._record(
                        room,
                        MeasurementKind.TALKER_TO_SEAT,
                        source=source,
                        receivers=(mic,),
                        result=d_part,
                        repeat=repeat,
                        meas_in_gain_db=meas_in_gain_db,
                        reference=talker.measurement_id,
                    )
                )
                if lobe_ids:
                    records.append(
                        self._record(
                            room,
                            MeasurementKind.TALKER_TO_LOBE,
                            source=source,
                            receivers=tuple(LobeReceiver(i) for i in lobe_ids),
                            result=m_part,
                            repeat=repeat,
                            meas_in_gain_db=None,
                            reference=talker.measurement_id,
                        )
                    )
            mean = _mean([run.ir for run in talker_runs])
            d = _columns(mean, 0, 1)
            m = _columns(mean, 1, mean.samples.shape[1]) if lobe_ids else None
        # Stored only once every sweep is in: a stopped run leaves nothing half-measured.
        for record in records:
            rig.store.add(record)
        progress(Progress(1.0, "point measured"))
        s_columns = [_mean([run.ir for run in runs]) for runs in zone_runs]
        s = LinearIr(
            np.concatenate([ir.samples for ir in s_columns], axis=1),
            time_zero_sample=s_columns[0].time_zero_sample,
            fs_hz=s_columns[0].fs_hz,
        )
        return PointMeasurement(
            mic=mic,
            zone_ids=zone_ids,
            s=s,
            talker=talker,
            lobe_ids=lobe_ids,
            d=d,
            m=m,
            meas_in_gain_db=meas_in_gain_db,
            measurement_ids=tuple(record.id for record in records),
        )

    def _record(
        self,
        room: Room,
        kind: MeasurementKind,
        *,
        source: ZoneSource | TalkerSource,
        receivers: tuple[MicAtSeat | MicAtPoint, ...] | tuple[LobeReceiver, ...],
        result: SweepResult,
        repeat: int,
        meas_in_gain_db: float | None,
        reference: MeasurementId | None = None,
    ) -> MeasurementRecord:
        return MeasurementRecord(
            id=MeasurementId(uuid.uuid4()),
            room_id=room.id,
            kind=kind,
            source=source,
            receivers=receivers,
            ir=result.ir,
            pnr_db=result.pnr_db,
            # The level really played (PR 3 review S3).
            stimulus_level_dbfs=result.level_dbfs,
            measured_at=self._rig.now(),
            repeat_index=repeat,
            meas_in_gain_db=meas_in_gain_db,
            talker_reference_id=reference,
        )


def _require_stored_reference(rig: MeasurementRig, room: Room, talker: TalkerReference) -> None:
    """The talker reference must be a stored R of this room and this talker (PR 1 review)."""
    record = rig.store.get(talker.measurement_id)
    if (
        record.room_id != room.id
        or record.kind is not MeasurementKind.TALKER_REFERENCE
        or record.source != TalkerSource(talker.talker_id)
        or record.stimulus_level_dbfs != talker.level_dbfs
    ):
        msg = (
            f"measurement {talker.measurement_id} is not the talker reference of talker "
            f"{talker.talker_id} at {talker.level_dbfs} dBFS in room {room.name!r}"
        )
        raise InvalidPortValueError(msg)


def _require_same_talker_gain(rig: MeasurementRig, talker: TalkerReference) -> None:
    """``CL_TalkerOut`` must be where R was measured (PR 3 review S2).

    R's level and the guard's talker ceiling are dBFS at the DVS output; the sensitivity they
    come from holds ``CL_TalkerOut``'s gain. Another gain plays D and M at another acoustic level.
    """
    gain_db = rig.dsp.get_level(TALKER_OUTPUT, FIRST_CHANNEL)
    if abs(gain_db - talker.talker_out_gain_db) > TALKER_GAIN_MATCH_TOLERANCE_DB:
        msg = (
            f"CL_TalkerOut is at {gain_db:g} dB, R was measured at {talker.talker_out_gain_db:g} "
            "dB: set it back, or calibrate the talker simulator again"
        )
        raise InvalidPortValueError(msg)


def _split(result: SweepResult, n_first: int) -> tuple[SweepResult, SweepResult]:
    """The first ``n_first`` columns and the rest, as two results."""
    ir = result.ir
    return (
        dataclasses.replace(result, ir=_columns(ir, 0, n_first), pnr_db=result.pnr_db[:n_first]),
        dataclasses.replace(
            result, ir=_columns(ir, n_first, ir.samples.shape[1]), pnr_db=result.pnr_db[n_first:]
        ),
    )


def _columns(ir: LinearIr, start: int, stop: int) -> LinearIr:
    return LinearIr(ir.samples[:, start:stop], ir.time_zero_sample, ir.fs_hz)


def _mean(irs: list[LinearIr]) -> LinearIr:
    first = irs[0]
    samples = np.mean([ir.samples for ir in irs], axis=0)
    return LinearIr(samples, time_zero_sample=first.time_zero_sample, fs_hz=first.fs_hz)
