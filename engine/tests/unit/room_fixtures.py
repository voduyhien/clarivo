"""A small valid room shared by the room, talker-group and validation tests."""

import uuid

from clarivo.domain.channels import ChannelMap, LobeInput, OutputChannel, SpeakerZone, ZoneId
from clarivo.domain.devices import Lobe, LobeId, MicArray, MicArrayId, Speaker, SpeakerId
from clarivo.domain.geometry import Angle, Direction3D, Point3D
from clarivo.domain.people import Seat, SeatId, SeatRole
from clarivo.domain.plan import Point2D, Polygon2D
from clarivo.domain.room import Room, RoomId
from clarivo.domain.units import Length

DOWN = Direction3D.from_components(0.0, 0.0, -1.0)


def p(x_m: float, y_m: float) -> Point2D:
    """Return a plan point from metres."""
    return Point2D.from_m(x_m, y_m)


def m(value_m: float) -> Length:
    """Return a length from metres."""
    return Length.from_m(value_m)


def speaker(x_m: float, y_m: float, name: str = "S") -> Speaker:
    """Return a ceiling loudspeaker at 3.0 m pointing down."""
    return Speaker(SpeakerId(uuid.uuid4()), name, Point3D(m(x_m), m(y_m), m(3.0)), DOWN)


def lobe(x_m: float, y_m: float, width_deg: float = 60.0) -> Lobe:
    """Return a lobe aimed at (x, y) at seated mouth height."""
    return Lobe(LobeId(uuid.uuid4()), "lobe", p(x_m, y_m), width_deg)


def speak_seat(x_m: float, y_m: float, name: str) -> Seat:
    """Return a SPEAK_AND_LISTEN seat facing +y."""
    return Seat(
        SeatId(uuid.uuid4()), name, p(x_m, y_m), Angle.from_deg(90), SeatRole.SPEAK_AND_LISTEN
    )


def valid_room() -> Room:
    """Return an 8 x 6 x 3 m room that passes validation with no issue at all.

    One MXA920 at the ceiling centre with two 60 deg lobes, each covering one speaking seat;
    four loudspeakers in two zones on four Tesira outputs; both lobes mapped to Tesira inputs.
    """
    lobe_a = lobe(2.0, 3.0)
    lobe_b = lobe(6.0, 3.0)
    array = MicArray(
        MicArrayId(uuid.uuid4()),
        "MXA920-1",
        Point3D(m(4.0), m(3.0), m(3.0)),
        Angle.from_deg(0),
        (lobe_a, lobe_b),
    )
    speakers = (speaker(1, 1, "S1"), speaker(1, 5, "S2"), speaker(7, 1, "S3"), speaker(7, 5, "S4"))
    zones = (
        SpeakerZone(
            ZoneId(uuid.uuid4()),
            "left",
            (OutputChannel(1, (speakers[0].id,)), OutputChannel(2, (speakers[1].id,))),
        ),
        SpeakerZone(
            ZoneId(uuid.uuid4()),
            "right",
            (OutputChannel(3, (speakers[2].id,)), OutputChannel(4, (speakers[3].id,))),
        ),
    )
    return Room(
        RoomId(uuid.uuid4()),
        "meeting",
        Polygon2D((p(0, 0), p(8, 0), p(8, 6), p(0, 6))),
        m(3.0),
        seats=(speak_seat(2.1, 3.0, "A1"), speak_seat(5.9, 3.0, "A2")),
        speakers=speakers,
        zones=zones,
        mic_arrays=(array,),
        channel_map=ChannelMap((LobeInput(lobe_a.id, 1), LobeInput(lobe_b.id, 2))),
    )
