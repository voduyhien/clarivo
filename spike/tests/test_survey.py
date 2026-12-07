"""End-to-end tests of the MXA920 survey (task 1.4) on the simulated bench.

The simulated room is known exactly, so each test installs a change with a known answer and
checks that the analysis finds it, and nothing else.
"""

import dataclasses
import json
import math
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

from bench.config import BenchConfig, ConfigError, SurveyScenario
from bench.devices import EmergencyStoppedError
from bench.runs_io import SurveyFilesError, load_survey
from bench.simulate import RoomCondition, SimulatedBench
from bench.survey import run_survey
from bench.survey_analysis import (
    REPEATABILITY_LIMIT_DB,
    SurveyAnalysis,
    analyse_survey,
    proposed_budget_db,
    scenario_runs,
)
from bench.survey_report import survey_report
from clarivo.application import SafetyGuard
from tests.bench_fixtures import ScriptedOperator, short_config

STARTED = datetime(2026, 12, 4, 9, 0)
BAND_HZ = (200.0, 8_000.0)


def _scenario(name: str, *, level_dbfs: float = -20.0, in_budget: bool = True) -> SurveyScenario:
    return SurveyScenario(
        name=name,
        instruction=f"set up {name}",
        level_dbfs=level_dbfs,
        n_repeats=2,
        in_budget=in_budget,
    )


def _config(guard: SafetyGuard, out_dir: Path, *scenarios: SurveyScenario) -> BenchConfig:
    return dataclasses.replace(short_config(guard, out_dir), survey=scenarios)


def _survey(
    tmp_path: Path,
    *scenarios: SurveyScenario,
    distortion: float = 0.0,
    **conditions: RoomCondition,
) -> SurveyAnalysis:
    guard = SafetyGuard()
    config = _config(guard, tmp_path, *scenarios)
    bench = SimulatedBench(config, seed=3, distortion=distortion, conditions=conditions)
    n_zones = len(config.zones)
    results = run_survey(
        config,
        device=bench,
        operator=ScriptedOperator(answers=[True] * n_zones * len(scenarios)),
        guard=guard,
        out_dir=tmp_path,
        started=STARTED,
    )
    return analyse_survey([scenario_runs(r.scenario, r.zones) for r in results], band_hz=BAND_HZ)


def _by_name(analysis: SurveyAnalysis, name: str):  # type: ignore[no-untyped-def]
    return next(s for s in analysis.scenarios if s.name == name)


# Noise-only bounds. The simulated noise is -80 dBFS RMS against paths at -20 dB re the
# -20 dBFS sweep. Over seeds 0-3 with 1 s sweeps (scratch run, unchanged room):
# - band spread and band change at most 0.005 dB; 0.05 dB keeps a 10x margin and is 10x below
#   the 0.5 dB repeatability criterion;
# - margin change at most 0.051 dB: the per-band minimum picks the noisiest bin, so it is
#   noisier than a band mean; 0.15 dB keeps a 3x margin.
NOISE_BOUND_DB = 0.05
MARGIN_NOISE_BOUND_DB = 0.15


def test_an_unchanged_room_shows_only_noise(tmp_path: Path) -> None:
    analysis = _survey(tmp_path, _scenario("ref"), _scenario("again"))
    for summary in analysis.scenarios:
        assert summary.repeat_third_max_db < NOISE_BOUND_DB
        assert summary.repeatable
        assert abs(summary.margin_change_max_db) < MARGIN_NOISE_BOUND_DB
    again = _by_name(analysis, "again")
    assert again.change_max_db is not None
    assert again.change_max_db < NOISE_BOUND_DB
    assert _by_name(analysis, "ref").change_max_db is None  # the reference itself


def test_a_lobe_gain_change_is_found_on_that_lobe_only(tmp_path: Path) -> None:
    analysis = _survey(
        tmp_path, _scenario("ref"), _scenario("l2"), l2=RoomCondition(lobe_gain_db={"L2": 1.0})
    )
    l2 = _by_name(analysis, "l2")
    for detail in l2.details:
        expected = 1.0 if detail.lobe == "L2" else 0.0
        assert detail.change_max_db == pytest.approx(expected, abs=NOISE_BOUND_DB)


def test_one_db_on_every_lobe_lowers_the_margin_by_one_db(tmp_path: Path) -> None:
    # With a uniform reference G, rho scales with the gain of every path: +1 dB on all of H is
    # exactly -1 dB of margin in every band (analytic answer).
    every = dict.fromkeys(("L1", "L2", "L3", "L4"), 1.0)
    analysis = _survey(
        tmp_path, _scenario("ref"), _scenario("up"), up=RoomCondition(lobe_gain_db=every)
    )
    up = _by_name(analysis, "up")
    np.testing.assert_allclose(up.margin_change_db, -1.0, atol=MARGIN_NOISE_BOUND_DB)
    assert up.margin_change_max_db == pytest.approx(-1.0, abs=MARGIN_NOISE_BOUND_DB)


def test_an_extra_reflection_changes_h_and_the_margin(tmp_path: Path) -> None:
    # A reflection at -6 dB re the direct sound, 2 ms later. The simulated reverberant tail
    # holds about 12 dB more energy than the direct sound, so band means move by at most
    # 0.48 dB; the per-band margin minimum, which sees the comb's peaks, moves by 0.9 dB (seed
    # 3). The test only asks for clear detection: 4x and 3x the noise-only bounds.
    door = RoomCondition(reflection_delay_s=2e-3, reflection_gain=0.5)
    analysis = _survey(tmp_path, _scenario("ref"), _scenario("door"), door=door)
    changed = _by_name(analysis, "door")
    assert changed.change_max_db is not None
    assert changed.change_max_db > 4 * NOISE_BOUND_DB
    assert abs(changed.margin_change_max_db) > 3 * MARGIN_NOISE_BOUND_DB


def test_people_walking_spoil_repeatability(tmp_path: Path) -> None:
    # A reflection as strong as the direct sound whose amplitude varies by +-1 from run to run:
    # spread P95 about 1.1 dB (seed 3), well above the 0.5 dB criterion.
    walking = RoomCondition(reflection_delay_s=3e-3, reflection_gain=1.0, reflection_jitter=1.0)
    analysis = _survey(tmp_path, _scenario("ref"), _scenario("walk"), walk=walking)
    ref, walk = _by_name(analysis, "ref"), _by_name(analysis, "walk")
    assert walk.repeat_third_p95_db > REPEATABILITY_LIMIT_DB
    assert not walk.repeatable
    assert ref.repeatable
    report = survey_report(analysis, started=STARTED)
    assert "KHÔNG ĐẠT" in report


def test_level_change_without_distortion_leaves_h_unchanged(tmp_path: Path) -> None:
    analysis = _survey(tmp_path, _scenario("ref"), _scenario("quiet", level_dbfs=-30.0))
    quiet = _by_name(analysis, "quiet")
    assert quiet.change_max_db is not None
    assert quiet.change_max_db < NOISE_BOUND_DB
    # 10 dB less stimulus, same noise: the peak-to-noise ratio falls by at least 10 dB. It
    # falls about 2 dB more because the PNR noise is broadband: near the sweep's band edges the
    # loopback noise exceeds the -60 dB regularisation (relative to the loopback's peak), and
    # 10 dB less stimulus lets it do so over more bins. Measured 11.9 dB; 9.5-13 dB accepted.
    drop_db = _by_name(analysis, "ref").pnr_median_db - quiet.pnr_median_db
    assert 9.5 < drop_db < 13.0


def test_level_change_with_a_compressing_loudspeaker_shows_the_compression(
    tmp_path: Path,
) -> None:
    # y = x + a·x³ on the zone drive: for a sine of amplitude A the fundamental is
    # A·(1 + 3/4·a·A²) (task 1.3 test). The sweep peak at the loudspeaker is the -20 dBFS peak
    # times nothing else (the simulated loopback is unity), so A = 0.1 at -20 dBFS and 0.0316 at
    # -30 dBFS. a = -10 gives -0.69 dB and -0.065 dB: a change of 0.62 dB between the levels.
    a = -10.0
    expected = 20 * math.log10(1 + 0.75 * a * 0.01) - 20 * math.log10(1 + 0.75 * a * 0.001)
    analysis = _survey(
        tmp_path, _scenario("ref"), _scenario("quiet", level_dbfs=-30.0), distortion=a
    )
    quiet = _by_name(analysis, "quiet")
    assert quiet.change_max_db == pytest.approx(abs(expected), abs=NOISE_BOUND_DB)


def test_budget_is_the_largest_in_budget_margin_change_rounded_up() -> None:
    assert proposed_budget_db([0.0, -0.3]) == 0.5
    assert proposed_budget_db([0.7, -1.2]) == 1.5
    assert proposed_budget_db([-1.0]) == 1.0
    assert proposed_budget_db([]) is None


def test_scenarios_outside_the_budget_do_not_count(tmp_path: Path) -> None:
    every = dict.fromkeys(("L1", "L2", "L3", "L4"), 3.0)
    analysis = _survey(
        tmp_path,
        _scenario("ref"),
        _scenario("intellimix", in_budget=False),
        intellimix=RoomCondition(lobe_gain_db=every),
    )
    assert analysis.budget_db == 0.5  # only the noise of "ref", rounded up
    report = survey_report(analysis, started=STARTED)
    assert "0.5 dB" in report
    assert "đề xuất" in report


def test_declining_stops_and_keeps_the_finished_scenarios(tmp_path: Path) -> None:
    guard = SafetyGuard()
    config = _config(guard, tmp_path, _scenario("ref"), _scenario("door"))
    bench = SimulatedBench(config)
    # Both zones of "ref", then no to the first zone of "door".
    operator = ScriptedOperator(answers=[True, True, False])
    results = run_survey(
        config, device=bench, operator=operator, guard=guard, out_dir=tmp_path, started=STARTED
    )
    assert [r.scenario.name for r in results] == ["ref"]
    assert bench.runs == 4  # 2 zones x 2 runs, nothing after the "no"
    assert (tmp_path / "ref" / "Z2_run2.npz").exists()
    assert not (tmp_path / "door").exists()


def test_each_scenario_instruction_is_shown_before_its_measurements(tmp_path: Path) -> None:
    class RecordingOperator(ScriptedOperator):
        questions_at_door: int = -1

        def wait(self, instruction: str) -> None:
            if "set up door" in instruction:
                self.questions_at_door = len(self.questions)
            super().wait(instruction)

    guard = SafetyGuard()
    config = _config(guard, tmp_path, _scenario("ref"), _scenario("door"))
    operator = RecordingOperator(answers=[True] * 4)
    run_survey(
        config,
        device=SimulatedBench(config),
        operator=operator,
        guard=guard,
        out_dir=tmp_path,
        started=STARTED,
    )
    # Both zones of "ref" were confirmed before the "door" instruction, none of "door".
    assert operator.questions_at_door == 2
    assert len(operator.questions) == 4


def test_estop_raises(tmp_path: Path) -> None:
    guard = SafetyGuard()
    config = _config(guard, tmp_path, _scenario("ref"))
    with pytest.raises(EmergencyStoppedError):
        run_survey(
            config,
            device=SimulatedBench(config),
            operator=ScriptedOperator(answers=[True, True], estop_after_polls=3),
            guard=guard,
            out_dir=tmp_path,
            started=STARTED,
        )
    assert guard.is_tripped()


def test_a_config_without_survey_is_refused(tmp_path: Path) -> None:
    guard = SafetyGuard()
    config = short_config(guard, tmp_path)
    config = dataclasses.replace(config, survey=None)
    with pytest.raises(ConfigError, match="survey"):
        run_survey(
            config,
            device=SimulatedBench(config),
            operator=ScriptedOperator(answers=[]),
            guard=guard,
            out_dir=tmp_path,
            started=STARTED,
        )


def test_report_rebuilt_from_the_files_equals_the_live_report(tmp_path: Path) -> None:
    guard = SafetyGuard()
    config = _config(guard, tmp_path, _scenario("ref"), _scenario("door"))
    door = RoomCondition(reflection_delay_s=2e-3, reflection_gain=0.5)
    results = run_survey(
        config,
        device=SimulatedBench(config, seed=1, conditions={"door": door}),
        operator=ScriptedOperator(answers=[True] * 4),
        guard=guard,
        out_dir=tmp_path,
        started=STARTED,
    )
    live_runs = [scenario_runs(r.scenario, r.zones) for r in results]
    live = survey_report(analyse_survey(live_runs, band_hz=BAND_HZ), started=STARTED)
    stored = load_survey(tmp_path)
    assert stored.started == STARTED
    # The sim has no noise events, so equal reports alone would not catch a column shift.
    for live_run, stored_run in zip(live_runs, stored.runs, strict=True):
        np.testing.assert_array_equal(live_run.peak_dbfs, stored_run.peak_dbfs)
        assert live_run.peak_dbfs.shape == (2, 4, 2)  # runs x lobes x zones
        assert np.all(live_run.peak_dbfs > -60.0)  # lobes, not the loopback or M23 columns
    rebuilt = survey_report(
        analyse_survey(stored.runs, band_hz=stored.report_band_hz), started=stored.started
    )
    assert rebuilt == live


def test_an_unfinished_scenario_is_left_out_of_the_rebuilt_report(tmp_path: Path) -> None:
    guard = SafetyGuard()
    config = _config(guard, tmp_path, _scenario("ref"), _scenario("door"))
    run_survey(
        config,
        device=SimulatedBench(config),
        operator=ScriptedOperator(answers=[True, True, True, False]),  # "door" Z2 declined
        guard=guard,
        out_dir=tmp_path,
        started=STARTED,
    )
    stored = load_survey(tmp_path)
    assert [r.name for r in stored.runs] == ["ref"]
    assert stored.incomplete == ("door",)


def test_loading_a_directory_without_a_survey_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SurveyFilesError, match=r"survey\.json"):
        load_survey(tmp_path)


def _stored_survey(tmp_path: Path) -> Path:
    guard = SafetyGuard()
    config = _config(guard, tmp_path, _scenario("ref"), _scenario("door"))
    run_survey(
        config,
        device=SimulatedBench(config),
        operator=ScriptedOperator(answers=[True] * 4),
        guard=guard,
        out_dir=tmp_path,
        started=STARTED,
    )
    return tmp_path


def _rewrite(path: Path, **changes: object) -> None:
    with np.load(path) as data:
        arrays = {key: data[key] for key in data.files}
    arrays.update(changes)
    np.savez(path, **arrays)


def test_permuted_channels_in_one_file_are_refused(tmp_path: Path) -> None:
    survey_dir = _stored_survey(tmp_path)
    path = survey_dir / "door" / "Z2_run1.npz"
    with np.load(path) as data:
        names = list(data["channel_names"])
    names[1], names[2] = names[2], names[1]
    _rewrite(path, channel_names=np.array(names))
    with pytest.raises(SurveyFilesError, match="channel"):
        load_survey(survey_dir)


def test_a_different_frequency_axis_is_refused(tmp_path: Path) -> None:
    survey_dir = _stored_survey(tmp_path)
    path = survey_dir / "ref" / "Z1_run2.npz"
    with np.load(path) as data:
        freqs = data["freqs_hz"] * 2.0  # same bin count, another sample rate
    _rewrite(path, freqs_hz=freqs)
    with pytest.raises(SurveyFilesError, match="freqs_hz"):
        load_survey(survey_dir)


def test_metadata_that_contradicts_the_file_name_is_refused(tmp_path: Path) -> None:
    survey_dir = _stored_survey(tmp_path)
    path = survey_dir / "ref" / "Z1_run1.npz"
    with np.load(path) as data:
        metadata = json.loads(str(data["metadata"]))
    metadata["zone"] = "Z2"
    _rewrite(path, metadata=json.dumps(metadata))
    with pytest.raises(SurveyFilesError, match="zone"):
        load_survey(survey_dir)


def test_a_file_without_pnr_is_refused(tmp_path: Path) -> None:
    survey_dir = _stored_survey(tmp_path)
    path = survey_dir / "ref" / "Z1_run1.npz"
    with np.load(path) as data:
        arrays = {key: data[key] for key in data.files if key != "pnr_db"}
    np.savez(path, **arrays)
    with pytest.raises(SurveyFilesError, match="pnr_db"):
        load_survey(survey_dir)


def test_a_zone_change_is_found_on_that_zone_only(tmp_path: Path) -> None:
    # Exercises the zone axis of H and the (lobe, zone) mapping of the details.
    analysis = _survey(
        tmp_path, _scenario("ref"), _scenario("z2"), z2=RoomCondition(zone_gain_db={"Z2": 1.0})
    )
    for detail in _by_name(analysis, "z2").details:
        expected = 1.0 if detail.zone == "Z2" else 0.0
        assert detail.change_max_db == pytest.approx(expected, abs=NOISE_BOUND_DB)


def test_a_louder_recording_is_reported_as_a_possible_noise_event(tmp_path: Path) -> None:
    # Same stimulus, recording peak 6 dB higher on one run: a noise event (bench, 2026-12-07).
    survey_dir = _stored_survey(tmp_path)
    path = survey_dir / "ref" / "Z1_run2.npz"
    with np.load(path) as data:
        names = list(data["channel_names"])
        peaks = data["peak_dbfs"].copy()
    peaks[1 + names.index("L2")] += 6.0  # column 0 is the loopback
    _rewrite(path, peak_dbfs=peaks)
    stored = load_survey(survey_dir)
    analysis = analyse_survey(stored.runs, band_hz=stored.report_band_hz)
    events = _by_name(analysis, "ref").noise_events
    assert [(e.lobe, e.zone, e.run) for e in events] == [("L2", "Z1", 2)]
    assert events[0].rise_db == pytest.approx(6.0, abs=0.01)  # the sim peaks agree within 0.01
    assert _by_name(analysis, "door").noise_events == ()
    report = survey_report(analysis, started=stored.started)
    assert "`ref`: L2 x Z1, lần 2: đỉnh bản ghi cao hơn các lần khác 6.0 dB" in report


def test_a_file_without_peak_is_refused(tmp_path: Path) -> None:
    survey_dir = _stored_survey(tmp_path)
    path = survey_dir / "ref" / "Z1_run1.npz"
    with np.load(path) as data:
        arrays = {key: data[key] for key in data.files if key != "peak_dbfs"}
    np.savez(path, **arrays)
    with pytest.raises(SurveyFilesError, match="peak_dbfs"):
        load_survey(survey_dir)


def test_a_lobe_without_signal_has_no_noise_events(tmp_path: Path) -> None:
    # An empty input: its IR is noise, so its recording peak says nothing about noise events
    # (same gate as the measure-h report).
    survey_dir = _stored_survey(tmp_path)
    for run in (1, 2):
        path = survey_dir / "ref" / f"Z1_run{run}.npz"
        with np.load(path) as data:
            names = list(data["channel_names"])
            pnr = data["pnr_db"].copy()
            peaks = data["peak_dbfs"].copy()
        pnr[names.index("L2")] = 13.0
        peaks[1 + names.index("L2")] = -101.0 if run == 1 else -95.0
        _rewrite(path, pnr_db=pnr, peak_dbfs=peaks)
    stored = load_survey(survey_dir)
    analysis = analyse_survey(stored.runs, band_hz=stored.report_band_hz)
    assert _by_name(analysis, "ref").noise_events == ()
