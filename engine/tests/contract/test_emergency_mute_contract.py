"""Contract of the ``EmergencyMute`` port (ADR-0016, ADR-0017, ADR-0019): bounded time per call."""

import time
from collections.abc import Callable

import pytest

from clarivo.adapters.sim.sim_dsp import SimDsp, SimEmergencyMute
from clarivo.ports.emergency import EMERGENCY_MUTE_TIMEOUT_S, EmergencyMute
from port_fakes import FakeMuter
from room_fixtures import valid_room

IMPLEMENTATIONS: dict[str, Callable[[], EmergencyMute]] = {
    "fake": FakeMuter,
    "sim": lambda: SimEmergencyMute(SimDsp(valid_room())),
}


@pytest.fixture(params=sorted(IMPLEMENTATIONS))
def muter(request: pytest.FixtureRequest) -> EmergencyMute:
    return IMPLEMENTATIONS[request.param]()


@pytest.mark.parametrize("call", ["mute_voice_lift", "mute_measurement"])
def test_each_mute_returns_within_the_port_timeout(muter: EmergencyMute, call: str) -> None:
    started = time.monotonic()
    getattr(muter, call)()
    assert time.monotonic() - started <= EMERGENCY_MUTE_TIMEOUT_S
