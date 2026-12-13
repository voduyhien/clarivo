"""Build the golden projects of the stored JSON format and write them once (task 3.2).

``golden_projects()`` reaches every class reachable from ``Project``, sets every optional field
to a real value at least once and uses every enum member; ``test_serialization`` checks that
this stays true. Ids are fixed, so the file is reproducible.

Run only when ``FORMAT_VERSION`` was raised on purpose, with a migration for older files::

    uv run python tests/data/serialization/make_golden.py

It refuses to overwrite an existing golden file: the file of a version is never edited.
"""

import json
import sys
import uuid
from collections.abc import Callable
from pathlib import Path

from clarivo.application.serialization import FORMAT_VERSION, to_json
from clarivo.domain.channels import ChannelMap, LobeInput, OutputChannel, SpeakerZone, ZoneId
from clarivo.domain.devices import Lobe, LobeId, MicArray, MicArrayId, Speaker, SpeakerId
from clarivo.domain.floor import FlatFloorRegion, FloorPlan, FloorRegionId, SlopedFloorRegion
from clarivo.domain.furniture import Board, BoardId, Lectern, LecternId, Obstacle, ObstacleId, Table
from clarivo.domain.geometry import Angle, Direction3D, Point3D
from clarivo.domain.people import (
    MeasurementPoint,
    MeasurementPointId,
    Seat,
    SeatId,
    SeatRole,
    TalkerArea,
    TalkerAreaId,
    TalkerPosition,
    TalkerPositionId,
    VocalEffort,
)
from clarivo.domain.plan import Point2D, Polygon2D, Pose2D
from clarivo.domain.room import DesignCounts, Project, ProjectId, Room, RoomId
from clarivo.domain.units import Length, UnitSystem

TARGET = Path(__file__).parent / f"projects_v{FORMAT_VERSION}.json"


def _m(value_m: float) -> Length:
    return Length.from_m(value_m)


def _p(x_m: float, y_m: float) -> Point2D:
    return Point2D.from_m(x_m, y_m)


def _box(x0_m: float, y0_m: float, x1_m: float, y1_m: float) -> Polygon2D:
    return Polygon2D((_p(x0_m, y0_m), _p(x1_m, y0_m), _p(x1_m, y1_m), _p(x0_m, y1_m)))


def _pose(x_m: float, y_m: float, rotation_deg: float = 0.0) -> Pose2D:
    return Pose2D(_p(x_m, y_m), Angle.from_deg(rotation_deg))


def _full_room(uid: Callable[[], uuid.UUID]) -> Room:
    tables = (
        Table.rectangle(_m(2.0), _m(1.0), _pose(3, 3), name="T-rect", new_id=uid),
        Table.square(_m(1.0), _pose(6, 3), name="T-square", new_id=uid),
        Table.round(_m(1.2), _pose(9, 3), name="T-round", new_id=uid),
        Table.oval(_m(2.0), _m(1.0), _pose(3, 6, 30), name="T-oval", new_id=uid),
        Table.u_shape(_m(4.0), _m(3.0), _m(0.6), _pose(7, 6), name="T-U", new_id=uid),
        Table.polygon(
            Polygon2D((_p(0, 0), _p(1, 0), _p(0.5, 1))), _pose(10.5, 7), name="T-poly", new_id=uid
        ),
    )
    speakers = (
        Speaker(
            SpeakerId(uid()),
            "S1",
            Point3D(_m(2), _m(2), _m(3.2)),
            Direction3D.from_components(0.0, 0.0, -1.0),
            "AD-C6",
        ),
        Speaker(
            SpeakerId(uid()),
            "S2",
            Point3D(_m(10), _m(2), _m(3.2)),
            Direction3D.from_components(0.0, 0.6, -0.8),
        ),
    )
    lobe_a = Lobe(LobeId(uid()), "L1", _p(3, 3), 60.0)
    lobe_b = Lobe(LobeId(uid()), "L2", _p(7, 6), 45.5, _m(1.6))
    return Room(
        id=RoomId(uid()),
        name="Hội trường",
        outline=_box(0, 0, 12, 9),
        ceiling_height=_m(3.2),
        notes="Trần thạch cao, sàn gỗ",
        floor=FloorPlan(
            (
                FlatFloorRegion(FloorRegionId(uid()), "Bục", _box(0, 7.5, 4, 9), _m(0.3)),
                SlopedFloorRegion(
                    FloorRegionId(uid()), "Dốc", _box(8, 7.5, 12, 9), 0, 2, _m(0.0), _m(0.45)
                ),
            )
        ),
        tables=tables,
        boards=(Board(BoardId(uid()), "Bảng", _p(4, 9), _p(8, 9), Angle.from_deg(270)),),
        lecterns=(Lectern(LecternId(uid()), "Bục giảng", _pose(6, 8.4, 270), _m(0.6), _m(0.5)),),
        obstacles=(Obstacle(ObstacleId(uid()), "Cột", _box(11, 0, 12, 1)),),
        seats=(
            Seat(SeatId(uid()), "A1", _p(3, 2.2), Angle.from_deg(90), table_id=tables[0].id),
            Seat(
                SeatId(uid()),
                "A2",
                _p(9, 2.1),
                Angle.from_deg(90),
                SeatRole.SPEAK_AND_LISTEN,
                _m(1.25),
                _m(1.15),
            ),
        ),
        talker_areas=(
            TalkerArea(TalkerAreaId(uid()), "Trước bảng", _box(4, 8, 8, 8.8)),
            TalkerArea(
                TalkerAreaId(uid()), "Bục", _box(0.5, 7.8, 3.5, 8.8), _m(1.55), Angle.from_deg(270)
            ),
        ),
        talker_positions=tuple(
            TalkerPosition(
                TalkerPositionId(uid()),
                _p(1 + i, 8.2),
                Angle.from_deg(270),
                _m(1.5 + 0.05 * i),
                effort,
                f"GV {i + 1}",
            )
            for i, effort in enumerate(VocalEffort)
        ),
        speakers=speakers,
        zones=(
            SpeakerZone(
                ZoneId(uid()),
                "Zone 1",
                (
                    OutputChannel(1, (speakers[0].id,)),
                    OutputChannel(2, (speakers[1].id,)),
                ),
            ),
        ),
        mic_arrays=(
            MicArray(
                MicArrayId(uid()),
                "MXA920-1",
                Point3D(_m(6), _m(4.5), _m(3.2)),
                Angle.from_deg(15),
                (lobe_a, lobe_b),
            ),
        ),
        measurement_points=(
            MeasurementPoint(MeasurementPointId(uid()), "P1", _p(6, 1.5), _m(1.2)),
        ),
        channel_map=ChannelMap((LobeInput(lobe_a.id, 1), LobeInput(lobe_b.id, 2))),
        design_counts=DesignCounts(speakers=2, mic_arrays=1),
    )


def golden_projects() -> tuple[Project, ...]:
    """Two projects: a full room in imperial units, and a bare one in metric."""
    ids = iter(range(1, 100_000))

    def uid() -> uuid.UUID:
        return uuid.UUID(int=next(ids))

    full = Project(
        ProjectId(uid()),
        "Trường A",
        "Khách",
        "Hà Nội",
        "Hiển",
        UnitSystem.IMPERIAL,
        (_full_room(uid),),
    )
    bare_room = Room(RoomId(uid()), "Phòng trống", _box(0, 0, 5, 4), _m(2.8))
    bare = Project(ProjectId(uid()), "", "", "", "", UnitSystem.METRIC, (bare_room,))
    return full, bare


def main() -> int:
    """Write ``projects_v<FORMAT_VERSION>.json`` next to this script."""
    if TARGET.exists():
        sys.stderr.write(f"{TARGET.name} exists; golden files are never rewritten\n")
        return 1
    data = [to_json(project) for project in golden_projects()]
    text = json.dumps(data, indent=1, ensure_ascii=False, allow_nan=False) + "\n"
    TARGET.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
