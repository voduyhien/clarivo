"""Domain <-> JSON conversion and the JSON Schema made from the same type hints (task 3.2)."""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import types
import typing
import uuid
from collections.abc import Callable
from enum import Enum
from pathlib import Path
from typing import NewType

import jsonschema
import pytest

from clarivo.application.errors import SerializationError
from clarivo.application.serialization import (
    FORMAT_VERSION,
    JsonObject,
    JsonValue,
    from_json,
    json_schema,
    json_schema_bundle,
    to_json,
)
from clarivo.domain.channels import LobeInput
from clarivo.domain.devices import LobeId
from clarivo.domain.floor import FlatFloorRegion, FloorPlan, FloorRegionId, SlopedFloorRegion
from clarivo.domain.geometry import Angle
from clarivo.domain.people import Seat, SeatId, SeatRole, VocalEffort
from clarivo.domain.plan import Point2D, Polygon2D
from clarivo.domain.room import Project, ProjectId, Room
from clarivo.domain.templates import (
    auditorium,
    classroom,
    group_training_room,
    long_table_meeting_room,
    round_table_room,
    u_table_room,
)
from clarivo.domain.units import Length, UnitSystem
from room_fixtures import valid_room

GOLDEN = Path(__file__).parents[1] / "data" / "serialization" / f"projects_v{FORMAT_VERSION}.json"

TEMPLATES: tuple[Callable[..., Room], ...] = (
    classroom,
    long_table_meeting_room,
    u_table_room,
    round_table_room,
    auditorium,
    group_training_room,
)


def _counter() -> Callable[[], uuid.UUID]:
    ids = iter(range(1, 100_000))
    return lambda: uuid.UUID(int=next(ids))


def _project(*rooms: Room) -> Project:
    return Project(
        ProjectId(uuid.UUID(int=0)),
        "Trường A",
        "Khách hàng",
        "Hà Nội",
        "Hiển",
        UnitSystem.IMPERIAL,
        rooms,
    )


def _square() -> Polygon2D:
    return Polygon2D.rectangle(Length.from_m(4.0), Length.from_m(3.0))


class TestRoundTrip:
    @pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t.__name__)
    def test_every_template_comes_back_equal(self, template: Callable[..., Room]) -> None:
        room = template(new_id=_counter())
        assert from_json(Room, to_json(room)) == room

    def test_a_project_with_rooms_comes_back_equal(self) -> None:
        project = _project(valid_room(), auditorium(tiered=True, new_id=_counter()))
        assert from_json(Project, to_json(project)) == project

    def test_the_output_is_plain_json(self) -> None:
        room = auditorium(tiered=True, new_id=_counter())
        text = json.dumps(to_json(room), allow_nan=False)
        assert from_json(Room, json.loads(text)) == room


class TestEncoding:
    def test_lengths_and_angles_keep_their_unit_in_the_key(self) -> None:
        assert to_json(Length.from_m(1.5)) == {"value_m": 1.5}
        assert to_json(Angle.from_deg(90)) == {"value_deg": 90.0}

    def test_ids_are_strings_and_enums_are_names(self) -> None:
        seat = Seat(
            SeatId(uuid.UUID(int=7)),
            "A1",
            Point2D.from_m(1, 2),
            Angle.from_deg(0),
            SeatRole.SPEAK_AND_LISTEN,
        )
        data = to_json(seat)
        assert isinstance(data, dict)
        assert data["id"] == "00000000-0000-0000-0000-000000000007"
        assert data["role"] == "SPEAK_AND_LISTEN"
        assert data["table_id"] is None

    def test_enum_names_are_used_even_when_values_are_numbers(self) -> None:
        # VocalEffort values are dB levels; the name is the stable identifier.
        assert to_json(VocalEffort.NORMAL) == "NORMAL"
        assert from_json(VocalEffort, "NORMAL") is VocalEffort.NORMAL

    def test_a_member_of_a_union_of_classes_is_tagged(self) -> None:
        flat = FlatFloorRegion(
            FloorRegionId(uuid.UUID(int=1)), "Bục", _square(), Length.from_m(0.3)
        )
        data = to_json(FloorPlan((flat,)))
        assert isinstance(data, dict)
        regions = data["regions"]
        assert isinstance(regions, list)
        assert regions[0] == {"type": "FlatFloorRegion", **_untagged(flat)}

    def test_a_class_on_its_own_is_not_tagged(self) -> None:
        data = to_json(Point2D.from_m(1, 2))
        assert isinstance(data, dict)
        assert "type" not in data

    def test_a_non_finite_float_is_refused(self) -> None:
        with pytest.raises(SerializationError, match="finite"):
            to_json(dataclasses.make_dataclass("F", [("x", float)], frozen=True)(float("inf")))

    def test_an_unsupported_value_is_refused(self) -> None:
        with pytest.raises(SerializationError, match="cannot convert"):
            to_json(object())


def _untagged(value: object) -> JsonObject:
    data = to_json(value)
    assert isinstance(data, dict)
    return dict(data)


class TestDecoding:
    def _seat_json(self) -> JsonObject:
        seat = Seat(
            SeatId(uuid.UUID(int=7)), "A1", Point2D.from_m(1, 2), Angle.from_deg(0), SeatRole.LISTEN
        )
        return _untagged(seat)

    def test_a_missing_field_with_a_default_takes_the_default(self) -> None:
        data = self._seat_json()
        del data["table_id"]
        assert from_json(Seat, data).table_id is None

    def test_a_missing_required_field_names_its_path(self) -> None:
        data = self._seat_json()
        position = data["position"]
        assert isinstance(position, dict)
        del position["x"]
        with pytest.raises(SerializationError, match=r"position\.x.*missing"):
            from_json(Seat, data)

    def test_an_unknown_field_is_refused(self) -> None:
        # A misspelt or newer field must not be dropped silently (ADR-0008: never lose data).
        data = self._seat_json()
        data["colour"] = "red"
        with pytest.raises(SerializationError, match="colour"):
            from_json(Seat, data)

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("name", 3),
            ("role", "SPEAKER"),
            ("id", "not-a-uuid"),
            ("position", [1, 2]),
            ("facing", {"value_deg": "90"}),
            ("facing", {"value_deg": True}),
        ],
    )
    def test_a_wrong_value_names_the_field(self, field: str, value: JsonValue) -> None:
        data = self._seat_json()
        data[field] = value
        with pytest.raises(SerializationError, match=field):
            from_json(Seat, data)

    def test_an_integer_is_accepted_for_a_float(self) -> None:
        assert from_json(Length, {"value_m": 2}) == Length.from_m(2.0)

    def test_a_bool_is_not_an_integer(self) -> None:
        with pytest.raises(SerializationError, match="tesira_input"):
            from_json(LobeInput, {"lobe_id": str(uuid.UUID(int=1)), "tesira_input": True})

    def test_the_domain_still_checks_the_values(self) -> None:
        # Decoding goes through the constructors, so __post_init__ rules hold for files too.
        with pytest.raises(SerializationError, match="ceiling"):
            room = _untagged(valid_room())
            room["ceiling_height"] = {"value_m": -1.0}
            from_json(Room, room)

    def test_a_union_member_needs_its_tag(self) -> None:
        flat = _untagged(
            FlatFloorRegion(FloorRegionId(uuid.UUID(int=1)), "Bục", _square(), Length.from_m(0.3))
        )
        with pytest.raises(SerializationError, match="type"):
            from_json(FloorPlan, {"regions": [flat]})
        with pytest.raises(SerializationError, match="Nope"):
            from_json(FloorPlan, {"regions": [{**flat, "type": "Nope"}]})

    def test_a_sloped_region_is_read_as_sloped(self) -> None:
        sloped = SlopedFloorRegion(
            FloorRegionId(uuid.UUID(int=2)),
            "Dốc",
            _square(),
            0,
            2,
            Length.from_m(0.0),
            Length.from_m(0.6),
        )
        plan = FloorPlan((sloped,))
        assert from_json(FloorPlan, to_json(plan)) == plan

    def test_the_root_must_be_an_object(self) -> None:
        with pytest.raises(SerializationError, match="object"):
            from_json(Room, [])


def _golden() -> list[JsonValue]:
    data = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert isinstance(data, list)
    return data


def _reached(value: object, seen: dict[str, set[str]]) -> None:
    """Record every class, enum member and non-None optional field reached from ``value``."""
    if isinstance(value, Enum):
        seen.setdefault(type(value).__name__, set()).add(value.name)
    elif dataclasses.is_dataclass(value) and not isinstance(value, type):
        fields = seen.setdefault(type(value).__name__, set())
        for f in dataclasses.fields(value):
            item = getattr(value, f.name)
            if item is not None:
                fields.add(f.name)
            _reached(item, seen)
    elif isinstance(value, tuple):
        for item in value:
            _reached(item, seen)


def _optional_fields(cls: type) -> set[str]:
    hints = typing.get_type_hints(cls)
    return {f.name for f in dataclasses.fields(cls) if type(None) in typing.get_args(hints[f.name])}


class TestGoldenFile:
    """The stored format, pinned by ``projects_v<FORMAT_VERSION>.json``.

    Only the format is tested, never the templates. If a test here fails because a stored class
    changed on purpose: raise FORMAT_VERSION, add a migration for the older files to the project
    store, and write a new golden file (``tests/data/serialization/make_golden.py``). Never edit
    the file of an older version.
    """

    def test_the_golden_projects_read_and_write_back_unchanged(self) -> None:
        for data in _golden():
            assert to_json(from_json(Project, data)) == data

    def test_the_golden_file_is_what_its_builder_makes(self) -> None:
        maker = _load_maker()
        assert [to_json(p) for p in maker.golden_projects()] == _golden()

    def test_every_stored_class_and_enum_member_is_in_the_golden_file(self) -> None:
        seen: dict[str, set[str]] = {}
        for data in _golden():
            _reached(from_json(Project, data), seen)
        defs = json_schema(Project)["$defs"]
        assert isinstance(defs, dict)
        assert set(seen) == set(defs), "the golden file misses a stored class"
        for name, entry in defs.items():
            assert isinstance(entry, dict)
            if "enum" in entry:
                assert seen[name] == set(typing.cast("list[str]", entry["enum"])), name

    def test_every_optional_field_holds_a_value_somewhere(self) -> None:
        seen: dict[str, set[str]] = {}
        classes: dict[str, type] = {}
        for data in _golden():
            project = from_json(Project, data)
            _reached(project, seen)
            _classes(project, classes)
        for name, cls in classes.items():
            missing = _optional_fields(cls) - seen[name]
            assert not missing, f"{name}: {sorted(missing)} never set in the golden file"


def _classes(value: object, found: dict[str, type]) -> None:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        found[type(value).__name__] = type(value)
        for f in dataclasses.fields(value):
            _classes(getattr(value, f.name), found)
    elif isinstance(value, tuple):
        for item in value:
            _classes(item, found)


def _load_maker() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("make_golden", GOLDEN.parent / "make_golden.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestSchema:
    def test_every_template_validates_against_the_schema(self) -> None:
        schema = json_schema(Room)
        validator = jsonschema.Draft202012Validator(schema)
        validator.check_schema(schema)
        for template in TEMPLATES:
            validator.validate(to_json(template(new_id=_counter())))

    def test_a_project_validates_against_the_schema(self) -> None:
        project = _project(valid_room(), auditorium(tiered=True, new_id=_counter()))
        jsonschema.validate(to_json(project), json_schema(Project))

    @pytest.mark.parametrize(
        "change",
        [
            lambda r: r.update(colour="red"),
            lambda r: r.pop("outline"),
            lambda r: r.update(ceiling_height={"value_m": "3"}),
            lambda r: r["seats"].append({"oops": 1}),
            lambda r: r["floor"]["regions"].append({"type": "Nope"}),
        ],
    )
    def test_the_schema_rejects_these_structural_errors_like_the_decoder(
        self, change: Callable[[JsonObject], object]
    ) -> None:
        room = _untagged(auditorium(tiered=True, new_id=_counter()))
        room = json.loads(json.dumps(room))
        change(room)
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(room, json_schema(Room))
        with pytest.raises(SerializationError):
            from_json(Room, room)

    def test_lengths_say_their_unit(self) -> None:
        schema = json_schema(Room)
        defs = schema["$defs"]
        assert isinstance(defs, dict)
        length = defs["Length"]
        assert isinstance(length, dict)
        assert length["properties"] == {"value_m": {"type": "number"}}
        assert defs["SeatRole"] == {"enum": ["LISTEN", "SPEAK_AND_LISTEN"]}

    def test_two_classes_with_the_same_name_are_refused(self) -> None:
        clash = dataclasses.make_dataclass("Length", [("value_ft", float)], frozen=True)
        holder = dataclasses.make_dataclass("Holder", [("a", clash), ("b", Length)], frozen=True)
        with pytest.raises(SerializationError, match="Length"):
            json_schema(holder)


Tag = NewType("Tag", str)


class Colour(Enum):
    RED = 1


THING = dataclasses.make_dataclass(
    "Thing",
    [("tag", Tag), ("colour", Colour), ("counts", tuple[int, ...], dataclasses.field(default=()))],
    frozen=True,
)


class TestUnsupportedTypes:
    def test_a_type_the_codec_does_not_know_is_refused_in_the_schema(self) -> None:
        odd = dataclasses.make_dataclass("Odd", [("when", complex)], frozen=True)
        with pytest.raises(SerializationError, match="complex"):
            json_schema(odd)
        with pytest.raises(SerializationError, match="complex"):
            to_json(odd(1j))

    def test_new_types_and_plain_enums_work(self) -> None:
        thing = THING(Tag("x"), Colour.RED, (1, 2))
        assert from_json(THING, to_json(thing)) == thing
        jsonschema.validate(to_json(thing), json_schema(THING))
        assert from_json(THING, {"tag": "x", "colour": "RED"}).counts == ()


TWO_COLOURS = dataclasses.make_dataclass(
    "TwoColours", [("a", Colour), ("b", Colour | None)], frozen=True
)
MIXED = dataclasses.make_dataclass("Mixed", [("v", int | str)], frozen=True)
PAIR = dataclasses.make_dataclass("Pair", [("v", tuple[int, str])], frozen=True)
LITERAL = dataclasses.make_dataclass("Lit", [("v", typing.Literal["a"])], frozen=True)
UNRESOLVED = dataclasses.make_dataclass("Unresolved", [("v", "NoSuchType")], frozen=True)
TEXT = dataclasses.make_dataclass("Text", [("v", str)], frozen=True)
NUMBERS = dataclasses.make_dataclass("Numbers", [("v", tuple[int, ...])], frozen=True)


class TestErrorPaths:
    @pytest.mark.parametrize(
        ("value", "match"),
        [
            (FloorPlan(typing.cast("typing.Any", (None,))), "None is not allowed"),
            (FloorPlan(typing.cast("typing.Any", (Point2D.from_m(0, 0),))), "Point2D is not one"),
            (MIXED(1), "only for dataclasses"),
            (PAIR((1, "a")), r"only tuple\[X, \.\.\.\]"),
            (LITERAL("a"), "cannot convert"),
            (UNRESOLVED(1), "NoSuchType"),
            (TEXT(1), "expected str"),
            (NUMBERS([1]), "expected a tuple"),
            (dataclasses.make_dataclass("F", [("v", float)])("1"), "expected float"),
            (dataclasses.make_dataclass("U", [("v", uuid.UUID)])("x"), "expected UUID"),
            (dataclasses.make_dataclass("E", [("v", Colour)])("RED"), "expected Colour"),
            (dataclasses.make_dataclass("D", [("v", Length)])(1.0), "expected Length"),
        ],
    )
    def test_a_value_that_cannot_be_written(self, value: object, match: str) -> None:
        with pytest.raises(SerializationError, match=match):
            to_json(value)

    @pytest.mark.parametrize(
        ("cls", "data", "match"),
        [
            (FloorPlan, {"regions": [None]}, "null is not allowed"),
            (FloorPlan, {"regions": [3]}, "expected an object"),
            (NUMBERS, {"v": 3}, "expected an array"),
            (LITERAL, {"v": "a"}, "cannot read"),
            (dataclasses.make_dataclass("C", [("v", complex)]), {"v": 1}, "cannot read"),
            (Seat, {"id": 5}, "not a UUID"),
            (TEXT, {"v": None}, "expected str"),
        ],
    )
    def test_data_that_cannot_be_read(self, cls: type, data: JsonValue, match: str) -> None:
        with pytest.raises(SerializationError, match=match):
            from_json(cls, data)

    def test_an_enum_used_twice_has_one_definition(self) -> None:
        schema = json_schema(TWO_COLOURS)
        defs = schema["$defs"]
        assert isinstance(defs, dict)
        assert sorted(defs) == ["Colour", "TwoColours"]
        jsonschema.validate(to_json(TWO_COLOURS(Colour.RED, None)), schema)


TAGGED_A = dataclasses.make_dataclass("A", [("x", int)], frozen=True)
TAGGED_B = dataclasses.make_dataclass("B", [("x", int)], frozen=True)
OTHER_B = dataclasses.make_dataclass("B", [("y", int)], frozen=True)
WITH_TYPE = dataclasses.make_dataclass("WithType", [("type", str)], frozen=True)
TAG_ONLY_IN_UNION = dataclasses.make_dataclass(
    "TagOnlyInUnion", [("v", TAGGED_A | TAGGED_B), ("w", TAGGED_B)], frozen=True
)


class TestReviewFixes:
    def test_a_field_named_like_the_tag_is_refused(self) -> None:
        holder = dataclasses.make_dataclass("H", [("v", WITH_TYPE | TAGGED_A)], frozen=True)
        with pytest.raises(SerializationError, match="field named 'type'"):
            to_json(holder(WITH_TYPE("hello")))
        with pytest.raises(SerializationError, match="field named 'type'"):
            json_schema(holder)

    def test_two_union_members_with_one_name_are_refused(self) -> None:
        holder = dataclasses.make_dataclass("H", [("v", TAGGED_B | OTHER_B)], frozen=True)
        with pytest.raises(SerializationError, match="share a class name"):
            from_json(holder, {"v": {"type": "B", "y": 1}})
        with pytest.raises(SerializationError, match="share a class name"):
            to_json(holder(TAGGED_B(1)))

    def test_the_tag_is_allowed_only_where_the_union_is(self) -> None:
        schema = json_schema(TAG_ONLY_IN_UNION)
        good: JsonObject = {"v": {"type": "B", "x": 1}, "w": {"x": 2}}
        jsonschema.validate(good, schema)
        assert from_json(TAG_ONLY_IN_UNION, good) == TAG_ONLY_IN_UNION(TAGGED_B(1), TAGGED_B(2))
        bad: JsonObject = {"v": {"type": "B", "x": 1}, "w": {"type": "B", "x": 2}}
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(bad, schema)
        with pytest.raises(SerializationError, match="unknown field"):
            from_json(TAG_ONLY_IN_UNION, bad)

    def test_an_integer_may_arrive_as_a_whole_float(self) -> None:
        # JavaScript has one number type; the schema's "integer" also accepts 2.0.
        assert from_json(LobeInput, {"lobe_id": str(uuid.UUID(int=1)), "tesira_input": 2.0}) == (
            LobeInput(LobeId(uuid.UUID(int=1)), 2)
        )
        with pytest.raises(SerializationError, match="tesira_input"):
            from_json(LobeInput, {"lobe_id": str(uuid.UUID(int=1)), "tesira_input": 2.5})

    @pytest.mark.parametrize(
        "text",
        [
            "not-a-uuid",
            "urn:uuid:00000000-0000-0000-0000-000000000001",
            "00000000000000000000000000000001",
            "{00000000-0000-0000-0000-000000000001}",
            "00000000-0000-0000-0000-00000000000A",
        ],
    )
    def test_only_the_canonical_uuid_form_is_read(self, text: str) -> None:
        data: JsonObject = {"lobe_id": text, "tesira_input": 1}
        with pytest.raises(SerializationError, match="lobe_id"):
            from_json(LobeInput, data)
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(data, json_schema(LobeInput))

    def test_a_lone_surrogate_is_refused_both_ways(self) -> None:
        # json.loads accepts "\\ud800" from a client, but such text can never be written as UTF-8.
        with pytest.raises(SerializationError, match="name"):
            to_json(dataclasses.replace(valid_room(), name="\ud800"))
        seat = TestDecoding()._seat_json()
        seat["name"] = json.loads('"\\ud800"')
        with pytest.raises(SerializationError, match="name"):
            from_json(Seat, seat)


@dataclasses.dataclass(frozen=True)
class Leaf:
    x: int


@dataclasses.dataclass(frozen=True)
class Node:
    kids: tuple[Node | Leaf, ...]


def test_a_class_that_refers_to_itself_through_a_union_has_no_schema() -> None:
    with pytest.raises(SerializationError, match="refers to itself"):
        json_schema(Node)


class TestSchemaBundle:
    """Several roots sharing one ``$defs``, for the API schema (task 3.2)."""

    def test_each_root_refers_into_the_shared_defs(self) -> None:
        refs, defs = json_schema_bundle({"length": Length, "seat": Seat})

        assert refs == {
            "length": {"$ref": "#/$defs/Length"},
            "seat": {"$ref": "#/$defs/Seat"},
        }
        assert "Length" in defs
        assert "SeatRole" in defs  # reached from Seat
        assert list(defs) == sorted(defs)

    def test_plain_roots_need_no_defs(self) -> None:
        refs, defs = json_schema_bundle({"n": int})

        assert refs == {"n": {"type": "integer"}}
        assert defs == {}

    def test_two_classes_with_one_name_are_refused(self) -> None:
        first = Colour

        class Colour2(Enum):
            RED = 1

        Colour2.__name__ = "Colour"

        with pytest.raises(SerializationError, match="two classes"):
            json_schema_bundle({"a": first, "b": Colour2})
