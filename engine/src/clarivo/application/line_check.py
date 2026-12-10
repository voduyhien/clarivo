"""Use case: line check of every Tesira output channel (workflow step ③, B18, task 2.6).

Each output that feeds one loudspeaker is routed straight to it (``RouteTarget.OUTPUT``) and
swept, with the M23 and every lobe recording. From the linear IRs:

- **no signal** if the M23's peak-to-noise ratio is under ``NO_SIGNAL_PNR_DB``: a dead
  loudspeaker, a broken cable or a muted amplifier;
- **which loudspeaker** it reaches, from the first arrivals at the M23 and at the lobes aimed at
  its loudspeaker (``model.wiring.check_wiring``);
- **polarity** against the other outputs (``model.wiring.check_polarity``);
- **level** of the direct sound at the M23 against the other outputs, distance corrected
  (``model.wiring.check_levels``).

An output that feeds several loudspeakers (e.g. a 70/100 V line) is not swept: it is reported
for a manual check, placing the M23 next to each loudspeaker (B18, decision L3; the guided step
comes with task 3.5).

A receiver whose IR is too noisy for a first arrival (``InsufficientDynamicRangeError``) is left
out of the wiring and polarity checks; with too few receivers left, the output's wiring is
reported as not verified rather than wrong (task 2.6 review of PR 1).
"""

from __future__ import annotations

import logging
import math
import uuid
from collections.abc import Hashable
from dataclasses import dataclass
from typing import Final

from clarivo.application.measurement_rig import (
    FIRST_CHANNEL,
    MEASUREMENT_INPUT,
    MeasurementRig,
    measuring,
)
from clarivo.application.sweep_measurement import SweepSettings, measure_sweep
from clarivo.domain.devices import Lobe, MicArray, MicArrayId, SpeakerId
from clarivo.domain.geometry import Point3D
from clarivo.domain.room import Room
from clarivo.dsp.arrival import direct_polarity, direct_sound_level_db, first_arrival_s
from clarivo.dsp.errors import InsufficientDynamicRangeError
from clarivo.model.wiring import (
    LevelFinding,
    PolarityVerdict,
    WiringFinding,
    WiringVerdict,
    check_levels,
    check_polarity,
    check_wiring,
)
from clarivo.ports.cancellation import CancelToken, Progress, ProgressCallback
from clarivo.ports.dsp_controller import MeasurementRoute, RouteTarget
from clarivo.ports.errors import InvalidPortValueError
from clarivo.ports.measurement_store import (
    LobeReceiver,
    MeasurementId,
    MeasurementKind,
    MeasurementRecord,
    OutputSource,
    Receiver,
)
from clarivo.ports.placement import MicAtPoint, MicAtSeat

_LOGGER = logging.getLogger(__name__)

# Decision L2 (proposal, as in spike 1.3): below this PNR at the M23 an output carries no signal.
# A noise-only IR of N samples has max²/mean² of about 2·ln N (13.9 dB for 2e5 samples); empty
# inputs on the Scarlett bench gave 12-13 dB.
NO_SIGNAL_PNR_DB: Final = 20.0
# A direct-sound sign is used only if it stands this far above the opposite excursion; a clean
# direct sound gives about 11 dB (task 2.6, dsp.arrival tests).
MIN_POLARITY_DOMINANCE_DB: Final = 3.0

# Decision L1 (proposal, to verify on the bench): a lobe stands for its array if it is aimed
# within this angle of the loudspeaker. One MXA920 beam width; the simulator's lobes keep the
# first arrival even at 145 deg, a real beamformer smears it, by how much is not yet measured.
MAX_LOBE_ANGLE_DEG: Final = 60.0

_M23: Final = "m23"


@dataclass(frozen=True, slots=True)
class OutputCheck:
    """Line check of one Tesira output channel.

    Attributes:
        tesira_output: The output channel (1-based).
        speaker_ids: Loudspeakers it feeds in the drawing.
        manual: True for a shared output, checked by hand (B18); nothing else is filled in.
        mic_pnr_db: Peak-to-noise ratio at the M23.
        has_signal: False if the M23 heard nothing (``NO_SIGNAL_PNR_DB``).
        wiring: Which loudspeaker it reaches.
        polarity: Its polarity against the other outputs.
        level: Its direct-sound level against the other outputs.
        measurement_id: The stored measurement.
    """

    tesira_output: int
    speaker_ids: tuple[SpeakerId, ...]
    manual: bool = False
    mic_pnr_db: float | None = None
    has_signal: bool | None = None
    wiring: WiringFinding | None = None
    polarity: PolarityVerdict | None = None
    level: LevelFinding | None = None
    measurement_id: MeasurementId | None = None

    @property
    def problems(self) -> tuple[str, ...]:
        """Short codes of what is wrong, for the report; empty when all is well."""
        if self.manual:
            return ("manual_check",)
        if not self.has_signal:
            return ("no_signal",)
        found = []
        if self.wiring is not None and self.wiring.verdict is WiringVerdict.REACHES_OTHER:
            found.append("wrong_loudspeaker")
        if self.wiring is not None and self.wiring.verdict is WiringVerdict.UNVERIFIED:
            found.append("wiring_unverified")
        if self.polarity is PolarityVerdict.INVERTED:
            found.append("inverted")
        if self.level is not None and self.level.out_of_tolerance:
            found.append("level")
        return tuple(found)


@dataclass(frozen=True, slots=True)
class _Heard:
    """What one output's sweep gave, before outputs are compared."""

    record: MeasurementRecord
    arrivals_s: dict[Hashable, float]
    signs: dict[Hashable, int]
    mic_level_db: float | None


class RunLineCheck:
    """Sweeps every single-loudspeaker output and checks wiring, polarity and level."""

    def __init__(self, rig: MeasurementRig, settings: SweepSettings | None = None) -> None:
        """Create the use case.

        Args:
            rig: The bench.
            settings: The sweep; default ``SweepSettings.for_zones`` at the sound card's rate.
        """
        self._rig = rig
        self._settings = settings or SweepSettings.for_zones(rig.audio.fs_hz)

    def run(
        self,
        room: Room,
        mic: MicAtSeat | MicAtPoint,
        *,
        cancel: CancelToken,
        progress: ProgressCallback,
    ) -> tuple[OutputCheck, ...]:
        """Check every output channel of ``room``, in Tesira output order.

        Args:
            room: The room as drawn: its zones, output channels, loudspeakers and lobes.
            mic: Where the M23 is put for the whole check; it should hear every loudspeaker.
            cancel: Stops the check (the safe preset is recalled).
            progress: Progress, one step per output.

        Returns:
            One check per output channel.

        Raises:
            InvalidPortValueError: If ``mic`` is not a seat or point of the room.
            EmergencyStopActiveError, OperationCancelledError, DeviceConnectionError: See
                ``measuring`` and ``play_guarded``.
        """
        mic_position = _mic_position(room, mic)
        channels = sorted(
            (ch for zone in room.zones for ch in zone.output_channels),
            key=lambda ch: ch.tesira_output,
        )
        single = [ch for ch in channels if not ch.is_shared]
        lobes = [
            (array, lobe) for array, lobe in room.lobes if lobe.id in self._rig.layout.lobe_inputs
        ]
        receivers: dict[Hashable, Point3D] = {_M23: mic_position}
        receivers.update({array.id: array.position for array, _ in lobes})
        speakers = {s.id: s.position for s in room.speakers}
        expected = {ch.tesira_output: ch.speaker_ids[0] for ch in single}

        self._rig.operator.request_placement(mic, cancel=cancel)
        heard: dict[int, _Heard] = {}
        with measuring(self._rig, cancel=cancel):
            meas_in_gain_db = self._rig.dsp.get_level(MEASUREMENT_INPUT, FIRST_CHANNEL)
            for index, channel in enumerate(single):
                progress(Progress(index / max(len(single), 1), f"output {channel.tesira_output}"))
                heard[channel.tesira_output] = self._sweep_output(
                    room,
                    channel.tesira_output,
                    mic=mic,
                    lobes=lobes,
                    own_speaker=speakers[expected[channel.tesira_output]],
                    meas_in_gain_db=meas_in_gain_db,
                    cancel=cancel,
                )
        progress(Progress(1.0, "line check done"))

        live = {j: h for j, h in heard.items() if _has_signal(h)}
        wiring = check_wiring(
            expected={j: expected[j] for j in live},
            speakers=speakers,
            receivers=receivers,
            arrivals_s={j: h.arrivals_s for j, h in live.items()},
        )
        polarity = check_polarity({j: h.signs for j, h in live.items()})
        levels = {j: h.mic_level_db for j, h in live.items() if h.mic_level_db is not None}
        reached = {
            j: (
                w.reached if w.verdict is WiringVerdict.REACHES_OTHER and w.reached else expected[j]
            )
            for j, w in wiring.items()
        }
        level_findings = check_levels(
            levels_db=levels,
            distances_m={j: speakers[reached[j]].distance_to(mic_position).value_m for j in levels},
        )
        checks = []
        for channel in channels:
            j = channel.tesira_output
            if channel.is_shared:
                checks.append(OutputCheck(j, channel.speaker_ids, manual=True))
                continue
            h = heard[j]
            checks.append(
                OutputCheck(
                    tesira_output=j,
                    speaker_ids=channel.speaker_ids,
                    mic_pnr_db=h.record.pnr_db[0],
                    has_signal=j in live,
                    wiring=wiring.get(j),
                    polarity=polarity.get(j),
                    level=level_findings.get(j),
                    measurement_id=h.record.id,
                )
            )
        return tuple(checks)

    def _sweep_output(
        self,
        room: Room,
        output: int,
        *,
        mic: MicAtSeat | MicAtPoint,
        lobes: list[tuple[MicArray, Lobe]],
        own_speaker: Point3D,
        meas_in_gain_db: float,
        cancel: CancelToken,
    ) -> _Heard:
        rig, settings = self._rig, self._settings
        lobe_ids = [lobe.id for _, lobe in lobes]
        inputs = (rig.layout.mic_input, *(rig.layout.lobe_inputs[lobe_id] for lobe_id in lobe_ids))
        result = measure_sweep(
            rig,
            settings,
            MeasurementRoute(RouteTarget.OUTPUT, output),
            inputs,
            cancel=cancel,
            progress=lambda _: None,
        )
        receivers: tuple[Receiver, ...] = (mic, *(LobeReceiver(lobe_id) for lobe_id in lobe_ids))
        record = MeasurementRecord(
            id=MeasurementId(uuid.uuid4()),
            room_id=room.id,
            kind=MeasurementKind.LINE_CHECK,
            source=OutputSource(output),
            receivers=receivers,
            ir=result.ir,
            pnr_db=result.pnr_db,
            stimulus_level_dbfs=settings.level_dbfs,
            measured_at=rig.now(),
            meas_in_gain_db=meas_in_gain_db,
        )
        rig.store.add(record)
        # Column 0 is the M23; per array, the lobe aimed closest to the loudspeaker stands for it.
        columns: dict[Hashable, int] = {_M23: 0}
        for array_id, column in _nearest_lobes(room, lobes, own_speaker).items():
            columns[array_id] = column + 1
        arrivals: dict[Hashable, float] = {}
        signs: dict[Hashable, int] = {}
        mic_level: float | None = None
        ir = result.ir
        for key, column in columns.items():
            if result.pnr_db[column] < NO_SIGNAL_PNR_DB:
                continue
            samples = ir.samples[:, column]
            try:
                arrival = first_arrival_s(
                    samples,
                    fs_hz=ir.fs_hz,
                    noise_window_s=settings.noise_window_s,
                    time_zero_sample=ir.time_zero_sample,
                )
            except InsufficientDynamicRangeError:
                _LOGGER.info("output %d: no clear first arrival at %s", output, key)
                continue
            arrivals[key] = arrival
            polarity = direct_polarity(
                samples, fs_hz=ir.fs_hz, arrival_s=arrival, time_zero_sample=ir.time_zero_sample
            )
            if polarity.dominance_db >= MIN_POLARITY_DOMINANCE_DB:
                signs[key] = polarity.sign
            if key == _M23:
                mic_level = direct_sound_level_db(
                    samples, fs_hz=ir.fs_hz, arrival_s=arrival, time_zero_sample=ir.time_zero_sample
                )
        return _Heard(record, arrivals, signs, mic_level)


def _has_signal(heard: _Heard) -> bool:
    return heard.record.pnr_db[0] >= NO_SIGNAL_PNR_DB


def _nearest_lobes(
    room: Room, lobes: list[tuple[MicArray, Lobe]], target: Point3D
) -> dict[MicArrayId, int]:
    """Per array, the index in ``lobes`` of the lobe aimed closest to ``target``, if close enough.

    A lobe aimed away from a loudspeaker smears or rejects its direct sound, and the first
    arrival may then land on a reflection (task 2.6, review of PR 1). Ceiling loudspeakers sit
    at an array's horizon while its lobes look down at seats, so no lobe has them in its beam;
    the lobe aimed closest is used if it is within ``MAX_LOBE_ANGLE_DEG`` (decision L1).
    """
    best: dict[MicArrayId, tuple[float, int]] = {}
    for index, (array, lobe) in enumerate(lobes):
        angle = _angle_deg(array.position, lobe.aim_point_3d(room.floor), target)
        if angle <= MAX_LOBE_ANGLE_DEG and angle < best.get(array.id, (math.inf, -1))[0]:
            best[array.id] = (angle, index)
    return {array_id: index for array_id, (_, index) in best.items()}


def _angle_deg(at: Point3D, aim: Point3D, target: Point3D) -> float:
    """Angle at ``at`` between the directions to ``aim`` and to ``target``."""

    def vector(a: Point3D, b: Point3D) -> tuple[float, float, float]:
        return (b.x.value_m - a.x.value_m, b.y.value_m - a.y.value_m, b.z.value_m - a.z.value_m)

    u, v = vector(at, aim), vector(at, target)
    norm = math.hypot(*u) * math.hypot(*v)
    if norm == 0.0:
        return math.inf
    cosine = sum(a * b for a, b in zip(u, v, strict=True)) / norm
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


def _mic_position(room: Room, mic: MicAtSeat | MicAtPoint) -> Point3D:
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


__all__ = ["NO_SIGNAL_PNR_DB", "OutputCheck", "RunLineCheck"]
