"""The wizard steps ① to ⑨ (overview §6, task 3.2)."""

import dataclasses
import uuid
from datetime import UTC, datetime

import numpy as np
import pytest

from clarivo.application.errors import WorkflowError
from clarivo.application.staleness import UNKNOWN, fingerprint
from clarivo.application.workflow import PHASE_1_GATE, StepState, clamp, go_to, step_statuses
from clarivo.domain.channels import ChannelMap
from clarivo.domain.geometry import Angle, Point3D
from clarivo.domain.people import (
    MeasurementPoint,
    MeasurementPointId,
    TalkerPosition,
    TalkerPositionId,
)
from clarivo.domain.plan import Point2D
from clarivo.domain.room import Room, RoomId
from clarivo.domain.units import Length
from clarivo.dsp.windowing import LinearIr
from clarivo.ports.measurement_store import (
    LobeReceiver,
    MeasurementId,
    MeasurementKind,
    MeasurementRecord,
    OutputSource,
    PathSource,
    Receiver,
    TalkerSource,
    ZoneSource,
)
from clarivo.ports.placement import MicAtPoint, MicAtTalkerReference
from clarivo.ports.project_state import WorkflowState, WorkflowStep
from room_fixtures import valid_room

POINT = MeasurementPoint(MeasurementPointId(uuid.UUID(int=81)), "P1", Point2D.from_m(4, 1))
TALKER = TalkerPosition(
    TalkerPositionId(uuid.UUID(int=82)), Point2D.from_m(4, 5), Angle.from_deg(270)
)
WHEN = datetime(2026, 12, 13, tzinfo=UTC)
REFERENCE_ID = MeasurementId(uuid.UUID(int=83))


@pytest.fixture
def room() -> Room:
    base: Room = valid_room()
    return dataclasses.replace(base, measurement_points=(POINT,), talker_positions=(TALKER,))


@pytest.fixture
def connected(room: Room) -> WorkflowState:
    return WorkflowState(room.id, WorkflowStep.LINE_CHECK, WHEN)


def _record(
    room: Room,
    kind: MeasurementKind,
    source: PathSource | None,
    receivers: tuple[Receiver, ...],
    record_id: MeasurementId | None = None,
) -> MeasurementRecord:
    normalised = kind in {MeasurementKind.TALKER_TO_LOBE, MeasurementKind.TALKER_TO_SEAT}
    return MeasurementRecord(
        id=record_id or MeasurementId(uuid.uuid4()),
        room_id=room.id,
        kind=kind,
        source=source,
        receivers=receivers,
        ir=LinearIr(samples=np.ones((8, len(receivers))), time_zero_sample=2, fs_hz=48_000.0),
        pnr_db=(-np.inf if source is None else 60.0,) * len(receivers),
        stimulus_level_dbfs=None if source is None else -20.0,
        measured_at=WHEN,
        talker_reference_id=REFERENCE_ID if normalised else None,
        meas_in_gain_db=None if all(isinstance(r, LobeReceiver) for r in receivers) else 20.0,
        fingerprint=fingerprint(room, kind, source, receivers),
    )


def _line_check(room: Room) -> list[MeasurementRecord]:
    lobes = tuple(LobeReceiver(lobe.id) for _, lobe in room.lobes)
    outputs = sorted({c.tesira_output for z in room.zones for c in z.output_channels})
    return [
        _record(room, MeasurementKind.NOISE, None, lobes),
        *(_record(room, MeasurementKind.LINE_CHECK, OutputSource(n), lobes) for n in outputs),
    ]


def _all_measured(room: Room) -> list[MeasurementRecord]:
    lobes = tuple(LobeReceiver(lobe.id) for _, lobe in room.lobes)
    talker = TalkerSource(TALKER.id)
    return [
        *_line_check(room),
        *(_record(room, MeasurementKind.ZONE_TO_LOBE, ZoneSource(z.id), lobes) for z in room.zones),
        *(
            _record(room, MeasurementKind.ZONE_TO_SEAT, ZoneSource(z.id), (MicAtPoint(POINT.id),))
            for z in room.zones
        ),
        _record(
            room,
            MeasurementKind.TALKER_REFERENCE,
            talker,
            (MicAtTalkerReference(TALKER.id),),
            REFERENCE_ID,
        ),
        _record(room, MeasurementKind.TALKER_TO_LOBE, talker, lobes),
        _record(room, MeasurementKind.TALKER_TO_SEAT, talker, (MicAtPoint(POINT.id),)),
    ]


def _states(statuses: tuple[object, ...]) -> list[StepState]:
    return [s.state for s in statuses]  # type: ignore[attr-defined]


def test_a_fresh_room_opens_layout_and_connection_only(room: Room) -> None:
    statuses = step_statuses(room, (), WorkflowState(room.id))
    assert [s.step for s in statuses] == list(WorkflowStep)
    assert _states(statuses) == [StepState.DONE, StepState.READY] + [StepState.LOCKED] * 7
    assert statuses[2].blocked_by == ("step:2",)


def test_an_incomplete_layout_lists_what_is_missing(room: Room) -> None:
    bare = dataclasses.replace(room, measurement_points=(), talker_positions=())
    status = step_statuses(bare, (), WorkflowState(room.id))[0]
    assert status.state is StepState.IN_PROGRESS
    assert status.missing == ("measurement_points", "talker_positions")


def test_line_check_opens_the_three_measurement_steps(room: Room, connected: WorkflowState) -> None:
    statuses = step_statuses(room, _line_check(room), connected)
    assert _states(statuses)[2:6] == [
        StepState.DONE,
        StepState.READY,
        StepState.READY,
        StepState.READY,
    ]


def test_a_partial_step_is_in_progress_with_what_is_left(
    room: Room, connected: WorkflowState
) -> None:
    zone_a, zone_b = room.zones
    lobes = tuple(LobeReceiver(lobe.id) for _, lobe in room.lobes)
    records = [
        *_line_check(room),
        _record(room, MeasurementKind.ZONE_TO_LOBE, ZoneSource(zone_a.id), lobes),
    ]
    h = step_statuses(room, records, connected)[3]
    assert h.state is StepState.IN_PROGRESS
    assert h.missing == tuple(f"zone:{zone_b.id}@lobe:{lobe.id}" for _, lobe in room.lobes)


def test_design_waits_for_the_phase_1_gate(room: Room, connected: WorkflowState) -> None:
    statuses = step_statuses(room, _all_measured(room), connected)
    assert _states(statuses)[:6] == [StepState.DONE] * 6
    assert statuses[6].state is StepState.LOCKED
    assert statuses[6].blocked_by == (PHASE_1_GATE,)
    opened = step_statuses(room, _all_measured(room), connected, phase_1_gate_passed=True)
    assert opened[6].state is StepState.READY
    assert opened[7].blocked_by == ("step:7",)


def test_a_stale_measurement_does_not_count(room: Room, connected: WorkflowState) -> None:
    moved = dataclasses.replace(POINT, position=Point2D.from_m(5, 1))
    after = dataclasses.replace(room, measurement_points=(moved,))
    statuses = step_statuses(after, _all_measured(room), connected)
    assert statuses[3].state is StepState.DONE  # H does not involve the point
    assert statuses[4].state is StepState.READY
    assert statuses[5].state is StepState.IN_PROGRESS


def test_records_of_another_room_are_ignored(room: Room, connected: WorkflowState) -> None:
    other = dataclasses.replace(room, id=RoomId(uuid.uuid4()))
    state = dataclasses.replace(connected, room_id=other.id)
    statuses = step_statuses(other, _line_check(room), state)
    assert statuses[2].state is StepState.READY


class TestGoTo:
    def test_an_open_step_can_be_shown(self, room: Room, connected: WorkflowState) -> None:
        statuses = step_statuses(room, _line_check(room), connected)
        assert go_to(connected, WorkflowStep.MEASURE_S, statuses).current_step is (
            WorkflowStep.MEASURE_S
        )
        assert go_to(connected, WorkflowStep.LAYOUT, statuses).current_step is WorkflowStep.LAYOUT

    def test_a_locked_step_is_refused(self, room: Room) -> None:
        state = WorkflowState(room.id)
        statuses = step_statuses(room, (), state)
        with pytest.raises(WorkflowError, match="step:2"):
            go_to(state, WorkflowStep.LINE_CHECK, statuses)


class TestReview:
    def test_a_room_change_keeps_every_measurement_with_a_warning(
        self, room: Room, connected: WorkflowState
    ) -> None:
        after = dataclasses.replace(room, ceiling_height=Length.from_m(3.4))
        statuses = step_statuses(after, _all_measured(room), connected)
        assert _states(statuses)[:6] == [StepState.DONE] * 6
        assert statuses[2].warnings == ()  # line check and noise ignore the room
        assert [s.warnings for s in statuses[3:6]] == [("room",)] * 3

    def test_moving_a_speaker_keeps_the_line_check(
        self, room: Room, connected: WorkflowState
    ) -> None:
        speaker = room.speakers[0]
        position = Point3D(
            Length.from_m(speaker.position.x.value_m + 0.5), speaker.position.y, speaker.position.z
        )
        moved = dataclasses.replace(speaker, position=position)
        after = dataclasses.replace(room, speakers=(moved, *room.speakers[1:]))
        statuses = step_statuses(after, _all_measured(room), connected)
        assert statuses[2].state is StepState.DONE
        assert statuses[3].state is StepState.IN_PROGRESS  # H of that zone only
        assert statuses[5].state is StepState.DONE

    def test_a_record_without_fingerprint_counts_with_a_warning(
        self, room: Room, connected: WorkflowState
    ) -> None:
        records = [dataclasses.replace(r, fingerprint=None) for r in _line_check(room)]
        status = step_statuses(room, records, connected)[2]
        assert status.state is StepState.DONE
        assert status.warnings == (UNKNOWN,)

    def test_going_back_to_a_step_that_became_locked_is_allowed(self, room: Room) -> None:
        state = WorkflowState(room.id, WorkflowStep.MEASURE_TALKERS)  # connection forgotten
        statuses = step_statuses(room, (), state)
        assert go_to(state, WorkflowStep.MEASURE_H, statuses).current_step is (
            WorkflowStep.MEASURE_H
        )
        with pytest.raises(WorkflowError):
            go_to(
                dataclasses.replace(state, current_step=WorkflowStep.LAYOUT),
                WorkflowStep.MEASURE_H,
                statuses,
            )

    def test_a_locked_shown_step_is_clamped_to_where_work_goes_on(self, room: Room) -> None:
        state = WorkflowState(room.id, WorkflowStep.MEASURE_TALKERS)
        statuses = step_statuses(room, (), state)
        assert clamp(state, statuses).current_step is WorkflowStep.CONNECT
        open_state = WorkflowState(room.id, WorkflowStep.LAYOUT)
        assert clamp(open_state, statuses) == open_state

    def test_layout_errors_keep_step_one_open(self, room: Room) -> None:
        unmapped = dataclasses.replace(room, channel_map=ChannelMap())
        status = step_statuses(unmapped, (), WorkflowState(room.id))[0]
        assert status.state is StepState.IN_PROGRESS
        assert any(m.startswith("issue:") for m in status.missing)

    def test_a_state_of_another_room_is_refused(self, room: Room) -> None:
        with pytest.raises(WorkflowError, match="workflow state"):
            step_statuses(room, (), WorkflowState(RoomId(uuid.uuid4())))
