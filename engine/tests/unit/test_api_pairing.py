"""Who may use the API: the laptop's token and LAN pairing by PIN (task 3.2, decision P5)."""

import logging
import re

import pytest

from clarivo.api.pairing import (
    LOCKOUT_S,
    MAX_DEVICE_NAME_CHARACTERS,
    MAX_PIN_FAILURES,
    MAX_REMOTE_DEVICES,
    MIN_LOCAL_TOKEN_CHARACTERS,
    PIN_DIGITS,
    Pairing,
    PairingError,
)

LOCAL_TOKEN = "t" * MIN_LOCAL_TOKEN_CHARACTERS


class FakeClock:
    def __init__(self) -> None:
        self.now_s = 1000.0

    def __call__(self) -> float:
        return self.now_s


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def pairing(clock: FakeClock) -> Pairing:
    return Pairing(LOCAL_TOKEN, clock=clock)


def _wrong(pin: str) -> str:
    return f"{(int(pin) + 1) % 10**PIN_DIGITS:0{PIN_DIGITS}d}"


def test_the_local_token_is_checked(pairing: Pairing) -> None:
    assert pairing.check_local(LOCAL_TOKEN)
    assert not pairing.check_local(LOCAL_TOKEN + "x")
    assert not pairing.check_local("")


def test_a_short_local_token_is_refused() -> None:
    with pytest.raises(ValueError, match="at least"):
        Pairing("t" * (MIN_LOCAL_TOKEN_CHARACTERS - 1))


def test_lan_is_off_until_switched_on(pairing: Pairing) -> None:
    assert not pairing.lan_enabled
    with pytest.raises(PairingError, match="off"):
        pairing.pair("000000", "iPad")


def test_each_switch_on_makes_a_new_six_digit_pin(pairing: Pairing) -> None:
    pins = set()
    for _ in range(20):
        pin = pairing.enable_lan()
        assert re.fullmatch(rf"\d{{{PIN_DIGITS}}}", pin)
        assert pairing.pin == pin
        pins.add(pin)
        pairing.disable_lan()

    assert len(pins) > 1
    assert pairing.pin is None


def test_switching_on_twice_keeps_the_pin(pairing: Pairing) -> None:
    pin = pairing.enable_lan()

    assert pairing.enable_lan() == pin


def test_the_pin_pairs_a_device_and_gives_it_a_token(pairing: Pairing) -> None:
    pin = pairing.enable_lan()

    device, token = pairing.pair(pin, "iPad Hiển")

    assert device.name == "iPad Hiển"
    assert pairing.resume(token) == device
    assert pairing.devices() == (device,)
    assert token != pin
    assert len(token) >= MIN_LOCAL_TOKEN_CHARACTERS


def test_at_most_two_devices(pairing: Pairing) -> None:
    pin = pairing.enable_lan()
    for n in range(MAX_REMOTE_DEVICES):
        pairing.pair(pin, f"iPad {n}")

    with pytest.raises(PairingError, match="already"):
        pairing.pair(pin, "one more")


def test_a_revoked_device_frees_its_place(pairing: Pairing) -> None:
    pin = pairing.enable_lan()
    devices = [pairing.pair(pin, f"iPad {n}") for n in range(MAX_REMOTE_DEVICES)]
    (first, token), _ = devices

    pairing.revoke(first.device_id)

    with pytest.raises(PairingError):
        pairing.resume(token)
    pairing.pair(pin, "next")


def test_revoking_an_unknown_device_is_an_error(pairing: Pairing) -> None:
    with pytest.raises(PairingError, match="no paired device"):
        pairing.revoke("nope")


def test_switching_lan_off_forgets_the_pin_and_every_device(pairing: Pairing) -> None:
    pin = pairing.enable_lan()
    device, token = pairing.pair(pin, "iPad")

    revoked = pairing.disable_lan()

    assert revoked == (device.device_id,)
    with pytest.raises(PairingError):
        pairing.resume(token)
    new_pin = pairing.enable_lan()
    if new_pin != pin:
        with pytest.raises(PairingError):
            pairing.pair(pin, "iPad")


def test_five_wrong_pins_lock_pairing_for_a_minute(pairing: Pairing, clock: FakeClock) -> None:
    pin = pairing.enable_lan()
    for _ in range(MAX_PIN_FAILURES):
        with pytest.raises(PairingError, match="wrong PIN"):
            pairing.pair(_wrong(pin), "iPad")

    with pytest.raises(PairingError, match="locked"):
        pairing.pair(pin, "iPad")  # even the right PIN
    clock.now_s += LOCKOUT_S - 0.001
    with pytest.raises(PairingError, match="locked"):
        pairing.pair(pin, "iPad")
    clock.now_s += 0.002
    pairing.pair(pin, "iPad")


def test_failures_are_forgotten_after_the_lock(pairing: Pairing, clock: FakeClock) -> None:
    pin = pairing.enable_lan()
    for _ in range(MAX_PIN_FAILURES):
        with pytest.raises(PairingError):
            pairing.pair(_wrong(pin), "iPad")
    clock.now_s += LOCKOUT_S

    with pytest.raises(PairingError, match="wrong PIN"):
        pairing.pair(_wrong(pin), "iPad")
    pairing.pair(pin, "iPad")


def test_a_right_pin_does_not_clear_the_count(pairing: Pairing) -> None:
    """Otherwise one paired device would let an attacker try forever."""
    pin = pairing.enable_lan()
    for _ in range(MAX_PIN_FAILURES - 1):
        with pytest.raises(PairingError):
            pairing.pair(_wrong(pin), "a")
    pairing.pair(pin, "a")

    with pytest.raises(PairingError):
        pairing.pair(_wrong(pin), "b")
    with pytest.raises(PairingError, match="locked"):
        pairing.pair(pin, "b")


@pytest.mark.parametrize("name", ["", "   ", "\u200b", "x" * (MAX_DEVICE_NAME_CHARACTERS + 1)])
def test_a_device_needs_a_short_visible_name(pairing: Pairing, name: str) -> None:
    pin = pairing.enable_lan()

    with pytest.raises(PairingError, match="name"):
        pairing.pair(pin, name)


def test_control_characters_are_removed_from_names(pairing: Pairing) -> None:
    pin = pairing.enable_lan()

    device, _ = pairing.pair(pin, "iPad\n\x1b[31m 2")

    assert device.name == "iPad[31m 2"


def test_a_bad_name_is_not_a_pin_failure(pairing: Pairing) -> None:
    pin = pairing.enable_lan()
    for _ in range(MAX_PIN_FAILURES):
        with pytest.raises(PairingError):
            pairing.pair(pin, "")

    pairing.pair(pin, "iPad")


def test_secrets_never_reach_the_log(pairing: Pairing, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    pin = pairing.enable_lan()
    device, token = pairing.pair(pin, "iPad")
    with pytest.raises(PairingError) as wrong:
        pairing.pair(_wrong(pin), "iPad 2")
    pairing.resume(token)
    pairing.revoke(device.device_id)
    pairing.disable_lan()

    text = caplog.text + repr(pairing) + str(wrong.value)
    for secret in (pin, _wrong(pin), token, LOCAL_TOKEN):
        assert secret not in text
    assert "paired" in caplog.text  # the events themselves are logged
