"""Property tests: any room survives JSON text unchanged and matches the schema (task 3.2)."""

import dataclasses
import json
import uuid

import jsonschema
from hypothesis import given, settings
from hypothesis import strategies as st

from clarivo.application.serialization import from_json, json_schema, to_json
from clarivo.domain.devices import Speaker, SpeakerId
from clarivo.domain.geometry import Angle, Direction3D, Point3D
from clarivo.domain.people import Seat, SeatId, SeatRole
from clarivo.domain.plan import Point2D
from clarivo.domain.room import Room
from clarivo.domain.templates import auditorium, classroom, round_table_room, u_table_room
from clarivo.domain.units import Length

# Any finite float a drawing could hold, including subnormals and huge values: JSON text must
# carry every bit (Python writes floats with repr, which round-trips exactly).
anything_m = st.floats(allow_nan=False, allow_infinity=False, min_value=-1e6, max_value=1e6)
names = st.text(max_size=20)
templates = st.sampled_from([classroom, auditorium, round_table_room, u_table_room])
SCHEMA = jsonschema.Draft202012Validator(json_schema(Room))

seats = st.builds(
    lambda i, n, x, y, a, r: Seat(
        SeatId(uuid.UUID(int=i)), n, Point2D.from_m(x, y), Angle.from_deg(a), r
    ),
    st.integers(min_value=0, max_value=2**128 - 1),
    names,
    anything_m,
    anything_m,
    st.floats(min_value=0.0, max_value=359.999),
    st.sampled_from(SeatRole),
)
speakers = st.builds(
    lambda i, n, x, y, z, model: Speaker(
        SpeakerId(uuid.UUID(int=i)),
        n,
        Point3D(Length.from_m(x), Length.from_m(y), Length.from_m(z)),
        Direction3D.from_components(0.0, 0.0, -1.0),
        model,
    ),
    st.integers(min_value=0, max_value=2**128 - 1),
    names,
    anything_m,
    anything_m,
    anything_m,
    st.none() | names,
)


@settings(max_examples=60, deadline=None)
@given(
    template=templates,
    extra_seats=st.lists(seats, max_size=5),
    extra_speakers=st.lists(speakers, max_size=3),
    name=names,
    notes=st.text(max_size=50),
)
def test_a_room_survives_json_text_and_matches_the_schema(
    template: object,
    extra_seats: list[Seat],
    extra_speakers: list[Speaker],
    name: str,
    notes: str,
) -> None:
    assert callable(template)
    base = template()
    assert isinstance(base, Room)
    room = dataclasses.replace(
        base,
        name=name,
        notes=notes,
        seats=(*base.seats, *extra_seats),
        speakers=(*base.speakers, *extra_speakers),
    )
    data = json.loads(json.dumps(to_json(room), allow_nan=False, ensure_ascii=False))
    SCHEMA.validate(data)
    assert from_json(Room, data) == room
