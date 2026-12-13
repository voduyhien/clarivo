"""Domain values <-> JSON, and the JSON Schema of the same format (task 3.2, ADR-0008).

One converter for the project file and the UI API, so the two cannot drift apart. It reads the
type hints of the frozen domain dataclasses, so a new field needs no extra code:

- a dataclass is an object with one key per constructor field, units kept in the key
  (``{"value_m": 1.5}`` for a ``Length``);
- a ``tuple[X, ...]`` is an array; ``X | None`` is the value or ``null``;
- a member of a union of several dataclasses carries a ``"type"`` tag with its class name;
- a ``UUID`` (and every ``NewType`` of one) is its string; an ``Enum`` is its member name,
  never its value (``VocalEffort`` values are dB levels);
- floats must be finite (JSON has no infinity or NaN).

Reading goes through the constructors, so every ``__post_init__`` rule holds for files too.
Unknown keys are refused rather than dropped: a misspelt or newer field must never lose data.

The stored format changes only together with ``FORMAT_VERSION`` and a migration for older files;
``tests/data/serialization/`` holds a golden file of each version.
"""

from __future__ import annotations

import dataclasses
import functools
import math
import types
import typing
import uuid
from collections.abc import Callable
from enum import Enum
from typing import Final

from clarivo.application.errors import SerializationError
from clarivo.domain.errors import DomainError

type JsonValue = bool | int | float | str | list[JsonValue] | dict[str, JsonValue] | None
type JsonObject = dict[str, JsonValue]

# Version of the stored JSON format of the domain. Raise it on any change to a stored class.
FORMAT_VERSION: Final = 1
# Key naming the class of a member of a union of several dataclasses.
TAG: Final = "type"
_ROOT: Final = "$"
_SCHEMA_DIALECT: Final = "https://json-schema.org/draft/2020-12/schema"


@dataclasses.dataclass(frozen=True, slots=True)
class _Field:
    name: str
    hint: object
    required: bool


def to_json(value: object) -> JsonValue:
    """Convert a domain value to plain JSON data (dicts, lists, str, numbers, None).

    Raises:
        SerializationError: If the value, or something in it, has no JSON form.
    """
    return _encode(type(value), value, _ROOT)


def from_json[T](cls: type[T], data: JsonValue) -> T:
    """Read a value of ``cls`` from JSON data made by :func:`to_json`.

    Raises:
        SerializationError: If the data does not match ``cls``, or the domain rejects a value;
            the message names the path of the offending field.
    """
    return typing.cast("T", _decode(cls, data, _ROOT))


def json_schema(root: type) -> JsonObject:
    """JSON Schema (draft 2020-12) of the JSON form of ``root``, classes under ``$defs``.

    Raises:
        SerializationError: If a type has no JSON form, or two classes share a name.
    """
    builder = _SchemaBuilder()
    ref = builder.schema(root)
    return {"$schema": _SCHEMA_DIALECT, **ref, "$defs": dict(sorted(builder.defs.items()))}


# ------------------------------------------------------------------------------ type helpers


@functools.cache
def _fields(cls: type) -> tuple[_Field, ...]:
    try:
        hints = typing.get_type_hints(cls)
    except NameError as error:
        msg = f"cannot read the type hints of {cls.__name__}: {error}"
        raise SerializationError(msg) from error
    return tuple(
        _Field(
            f.name,
            hints[f.name],
            f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING,
        )
        for f in dataclasses.fields(cls)
        if f.init
    )


def _is_union(hint: object) -> bool:
    return typing.get_origin(hint) in (typing.Union, types.UnionType)


def _union_members(hint: object) -> tuple[tuple[object, ...], bool]:
    """The non-None members of a union, and whether None is allowed."""
    args = typing.get_args(hint)
    return tuple(a for a in args if a is not type(None)), type(None) in args


def _tagged_members(members: tuple[object, ...], path: str) -> dict[str, type]:
    """Members of a union of several dataclasses, by tag."""
    if not all(isinstance(m, type) and dataclasses.is_dataclass(m) for m in members):
        msg = f"{path}: a union of several types is supported only for dataclasses: {members}"
        raise SerializationError(msg)
    return {typing.cast("type", m).__name__: typing.cast("type", m) for m in members}


def _tuple_item(hint: object, path: str) -> object:
    args = typing.get_args(hint)
    if len(args) != 2 or args[1] is not Ellipsis:  # noqa: PLR2004 - tuple[X, ...]
        msg = f"{path}: only tuple[X, ...] is supported, got {hint}"
        raise SerializationError(msg)
    return args[0]


def _is_dataclass_type(hint: object) -> bool:
    return isinstance(hint, type) and dataclasses.is_dataclass(hint)


# ---------------------------------------------------------------------------------- encoding


def _encode(hint: object, value: object, path: str) -> JsonValue:
    if _is_union(hint):
        return _encode_union(hint, value, path)
    if typing.get_origin(hint) is tuple:
        if not isinstance(value, tuple):
            msg = f"{path}: expected a tuple, got {value!r}"
            raise SerializationError(msg)
        item = _tuple_item(hint, path)
        return [_encode(item, v, f"{path}[{i}]") for i, v in enumerate(value)]
    supertype = getattr(hint, "__supertype__", None)
    if supertype is not None:
        return _encode(supertype, value, path)
    if isinstance(hint, type):
        return _encode_type(hint, value, path)
    msg = f"{path}: cannot convert a value of type {hint}"
    raise SerializationError(msg)


def _encode_union(hint: object, value: object, path: str) -> JsonValue:
    members, optional = _union_members(hint)
    if value is None:
        if optional:
            return None
        msg = f"{path}: None is not allowed here"
        raise SerializationError(msg)
    if len(members) == 1:
        return _encode(members[0], value, path)
    by_tag = _tagged_members(members, path)
    cls = by_tag.get(type(value).__name__)
    if cls is not type(value):
        msg = f"{path}: {type(value).__name__} is not one of {sorted(by_tag)}"
        raise SerializationError(msg)
    encoded = _encode_dataclass(cls, value, path)
    return {TAG: cls.__name__, **encoded}


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


# JSON form of the plain types: a test that a value (or JSON datum) has the type.
_PLAIN: Final[dict[type, Callable[[object], bool]]] = {
    bool: lambda v: isinstance(v, bool),
    int: lambda v: isinstance(v, int) and not isinstance(v, bool),
    str: lambda v: isinstance(v, str),
}


def _finite(value: object, path: str) -> float:
    number = typing.cast("float", value)
    if not math.isfinite(number):
        msg = f"{path}: JSON numbers must be finite, got {value!r}"
        raise SerializationError(msg)
    return float(number)


def _encode_type(cls: type, value: object, path: str) -> JsonValue:
    plain = _PLAIN.get(cls)
    if plain is not None:
        if plain(value):
            return typing.cast("JsonValue", value)
    elif cls is float:
        if _is_number(value):
            return _finite(value, path)
    elif cls is uuid.UUID:
        if isinstance(value, uuid.UUID):
            return str(value)
    elif issubclass(cls, Enum):
        if isinstance(value, cls):
            return value.name
    elif dataclasses.is_dataclass(cls):
        if type(value) is cls:
            return _encode_dataclass(cls, value, path)
    else:
        msg = f"{path}: cannot convert a value of type {cls.__name__}"
        raise SerializationError(msg)
    msg = f"{path}: expected {cls.__name__}, got {value!r}"
    raise SerializationError(msg)


def _encode_dataclass(cls: type, value: object, path: str) -> JsonObject:
    return {
        f.name: _encode(f.hint, getattr(value, f.name), f"{path}.{f.name}") for f in _fields(cls)
    }


# ---------------------------------------------------------------------------------- decoding


def _decode(hint: object, data: JsonValue, path: str) -> object:
    if _is_union(hint):
        return _decode_union(hint, data, path)
    if typing.get_origin(hint) is tuple:
        if not isinstance(data, list):
            msg = f"{path}: expected an array, got {data!r}"
            raise SerializationError(msg)
        item = _tuple_item(hint, path)
        return tuple(_decode(item, v, f"{path}[{i}]") for i, v in enumerate(data))
    supertype = getattr(hint, "__supertype__", None)
    if supertype is not None:
        return _decode(supertype, data, path)
    if isinstance(hint, type):
        return _decode_type(hint, data, path)
    msg = f"{path}: cannot read a value of type {hint}"
    raise SerializationError(msg)


def _decode_union(hint: object, data: JsonValue, path: str) -> object:
    members, optional = _union_members(hint)
    if data is None:
        if optional:
            return None
        msg = f"{path}: null is not allowed here"
        raise SerializationError(msg)
    if len(members) == 1:
        return _decode(members[0], data, path)
    by_tag = _tagged_members(members, path)
    if not isinstance(data, dict):
        msg = f"{path}: expected an object, got {data!r}"
        raise SerializationError(msg)
    tag = data.get(TAG)
    if not isinstance(tag, str):
        msg = f"{path}: needs a {TAG!r} tag naming one of {sorted(by_tag)}"
        raise SerializationError(msg)
    cls = by_tag.get(tag)
    if cls is None:
        msg = f"{path}.{TAG}: {tag!r} is not one of {sorted(by_tag)}"
        raise SerializationError(msg)
    return _decode_dataclass(cls, {k: v for k, v in data.items() if k != TAG}, path)


def _decode_type(cls: type, data: JsonValue, path: str) -> object:
    plain = _PLAIN.get(cls)
    if plain is not None:
        if plain(data):
            return data
    elif cls is float:
        if _is_number(data):
            return _finite(data, path)
    elif cls is uuid.UUID:
        return _decode_uuid(data, path)
    elif issubclass(cls, Enum):
        if isinstance(data, str) and data in cls.__members__:
            return cls.__members__[data]
        msg = f"{path}: {data!r} is not one of {list(cls.__members__)}"
        raise SerializationError(msg)
    elif dataclasses.is_dataclass(cls):
        if isinstance(data, dict):
            return _decode_dataclass(cls, data, path)
        msg = f"{path}: expected an object for {cls.__name__}, got {data!r}"
        raise SerializationError(msg)
    else:
        msg = f"{path}: cannot read a value of type {cls.__name__}"
        raise SerializationError(msg)
    msg = f"{path}: expected {cls.__name__}, got {data!r}"
    raise SerializationError(msg)


def _decode_uuid(data: JsonValue, path: str) -> uuid.UUID:
    if isinstance(data, str):
        try:
            return uuid.UUID(data)
        except ValueError:
            pass
    msg = f"{path}: {data!r} is not a UUID"
    raise SerializationError(msg)


def _decode_dataclass(cls: type, data: JsonObject, path: str) -> object:
    fields = _fields(cls)
    unknown = sorted(set(data) - {f.name for f in fields})
    if unknown:
        msg = f"{path}: unknown field(s) {unknown} for {cls.__name__}"
        raise SerializationError(msg)
    kwargs: dict[str, object] = {}
    for f in fields:
        if f.name in data:
            kwargs[f.name] = _decode(f.hint, data[f.name], f"{path}.{f.name}")
        elif f.required:
            msg = f"{path}.{f.name}: missing"
            raise SerializationError(msg)
    try:
        return cls(**kwargs)
    except (DomainError, ValueError, TypeError) as error:
        msg = f"{path}: {cls.__name__} rejected the value: {error}"
        raise SerializationError(msg) from error


# ------------------------------------------------------------------------------------ schema


class _SchemaBuilder:
    """Collects one ``$defs`` entry per class and enum."""

    def __init__(self) -> None:
        self.defs: dict[str, JsonObject] = {}
        self._owners: dict[str, type] = {}

    def schema(self, hint: object, path: str = _ROOT) -> JsonObject:
        if _is_union(hint):
            return self._union(hint, path)
        if typing.get_origin(hint) is tuple:
            return {"type": "array", "items": self.schema(_tuple_item(hint, path), path)}
        supertype = getattr(hint, "__supertype__", None)
        if supertype is not None:
            return self.schema(supertype, path)
        simple = _SIMPLE_SCHEMAS.get(hint)
        if simple is not None:
            return dict(simple)
        if isinstance(hint, type) and issubclass(hint, Enum):
            if self._claim(hint):
                self.defs[hint.__name__] = {"enum": list(hint.__members__)}
            return _ref(hint)
        if _is_dataclass_type(hint):
            return self._dataclass(typing.cast("type", hint))
        name = getattr(hint, "__name__", repr(hint))
        msg = f"{path}: no JSON form for type {name}"
        raise SerializationError(msg)

    def _union(self, hint: object, path: str) -> JsonObject:
        members, optional = _union_members(hint)
        if len(members) == 1:
            options = [self.schema(members[0], path)]
        else:
            options = []
            for tag, cls in _tagged_members(members, path).items():
                self._dataclass(cls)
                properties = self.defs[tag]["properties"]
                assert isinstance(properties, dict)
                properties[TAG] = {"const": tag}
                options.append({"allOf": [_ref(cls), {"required": [TAG]}]})
        if optional:
            options.append({"type": "null"})
        return options[0] if len(options) == 1 else {"anyOf": list(options)}

    def _dataclass(self, cls: type) -> JsonObject:
        if self._claim(cls):
            entry: JsonObject = {"type": "object"}
            self.defs[cls.__name__] = entry  # before the fields: a class may refer to itself
            fields = _fields(cls)
            properties: JsonObject = {}
            for f in fields:
                properties[f.name] = self.schema(f.hint, f"{cls.__name__}.{f.name}")
            entry["properties"] = properties
            entry["required"] = [f.name for f in fields if f.required]
            entry["additionalProperties"] = False
        return _ref(cls)

    def _claim(self, cls: type) -> bool:
        """True the first time a class is seen; refuses a second class with the same name."""
        owner = self._owners.get(cls.__name__)
        if owner is None:
            self._owners[cls.__name__] = cls
            return True
        if owner is not cls:
            msg = (
                f"two classes are named {cls.__name__} "
                f"({owner.__module__} and {cls.__module__}); $defs needs unique names"
            )
            raise SerializationError(msg)
        return False


_SIMPLE_SCHEMAS: Final[dict[object, JsonObject]] = {
    bool: {"type": "boolean"},
    int: {"type": "integer"},
    float: {"type": "number"},
    str: {"type": "string"},
    uuid.UUID: {"type": "string", "format": "uuid"},
}


def _ref(cls: type) -> JsonObject:
    return {"$ref": f"#/$defs/{cls.__name__}"}
