"""The ring-out procedure on the simulated loop (task 1.5)."""

import dataclasses
import itertools
import math
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

from bench.__main__ import EXIT_ABORTED, EXIT_ESTOP, EXIT_OK, main
from bench.config import parse_config
from bench.devices import EmergencyStoppedError
from bench.ringout import RingoutResult, master_levels, run_ringouts
from bench.ringout_report import (
    DETECTOR_EARLY_DB,
    GATE_FREQUENCY_OCTAVES,
    RingoutBench,
    detector_late_db,
    frequency_error_octaves,
    passes_gate,
    ringout_report,
    save_results,
)
from clarivo.application import SafetyGuard
from clarivo.application.feedback_detector import Detection, DetectionKind
from clarivo.model.ringout import RingPrediction
from clarivo.model.transfer_matrix import TransferMatrix
from tests.bench_fixtures import EXAMPLE, ScriptedOperator
from tests.ringout_fixtures import loop_and_h, small_ringout_config, small_ringout_data

LOBES = ("L1", "L2")
STEP_DB = 0.5  # [ringout] step_db of the example
ZONES = ("Z1",)


def _run(
    tmp_path: Path, operator: ScriptedOperator, *, gain_error_db: float = 0.0
) -> tuple[tuple[RingoutResult, ...], list[float | None], SafetyGuard]:
    guard = SafetyGuard()
    config = small_ringout_config(guard, tmp_path)
    assert config.ringout is not None
    loop, h = loop_and_h(config, gain_error_db=gain_error_db)
    results = run_ringouts(
        config.ringout, h=h, lobes=LOBES, zones=ZONES, rig=loop, operator=operator, guard=guard
    )
    return results, loop.master_history, guard


@pytest.fixture(scope="module")
def simulated(
    tmp_path_factory: pytest.TempPathFactory,
) -> tuple[tuple[RingoutResult, ...], list[float | None]]:
    # Every lobe, then each lobe alone; one confirmation to run and one to reset after each ring.
    results, history, _ = _run(tmp_path_factory.mktemp("ro"), ScriptedOperator(answers=[True] * 6))
    return results, history


def test_every_subset_rings_where_the_nyquist_prediction_says(
    simulated: tuple[tuple[RingoutResult, ...], list[float | None]],
) -> None:
    results, _ = simulated
    assert [r.open_lobes for r in results] == [LOBES, ("L1",), ("L2",)]
    for r in results:
        assert r.rang
        # The simulated loop is the model, so its true threshold is the Nyquist one; the trip lies
        # in the detector's interval around it (early: the 1x1 statistic, never binding on this
        # MIMO loop; late: two steps, see ringout_report).
        error_db = r.master_db - r.nyquist.master_db
        assert -DETECTOR_EARLY_DB <= error_db <= detector_late_db(STEP_DB)
        assert r.nyquist.master_db >= r.rho.master_db
        assert abs(frequency_error_octaves(r, r.nyquist)) <= GATE_FREQUENCY_OCTAVES


def test_the_master_is_muted_after_each_ring_and_never_above_the_cap(
    simulated: tuple[tuple[RingoutResult, ...], list[float | None]],
) -> None:
    results, history = simulated
    assert history[-1] is None
    levels = [level for level in history if level is not None]
    assert max(levels) <= max(r.rho.master_db for r in results) + 4.0 + 1e-9
    # The history is one muted run per ring-out: each starts with a mute, and the entry right
    # after the last level of a run is the mute that followed its trip.
    runs: list[list[float]] = []
    for entry in history:
        if entry is None:
            runs.append([])
        else:
            runs[-1].append(entry)
    rung = [run for run in runs if run]
    assert len(rung) == len(results)
    for run, r in zip(rung, results, strict=True):
        assert run[-1] == pytest.approx(r.master_db)
        assert all(b > a for a, b in itertools.pairwise(run))  # only ever raised


def test_a_loop_weaker_than_predicted_stops_at_the_cap(tmp_path: Path) -> None:
    # The real loop is 6 dB weaker than the model: it would ring 6 dB above the prediction, but
    # CL_Master stops at master* + 4 dB and the ring-out is recorded as "no ring".
    results, history, _ = _run(
        tmp_path, ScriptedOperator(answers=[True, False]), gain_error_db=-6.0
    )
    first = results[0]
    assert not first.rang
    assert first.master_db == pytest.approx(first.rho.master_db + 4.0)
    assert max(level for level in history if level is not None) <= first.master_db + 1e-9
    assert history[-1] is None
    assert not passes_gate(first, first.rho)


def test_declining_plays_nothing(tmp_path: Path) -> None:
    results, history, _ = _run(tmp_path, ScriptedOperator(answers=[False]))
    assert results == ()
    assert history == []


def test_declining_the_reset_stops_after_the_first_ring(tmp_path: Path) -> None:
    results, history, guard = _run(tmp_path, ScriptedOperator(answers=[True, False]))
    assert len(results) == 1
    assert results[0].rang
    assert history[-1] is None
    assert guard.is_tripped()  # left tripped: nothing else plays


def test_the_estop_key_mutes_and_raises(tmp_path: Path) -> None:
    guard = SafetyGuard()
    config = small_ringout_config(guard, tmp_path)
    assert config.ringout is not None
    loop, h = loop_and_h(config)
    operator = ScriptedOperator(answers=[True], estop_after_polls=300)
    with pytest.raises(EmergencyStoppedError):
        run_ringouts(
            config.ringout, h=h, lobes=LOBES, zones=ZONES, rig=loop, operator=operator, guard=guard
        )
    assert loop.master_history[-1] is None
    assert guard.trip_reason == "keyboard E-STOP"


class _FailingLoop:
    """A rig whose recording fails after a few blocks (a lost audio device)."""

    def __init__(self, loop: object, fail_after: int) -> None:
        self._loop = loop
        self._left = fail_after
        self.master_history = loop.master_history  # type: ignore[attr-defined]

    def __getattr__(self, name: str) -> object:
        return getattr(self._loop, name)

    def record(self, n_frames: int) -> object:
        self._left -= 1
        if self._left < 0:
            msg = "audio device lost"
            raise OSError(msg)
        return self._loop.record(n_frames)  # type: ignore[attr-defined]


def test_an_error_during_a_ring_out_mutes_and_propagates(tmp_path: Path) -> None:
    guard = SafetyGuard()
    config = small_ringout_config(guard, tmp_path)
    assert config.ringout is not None
    loop, h = loop_and_h(config)
    rig = _FailingLoop(loop, fail_after=400)
    with pytest.raises(OSError, match="audio device lost"):
        run_ringouts(
            config.ringout,
            h=h,
            lobes=LOBES,
            zones=ZONES,
            rig=rig,  # type: ignore[arg-type]
            operator=ScriptedOperator(answers=[True]),
            guard=guard,
        )
    assert loop.master_history[-1] is None
    assert any(level is not None for level in loop.master_history)


def test_a_prediction_above_the_absolute_limit_is_skipped(tmp_path: Path) -> None:
    # A limit of -20 dB is under every subset's starting level: nothing is asked, nothing plays.
    data = small_ringout_data(tmp_path)
    data["ringout"]["max_master_db"] = -20.0
    guard = SafetyGuard()
    config = parse_config(data, guard=guard)
    assert config.ringout is not None
    loop, h = loop_and_h(config)
    operator = ScriptedOperator(answers=[])
    results = run_ringouts(
        config.ringout, h=h, lobes=LOBES, zones=ZONES, rig=loop, operator=operator, guard=guard
    )
    assert results == ()
    assert loop.master_history == []
    assert any("giới hạn tuyệt đối" in line for line in operator.lines)


def test_the_absolute_limit_clips_the_cap(tmp_path: Path) -> None:
    config = small_ringout_config(SafetyGuard(), tmp_path)
    assert config.ringout is not None
    limited = dataclasses.replace(config.ringout, max_master_db=-3.0)
    assert master_levels(-5.0, limited)[-1] == pytest.approx(-3.0)


def test_a_subset_without_loop_gain_is_skipped(tmp_path: Path) -> None:
    # A silent room (H = 0): rho is 0 in the band, master* infinite; nothing is asked or played.
    guard = SafetyGuard()
    config = small_ringout_config(guard, tmp_path)
    assert config.ringout is not None
    loop, h = loop_and_h(config)
    silent = TransferMatrix(
        freqs_hz=h.freqs_hz,
        values=np.zeros_like(h.values),
        row_ids=h.row_ids,
        column_ids=h.column_ids,
    )
    operator = ScriptedOperator(answers=[])
    results = run_ringouts(
        config.ringout, h=silent, lobes=LOBES, zones=ZONES, rig=loop, operator=operator, guard=guard
    )
    assert results == ()
    assert loop.master_history == []
    assert any("không thể hú" in line for line in operator.lines)


def test_master_levels_run_from_the_start_offset_to_the_cap(tmp_path: Path) -> None:
    config = small_ringout_config(SafetyGuard(), tmp_path)
    assert config.ringout is not None
    levels = master_levels(-5.0, config.ringout)
    assert levels[0] == pytest.approx(-8.0)
    assert levels[-1] == pytest.approx(-1.0)
    assert all(b - a == pytest.approx(0.5) for a, b in itertools.pairwise(levels))


def _result(master_db: float, frequency_hz: float, *, rang: bool = True) -> RingoutResult:
    prediction = RingPrediction(master_db=-5.0, frequency_hz=1_000.0, open_lobes=())
    detection = Detection(DetectionKind.GROWING_PEAK, 0, frequency_hz, 8.0, -40.0)
    return RingoutResult(
        "uniform", ("L1",), prediction, prediction, rang, master_db, detection if rang else None
    )


@pytest.mark.parametrize(
    ("master_db", "frequency_hz", "rang", "expected"),
    [
        (-4.0, 1_000.0, True, True),
        (-3.0, 1_000.0, True, True),  # exactly 2 dB
        (-2.5, 1_000.0, True, False),
        (-4.0, 1_100.0, True, False),  # 0.14 octave
        (-4.0, math.nan, True, False),  # ceiling trip: no frequency
        (-1.0, 1_000.0, False, False),  # no ring
    ],
)
def test_gate_verdict(master_db: float, frequency_hz: float, rang: bool, expected: bool) -> None:
    result = _result(master_db, frequency_hz, rang=rang)
    assert passes_gate(result, result.rho) is expected


def test_report_and_results_file(tmp_path: Path) -> None:
    results = (_result(-4.0, 1_000.0), _result(-1.0, 1_000.0, rang=False))
    report = ringout_report(
        results, started=datetime(2026, 12, 7, 20, 0), bench=RingoutBench.SIMULATED, step_db=STEP_DB
    )
    assert "[-5.0; -3.1] dB" in report  # trip -4.0: [trip - 2 steps, trip + 0.9]
    assert "Vòng giả lập" in report
    assert "không hú tới -1.0 dB" in report
    assert "Đạt cổng: 1/2 theo \u03c1, 1/2 theo Nyquist." in report
    assert save_results(results, out_dir=tmp_path).exists()


def _config_file(tmp_path: Path) -> Path:
    """The example with 2 lobes, 1 zone and one small ring-out configuration."""
    text = EXAMPLE.read_text(encoding="utf-8")
    text = text[: text.index("[ringout]")]
    text = text.replace('"L3" = 13\n', "").replace('"L4" = 14\n', "")
    text = text.replace('names = ["Z1", "Z2"]', 'names = ["Z1"]')
    text = text.replace('output_dir = "~/ClarivoBench"', f'output_dir = "{tmp_path.as_posix()}"')
    text += """
[ringout]
common_latency_ms = 6.0
band_hz = [50.0, 12000.0]
start_offset_db = 3.0
step_db = 0.5
dwell_s = 3.0
max_overshoot_db = 4.0
max_master_db = 12.0
n_worst_subsets = 0

[[ringout.config]]
name = "uniform"
levels_db = [[0.0, "off"]]
"""
    path = tmp_path / "bench.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_ringout_runs_end_to_end_and_writes_the_validation_report(tmp_path: Path) -> None:
    code = main(
        ["ringout", "--config", str(_config_file(tmp_path)), "--simulate"],
        operator=ScriptedOperator(answers=[True, True]),
    )
    assert code == EXIT_OK
    (run_dir,) = [p for p in tmp_path.iterdir() if p.is_dir()]
    assert run_dir.name.endswith("-ringout-sim")
    (report,) = run_dir.glob("validation-*.md")
    assert "Kiểm chứng ngưỡng hú" in report.read_text(encoding="utf-8")
    assert (run_dir / "ringout.json").exists()


def test_ringout_on_real_hardware_is_refused_for_now(tmp_path: Path) -> None:
    operator = ScriptedOperator(answers=[])
    assert main(["ringout", "--config", str(_config_file(tmp_path))], operator=operator) == (
        EXIT_ABORTED
    )
    assert any("VERIFIED" in line for line in operator.lines)


def test_ringout_without_a_ringout_section_is_refused(tmp_path: Path) -> None:
    text = EXAMPLE.read_text(encoding="utf-8")
    text = text[: text.index("[ringout]")]
    path = tmp_path / "bench.toml"
    path.write_text(text, encoding="utf-8")
    operator = ScriptedOperator(answers=[])
    assert main(["ringout", "--config", str(path), "--simulate"], operator=operator) == (
        EXIT_ABORTED
    )


def test_an_error_in_the_cli_trips_and_shows_the_safe_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        msg = "boom"
        raise RuntimeError(msg)

    monkeypatch.setattr("bench.__main__.run_ringouts", broken)
    operator = ScriptedOperator(answers=[])
    with pytest.raises(RuntimeError, match="boom"):
        main(["ringout", "--config", str(_config_file(tmp_path)), "--simulate"], operator=operator)
    assert any("LỖI: boom" in line for line in operator.lines)


def test_ringout_estop_exits_with_its_code(tmp_path: Path) -> None:
    operator = ScriptedOperator(answers=[True], estop_after_polls=100)
    code = main(
        ["ringout", "--config", str(_config_file(tmp_path)), "--simulate"], operator=operator
    )
    assert code == EXIT_ESTOP
