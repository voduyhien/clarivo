"""Markdown report of an H measurement (Vietnamese, for docs/bench/)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Final

import numpy as np
from numpy.typing import NDArray

from bench.analysis import (
    CLIP_WARNING_DBFS,
    NO_SIGNAL_PNR_DB,
    NOISE_EVENT_RISE_DB,
    PNR_TARGET_DB,
    peak_rise_db,
    repeatability,
)
from bench.config import BenchConfig
from bench.measure_h import ZoneResult

_MS_PER_S: Final = 1e3
_US_PER_S: Final = 1e6
_NO_FIGURE: Final = "—"


def h_report(results: Sequence[ZoneResult], *, config: BenchConfig, started: datetime) -> str:
    """Format the task 1.3 report: delays, PNR, recording peaks and repeatability per zone.

    A channel without signal shows no delay or repeatability; low PNR and clipping are flagged.
    """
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
        pnr_min = float(np.min(pnr[:, k]))
        # No signal only if no run has one: a single noisy run does not mean a wiring fault.
        if float(np.max(pnr[:, k])) < NO_SIGNAL_PNR_DB:
            # The IR is noise: its peak, hence delay and spread, mean nothing.
            delay = spread_delay = third = narrow = _NO_FIGURE
            warnings.append(
                f"- ⚠️ {name}: không có tín hiệu (PNR max {np.max(pnr[:, k]):.1f} dB < "
                f"{NO_SIGNAL_PNR_DB:g} dB). Kiểm dây, nguồn 48 V, gain, định tuyến."
            )
        else:
            # Rounding first, then adding 0.0, turns -0.0 into 0.0 so "-0.000" is never printed.
            delay = f"{round(float(np.mean(delays[:, k])) * _MS_PER_S, 3) + 0.0:.3f}"
            spread_delay = f"{np.ptp(delays[:, k]) * _US_PER_S:.1f}"
            third = f"{spread.third_octave_max_db[k]:.2f} / {spread.third_octave_p95_db[k]:.2f}"
            narrow = f"{spread.narrow_max_db[k]:.2f} / {spread.narrow_p95_db[k]:.2f}"
            if pnr_min < PNR_TARGET_DB:
                warnings.append(
                    f"- ⚠️ {name}: PNR min {pnr_min:.1f} dB < {PNR_TARGET_DB:g} dB, nền ồn cao. "
                    "Độ lặp kém có thể do ồn, không phải do hệ thống: kiểm nguồn ồn rồi đo lại."
                )
            warnings += _noise_event_warnings(name, peaks[:, k + 1])
        lines.append(
            f"| {name} | {delay} | {spread_delay} | {pnr_min:.1f} | {peak:.1f} "
            f"| {third} | {narrow} |"
        )
        if peak >= CLIP_WARNING_DBFS:
            warnings.append(f"- ⚠️ {name}: đỉnh {peak:.1f} dBFS, có thể bị cắt ngọn.")
    if float(np.max(peaks[:, 0])) >= CLIP_WARNING_DBFS:
        warnings.append("- ⚠️ loopback: có thể bị cắt ngọn.")
    return lines + (["", *warnings] if warnings else [])


def _noise_event_warnings(name: str, peaks_dbfs: NDArray[np.float64]) -> list[str]:
    """One warning per run whose recording peak stands out from the other runs."""
    rise = peak_rise_db(peaks_dbfs)
    return [
        f"- ⚠️ {name}: lần {k + 1} có đỉnh bản ghi cao hơn các lần khác {rise[k]:.1f} dB dù mức "
        "phát như nhau: có thể có tiếng động, nên đo lại."
        for k in range(len(rise))
        if rise[k] > NOISE_EVENT_RISE_DB
    ]
