"""JSON-RPC 2.0 messages of the UI API (task 3.2, ADR-0016).

One request per WebSocket text message; batches and positional parameters are not used by the
UI and are refused, which keeps every method's parameters one named object that its dataclass
describes. Numbers must be finite: JSON has no NaN or infinity, and Python's ``json`` would
otherwise accept and write them.

Error codes: the JSON-RPC 2.0 specification reserves -32768..-32000; Clarivo's own codes are in
the "server error" range -32099..-32000 it leaves to implementations.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Final

from clarivo.application.serialization import JsonObject, JsonValue

VERSION: Final = "2.0"

# JSON-RPC 2.0 specification §5.1.
PARSE_ERROR: Final = -32700
INVALID_REQUEST: Final = -32600
METHOD_NOT_FOUND: Final = -32601
INVALID_PARAMS: Final = -32602
INTERNAL_ERROR: Final = -32603
# Clarivo's codes (implementation-defined server errors).
NOT_AUTHENTICATED: Final = -32001
FORBIDDEN: Final = -32002
CANCELLED: Final = -32003
FAILED: Final = -32004  # the use case refused or failed; the message says why
UNAVAILABLE: Final = -32005  # the server cannot do it now (shutting down, LAN off)

# A request id is echoed back; a long one is a client bug or abuse.
MAX_REQUEST_ID_CHARACTERS: Final = 64

type RequestId = int | str

_KEYS: Final = frozenset({"jsonrpc", "id", "method", "params"})


class RpcError(Exception):
    """A request that gets an error response.

    Attributes:
        code: JSON-RPC error code.
        message: Text for the engineer; never holds a PIN or a token.
        request_id: The request's id when it could be read, else None.
    """

    def __init__(self, code: int, message: str, request_id: RequestId | None = None) -> None:
        """Create the error."""
        super().__init__(message)
        self.code = code
        self.message = message
        self.request_id = request_id


@dataclass(frozen=True, slots=True)
class Request:
    """One call or notification.

    Attributes:
        request_id: Echoed in the response; None for a notification, which gets none.
        method: Method name, such as ``estop.trip``.
        params: Named parameters.
    """

    request_id: RequestId | None
    method: str
    params: JsonObject = field(default_factory=dict)


def parse_request(text: str) -> Request:
    """Read one request.

    Raises:
        RpcError: ``PARSE_ERROR`` if the text is not JSON, ``INVALID_REQUEST`` if it is not a
            single JSON-RPC 2.0 request with named parameters.
    """
    try:
        message: JsonValue = json.loads(text, parse_constant=_refuse_constant)
        # Lone surrogates parse but cannot be written as UTF-8 again.
        json.dumps(message, ensure_ascii=False).encode("utf-8")
    except (ValueError, UnicodeEncodeError, RecursionError) as error:
        msg = f"not valid JSON: {type(error).__name__}"
        raise RpcError(PARSE_ERROR, msg) from None
    if not isinstance(message, dict):
        raise RpcError(INVALID_REQUEST, "a request is one JSON object; batches are not supported")
    request_id = _request_id(message)
    try:
        return _request(message, request_id)
    except RpcError as error:
        error.request_id = request_id
        raise


def result_message(request_id: RequestId | None, result: JsonValue) -> str:
    """The response to a call that succeeded.

    Raises:
        ValueError: If ``result`` holds a NaN or an infinity.
    """
    return _dump({"jsonrpc": VERSION, "id": request_id, "result": result})


def error_message(request_id: RequestId | None, code: int, message: str) -> str:
    """The response to a call that failed; ``request_id`` is None if it could not be read."""
    return _dump(
        {"jsonrpc": VERSION, "id": request_id, "error": {"code": code, "message": message}}
    )


def notification(method: str, params: JsonObject) -> str:
    """A message from the server that expects no answer (progress, E-STOP reports).

    Raises:
        ValueError: If ``params`` holds a NaN or an infinity.
    """
    return _dump({"jsonrpc": VERSION, "method": method, "params": params})


def _request(message: dict[str, JsonValue], request_id: RequestId | None) -> Request:
    unknown = sorted(set(message) - _KEYS)
    if unknown:
        msg = f"unknown request keys: {', '.join(unknown)}"
        raise RpcError(INVALID_REQUEST, msg)
    if message.get("jsonrpc") != VERSION:
        raise RpcError(INVALID_REQUEST, 'a request needs "jsonrpc": "2.0"')
    if "id" in message and request_id is None:
        msg = f"a request id is an integer or a string of at most {MAX_REQUEST_ID_CHARACTERS}"
        raise RpcError(INVALID_REQUEST, msg)
    method = message.get("method")
    if not isinstance(method, str) or not method:
        raise RpcError(INVALID_REQUEST, "a request needs a method name")
    params = message.get("params", {})
    if not isinstance(params, dict):
        raise RpcError(INVALID_REQUEST, "params must be an object of named parameters")
    return Request(request_id=request_id, method=method, params=params)


def _request_id(message: dict[str, JsonValue]) -> RequestId | None:
    """The id if it is a usable one (an integer, or a short string), else None."""
    value = message.get("id")
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and len(value) <= MAX_REQUEST_ID_CHARACTERS:
        return value
    return None


def _refuse_constant(name: str) -> float:
    msg = f"{name} is not a JSON number"
    raise ValueError(msg)


def _dump(message: JsonObject) -> str:
    return json.dumps(message, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
