"""Unit tests for the per-output level ceilings of the minimal SafetyGuard (task 1.0, B15)."""

import math

import pytest

from clarivo.application.errors import InvalidLevelError, SafetyError
from clarivo.application.safety import (
    DEFAULT_OUTPUT_CEILINGS,
    MAX_TALKER_LEVEL_DBA_AT_1M,
    SILENCE_FLOOR_DBFS,
    OutputCeilings,
    OutputPath,
)


class TestDefaults:
    def test_every_output_path_has_a_ceiling(self) -> None:
        for path in OutputPath:
            assert SILENCE_FLOOR_DBFS < DEFAULT_OUTPUT_CEILINGS.ceiling_dbfs(path) <= 0.0

    def test_talker_simulator_ceiling_is_stricter_than_zone_stimulus(self) -> None:
        # B15: the small talker simulator has its own, lower ceiling.
        talker = DEFAULT_OUTPUT_CEILINGS.ceiling_dbfs(OutputPath.TALKER_SIMULATOR)
        zone = DEFAULT_OUTPUT_CEILINGS.ceiling_dbfs(OutputPath.ZONE_STIMULUS)
        assert talker < zone

    def test_proposed_values(self) -> None:
        # Values proposed in the task 1.0 plan (Q1); change here only when Hiển decides.
        assert DEFAULT_OUTPUT_CEILINGS.ceiling_dbfs(OutputPath.ZONE_STIMULUS) == -12.0
        assert DEFAULT_OUTPUT_CEILINGS.ceiling_dbfs(OutputPath.G_TEST) == -20.0
        assert DEFAULT_OUTPUT_CEILINGS.ceiling_dbfs(OutputPath.TALKER_SIMULATOR) == -20.0
        assert MAX_TALKER_LEVEL_DBA_AT_1M == 85.0
        assert SILENCE_FLOOR_DBFS == -100.0


class TestValidation:
    @pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
    def test_non_finite_ceiling_is_rejected(self, bad: float) -> None:
        with pytest.raises(InvalidLevelError):
            OutputCeilings(zone_stimulus_dbfs=bad, talker_simulator_dbfs=-20.0, g_test_dbfs=-20.0)

    def test_ceiling_above_full_scale_is_rejected(self) -> None:
        with pytest.raises(InvalidLevelError):
            OutputCeilings(zone_stimulus_dbfs=-12.0, talker_simulator_dbfs=0.5, g_test_dbfs=-20.0)

    def test_ceiling_at_or_below_silence_floor_is_rejected(self) -> None:
        with pytest.raises(InvalidLevelError):
            OutputCeilings(
                zone_stimulus_dbfs=-12.0,
                talker_simulator_dbfs=-20.0,
                g_test_dbfs=SILENCE_FLOOR_DBFS,
            )

    def test_invalid_level_error_is_a_safety_error_and_value_error(self) -> None:
        assert issubclass(InvalidLevelError, SafetyError)
        assert issubclass(InvalidLevelError, ValueError)


class TestTalkerCalibration:
    def test_calibration_tightens_talker_ceiling_when_acoustic_limit_is_lower(self) -> None:
        # 0 dBFS gives 110 dBA at 1 m -> 85 dBA is reached at -25 dBFS, below the -20 dBFS ceiling.
        ceilings = DEFAULT_OUTPUT_CEILINGS.with_talker_sensitivity(110.0)
        assert ceilings.ceiling_dbfs(OutputPath.TALKER_SIMULATOR) == -25.0

    def test_calibration_never_loosens_talker_ceiling(self) -> None:
        # 0 dBFS gives 95 dBA at 1 m -> 85 dBA at -10 dBFS; the -20 dBFS ceiling stays.
        ceilings = DEFAULT_OUTPUT_CEILINGS.with_talker_sensitivity(95.0)
        assert ceilings.ceiling_dbfs(OutputPath.TALKER_SIMULATOR) == -20.0

    def test_calibration_leaves_other_paths_unchanged(self) -> None:
        ceilings = DEFAULT_OUTPUT_CEILINGS.with_talker_sensitivity(110.0)
        for path in (OutputPath.ZONE_STIMULUS, OutputPath.G_TEST):
            assert ceilings.ceiling_dbfs(path) == DEFAULT_OUTPUT_CEILINGS.ceiling_dbfs(path)

    def test_non_finite_sensitivity_is_rejected(self) -> None:
        with pytest.raises(InvalidLevelError):
            DEFAULT_OUTPUT_CEILINGS.with_talker_sensitivity(math.nan)

    def test_sensitivity_so_high_that_no_level_is_safe_is_rejected(self) -> None:
        # 85 dBA at 1 m would need a level at or below the silence floor.
        with pytest.raises(InvalidLevelError, match="sensitivity"):
            DEFAULT_OUTPUT_CEILINGS.with_talker_sensitivity(MAX_TALKER_LEVEL_DBA_AT_1M + 100.0)
