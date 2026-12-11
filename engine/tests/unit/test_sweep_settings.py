"""Sweep settings of the measurement use cases (decisions L5 and L6 of task 2.6)."""

import pytest

from clarivo.application.safety import OutputPath
from clarivo.application.sweep_measurement import (
    MIN_IR_LENGTH_S,
    TAIL_AFTER_IR_S,
    SweepSettings,
    ir_length_for_rt60_s,
)
from clarivo.ports.errors import InvalidPortValueError

FS_HZ = 48_000.0


def test_talker_sweeps_use_the_talker_path_at_the_given_level() -> None:
    settings = SweepSettings.for_talker(FS_HZ, -27.0)

    assert settings.path is OutputPath.TALKER_SIMULATOR
    assert settings.level_dbfs == -27.0
    assert settings.sweep == SweepSettings.for_zones(FS_HZ).sweep


def test_a_longer_ir_records_a_longer_tail() -> None:
    settings = SweepSettings.for_zones(FS_HZ).with_ir_length(2.4)

    assert settings.ir_length_s == 2.4
    assert settings.tail_s == pytest.approx(2.4 + TAIL_AFTER_IR_S)


def test_a_shorter_ir_keeps_the_default_tail() -> None:
    default = SweepSettings.for_zones(FS_HZ)

    assert default.with_ir_length(1.0).tail_s == default.tail_s


@pytest.mark.parametrize(("rt60_s", "expected_s"), [(0.6, 1.2), (0.3, MIN_IR_LENGTH_S)])
def test_the_ir_lasts_twice_the_rt60_and_at_least_1_s(rt60_s: float, expected_s: float) -> None:
    # Decision L6 (CLAUDE.md §4: window >= 2 x RT60).
    assert ir_length_for_rt60_s(rt60_s) == pytest.approx(expected_s)


@pytest.mark.parametrize("bad", [0.0, -1.0, float("nan")])
def test_a_bad_ir_length_is_refused(bad: float) -> None:
    with pytest.raises(InvalidPortValueError):
        SweepSettings.for_zones(FS_HZ).with_ir_length(bad)
