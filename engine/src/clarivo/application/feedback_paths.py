"""Use case: measure H, every zone to every lobe (workflow step ④, ADR-0010, task 2.6).

Each zone is excited at ``CL_ZoneSum_<k>`` (``RouteTarget.ZONE``) and every lobe records, as a
linear IR against the DVS stimulus. The whole set is measured ``H_REPEATS`` times, one round of all
zones after the other, so the repeats are spread over the measurement time (decision L4).

The IR window must hold at least 2 x RT60 (CLAUDE.md §4, decision L6), and RT60 is not known
before the first measurement in the room. So a first sweep of zone 1, kept long
(``PROBE_IR_LENGTH_S``), gives T30 at every lobe in octave bands 125 Hz-4 kHz; the largest
valid T30 sets the window. That probe is not stored: every stored H uses the same window.

Results:

- H per zone, the mean of the repeats (no smoothing, CLAUDE.md §4);
- per path, the repeatability over one-third octaves 125 Hz-8 kHz (the voice-lift band,
  ADR-0010) and the spread of the IR-peak delay (decision L10). A path whose band levels differ
  by more than ``REPEATABILITY_WARNING_DB`` between runs is reported, not dropped (L10).

The uncertainty budget of the stability margin needs G·H and comes with Phase 4 (L10).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

import numpy as np

from clarivo.application.measurement_rig import MeasurementRig, measuring, require_not_tripped
from clarivo.application.sweep_measurement import (
    SweepResult,
    SweepSettings,
    ir_length_for_rt60_s,
    measure_sweep,
)
from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.domain.room import Room
from clarivo.dsp.bands import octave_bands, third_octave_bands
from clarivo.dsp.quality import MIN_RUNS, Repeatability, repeatability
from clarivo.dsp.room_acoustics import analyse_ir
from clarivo.dsp.windowing import LinearIr
from clarivo.ports.cancellation import CancelToken, Progress, ProgressCallback
from clarivo.ports.dsp_controller import MeasurementMuteLayout, MeasurementRoute, RouteTarget
from clarivo.ports.errors import InvalidPortValueError
from clarivo.ports.measurement_store import (
    LobeReceiver,
    MeasurementId,
    MeasurementKind,
    MeasurementRecord,
    ZoneSource,
)

_LOGGER = logging.getLogger(__name__)

# Decision L4: H is measured three times (spec: at least twice).
H_REPEATS: Final = 3
# Decision L10: a path whose band levels differ by more than this between runs is reported.
REPEATABILITY_WARNING_DB: Final = 0.5
# The voice-lift band (ADR-0010) in one-third octaves, for the repeatability.
REPEATABILITY_BANDS: Final = third_octave_bands(125.0, 8_000.0)
# Octave bands for RT60 (T30), ISO 3382-2 §6.1 (clause to verify): 125 Hz-4 kHz.
RT60_BANDS: Final = octave_bands(125.0, 4_000.0)
# IR kept by the RT60 probe: enough for T30 of rooms up to RT60 = 1.5 s at 2 x RT60.
PROBE_IR_LENGTH_S: Final = 3.0
# A T30 above this cannot be read from the probe (its decay would not fit twice); one band of one
# lobe reading longer is capped here with a warning, so the window cannot run away
# (PR 3 review S6).
MAX_RT60_S: Final = PROBE_IR_LENGTH_S / 2.0


@dataclass(frozen=True, slots=True)
class FeedbackPaths:
    """H of the room, zone -> lobe, with its repeatability.

    Attributes:
        lobe_ids: The lobes, one IR column each, in this order.
        zone_ids: The zones, in Tesira order.
        ir: Per zone, the mean IR of the repeats (FS/FS against the DVS stimulus).
        repeatability: Per (zone, lobe) path, the spread between the repeats.
        rt60_s: Largest T30 found by the probe; None if none could be read.
        ir_length_s: Causal IR length kept (2 x RT60, at least 1 s).
        measurement_ids: The stored records, ``H_REPEATS`` per zone.
    """

    lobe_ids: tuple[LobeId, ...]
    zone_ids: tuple[ZoneId, ...]
    ir: Mapping[ZoneId, LinearIr]
    repeatability: Mapping[tuple[ZoneId, LobeId], Repeatability]
    rt60_s: float | None
    ir_length_s: float
    measurement_ids: tuple[MeasurementId, ...]

    @property
    def unsteady_paths(self) -> tuple[tuple[ZoneId, LobeId], ...]:
        """Paths whose band levels differ by more than ``REPEATABILITY_WARNING_DB`` (L10)."""
        return tuple(
            path
            for path, spread in self.repeatability.items()
            if spread.max_spread_db > REPEATABILITY_WARNING_DB
        )


class MeasureFeedbackPaths:
    """Measures H: every zone to every lobe, ``H_REPEATS`` times."""

    def __init__(
        self, rig: MeasurementRig, settings: SweepSettings | None = None, repeats: int = H_REPEATS
    ) -> None:
        """Create the use case.

        Args:
            rig: The bench.
            settings: The sweep; default ``SweepSettings.for_zones`` at the sound card's rate.
                Its IR length is replaced by the one the RT60 probe sets.
            repeats: Rounds over all zones, at least 2 (decision L4).

        Raises:
            InvalidPortValueError: If ``repeats`` is under 2.
        """
        if repeats < MIN_RUNS:
            msg = f"H is measured at least twice, got repeats={repeats}"
            raise InvalidPortValueError(msg)
        self._rig = rig
        self._settings = settings or SweepSettings.for_zones(rig.audio.fs_hz)
        self._repeats = repeats

    def run(self, room: Room, *, cancel: CancelToken, progress: ProgressCallback) -> FeedbackPaths:
        """Measure H in ``room``.

        Args:
            room: The room: its zones and lobes.
            cancel: Stops the measurement (the safe preset is recalled; nothing more is stored).
            progress: One step per sweep, the probe included.

        Returns:
            H, its repeatability and the window used.

        Raises:
            InvalidPortValueError: If the room has no zone or no lobe on the sound card.
            EmergencyStopActiveError, OperationCancelledError, DeviceConnectionError: See
                ``measuring`` and ``play_guarded``.
        """
        rig = self._rig
        lobe_ids = tuple(lobe.id for _, lobe in room.lobes if lobe.id in rig.layout.lobe_inputs)
        zone_ids = tuple(zone.id for zone in room.zones)
        if not lobe_ids or not zone_ids:
            msg = f"room {room.name!r} needs zones and lobes on the sound card to measure H"
            raise InvalidPortValueError(msg)
        inputs = tuple(rig.layout.lobe_inputs[lobe_id] for lobe_id in lobe_ids)
        mute_layout = MeasurementMuteLayout.for_room(room)
        n_sweeps = 1 + self._repeats * len(zone_ids)
        done = 0

        def sweep(settings: SweepSettings, zone_number: int) -> SweepResult:
            nonlocal done
            progress(Progress(done / n_sweeps, f"zone {zone_number}"))
            result = measure_sweep(
                rig,
                settings,
                MeasurementRoute(RouteTarget.ZONE, zone_number),
                inputs,
                mute_layout=mute_layout,
                cancel=cancel,
                progress=lambda _: None,
            )
            done += 1
            return result

        require_not_tripped(rig.guard)
        runs: dict[ZoneId, list[SweepResult]] = {zone_id: [] for zone_id in zone_ids}
        records: list[MeasurementRecord] = []
        with measuring(rig, mute_layout, cancel=cancel):
            probe = sweep(self._settings.with_ir_length(PROBE_IR_LENGTH_S), 1)
            rt60_s = largest_t30_s(probe.ir)
            ir_length_s = (
                ir_length_for_rt60_s(rt60_s) if rt60_s is not None else self._settings.ir_length_s
            )
            if rt60_s is None:
                _LOGGER.warning("no T30 could be read; H keeps %.2f s of IR", ir_length_s)
            settings = self._settings.with_ir_length(ir_length_s)
            for repeat in range(self._repeats):
                for number, zone_id in enumerate(zone_ids, start=1):
                    result = sweep(settings, number)
                    runs[zone_id].append(result)
                    records.append(self._record(room, zone_id, lobe_ids, result, repeat))
        # Stored only once every sweep is in: a stopped run leaves nothing half-measured.
        for record in records:
            rig.store.add(record)
        progress(Progress(1.0, "H measured"))
        return FeedbackPaths(
            lobe_ids=lobe_ids,
            zone_ids=zone_ids,
            ir={zone_id: _mean(results) for zone_id, results in runs.items()},
            repeatability={
                (zone_id, lobe_id): _path_repeatability(results, column)
                for zone_id, results in runs.items()
                for column, lobe_id in enumerate(lobe_ids)
            },
            rt60_s=rt60_s,
            ir_length_s=ir_length_s,
            measurement_ids=tuple(record.id for record in records),
        )

    def _record(
        self,
        room: Room,
        zone_id: ZoneId,
        lobe_ids: tuple[LobeId, ...],
        result: SweepResult,
        repeat: int,
    ) -> MeasurementRecord:
        return MeasurementRecord(
            id=MeasurementId(uuid.uuid4()),
            room_id=room.id,
            kind=MeasurementKind.ZONE_TO_LOBE,
            source=ZoneSource(zone_id),
            receivers=tuple(LobeReceiver(lobe_id) for lobe_id in lobe_ids),
            ir=result.ir,
            pnr_db=result.pnr_db,
            stimulus_level_dbfs=result.level_dbfs,
            measured_at=self._rig.now(),
            repeat_index=repeat,
        )


def largest_t30_s(ir: LinearIr) -> float | None:
    """Largest valid T30 over the probe's lobes and ``RT60_BANDS``; None if there is none.

    Capped at ``MAX_RT60_S``, with a warning.
    """
    causal = ir.samples[ir.time_zero_sample :]
    found = [
        band.t30_s.value
        for column in range(causal.shape[1])
        if np.any(causal[:, column])
        for band in analyse_ir(causal[:, column], fs_hz=ir.fs_hz, bands=RT60_BANDS).bands
        if band.t30_s.value is not None
    ]
    if not found:
        return None
    largest = max(found)
    if largest > MAX_RT60_S:
        _LOGGER.warning(
            "T30 of %.2f s is longer than the probe can measure; H keeps 2 x %.2f s",
            largest,
            MAX_RT60_S,
        )
        return MAX_RT60_S
    return largest


def _mean(results: list[SweepResult]) -> LinearIr:
    first = results[0].ir
    samples = np.mean([result.ir.samples for result in results], axis=0)
    return LinearIr(samples, time_zero_sample=first.time_zero_sample, fs_hz=first.fs_hz)


def _path_repeatability(results: list[SweepResult], column: int) -> Repeatability:
    ir = results[0].ir
    runs = np.stack(
        [result.ir.samples[ir.time_zero_sample :, column] for result in results], axis=0
    )
    return repeatability(runs, fs_hz=ir.fs_hz, bands=REPEATABILITY_BANDS)
