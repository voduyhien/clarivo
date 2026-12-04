"""End-to-end test of measure-h on the simulated bench (task 1.3)."""

import json
import math
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
import scipy.io.wavfile

from bench.devices import EmergencyStoppedError
from bench.measure_h import ZoneResult, measure_h, measure_zones
from bench.report import h_report
from bench.simulate import LOOPBACK_DELAY_S, RoomCondition, SimulatedBench
from clarivo.application import SafetyGuard
from clarivo.dsp.bands import band_levels_db, third_octave_bands
from tests.bench_fixtures import ScriptedOperator, short_config

FS_HZ = 48_000.0
STARTED = datetime(2026, 12, 3, 10, 0)


@pytest.fixture(scope="module")
def measured(
    tmp_path_factory: pytest.TempPathFactory,
) -> tuple[tuple[ZoneResult, ...], SimulatedBench, Path]:
    out_dir = tmp_path_factory.mktemp("bench")
    guard = SafetyGuard()
    config = short_config(guard, out_dir)
    bench = SimulatedBench(config, seed=5)
    results = measure_h(
        config,
        device=bench,
        operator=ScriptedOperator(answers=[True, True]),
        guard=guard,
        out_dir=out_dir,
        started=STARTED,
    )
    assert results is not None
    return results, bench, out_dir


def test_every_zone_is_measured_n_times(
    measured: tuple[tuple[ZoneResult, ...], SimulatedBench, Path],
) -> None:
    results, bench, _ = measured
    assert [zone.zone for zone in results] == ["Z1", "Z2"]
    assert all(len(zone.runs) == 3 for zone in results)
    assert bench.runs == 6


def test_delays_match_the_simulated_paths(
    measured: tuple[tuple[ZoneResult, ...], SimulatedBench, Path],
) -> None:
    # Task 1.1 accuracy, 0.1 sample, holds on the full chain too.
    results, bench, _ = measured
    for zone in results:
        for run in zone.runs:
            for k, name in enumerate(run.channel_names):
                expected = bench.acoustic_delay_s(zone.zone, name)
                assert run.delay_s[k] == pytest.approx(expected, abs=0.1 / FS_HZ)
            assert run.loopback_delay_s == pytest.approx(LOOPBACK_DELAY_S, abs=0.1 / FS_HZ)


def test_h_matches_the_simulated_path_in_third_octaves(
    measured: tuple[tuple[ZoneResult, ...], SimulatedBench, Path],
) -> None:
    # The true IR is zero-padded to the measured IR length so both band means use the same bins
    # (a band mean over a different bin grid of a comb-like response differs by up to 0.12 dB).
    # On the same grid the worst deviation over all runs and channels is 0.004 dB (the -80 dBFS
    # noise in the weakest bands); 0.05 dB keeps a 10x margin.
    results, bench, _ = measured
    bands = third_octave_bands(200.0, 8_000.0)
    for zone in results:
        for run in zone.runs:
            n = 2 * (run.freqs_hz.size - 1)  # the recording length (even)
            for k, name in enumerate(run.channel_names):
                true_values = np.fft.rfft(bench.acoustic_ir(zone.zone, name), n=n)
                expected = band_levels_db(true_values.astype(np.complex128), run.freqs_hz, bands)
                got = band_levels_db(run.values[:, k], run.freqs_hz, bands)
                np.testing.assert_allclose(got, expected, atol=0.05)


def test_files_are_written_and_readable(
    measured: tuple[tuple[ZoneResult, ...], SimulatedBench, Path],
) -> None:
    results, _, out_dir = measured
    fs, ir = scipy.io.wavfile.read(out_dir / "Z2_run3.wav")
    assert fs == 48_000
    assert ir.dtype == np.float32
    assert ir.shape[1] == 5  # M23 + 4 lobes
    with np.load(out_dir / "Z2_run3.npz") as data:
        assert list(data["channel_names"]) == ["M23", "L1", "L2", "L3", "L4"]
        np.testing.assert_allclose(data["values"], results[1].runs[2].values)
        assert '"meas_in_gain_db": 40.0' in str(data["metadata"])


def test_report_lists_every_channel_and_the_round_trip(
    measured: tuple[tuple[ZoneResult, ...], SimulatedBench, Path],
) -> None:
    results, _, out_dir = measured
    report = h_report(results, config=short_config(SafetyGuard(), out_dir), started=STARTED)
    assert "Loopback khứ hồi DVS → Tesira → DVS: 3.207 ms" in report
    assert report.count("| L3 |") == 2
    assert "## Zone Z2" in report
    assert "cắt ngọn" not in report


def test_declining_plays_nothing(tmp_path: Path) -> None:
    guard = SafetyGuard()
    config = short_config(guard, tmp_path)
    bench = SimulatedBench(config)
    operator = ScriptedOperator(answers=[False])
    result = measure_h(
        config, device=bench, operator=operator, guard=guard, out_dir=tmp_path, started=STARTED
    )
    assert result is None
    assert bench.runs == 0
    assert "-20.0 dBFS" in operator.questions[0]


def test_estop_stops_the_measurement(tmp_path: Path) -> None:
    guard = SafetyGuard()
    config = short_config(guard, tmp_path)
    bench = SimulatedBench(config)
    with pytest.raises(EmergencyStoppedError, match="keyboard"):
        measure_h(
            config,
            device=bench,
            operator=ScriptedOperator(answers=[True], estop_after_polls=10),
            guard=guard,
            out_dir=tmp_path,
            started=STARTED,
        )
    assert guard.is_tripped()
    assert bench.runs == 1
    assert not list(tmp_path.glob("*.npz"))


def test_harmonics_stay_out_of_h(tmp_path: Path) -> None:
    # Loudspeaker y = x + a·x³ with a = 10 at the -20 dBFS peak A = 0.1: the 3rd harmonic is
    # a·A²/4 = -32 dB below the fundamental, and the fundamental itself rises by
    # 20·log10(1 + 3/4·a·A²) = 0.63 dB (sin³ = 3/4·sin - 1/4·sin 3). If the harmonic cut works, H
    # is the room path plus exactly that rise. Measured worst residual over all runs and channels:
    # 0.016 dB with this 1 s sweep (0.004 dB with 5 s); 0.05 dB keeps a 3x margin.
    a = 10.0
    peak = 0.1
    guard = SafetyGuard()
    config = short_config(guard, tmp_path)
    bench = SimulatedBench(config, seed=1, distortion=a)
    results = measure_h(
        config,
        device=bench,
        operator=ScriptedOperator(answers=[True, True]),
        guard=guard,
        out_dir=tmp_path,
        started=STARTED,
    )
    assert results is not None
    rise_db = 20 * np.log10(1 + 0.75 * a * peak**2)
    bands = third_octave_bands(200.0, 8_000.0)
    for zone in results:
        for run in zone.runs:
            n = 2 * (run.freqs_hz.size - 1)
            for k, name in enumerate(run.channel_names):
                true_values = np.fft.rfft(bench.acoustic_ir(zone.zone, name), n=n)
                expected = band_levels_db(true_values.astype(np.complex128), run.freqs_hz, bands)
                got = band_levels_db(run.values[:, k], run.freqs_hz, bands)
                np.testing.assert_allclose(got, expected + rise_db, atol=0.05)


def test_measure_zones_passes_scenario_level_and_repeats(tmp_path: Path) -> None:
    guard = SafetyGuard()
    config = short_config(guard, tmp_path)
    # +6.02 dB (amplitude x 2) on L1 in scenario "up": seen only if the route carries the scenario.
    bench = SimulatedBench(
        config, conditions={"up": RoomCondition(lobe_gain_db={"L1": 20 * math.log10(2.0)})}
    )
    results = measure_zones(
        config,
        level_dbfs=-30.0,
        n_repeats=2,
        scenario="up",
        device=bench,
        operator=ScriptedOperator(answers=[True, True]),
        guard=guard,
        out_dir=tmp_path,
        started=STARTED,
    )
    assert results is not None
    assert [len(zone.runs) for zone in results] == [2, 2]
    with np.load(tmp_path / "Z1_run2.npz") as data:
        metadata = json.loads(str(data["metadata"]))
    assert metadata["scenario"] == "up"
    assert metadata["stimulus_dbfs"] == -30.0
    run = results[0].runs[0]
    l1 = run.channel_names.index("L1")
    bands = third_octave_bands(200.0, 8_000.0)
    n = 2 * (run.freqs_hz.size - 1)
    true_values = np.fft.rfft(bench.acoustic_ir("Z1", "L1"), n=n).astype(np.complex128)
    # H is measured against the loopback, so the level does not change it; the scenario adds
    # 6.02 dB. 0.05 dB: as in test_h_matches_the_simulated_path_in_third_octaves.
    np.testing.assert_allclose(
        band_levels_db(run.values[:, l1], run.freqs_hz, bands)
        - band_levels_db(true_values, run.freqs_hz, bands),
        20 * math.log10(2.0),
        atol=0.05,
    )
