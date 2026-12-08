"""Unit tests for the warnings of the H report: no signal, low PNR, clipping."""

from datetime import datetime
from pathlib import Path

import numpy as np

from bench.analysis import RunAnalysis
from bench.measure_h import ZoneResult
from bench.report import h_report
from clarivo.application import SafetyGuard
from tests.bench_fixtures import short_config

FS_HZ = 48_000.0
N_BINS = 1_025
CHANNELS = ("M23", "L1", "L2")


def _run(
    *,
    pnr_db: tuple[float, ...],
    peak_dbfs: tuple[float, ...],
    delay_s: tuple[float, ...] = (3.2, 0.002575, 0.0029),
) -> RunAnalysis:
    """A run with flat H and chosen PNR and recording peaks (loopback first in ``peak_dbfs``)."""
    n = len(CHANNELS)
    return RunAnalysis(
        channel_names=CHANNELS,
        freqs_hz=np.linspace(0.0, FS_HZ / 2.0, N_BINS),
        values=np.ones((N_BINS, n), dtype=np.complex128),
        linear_ir=np.zeros((8, n)),
        delay_s=np.array(delay_s),
        pnr_db=np.array(pnr_db),
        peak_dbfs=np.array(peak_dbfs),
        loopback_delay_s=0.0337,
        time_zero_sample=4,
    )


def _report(tmp_path: Path, run: RunAnalysis) -> str:
    zone = ZoneResult(zone="Z1", runs=(run, run, run))
    config = short_config(SafetyGuard(), tmp_path)
    return h_report((zone,), config=config, started=datetime(2026, 12, 6, 17, 0))


def test_channel_without_signal_shows_no_figures(tmp_path: Path) -> None:
    # M23 at PNR 13 dB is the noise-only IR of an empty input (bench, 2026-12-06).
    report = _report(tmp_path, _run(pnr_db=(13.0, 68.0, 68.0), peak_dbfs=(-40, -101, -9, -9)))
    m23_row = next(line for line in report.splitlines() if line.startswith("| M23 |"))
    assert "3200.000" not in m23_row
    assert m23_row.count("—") == 4  # delay, delay spread, both repeatabilities
    assert "M23: không có tín hiệu" in report
    assert "L1: không có tín hiệu" not in report


def test_low_pnr_is_flagged(tmp_path: Path) -> None:
    report = _report(tmp_path, _run(pnr_db=(68.0, 68.0, 45.0), peak_dbfs=(-40, -9, -9, -9)))
    assert "L2: PNR min 45.0 dB < 60 dB" in report
    assert "L1: PNR" not in report
    assert "không có tín hiệu" not in report


def test_clean_run_has_no_warnings(tmp_path: Path) -> None:
    report = _report(tmp_path, _run(pnr_db=(68.0, 68.0, 66.0), peak_dbfs=(-40, -9, -9, -9)))
    assert "⚠️" not in report
    assert "| L1 | 2.575 |" in report


def test_tiny_negative_delay_prints_without_a_minus_sign(tmp_path: Path) -> None:
    # The cable test (2026-12-07) gave a delay of a few ns below zero, printed as "-0.000".
    run = _run(pnr_db=(68.0, 68.0, 66.0), peak_dbfs=(-40, -9, -9, -9), delay_s=(3.2, -2e-9, 0.0))
    assert "| L1 | 0.000 |" in _report(tmp_path, run)


def test_run_with_a_louder_recording_is_flagged(tmp_path: Path) -> None:
    runs = (
        _run(pnr_db=(68.0, 68.0, 66.0), peak_dbfs=(-40, -9, -19.5, -9)),
        _run(pnr_db=(68.0, 68.0, 66.0), peak_dbfs=(-40, -9, -19.5, -9)),
        _run(pnr_db=(68.0, 68.0, 66.0), peak_dbfs=(-40, -9, -14.8, -9)),
    )
    zone = ZoneResult(zone="Z1", runs=runs)
    report = h_report(
        (zone,), config=short_config(SafetyGuard(), tmp_path), started=datetime(2026, 12, 7)
    )
    assert "L1: lần 3 có đỉnh bản ghi cao hơn các lần khác 4.7 dB" in report
    assert "L2: lần" not in report


def test_one_noisy_run_is_not_reported_as_no_signal(tmp_path: Path) -> None:
    # One run below 20 dB (e.g. a loud event) while the others carry the signal: the wiring works.
    runs = (
        _run(pnr_db=(68.0, 68.0, 66.0), peak_dbfs=(-40, -9, -9, -9)),
        _run(pnr_db=(68.0, 15.0, 66.0), peak_dbfs=(-40, -9, -9, -9)),
        _run(pnr_db=(68.0, 68.0, 66.0), peak_dbfs=(-40, -9, -9, -9)),
    )
    zone = ZoneResult(zone="Z1", runs=runs)
    report = h_report(
        (zone,), config=short_config(SafetyGuard(), tmp_path), started=datetime(2026, 12, 7)
    )
    assert "không có tín hiệu" not in report
    assert "L1: PNR min 15.0 dB < 60 dB" in report
    assert "| L1 | 2.575 |" in report
