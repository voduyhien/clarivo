"""Tests for the bench configuration (task 1.3)."""

import tomllib
from pathlib import Path
from typing import Any

import pytest

from bench.config import ConfigError, load_config, parse_config
from clarivo.application import SafetyGuard
from clarivo.application.errors import LevelAboveCeilingError

EXAMPLE = Path(__file__).resolve().parents[1] / "bench.example.toml"


def _data() -> dict[str, Any]:
    with EXAMPLE.open("rb") as f:
        return tomllib.load(f)


class TestExample:
    def test_example_loads(self) -> None:
        config = load_config(EXAMPLE, guard=SafetyGuard())
        assert config.fs_hz == 48_000.0
        assert [lobe.name for lobe in config.lobes] == ["L1", "L2", "L3", "L4"]
        assert config.zones == ("Z1", "Z2")
        assert config.n_repeats == 3
        assert config.g_test is not None
        assert config.g_test.crosspoint_delays_ms == (0.0, 10.0)

    def test_channels_are_zero_based_inside(self) -> None:
        config = load_config(EXAMPLE, guard=SafetyGuard())
        assert config.stimulus_output == 0
        assert config.loopback_input == 0
        assert config.lobes[0].input == 10

    def test_output_dir_expands_home(self) -> None:
        config = load_config(EXAMPLE, guard=SafetyGuard())
        assert "~" not in str(config.output_dir)

    def test_g_test_section_is_optional(self) -> None:
        data = _data()
        del data["g_test"]
        assert parse_config(data, guard=SafetyGuard()).g_test is None


class TestValidation:
    def test_duplicate_input_channel_is_refused(self) -> None:
        data = _data()
        data["lobes"]["L2"] = 2  # same as m23_input
        with pytest.raises(ConfigError, match="more than once"):
            parse_config(data, guard=SafetyGuard())

    def test_more_than_64_recorded_channels_is_refused(self) -> None:
        # lobes + loopback + M23 <= 64 (docs/spec/tesira-template.md §1).
        data = _data()
        data["lobes"] = {f"L{k}": k + 10 for k in range(63)}
        with pytest.raises(ConfigError, match="64"):
            parse_config(data, guard=SafetyGuard())

    def test_channel_out_of_range_is_refused(self) -> None:
        data = _data()
        data["channels"]["m23_input"] = 0
        with pytest.raises(ConfigError, match="m23_input"):
            parse_config(data, guard=SafetyGuard())

    def test_level_above_ceiling_is_refused_at_load(self) -> None:
        data = _data()
        data["levels"]["zone_stimulus_dbfs"] = -6.0
        with pytest.raises(LevelAboveCeilingError):
            parse_config(data, guard=SafetyGuard())

    def test_g_test_level_above_ceiling_is_refused(self) -> None:
        data = _data()
        data["levels"]["g_test_dbfs"] = -12.0
        with pytest.raises(LevelAboveCeilingError):
            parse_config(data, guard=SafetyGuard())

    def test_missing_key_names_the_key(self) -> None:
        data = _data()
        del data["sweep"]["duration_s"]
        with pytest.raises(ConfigError, match="duration_s"):
            parse_config(data, guard=SafetyGuard())

    def test_unknown_g_test_lobe_is_refused(self) -> None:
        data = _data()
        data["g_test"]["lobe"] = "L9"
        with pytest.raises(ConfigError, match="L9"):
            parse_config(data, guard=SafetyGuard())

    def test_fewer_than_two_repeats_is_refused(self) -> None:
        data = _data()
        data["measurement"]["n_repeats"] = 1
        with pytest.raises(ConfigError, match="n_repeats"):
            parse_config(data, guard=SafetyGuard())

    def test_invalid_sweep_is_refused(self) -> None:
        data = _data()
        data["sweep"]["f_end_hz"] = 30_000.0  # above Nyquist at 48 kHz
        with pytest.raises(ConfigError, match="sweep"):
            parse_config(data, guard=SafetyGuard())

    def test_wrong_type_is_refused(self) -> None:
        data = _data()
        data["device"]["fs_hz"] = "48k"
        with pytest.raises(ConfigError, match="fs_hz"):
            parse_config(data, guard=SafetyGuard())

    def test_negative_crosspoint_delay_is_refused(self) -> None:
        data = _data()
        data["g_test"]["crosspoint_delays_ms"] = [-1.0]
        with pytest.raises(ConfigError, match="delay"):
            parse_config(data, guard=SafetyGuard())


class TestCrossChecks:
    def test_g_test_branch_gain_above_limit_is_refused(self) -> None:
        # input 0 + crosspoint -6 + master 0 + zone 0 = -6 dB in the example; +10 dB input -> +4.
        data = _data()
        data["g_test"]["input_gain_db"] = 10.0
        with pytest.raises(ConfigError, match="branch gain"):
            parse_config(data, guard=SafetyGuard())

    def test_report_band_outside_the_sweep_is_refused(self) -> None:
        data = _data()
        data["measurement"]["report_band_hz"] = [10.0, 8_000.0]
        with pytest.raises(ConfigError, match="sweep band"):
            parse_config(data, guard=SafetyGuard())

    def test_compare_band_outside_the_sweep_is_refused(self) -> None:
        data = _data()
        data["g_test"]["compare_band_hz"] = [125.0, 22_000.0]
        with pytest.raises(ConfigError, match="sweep band"):
            parse_config(data, guard=SafetyGuard())

    def test_block_frames_must_be_positive(self) -> None:
        data = _data()
        data["device"]["block_frames"] = 0
        with pytest.raises(ConfigError, match="block_frames"):
            parse_config(data, guard=SafetyGuard())

    def test_noise_window_must_follow_the_room_decay(self) -> None:
        # 5 s sweep + 3 s tail: linear IR 5.83 s, so a 3 s noise window would start at 2.83 s,
        # before the 3 s room decay ends.
        data = _data()
        data["measurement"]["noise_window_s"] = 3.0
        with pytest.raises(ConfigError, match="noise window"):
            parse_config(data, guard=SafetyGuard())

    def test_dante_latency_is_read_in_seconds(self) -> None:
        assert parse_config(_data(), guard=SafetyGuard()).dante_latency_s == pytest.approx(0.001)


def test_mxa_dante_latency_is_read_in_ms() -> None:
    config = parse_config(_data(), guard=SafetyGuard())
    assert config.g_test is not None
    assert config.g_test.mxa_dante_latency_ms == pytest.approx(1.0)


def test_mxa_dante_latency_must_be_positive() -> None:
    data = _data()
    data["g_test"]["mxa_dante_latency_ms"] = 0.0
    with pytest.raises(ConfigError, match="mxa_dante_latency_ms"):
        parse_config(data, guard=SafetyGuard())


class TestSurvey:
    def test_example_scenarios_load(self) -> None:
        config = parse_config(_data(), guard=SafetyGuard())
        assert config.survey is not None
        names = [s.name for s in config.survey]
        assert names == ["ref", "intellimix_on", "people_walking", "door_open", "level_minus_10"]
        ref, _, walking, _, quiet = config.survey
        assert ref.n_repeats == config.n_repeats  # default from [measurement]
        assert walking.n_repeats == 5
        assert ref.level_dbfs == config.zone_stimulus_dbfs
        assert quiet.level_dbfs == pytest.approx(config.zone_stimulus_dbfs - 10.0)
        assert [s.in_budget for s in config.survey] == [True, False, True, True, False]
        assert "IntelliMix" in ref.instruction

    def test_survey_section_is_optional(self) -> None:
        data = _data()
        del data["survey"]
        assert parse_config(data, guard=SafetyGuard()).survey is None

    def test_positive_level_offset_is_refused(self) -> None:
        # The guard authorised zone_stimulus_dbfs; a scenario may only play below it.
        data = _data()
        data["survey"]["scenario"][1]["level_offset_db"] = 1.0
        with pytest.raises(ConfigError, match="level_offset_db"):
            parse_config(data, guard=SafetyGuard())

    def test_duplicate_scenario_name_is_refused(self) -> None:
        data = _data()
        data["survey"]["scenario"][1]["name"] = "ref"
        with pytest.raises(ConfigError, match="unique"):
            parse_config(data, guard=SafetyGuard())

    def test_scenario_name_must_be_a_plain_word(self) -> None:
        # It names a directory and is joined to the zone in the device route with "@".
        data = _data()
        data["survey"]["scenario"][1]["name"] = "door@open"
        with pytest.raises(ConfigError, match="name"):
            parse_config(data, guard=SafetyGuard())

    def test_too_few_repeats_is_refused(self) -> None:
        data = _data()
        data["survey"]["scenario"][2]["n_repeats"] = 1
        with pytest.raises(ConfigError, match="n_repeats"):
            parse_config(data, guard=SafetyGuard())

    def test_empty_scenario_list_is_refused(self) -> None:
        data = _data()
        data["survey"]["scenario"] = []
        with pytest.raises(ConfigError, match="scenario"):
            parse_config(data, guard=SafetyGuard())

    def test_every_scenario_level_is_authorised_by_the_guard(self) -> None:
        guard = SafetyGuard()
        calls: list[float] = []
        original = guard.authorise_level

        def spy(path: object, level_dbfs: float) -> float:
            calls.append(level_dbfs)
            return original(path, level_dbfs)  # type: ignore[arg-type]

        guard.authorise_level = spy  # type: ignore[method-assign]
        parse_config(_data(), guard=guard)
        assert -30.0 in calls  # level_minus_10 = -20 - 10

    def test_in_budget_must_be_a_boolean(self) -> None:
        data = _data()
        data["survey"]["scenario"][0]["in_budget"] = "yes"
        with pytest.raises(ConfigError, match="in_budget"):
            parse_config(data, guard=SafetyGuard())


SCARLETT = Path(__file__).resolve().parents[1] / "bench.scarlett.example.toml"


class TestScarlettDryRun:
    """The dry-run profile: Scarlett 18i20 + M23 + one loudspeaker, no Tesira, no Dante."""

    def test_scarlett_example_loads(self) -> None:
        config = load_config(SCARLETT, guard=SafetyGuard())
        assert config.device_name == "Scarlett 18i20"
        assert config.dante_latency_s == 0.0
        assert config.block_frames == 512
        assert config.zones == ("Z1",)
        assert [lobe.name for lobe in config.lobes] == ["L1"]
        assert config.g_test is None
        assert config.g_tap_input is None
        assert config.survey is not None
        assert "intellimix_on" not in [s.name for s in config.survey]

    def test_zero_dante_latency_means_no_dante(self) -> None:
        data = _data()
        data["device"]["dante_latency_ms"] = 0.0
        assert parse_config(data, guard=SafetyGuard()).dante_latency_s == 0.0

    def test_negative_dante_latency_is_refused(self) -> None:
        data = _data()
        data["device"]["dante_latency_ms"] = -1.0
        with pytest.raises(ConfigError, match="dante_latency_ms"):
            parse_config(data, guard=SafetyGuard())


class TestRingout:
    """The [ringout] section (task 1.5)."""

    def test_example_ringout_loads(self) -> None:
        config = load_config(EXAMPLE, guard=SafetyGuard())
        ringout = config.ringout
        assert ringout is not None
        assert [c.name for c in ringout.configs] == ["uniform", "mix_minus", "mix_minus_delay"]
        assert ringout.step_db == 0.5
        assert ringout.start_offset_db == 10.0
        mix_minus = ringout.configs[1]
        # Rows are zones, columns lobes; "off" leaves the crosspoint out.
        assert ("Z1", "L1") in mix_minus.crosspoints
        assert ("Z1", "L4") not in mix_minus.crosspoints
        delayed = ringout.configs[2]
        assert delayed.crosspoints[("Z1", "L1")] == (0.0, 10.0)

    def test_ringout_section_is_optional(self) -> None:
        data = _data()
        del data["ringout"]
        assert parse_config(data, guard=SafetyGuard()).ringout is None

    def test_matrix_shape_must_match_zones_and_lobes(self) -> None:
        data = _data()
        data["ringout"]["config"][0]["levels_db"] = [[0.0, 0.0]]
        with pytest.raises(ConfigError, match="zones x lobes"):
            parse_config(data, guard=SafetyGuard())

    def test_a_config_with_every_crosspoint_off_is_refused(self) -> None:
        data = _data()
        data["ringout"]["config"][0]["levels_db"] = [["off"] * 4, ["off"] * 4]
        with pytest.raises(ConfigError, match="no crosspoint"):
            parse_config(data, guard=SafetyGuard())

    @pytest.mark.parametrize(
        ("key", "value", "match"),
        [
            ("step_db", 3.5, "step_db"),
            ("step_db", 0.0, "step_db"),
            ("max_overshoot_db", 4.5, "max_overshoot_db"),
            ("start_offset_db", 0.0, "start_offset_db"),
            ("dwell_s", 0.0, "dwell_s"),
            ("n_worst_subsets", -1, "n_worst_subsets"),
            ("max_master_db", 12.5, "max_master_db"),
        ],
    )
    def test_unsafe_procedure_settings_are_refused(
        self, key: str, value: float, match: str
    ) -> None:
        data = _data()
        data["ringout"][key] = value
        with pytest.raises(ConfigError, match=match):
            parse_config(data, guard=SafetyGuard())

    def test_duplicate_config_name_is_refused(self) -> None:
        data = _data()
        data["ringout"]["config"][1]["name"] = "uniform"
        with pytest.raises(ConfigError, match="unique"):
            parse_config(data, guard=SafetyGuard())

    def test_negative_delay_is_refused(self) -> None:
        data = _data()
        data["ringout"]["config"][2]["delays_ms"][0][0] = -1.0
        with pytest.raises(ConfigError, match="delay"):
            parse_config(data, guard=SafetyGuard())
