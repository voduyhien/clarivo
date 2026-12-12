"""Contract of the ``EmergencyMute`` port (ADR-0016, ADR-0017, ADR-0019): bounded time per call."""

from collections.abc import Callable, Iterator

import pytest

from clarivo.adapters.sim.fake_ttp_server import FakeTtpServerProcess
from clarivo.adapters.sim.sim_dsp import SimDsp, SimEmergencyMute
from clarivo.adapters.tesira_ttp.safety_connection import TesiraSafetyConnection
from clarivo.application.estop import estop_clock_s
from clarivo.ports.emergency import EMERGENCY_MUTE_TIMEOUT_S, EmergencyMute
from port_fakes import FakeMuter
from room_fixtures import valid_room

IMPLEMENTATIONS: dict[str, Callable[[], EmergencyMute]] = {
    "fake": FakeMuter,
    "sim": lambda: SimEmergencyMute(SimDsp(valid_room())),
}
TTP = "ttp"
# Opening the session at start-up has time; only the mutes have the 40 ms contract.
CONNECT_TIMEOUT_S = 2.0


@pytest.fixture(params=[*sorted(IMPLEMENTATIONS), TTP])
def muter(request: pytest.FixtureRequest) -> Iterator[EmergencyMute]:
    if request.param != TTP:
        yield IMPLEMENTATIONS[request.param]()
        return
    # The safety connection against the fake Tesira, in its own process like a real one; the
    # session is opened first, as the safety process does at start-up.
    with FakeTtpServerProcess() as server:
        connection = TesiraSafetyConnection(*server.address)
        connection.connect(timeout_s=CONNECT_TIMEOUT_S)
        try:
            yield connection
        finally:
            connection.close()


@pytest.mark.parametrize("call", ["mute_voice_lift", "mute_measurement"])
def test_each_mute_returns_within_the_port_timeout(muter: EmergencyMute, call: str) -> None:
    started = estop_clock_s()
    getattr(muter, call)()
    assert estop_clock_s() - started <= EMERGENCY_MUTE_TIMEOUT_S
