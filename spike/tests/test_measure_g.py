"""End-to-end test of measure-g (electrical G test path) on the simulated bench."""

import dataclasses
from datetime import datetime
from pathlib import Path

import pytest

from bench.config import BenchConfig, ConfigError
from bench.measure_g import g_report, measure_g
from bench.simulate import G_PATH_LATENCY_S, SimulatedBench
from clarivo.application import SafetyGuard
from tests.bench_fixtures import ScriptedOperator, short_config

FS_HZ = 48_000.0
STARTED = datetime(2026, 12, 3, 11, 0)


def _run(config: BenchConfig, bench: SimulatedBench, guard: SafetyGuard, out_dir: Path):  # type: ignore[no-untyped-def]
    return measure_g(
        config,
        device=bench,
        operator=ScriptedOperator(answers=[True, True]),
        guard=guard,
        out_dir=out_dir,
        started=STARTED,
    )


def test_latency_and_g_match_on_a_consistent_bench(tmp_path: Path) -> None:
    guard = SafetyGuard()
    config = short_config(guard, tmp_path)
    bench = SimulatedBench(config, seed=2)
    result = _run(config, bench, guard, tmp_path)
    assert result is not None
    assert [run.crosspoint_delay_ms for run in result.runs] == [0.0, 10.0]
    for run in result.runs:
        # Task 1.1 delay accuracy: 0.1 sample.
        assert run.latency_ms == pytest.approx(G_PATH_LATENCY_S * 1e3, abs=0.1 / FS_HZ * 1e3)
        # The simulator uses the same gain formula as the check, so the magnitude agreement here
        # only shows the chain adds no error; the real check is the 1 dB typo test below.
        # The simulated path is exactly the configured gain and delay; what remains is the
        # residual of the delay estimate and the -80 dBFS noise: at most 0.008 dB and 0.08° over
        # seeds 0-2 with 1 s and 5 s sweeps. 0.05 dB and 0.5° keep a 6x margin.
        assert run.max_magnitude_deviation_db < 0.05
        assert run.max_phase_deviation_deg < 0.5
        # Decision task-1.3 Q7: common_latency_ms = branch latency + the MXA920 -> Tesira Dante
        # latency set in Dante Controller (1 ms in the example).
        assert run.common_latency_ms == pytest.approx(run.latency_ms + 1.0)
    assert result.passed
    assert (tmp_path / "g_delay10ms.npz").exists()
    report = g_report(result, settings=config.g_test, started=STARTED)  # type: ignore[arg-type]
    assert "**ĐẠT**" in report
    assert "common_latency_ms" in report
    assert "PENDING" not in report and "chờ anh chốt" not in report


def test_a_wrong_level_in_the_settings_fails(tmp_path: Path) -> None:
    # The bench is built from the true settings; the operator typed the crosspoint 1 dB off.
    guard = SafetyGuard()
    config = short_config(guard, tmp_path)
    bench = SimulatedBench(config, seed=2)
    assert config.g_test is not None
    typed = dataclasses.replace(
        config,
        g_test=dataclasses.replace(
            config.g_test, crosspoint_level_db=config.g_test.crosspoint_level_db - 1.0
        ),
    )
    result = _run(typed, bench, guard, tmp_path)
    assert result is not None
    assert all(
        run.max_magnitude_deviation_db == pytest.approx(1.0, abs=0.05) for run in result.runs
    )
    assert not result.passed
    assert "**KHÔNG ĐẠT**" in g_report(result, settings=typed.g_test, started=STARTED)  # type: ignore[arg-type]


def test_declining_plays_nothing(tmp_path: Path) -> None:
    guard = SafetyGuard()
    config = short_config(guard, tmp_path)
    bench = SimulatedBench(config)
    operator = ScriptedOperator(answers=[False])
    result = measure_g(
        config, device=bench, operator=operator, guard=guard, out_dir=tmp_path, started=STARTED
    )
    assert result is None
    assert bench.runs == 0
    assert "-30.0 dBFS" in operator.questions[0]


def test_needs_a_g_test_section(tmp_path: Path) -> None:
    guard = SafetyGuard()
    config = dataclasses.replace(short_config(guard, tmp_path), g_test=None)
    with pytest.raises(ConfigError, match="g_test"):
        _run(config, SimulatedBench(config), guard, tmp_path)
