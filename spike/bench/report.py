"""Markdown report of an H measurement (Vietnamese, for docs/bench/)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Final

import numpy as np

from bench.analysis import CLIP_WARNING_DBFS, repeatability
from bench.config import BenchConfig
from bench.measure_h import ZoneResult

_MS_PER_S: Final = 1e3
_US_PER_S: Final = 1e6


def h_report(results: Sequence[ZoneResult], *, config: BenchConfig, started: datetime) -> str:
    """Format the task 1.3 report: delays, PNR, recording peaks and repeatability per zone."""
    low, high = config.report_band_hz
    lines = [
        f"# Đo H trên bàn thử — {started:%Y-%m-%d %H:%M}",
        "",
        f"- Sweep {config.sweep.f_start_hz:g}-{config.sweep.f_end_hz:g} Hz, "
        f"{config.sweep.duration_s:g} s + {config.tail_s:g} s im lặng, "
        f"{config.zone_stimulus_dbfs:.1f} dBFS đỉnh; fs {config.fs_hz:g} Hz.",
        f"- {config.n_repeats} lần đo liên tiếp mỗi zone; "
        f"gain CL_MeasIn {config.meas_in_gain_db:g} dB.",
        "- H chia cho loopback; trễ = đỉnh IR (quyết định 1.1-Q4), tính sau loopback.",
        f"- Độ lặp = max - min giữa các lần, trên {low:g}-{high:g} Hz: lớn nhất / P95.",
        "",
        "## Trễ hệ thống",
        "",
    ]
    round_trips = [run.loopback_delay_s for zone in results for run in zone.runs]
    lines.append(
        "- Loopback khứ hồi DVS → Tesira → DVS: "
        f"{np.mean(round_trips) * _MS_PER_S:.3f} ms "
        f"(min {np.min(round_trips) * _MS_PER_S:.3f}, max {np.max(round_trips) * _MS_PER_S:.3f})."
    )
    for zone in results:
        lines += _zone_section(zone, band_hz=config.report_band_hz)
    return "\n".join(lines) + "\n"


def _zone_section(zone: ZoneResult, *, band_hz: tuple[float, float]) -> list[str]:
    spread = repeatability(zone.runs, band_hz)
    delays = np.stack([run.delay_s for run in zone.runs])
    pnr = np.stack([run.pnr_db for run in zone.runs])
    peaks = np.stack([run.peak_dbfs for run in zone.runs])
    lines = [
        "",
        f"## Zone {zone.zone}",
        "",
        "| Kênh | Trễ (ms) | Trễ lệch giữa các lần (µs) | PNR min (dB) | Đỉnh bản ghi max (dBFS) "
        "| Lặp 1/3 oct (dB) | Lặp băng hẹp (dB) |",
        "|---|---|---|---|---|---|---|",
    ]
    warnings = []
    for k, name in enumerate(zone.runs[0].channel_names):
        peak = float(np.max(peaks[:, k + 1]))
        lines.append(
            f"| {name} | {np.mean(delays[:, k]) * _MS_PER_S:.3f} "
            f"| {np.ptp(delays[:, k]) * _US_PER_S:.1f} | {np.min(pnr[:, k]):.1f} | {peak:.1f} "
            f"| {spread.third_octave_max_db[k]:.2f} / {spread.third_octave_p95_db[k]:.2f} "
            f"| {spread.narrow_max_db[k]:.2f} / {spread.narrow_p95_db[k]:.2f} |"
        )
        if peak >= CLIP_WARNING_DBFS:
            warnings.append(f"- ⚠️ {name}: đỉnh {peak:.1f} dBFS, có thể bị cắt ngọn.")
    if float(np.max(peaks[:, 0])) >= CLIP_WARNING_DBFS:
        warnings.append("- ⚠️ loopback: có thể bị cắt ngọn.")
    return lines + (["", *warnings] if warnings else [])
