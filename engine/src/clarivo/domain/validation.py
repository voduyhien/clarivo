"""Room validation: rules that involve several objects (task 0.4, decisions B14, B18).

:func:`validate_room` never raises for a rule; it returns a report. An ERROR blocks the
measurement steps but never saving; a WARNING only informs. Each issue carries the ids of the
objects involved so the UI can jump to them. Messages are Vietnamese because they are shown to
the engineer (CLAUDE.md §12).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum
from typing import Final
from uuid import UUID

from clarivo.domain.limits import (
    MAX_LOBES_TOTAL,
    MAX_MEASUREMENT_POINTS,
    MAX_MIC_ARRAYS,
    MAX_SEATS_WITHOUT_WARNING,
    MAX_SPEAKERS,
    MAX_TALKER_POSITIONS,
    MAX_ZONES,
    MIN_MIC_ARRAYS,
    MIN_SPEAKERS,
    MIN_ZONES,
)
from clarivo.domain.people import SEAT_FOOTPRINT_RADIUS
from clarivo.domain.plan import GEOMETRY_TOLERANCE_M, Polygon2D
from clarivo.domain.room import Room
from clarivo.domain.talkers import talker_groups


class Severity(Enum):
    """How serious an issue is."""

    ERROR = "error"  # LỖI: blocks measurement, not saving
    WARNING = "warning"  # CẢNH BÁO


class IssueCode(Enum):
    """Stable machine-readable code of each rule."""

    MIC_ARRAY_COUNT = "mic_array_count"
    SPEAKER_COUNT = "speaker_count"
    ZONE_COUNT = "zone_count"
    LOBE_TOTAL = "lobe_total"
    TALKER_POSITION_COUNT = "talker_position_count"
    MEASUREMENT_POINT_COUNT = "measurement_point_count"
    SEAT_COUNT = "seat_count"
    DUPLICATE_TESIRA_INPUT = "duplicate_tesira_input"
    DUPLICATE_TESIRA_OUTPUT = "duplicate_tesira_output"
    LOBE_WITHOUT_INPUT = "lobe_without_input"
    LOBE_NOT_IN_ARRAY = "lobe_not_in_array"
    SPEAKER_ZONE_MEMBERSHIP = "speaker_zone_membership"
    UNKNOWN_SPEAKER = "unknown_speaker"
    DUPLICATE_ID = "duplicate_id"
    DUPLICATE_SEAT_NAME = "duplicate_seat_name"
    FLOOR_REGIONS_OVERLAP = "floor_regions_overlap"
    SEAT_OVERLAPS_FURNITURE = "seat_overlaps_furniture"
    TALKER_NOT_COVERED = "talker_not_covered"
    COUNT_MISMATCH = "count_mismatch"
    SHARED_OUTPUT_CHANNEL = "shared_output_channel"


# Rules about the drawing itself (not devices or wiring); a room template must pass all of them.
GEOMETRY_CODES: Final = frozenset(
    {
        IssueCode.DUPLICATE_ID,
        IssueCode.DUPLICATE_SEAT_NAME,
        IssueCode.FLOOR_REGIONS_OVERLAP,
        IssueCode.SEAT_OVERLAPS_FURNITURE,
    }
)


@dataclass(frozen=True, slots=True)
class Issue:
    """One finding.

    Attributes:
        severity: ERROR or WARNING.
        code: Which rule.
        message: Description for the engineer, in Vietnamese.
        object_ids: Ids of the objects involved (may be empty for count rules).
    """

    severity: Severity
    code: IssueCode
    message: str
    object_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True, slots=True)
class ValidationReport:
    """All findings for a room, in rule order.

    Attributes:
        issues: The findings.
    """

    issues: tuple[Issue, ...]

    @property
    def errors(self) -> tuple[Issue, ...]:
        """Findings of severity ERROR."""
        return tuple(i for i in self.issues if i.severity is Severity.ERROR)

    @property
    def warnings(self) -> tuple[Issue, ...]:
        """Findings of severity WARNING."""
        return tuple(i for i in self.issues if i.severity is Severity.WARNING)

    @property
    def has_errors(self) -> bool:
        """True if any finding blocks measurement."""
        return bool(self.errors)

    @property
    def codes(self) -> frozenset[IssueCode]:
        """The set of rule codes found."""
        return frozenset(i.code for i in self.issues)


def _error(code: IssueCode, message: str, *ids: UUID) -> Issue:
    return Issue(Severity.ERROR, code, message, ids)


def _warning(code: IssueCode, message: str, *ids: UUID) -> Issue:
    return Issue(Severity.WARNING, code, message, ids)


def _count_issues(room: Room) -> Iterator[Issue]:
    n = room.mic_array_count
    if not MIN_MIC_ARRAYS <= n <= MAX_MIC_ARRAYS:
        msg = f"Phòng có {n} MXA920; cần từ {MIN_MIC_ARRAYS} đến {MAX_MIC_ARRAYS}."
        yield _error(IssueCode.MIC_ARRAY_COUNT, msg)
    m = room.speaker_count
    if not MIN_SPEAKERS <= m <= MAX_SPEAKERS:
        msg = f"Phòng có {m} loa; cần từ {MIN_SPEAKERS} đến {MAX_SPEAKERS}."
        yield _error(IssueCode.SPEAKER_COUNT, msg)
    k = len(room.zones)
    if not MIN_ZONES <= k <= MAX_ZONES:
        msg = f"Phòng có {k} zone; cần từ {MIN_ZONES} đến {MAX_ZONES} (ít nhất 2 để có mix-minus)."
        yield _error(IssueCode.ZONE_COUNT, msg)
    lobes = len(room.lobes)
    if lobes > MAX_LOBES_TOTAL:
        msg = f"Tổng cộng {lobes} lobe; tối đa {MAX_LOBES_TOTAL}."
        yield _error(IssueCode.LOBE_TOTAL, msg)
    talkers = len(room.talker_positions)
    if talkers > MAX_TALKER_POSITIONS:
        msg = f"Có {talkers} vị trí người nói; tối đa {MAX_TALKER_POSITIONS}."
        yield _error(IssueCode.TALKER_POSITION_COUNT, msg)
    points = len(room.measurement_points)
    if points > MAX_MEASUREMENT_POINTS:
        msg = f"Có {points} điểm đo; tối đa {MAX_MEASUREMENT_POINTS}."
        yield _error(IssueCode.MEASUREMENT_POINT_COUNT, msg)
    seats = len(room.seats)
    if seats > MAX_SEATS_WITHOUT_WARNING:
        msg = f"Có {seats} ghế, nhiều hơn {MAX_SEATS_WITHOUT_WARNING}; tính toán sẽ chậm hơn."
        yield _warning(IssueCode.SEAT_COUNT, msg)


def _input_issues(room: Room) -> Iterator[Issue]:
    entries = room.channel_map.lobe_inputs
    for number, uses in sorted(Counter(e.tesira_input for e in entries).items()):
        if uses > 1:
            lobe_ids = (e.lobe_id for e in entries if e.tesira_input == number)
            msg = f"Input Tesira {number} được gán cho {uses} lobe."
            yield _error(IssueCode.DUPLICATE_TESIRA_INPUT, msg, *lobe_ids)
    for array, lobe in room.lobes:
        if room.channel_map.input_for(lobe.id) is None:
            msg = f"Lobe {lobe.name!r} của {array.name!r} chưa có input Tesira."
            yield _error(IssueCode.LOBE_WITHOUT_INPUT, msg, lobe.id)
    known = {lobe.id for _, lobe in room.lobes}
    for entry in entries:
        if entry.lobe_id not in known:
            msg = f"Input Tesira {entry.tesira_input} gán cho một lobe không thuộc MXA920 nào."
            yield _error(IssueCode.LOBE_NOT_IN_ARRAY, msg, entry.lobe_id)


def _output_issues(room: Room) -> Iterator[Issue]:
    channels = [(zone, ch) for zone in room.zones for ch in zone.output_channels]
    for number, uses in sorted(Counter(ch.tesira_output for _, ch in channels).items()):
        if uses > 1:
            zone_ids = (zone.id for zone, ch in channels if ch.tesira_output == number)
            msg = f"Output Tesira {number} có trong {uses} zone."
            yield _error(IssueCode.DUPLICATE_TESIRA_OUTPUT, msg, *zone_ids)
    memberships = Counter(sid for zone in room.zones for sid in set(zone.speaker_ids))
    for speaker in room.speakers:
        count = memberships[speaker.id]
        if count != 1:
            msg = f"Loa {speaker.name!r} thuộc {count} zone; mỗi loa phải thuộc đúng 1 zone."
            yield _error(IssueCode.SPEAKER_ZONE_MEMBERSHIP, msg, speaker.id)
    known = {speaker.id for speaker in room.speakers}
    for zone in room.zones:
        for sid in zone.speaker_ids:
            if sid not in known:
                msg = f"Zone {zone.name!r} chứa một loa không có trên mặt bằng."
                yield _error(IssueCode.UNKNOWN_SPEAKER, msg, zone.id, sid)
    for _, channel in channels:
        if channel.is_shared:
            msg = (
                f"Output {channel.tesira_output} cấp cho {len(channel.speaker_ids)} loa đấu chung;"
                " line check từng loa phải làm thủ công."
            )
            yield _warning(IssueCode.SHARED_OUTPUT_CHANNEL, msg, *channel.speaker_ids)


def _all_ids(room: Room) -> Iterator[UUID]:
    yield from (r.id for r in room.floor.regions)
    for group in (
        room.tables,
        room.boards,
        room.lecterns,
        room.obstacles,
        room.seats,
        room.talker_areas,
        room.talker_positions,
        room.speakers,
        room.zones,
        room.mic_arrays,
        room.measurement_points,
    ):
        yield from (item.id for item in group)
    yield from (lobe.id for _, lobe in room.lobes)


def _identity_issues(room: Room) -> Iterator[Issue]:
    for object_id, uses in Counter(_all_ids(room)).items():
        if uses > 1:
            msg = f"Có {uses} đối tượng dùng chung một id."
            yield _error(IssueCode.DUPLICATE_ID, msg, object_id)
    for name, uses in Counter(seat.name for seat in room.seats).items():
        if uses > 1:
            seat_ids = (seat.id for seat in room.seats if seat.name == name)
            msg = f"Tên ghế {name!r} bị trùng ({uses} ghế)."
            yield _error(IssueCode.DUPLICATE_SEAT_NAME, msg, *seat_ids)


def _furniture(room: Room) -> Iterator[tuple[UUID, str, Polygon2D]]:
    yield from ((t.id, t.name or "bàn", t.footprint()) for t in room.tables)
    yield from ((le.id, le.name or "bục", le.footprint()) for le in room.lecterns)
    yield from ((o.id, o.name or "vật cản", o.outline) for o in room.obstacles)


def _geometry_issues(room: Room) -> Iterator[Issue]:
    for first, second in room.floor.overlapping_pairs():
        msg = "Hai vùng sàn chồng lên nhau; cao độ sàn ở phần chồng không xác định."
        yield _error(IssueCode.FLOOR_REGIONS_OVERLAP, msg, first, second)
    radius_m = SEAT_FOOTPRINT_RADIUS.value_m - GEOMETRY_TOLERANCE_M
    furniture = list(_furniture(room))
    for seat in room.seats:
        for item_id, name, outline in furniture:
            if outline.contains(seat.position) or (
                outline.distance_to_boundary(seat.position).value_m < radius_m
            ):
                msg = f"Ghế {seat.name!r} chồng lên {name!r}."
                yield _warning(IssueCode.SEAT_OVERLAPS_FURNITURE, msg, seat.id, item_id)


def _coverage_issues(room: Room) -> Iterator[Issue]:
    assignment = talker_groups(room)
    names = {seat.id: seat.name for seat in room.seats}
    for seat_id in assignment.uncovered_seat_ids:
        msg = (
            f"Ghế {names[seat_id]!r} nói nhưng không lobe nào thu: chỗ này nói không ai nghe thấy."
        )
        yield _warning(IssueCode.TALKER_NOT_COVERED, msg, seat_id)
    for talker_id in assignment.uncovered_talker_position_ids:
        msg = "Vị trí người nói nằm ngoài mọi lobe: chỗ này nói không ai nghe thấy."
        yield _warning(IssueCode.TALKER_NOT_COVERED, msg, talker_id)


def _design_issues(room: Room) -> Iterator[Issue]:
    design = room.design_counts
    if design is None:
        return
    if design.speakers is not None and design.speakers != room.speaker_count:
        msg = f"Bản vẽ có {room.speaker_count} loa, thiết kế ghi {design.speakers}."
        yield _warning(IssueCode.COUNT_MISMATCH, msg)
    if design.mic_arrays is not None and design.mic_arrays != room.mic_array_count:
        msg = f"Bản vẽ có {room.mic_array_count} MXA920, thiết kế ghi {design.mic_arrays}."
        yield _warning(IssueCode.COUNT_MISMATCH, msg)


def validate_room(room: Room) -> ValidationReport:
    """Check every cross-object rule of a room and return the findings.

    Pure: the room is not changed and nothing is raised for a broken rule.
    """
    return ValidationReport(
        (
            *_count_issues(room),
            *_input_issues(room),
            *_output_issues(room),
            *_identity_issues(room),
            *_geometry_issues(room),
            *_coverage_issues(room),
            *_design_issues(room),
        )
    )
