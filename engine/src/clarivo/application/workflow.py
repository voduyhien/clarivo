"""The commissioning wizard, steps ① to ⑨ (overview §6, task 3.2).

The status of every step is computed from the room, its measurements and the saved
:class:`WorkflowState`; nothing else is stored. A step is:

- ``DONE`` when nothing is missing;
- ``IN_PROGRESS`` when it is open and part of it is there;
- ``READY`` when it is open and nothing of it is there yet;
- ``LOCKED`` when a step it needs is not done, or a gate holds it.

Which step needs which (proposed, Hiển to confirm with the mockup review):

- ③ needs ① and ②; ④, ⑤ and ⑥ each need ③ only, because ⑤ and ⑥ are measured together at
  each M23 position (overview §6) and H does not depend on them;
- ⑦ needs ④, ⑤ and ⑥, and stays locked until the Phase 1 gate is passed
  (docs/decisions/2026-12-13-phase3-before-gates.md); ⑧ needs ⑦, ⑨ needs ⑧.

A measurement counts while it is usable (:mod:`clarivo.application.staleness`): a part it
depended on that moved makes it count no more; a change to the room itself, or a record whose
staleness is unknown, only adds a warning to its step. Missing items are machine keys
(``"lobe:<id>"``, ``"zone:<id>@point:<id>"``, ``"issue:<code>"`` ...) for the UI to word.

⑤ and ⑥ ask for the measurement points of ① (overview §6: "tại mỗi điểm"); a measurement at a
seat is kept and used, but does not stand for a point.

Going back to the shown step or any earlier one is always allowed, even to a step that a later
change locked, so its results can be read; :func:`clamp` moves a shown step that became locked
back to where work can go on.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from enum import Enum
from typing import Final

from clarivo.application.errors import WorkflowError
from clarivo.application.staleness import assess
from clarivo.domain.room import Room
from clarivo.domain.validation import validate_room
from clarivo.ports.measurement_store import (
    LobeReceiver,
    MeasurementKind,
    MeasurementRecord,
    OutputSource,
    TalkerSource,
    ZoneSource,
)
from clarivo.ports.placement import MicAtPoint
from clarivo.ports.project_state import WorkflowState, WorkflowStep

PHASE_1_GATE: Final = "gate:phase-1"


class StepState(Enum):
    """Where a wizard step stands."""

    LOCKED = "locked"
    READY = "ready"
    IN_PROGRESS = "in_progress"
    DONE = "done"


@dataclass(frozen=True, slots=True)
class StepStatus:
    """The status of one step.

    Attributes:
        step: The step.
        state: Where it stands.
        missing: What is still to do, as machine keys; empty when done.
        blocked_by: Steps or gates that keep it locked; empty unless locked.
        warnings: Why some of its measurements may need a look (``"room"``,
            ``"fingerprint:unknown"``), sorted.
    """

    step: WorkflowStep
    state: StepState
    missing: tuple[str, ...] = ()
    blocked_by: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


_NEEDS: Final[dict[WorkflowStep, tuple[WorkflowStep, ...]]] = {
    WorkflowStep.LAYOUT: (),
    WorkflowStep.CONNECT: (),
    WorkflowStep.LINE_CHECK: (WorkflowStep.LAYOUT, WorkflowStep.CONNECT),
    WorkflowStep.MEASURE_H: (WorkflowStep.LINE_CHECK,),
    WorkflowStep.MEASURE_S: (WorkflowStep.LINE_CHECK,),
    WorkflowStep.MEASURE_TALKERS: (WorkflowStep.LINE_CHECK,),
    WorkflowStep.DESIGN: (
        WorkflowStep.MEASURE_H,
        WorkflowStep.MEASURE_S,
        WorkflowStep.MEASURE_TALKERS,
    ),
    WorkflowStep.APPLY_VERIFY: (WorkflowStep.DESIGN,),
    WorkflowStep.REPORT: (WorkflowStep.APPLY_VERIFY,),
}
# Steps whose work is not built yet; they are never done here.
_NOT_BUILT: Final = frozenset({WorkflowStep.DESIGN, WorkflowStep.APPLY_VERIFY, WorkflowStep.REPORT})


def step_statuses(
    room: Room,
    records: Iterable[MeasurementRecord],
    state: WorkflowState,
    *,
    phase_1_gate_passed: bool = False,
) -> tuple[StepStatus, ...]:
    """The status of every step, ① to ⑨, for one room.

    Args:
        room: The room as it is now.
        records: Its measurements; stale ones are ignored.
        state: Its saved workflow state.
        phase_1_gate_passed: Whether the Phase 1 gate is passed (unlocks ⑦).
    """
    if state.room_id != room.id:
        msg = f"the workflow state is of room {state.room_id}, not {room.id}"
        raise WorkflowError(msg)
    fresh: list[MeasurementRecord] = []
    warnings: dict[MeasurementKind, set[str]] = {}
    for record in records:
        if record.room_id != room.id:
            continue
        found = assess(room, record.fingerprint)
        if found.usable:
            fresh.append(record)
            warnings.setdefault(record.kind, set()).update(found.warnings)
    statuses: dict[WorkflowStep, StepStatus] = {}
    for step in WorkflowStep:
        missing, started = _work(step, room, fresh, state)
        noted = tuple(
            sorted(set().union(*(warnings.get(k, set()) for k in _KINDS_OF_STEP.get(step, ()))))
        )
        blockers = [f"step:{need.value}" for need in _NEEDS[step]]
        blockers = [
            b
            for b, need in zip(blockers, _NEEDS[step], strict=True)
            if statuses[need].state is not StepState.DONE
        ]
        if step is WorkflowStep.DESIGN and not phase_1_gate_passed:
            blockers.append(PHASE_1_GATE)
        if blockers:
            statuses[step] = StepStatus(step, StepState.LOCKED, missing, tuple(blockers), noted)
        elif not missing:
            statuses[step] = StepStatus(step, StepState.DONE, warnings=noted)
        else:
            open_state = StepState.IN_PROGRESS if started else StepState.READY
            statuses[step] = StepStatus(step, open_state, missing, warnings=noted)
    return tuple(statuses.values())


def go_to(
    state: WorkflowState, step: WorkflowStep, statuses: tuple[StepStatus, ...]
) -> WorkflowState:
    """The state with ``step`` shown.

    Raises:
        WorkflowError: If the step is locked and after the step shown now.
    """
    status = next(s for s in statuses if s.step is step)
    going_back = step.value <= state.current_step.value
    if status.state is StepState.LOCKED and not going_back:
        msg = f"step {step.value} is locked by {', '.join(status.blocked_by)}"
        raise WorkflowError(msg)
    return replace(state, current_step=step)


def clamp(state: WorkflowState, statuses: tuple[StepStatus, ...]) -> WorkflowState:
    """Move a shown step that became locked back to the first step where work can go on.

    Use when a project is opened or the room changed; a step that is open stays shown.
    """
    shown = next(s for s in statuses if s.step is state.current_step)
    if shown.state is not StepState.LOCKED:
        return state
    workable = [s.step for s in statuses if s.state in (StepState.READY, StepState.IN_PROGRESS)]
    return replace(state, current_step=workable[0] if workable else WorkflowStep.LAYOUT)


def _work(
    step: WorkflowStep, room: Room, fresh: list[MeasurementRecord], state: WorkflowState
) -> tuple[tuple[str, ...], bool]:
    """What the step still lacks, and whether any of it is there."""
    if step is WorkflowStep.LAYOUT:
        return _layout_missing(room), True
    if step is WorkflowStep.CONNECT:
        done = state.connection_checked_at is not None
        return ((), True) if done else (("connection",), False)
    if step in _NOT_BUILT:
        return ((f"step:{step.value}",), False)
    needed = _needed(step, room)
    have = _measured(step, fresh)
    missing = tuple(k for k in needed if k not in have)
    return missing, bool(have & set(needed))


def _layout_missing(room: Room) -> tuple[str, ...]:
    missing = [
        f"issue:{code}" for code in sorted({i.code.value for i in validate_room(room).errors})
    ]
    if not room.zones:
        missing.append("zones")
    if not room.lobes:
        missing.append("lobes")
    if not room.measurement_points:
        missing.append("measurement_points")
    if not room.talker_positions:
        missing.append("talker_positions")
    mapped = {i.lobe_id for i in room.channel_map.lobe_inputs}
    missing.extend(f"input_of:lobe:{lobe.id}" for _, lobe in room.lobes if lobe.id not in mapped)
    return tuple(missing)


def _needed(step: WorkflowStep, room: Room) -> list[str]:
    lobes = [f"lobe:{lobe.id}" for _, lobe in room.lobes]
    points = [f"point:{p.id}" for p in room.measurement_points]
    if step is WorkflowStep.LINE_CHECK:
        outputs = sorted({c.tesira_output for z in room.zones for c in z.output_channels})
        return ["noise", *(f"output:{n}" for n in outputs)]
    if step is WorkflowStep.MEASURE_H:
        return [f"zone:{z.id}@{lobe}" for z in room.zones for lobe in lobes]
    if step is WorkflowStep.MEASURE_S:
        return [f"zone:{z.id}@{point}" for z in room.zones for point in points]
    needed = []
    for talker in room.talker_positions:
        key = f"talker:{talker.id}"
        needed.append(f"{key}@reference")
        needed.extend(f"{key}@{target}" for target in (*lobes, *points))
    return needed


_KINDS_OF_STEP: Final = {
    WorkflowStep.LINE_CHECK: {MeasurementKind.LINE_CHECK, MeasurementKind.NOISE},
    WorkflowStep.MEASURE_H: {MeasurementKind.ZONE_TO_LOBE},
    WorkflowStep.MEASURE_S: {MeasurementKind.ZONE_TO_SEAT},
    WorkflowStep.MEASURE_TALKERS: {
        MeasurementKind.TALKER_REFERENCE,
        MeasurementKind.TALKER_TO_LOBE,
        MeasurementKind.TALKER_TO_SEAT,
    },
}


def _measured(step: WorkflowStep, fresh: list[MeasurementRecord]) -> set[str]:
    have: set[str] = set()
    for record in fresh:
        if record.kind not in _KINDS_OF_STEP[step]:
            continue
        source = record.source
        if record.kind is MeasurementKind.NOISE:
            have.add("noise")
        elif isinstance(source, OutputSource):
            have.add(f"output:{source.tesira_output}")
        elif record.kind is MeasurementKind.TALKER_REFERENCE and isinstance(source, TalkerSource):
            have.add(f"talker:{source.talker_id}@reference")
        elif isinstance(source, ZoneSource | TalkerSource):
            prefix = (
                f"zone:{source.zone_id}"
                if isinstance(source, ZoneSource)
                else f"talker:{source.talker_id}"
            )
            for receiver in record.receivers:
                if isinstance(receiver, LobeReceiver):
                    have.add(f"{prefix}@lobe:{receiver.lobe_id}")
                elif isinstance(receiver, MicAtPoint):
                    have.add(f"{prefix}@point:{receiver.point_id}")
    return have
