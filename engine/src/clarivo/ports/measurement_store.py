"""Measurement store port: every measured path, with what is needed to use it later (task 2.6).

A record holds the linear IR of one sweep from one source to one or more receivers, as a
dimensionless FS/FS ratio against the DVS stimulus, measured over the loopback with the
``CL_LoopbackRef`` gain taken out (ADR-0010: calibration is stored separately and
never multiplied into stored data). Together with the record go the figures ADR-0010 requires:
the stimulus level, the ``CL_MeasIn`` gain of an M23 measurement, and, for talker paths, the id
of the talker reference R they are normalised by.

Kept apart from ``ProjectRepository`` (one small port per job, CLAUDE.md §2). A record also names
its measurement session and carries the fingerprint of the room objects and wiring it depended
on, which tells when it must be measured again (ADR-0008, task 3.2).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import NewType, Protocol
from uuid import UUID

from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.domain.people import TalkerPositionId
from clarivo.domain.room import RoomId
from clarivo.dsp.windowing import LinearIr
from clarivo.ports.errors import InvalidPortValueError
from clarivo.ports.placement import MicAtPoint, MicAtSeat, MicAtTalkerReference, MicPlacement

MeasurementId = NewType("MeasurementId", UUID)
# Identity of a measurement session (overview §5: date, engineer, room conditions).
SessionId = NewType("SessionId", UUID)
# Identity of an M23 level calibration (ADR-0002, glossary); None on a record means uncalibrated.
CalibrationId = NewType("CalibrationId", str)

# Highest stimulus level a record can carry: digital full scale.
_FULL_SCALE_DBFS = 0.0


class MeasurementKind(Enum):
    """What a measurement is (spec 00-overview, workflow steps ③ to ⑥)."""

    LINE_CHECK = "line_check"  # one Tesira output channel to the M23 and every lobe (B18)
    NOISE = "noise"  # nothing played: the background noise at the M23 and every lobe
    ZONE_TO_LOBE = "zone_to_lobe"  # H
    ZONE_TO_SEAT = "zone_to_seat"  # S
    TALKER_TO_SEAT = "talker_to_seat"  # D
    TALKER_TO_LOBE = "talker_to_lobe"  # M
    TALKER_REFERENCE = "talker_reference"  # R, 1 m on axis (ADR-0010)


@dataclass(frozen=True, slots=True)
class ZoneSource:
    """A loudspeaker zone, excited at ``CL_ZoneSum`` (ADR-0010)."""

    zone_id: ZoneId


@dataclass(frozen=True, slots=True)
class OutputSource:
    """One Tesira output channel, routed straight to it (line check, B18)."""

    tesira_output: int

    def __post_init__(self) -> None:
        if isinstance(self.tesira_output, bool) or self.tesira_output < 1:
            msg = f"tesira_output is 1-based, got {self.tesira_output!r}"
            raise InvalidPortValueError(msg)


@dataclass(frozen=True, slots=True)
class TalkerSource:
    """The talker simulator at a talker position."""

    talker_id: TalkerPositionId


@dataclass(frozen=True, slots=True)
class LobeReceiver:
    """One MXA920 lobe, at its Dante output (B17)."""

    lobe_id: LobeId


PathSource = ZoneSource | OutputSource | TalkerSource
Receiver = LobeReceiver | MicPlacement


@dataclass(frozen=True, slots=True)
class FingerprintPart:
    """The digest of one thing a measurement depended on.

    Attributes:
        key: What it is, e.g. ``"room"`` or ``"zone:<id>"`` (``application.staleness``).
        digest: Hex digest of its state when measured; ``"absent"`` if it did not exist.
    """

    key: str
    digest: str

    def __post_init__(self) -> None:
        if not self.key or not self.digest:
            msg = "a fingerprint part needs a key and a digest"
            raise InvalidPortValueError(msg)


@dataclass(frozen=True, slots=True)
class Fingerprint:
    """The geometry and wiring a measurement depended on, part by part (ADR-0008).

    Attributes:
        parts: One digest per thing depended on, keys unique and sorted.
        version: The digest rules used (``application.staleness.FINGERPRINT_VERSION``); a
            fingerprint made with other rules cannot be compared and is reported as unknown.
    """

    parts: tuple[FingerprintPart, ...]
    # The default only lets rows stored before this field existed read as version 1; it must
    # never follow FINGERPRINT_VERSION, which ``fingerprint()`` always passes.
    version: int = 1

    def __post_init__(self) -> None:
        keys = [p.key for p in self.parts]
        if keys != sorted(set(keys)):
            msg = f"fingerprint parts must have unique keys in sorted order, got {keys}"
            raise InvalidPortValueError(msg)


_SOURCE_OF_KIND: dict[MeasurementKind, type | None] = {
    MeasurementKind.LINE_CHECK: OutputSource,
    MeasurementKind.NOISE: None,
    MeasurementKind.ZONE_TO_LOBE: ZoneSource,
    MeasurementKind.ZONE_TO_SEAT: ZoneSource,
    MeasurementKind.TALKER_TO_SEAT: TalkerSource,
    MeasurementKind.TALKER_TO_LOBE: TalkerSource,
    MeasurementKind.TALKER_REFERENCE: TalkerSource,
}
_RECEIVERS_OF_KIND: dict[MeasurementKind, tuple[type, ...]] = {
    MeasurementKind.ZONE_TO_LOBE: (LobeReceiver,),
    MeasurementKind.TALKER_TO_LOBE: (LobeReceiver,),
    MeasurementKind.ZONE_TO_SEAT: (MicAtSeat, MicAtPoint),
    MeasurementKind.TALKER_TO_SEAT: (MicAtSeat, MicAtPoint),
    MeasurementKind.TALKER_REFERENCE: (MicAtTalkerReference,),
}
# Talker paths are normalised by the talker reference R (ADR-0010).
_NORMALISED_BY_REFERENCE = frozenset(
    {MeasurementKind.TALKER_TO_SEAT, MeasurementKind.TALKER_TO_LOBE}
)


@dataclass(frozen=True, slots=True)
class MeasurementRecord:
    """One measured sweep (or noise recording) from one source to its receivers.

    Attributes:
        id: Identity of the record.
        room_id: Room the measurement belongs to.
        kind: What was measured.
        source: What was played; None for a noise recording.
        receivers: The receivers, one per IR column.
        ir: Linear IR of every receiver, FS/FS against the DVS stimulus (loopback gain taken
            out); for a noise recording the recorded noise itself, in FS.
        pnr_db: Peak-to-noise ratio of each receiver's IR (decision task-1.3 Q3); ``+inf`` for a
            noiseless (simulated) path; ``-inf`` for every receiver of a noise recording, and
            only there.
        stimulus_level_dbfs: Peak level of the sweep as played; None for a noise recording.
        measured_at: When it was measured, timezone-aware.
        repeat_index: Which repetition of the same path this is (0 for the first).
        meas_in_gain_db: ``CL_MeasIn`` gain when an M23 receiver was measured (ADR-0010), else
            None.
        talker_reference_id: For D and M, the talker reference R they are normalised by.
        calibration_id: M23 level calibration in force; None when the M23 was uncalibrated
            (ADR-0002, glossary).
        session_id: Measurement session it was taken in; None outside a session.
        fingerprint: What it depended on when measured; None if not tracked.
    """

    id: MeasurementId
    room_id: RoomId
    kind: MeasurementKind
    source: PathSource | None
    receivers: tuple[Receiver, ...]
    ir: LinearIr
    pnr_db: tuple[float, ...]
    stimulus_level_dbfs: float | None
    measured_at: datetime
    repeat_index: int = 0
    meas_in_gain_db: float | None = None
    talker_reference_id: MeasurementId | None = None
    calibration_id: CalibrationId | None = None
    session_id: SessionId | None = None
    fingerprint: Fingerprint | None = None

    def __post_init__(self) -> None:
        self._check_source()
        self._check_receivers()
        self._check_levels()
        if (self.talker_reference_id is not None) != (self.kind in _NORMALISED_BY_REFERENCE):
            msg = f"a {self.kind.value} record must name a talker reference only for D and M"
            raise InvalidPortValueError(msg)
        if self.measured_at.tzinfo is None:
            msg = "measured_at must be timezone-aware"
            raise InvalidPortValueError(msg)
        if self.repeat_index < 0:
            msg = f"repeat_index must be >= 0, got {self.repeat_index}"
            raise InvalidPortValueError(msg)

    def _check_source(self) -> None:
        expected = _SOURCE_OF_KIND[self.kind]
        if expected is None:
            if self.source is not None:
                msg = "a noise recording has no source"
                raise InvalidPortValueError(msg)
        elif not isinstance(self.source, expected):
            msg = f"a {self.kind.value} record needs a {expected.__name__}, got {self.source!r}"
            raise InvalidPortValueError(msg)

    def _check_receivers(self) -> None:
        if not self.receivers:
            msg = "a measurement needs at least one receiver"
            raise InvalidPortValueError(msg)
        allowed = _RECEIVERS_OF_KIND.get(self.kind)
        if allowed is not None and not all(isinstance(r, allowed) for r in self.receivers):
            msg = f"a {self.kind.value} record cannot have receivers {self.receivers!r}"
            raise InvalidPortValueError(msg)
        if len(set(self.receivers)) != len(self.receivers):
            msg = f"a receiver is listed twice: {self.receivers!r}"
            raise InvalidPortValueError(msg)
        mics = [r for r in self.receivers if not isinstance(r, LobeReceiver)]
        if len(mics) > 1:
            msg = f"there is one M23, so at most one M23 placement per record, got {mics!r}"
            raise InvalidPortValueError(msg)
        if (
            self.kind is MeasurementKind.TALKER_REFERENCE
            and isinstance(self.source, TalkerSource)
            and any(
                isinstance(r, MicAtTalkerReference) and r.talker_id != self.source.talker_id
                for r in self.receivers
            )
        ):
            msg = "a talker reference is measured in front of the talker that plays it"
            raise InvalidPortValueError(msg)
        n = len(self.receivers)
        if self.ir.samples.ndim != 2 or self.ir.samples.shape[1] != n:  # noqa: PLR2004 - (n, ch)
            msg = f"ir must have one column per receiver ({n}), got {self.ir.samples.shape}"
            raise InvalidPortValueError(msg)
        if len(self.pnr_db) != n or any(math.isnan(p) for p in self.pnr_db):
            msg = f"pnr_db must hold one number per receiver ({n}), got {self.pnr_db!r}"
            raise InvalidPortValueError(msg)
        noise = self.kind is MeasurementKind.NOISE
        if any((p == -math.inf) != noise for p in self.pnr_db):
            msg = f"pnr_db is -inf for a noise recording, and only there: {self.pnr_db!r}"
            raise InvalidPortValueError(msg)
        if mics and self.meas_in_gain_db is None:
            msg = "a measurement with the M23 must record the CL_MeasIn gain (ADR-0010)"
            raise InvalidPortValueError(msg)

    def _check_levels(self) -> None:
        level = self.stimulus_level_dbfs
        if (level is None) != (self.kind is MeasurementKind.NOISE):
            msg = "the stimulus level is given for every kind except noise"
            raise InvalidPortValueError(msg)
        if level is not None and not (math.isfinite(level) and level <= _FULL_SCALE_DBFS):
            msg = f"stimulus_level_dbfs must be finite and <= 0, got {level!r}"
            raise InvalidPortValueError(msg)
        gain = self.meas_in_gain_db
        if gain is not None and not math.isfinite(gain):
            msg = f"meas_in_gain_db must be finite, got {gain!r}"
            raise InvalidPortValueError(msg)
        if self.calibration_id is not None and not self.calibration_id.strip():
            msg = "calibration_id must not be blank; use None for an uncalibrated M23"
            raise InvalidPortValueError(msg)


class MeasurementStore(Protocol):
    """Stores measurement records."""

    def add(self, record: MeasurementRecord) -> None:
        """Store a record.

        Raises:
            InvalidPortValueError: If a record with the same id is already stored.
        """
        ...

    def get(self, measurement_id: MeasurementId) -> MeasurementRecord:
        """The record with this id.

        Raises:
            MeasurementNotFoundError: If there is none.
        """
        ...

    def list_records(
        self, room_id: RoomId, kind: MeasurementKind | None = None
    ) -> tuple[MeasurementRecord, ...]:
        """Records of a room, optionally of one kind, oldest first."""
        ...
