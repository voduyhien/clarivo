"""Contract of the ``DspController`` port, shared by every implementation.

Parametrised over the unit-test fake and the bench simulator (task 2.4); the Tesira adapter
(task 2.5, marked hardware) joins the list.
"""

from collections.abc import Callable

import pytest

from clarivo.adapters.sim.sim_dsp import SimDsp
from clarivo.ports.dsp_controller import (
    CrosspointSetting,
    DspController,
    DspSnapshot,
    LevelPoint,
    LevelRole,
)
from clarivo.ports.errors import DeviceCommandError
from port_fakes import FakeDsp
from room_fixtures import valid_room

IMPLEMENTATIONS: dict[str, Callable[[], DspController]] = {
    "fake": FakeDsp,
    "sim": lambda: SimDsp(valid_room()),
}

ZONE_1 = LevelPoint(LevelRole.ZONE_LEVEL, 1)


@pytest.fixture(params=sorted(IMPLEMENTATIONS))
def dsp(request: pytest.FixtureRequest) -> DspController:
    return IMPLEMENTATIONS[request.param]()


def test_a_level_reads_back_as_written(dsp: DspController) -> None:
    dsp.set_level(ZONE_1, 1, -7.5)
    assert dsp.get_level(ZONE_1, 1) == pytest.approx(-7.5)


def test_a_crosspoint_reads_back_as_written(dsp: DspController) -> None:
    setting = CrosspointSetting(1, 1, level_db=-12.0, delay_ms=8.5, enabled=True)
    dsp.set_crosspoint(setting)
    assert setting in dsp.read_crosspoints()


def test_restoring_a_snapshot_puts_back_levels_and_crosspoints(dsp: DspController) -> None:
    dsp.set_level(ZONE_1, 1, -3.0)
    snapshot = dsp.take_snapshot()
    dsp.set_level(ZONE_1, 1, -20.0)
    dsp.set_crosspoint(CrosspointSetting(1, 2, level_db=0.0, delay_ms=0.0, enabled=True))
    dsp.restore_snapshot(snapshot)
    assert dsp.get_level(ZONE_1, 1) == pytest.approx(-3.0)
    assert all(not (c.tesira_input == 1 and c.zone_output == 2) for c in dsp.read_crosspoints())


def test_an_unknown_snapshot_is_refused(dsp: DspController) -> None:

    with pytest.raises(DeviceCommandError):
        dsp.restore_snapshot(DspSnapshot("never-taken"))


def test_the_template_of_a_valid_project_checks_out(dsp: DspController) -> None:
    assert dsp.check_template().ok
