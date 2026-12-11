"""The 12 x 9 x 3.2 m classroom of the task 2.6 tests (phase file, task 2.6).

Two MXA920 at the ceiling, six lobes each, aimed at a 4 x 3 grid of seats; eight ceiling
loudspeakers on a 4 x 2 grid, two per zone, each on its own Tesira output.
"""

import dataclasses
import uuid

from clarivo.domain.channels import ChannelMap, LobeInput, OutputChannel, SpeakerZone, ZoneId
from clarivo.domain.devices import LobeId, MicArray, MicArrayId, Speaker, SpeakerId
from clarivo.domain.geometry import Angle, Point3D
from clarivo.domain.people import Seat, SeatId, SeatRole
from clarivo.domain.plan import Polygon2D
from clarivo.domain.room import Room, RoomId
from room_fixtures import DOWN, lobe, m, p

CEILING_M = 3.2
SPEAKER_XS_M = (1.5, 4.5, 7.5, 10.5)
SPEAKER_YS_M = (2.25, 6.75)
SEAT_XS_M = (2.0, 4.5, 7.5, 10.0)
SEAT_YS_M = (2.0, 4.5, 7.0)


def classroom() -> Room:
    """Return the classroom; ids are fixed so that repeated calls give the same room."""
    ids = iter(range(1, 1000))

    def uid() -> uuid.UUID:
        return uuid.UUID(int=next(ids))

    seats = tuple(
        Seat(SeatId(uid()), f"R{r}C{c}", p(x, y), Angle.from_deg(90), SeatRole.SPEAK_AND_LISTEN)
        for r, y in enumerate(SEAT_YS_M, start=1)
        for c, x in enumerate(SEAT_XS_M, start=1)
    )
    arrays = []
    for k, (x0, xs) in enumerate(((3.25, SEAT_XS_M[:2]), (8.75, SEAT_XS_M[2:])), start=1):
        lobes = tuple(
            dataclasses.replace(lobe(x, y), id=LobeId(uid())) for y in SEAT_YS_M for x in xs
        )
        arrays.append(
            MicArray(
                MicArrayId(uid()),
                f"MXA920-{k}",
                Point3D(m(x0), m(4.5), m(CEILING_M)),
                Angle.from_deg(0),
                lobes,
            )
        )
    speakers = tuple(
        Speaker(SpeakerId(uid()), f"S{i + 1}", Point3D(m(x), m(y), m(CEILING_M)), DOWN)
        for i, (y, x) in enumerate((y, x) for y in SPEAKER_YS_M for x in SPEAKER_XS_M)
    )
    zones = tuple(
        SpeakerZone(
            ZoneId(uid()),
            f"Z{z + 1}",
            tuple(OutputChannel(2 * z + k + 1, (speakers[2 * z + k].id,)) for k in range(2)),
        )
        for z in range(4)
    )
    lobe_ids = [lb.id for array in arrays for lb in array.lobes]
    return Room(
        RoomId(uid()),
        "classroom",
        Polygon2D((p(0, 0), p(12, 0), p(12, 9), p(0, 9))),
        m(CEILING_M),
        seats=seats,
        speakers=speakers,
        zones=zones,
        mic_arrays=tuple(arrays),
        channel_map=ChannelMap(tuple(LobeInput(lid, i) for i, lid in enumerate(lobe_ids, start=1))),
    )
