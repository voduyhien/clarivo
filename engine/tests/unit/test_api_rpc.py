"""JSON-RPC 2.0 framing of the UI API (task 3.2, ADR-0016)."""

import json

import pytest

from clarivo.api.rpc import (
    INVALID_REQUEST,
    MAX_REQUEST_ID_CHARACTERS,
    PARSE_ERROR,
    Request,
    RpcError,
    error_message,
    notification,
    parse_request,
    result_message,
)


def test_a_call_is_parsed() -> None:
    text = json.dumps({"jsonrpc": "2.0", "id": 7, "method": "estop.trip", "params": {"a": 1}})

    assert parse_request(text) == Request(request_id=7, method="estop.trip", params={"a": 1})


def test_params_may_be_left_out() -> None:
    text = json.dumps({"jsonrpc": "2.0", "id": "x", "method": "estop.status"})

    assert parse_request(text) == Request(request_id="x", method="estop.status", params={})


def test_a_notification_has_no_id() -> None:
    text = json.dumps({"jsonrpc": "2.0", "method": "estop.trip"})

    assert parse_request(text).request_id is None


@pytest.mark.parametrize(
    "text",
    ["{", "[1, 2", "nan", "NaN", '{"a": Infinity}', '"\\ud800"'],
)
def test_text_that_is_not_json_is_a_parse_error(text: str) -> None:
    with pytest.raises(RpcError) as caught:
        parse_request(text)

    assert caught.value.code == PARSE_ERROR


@pytest.mark.parametrize(
    "message",
    [
        [],  # batches are not supported
        [{"jsonrpc": "2.0", "id": 1, "method": "a"}],
        {"id": 1, "method": "a"},  # no version
        {"jsonrpc": "1.0", "id": 1, "method": "a"},
        {"jsonrpc": "2.0", "id": 1},  # no method
        {"jsonrpc": "2.0", "id": 1, "method": ""},
        {"jsonrpc": "2.0", "id": 1, "method": 3},
        {"jsonrpc": "2.0", "id": 1, "method": "a", "params": [1]},  # positional params
        {"jsonrpc": "2.0", "id": 1.5, "method": "a"},
        {"jsonrpc": "2.0", "id": True, "method": "a"},
        {"jsonrpc": "2.0", "id": None, "method": "a"},
        {"jsonrpc": "2.0", "id": "x" * (MAX_REQUEST_ID_CHARACTERS + 1), "method": "a"},
        {"jsonrpc": "2.0", "id": 1, "method": "a", "extra": 1},
        "text",
    ],
)
def test_a_malformed_request_is_refused(message: object) -> None:
    with pytest.raises(RpcError) as caught:
        parse_request(json.dumps(message))

    assert caught.value.code == INVALID_REQUEST


def test_the_id_of_a_malformed_request_is_kept_when_readable() -> None:
    text = json.dumps({"jsonrpc": "2.0", "id": 4, "method": "a", "params": [1]})

    with pytest.raises(RpcError) as caught:
        parse_request(text)

    assert caught.value.request_id == 4


def test_messages_are_json_rpc_2() -> None:
    assert json.loads(result_message(3, {"ok": True})) == {
        "jsonrpc": "2.0",
        "id": 3,
        "result": {"ok": True},
    }
    assert json.loads(error_message(None, INVALID_REQUEST, "bad")) == {
        "jsonrpc": "2.0",
        "id": None,
        "error": {"code": INVALID_REQUEST, "message": "bad"},
    }
    assert json.loads(notification("progress", {"fraction": 0.5})) == {
        "jsonrpc": "2.0",
        "method": "progress",
        "params": {"fraction": 0.5},
    }


def test_messages_never_hold_nan() -> None:
    with pytest.raises(ValueError, match="Out of range"):
        result_message(1, {"x": float("nan")})
