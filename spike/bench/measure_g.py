"""``measure-g``: the electrical G test path, and computed G against measured G (B17).

The stimulus enters the voice-lift branch at ``CL_GTestIn`` (in place of one lobe) and comes
back from ``CL_ZoneSum_<k>`` through ``CL_GTestTap``; the loopback is the reference. For each
crosspoint delay set by hand, one run gives:

- the branch latency relative to the loopback: delay of the measured G minus the crosspoint
  delay. Both the test signal and the loopback cross the same DVS -> Tesira and Tesira -> DVS
  Dante flows, so this is (voice-lift branch processing) - (loopback path processing);
- the ``common_latency_ms`` of B17: the branch latency plus the receive latency of the
  MXA920 -> Tesira Dante flow as set in Dante Controller (decision task-1.3 Q7). A Dante
  receiver plays out at its configured latency after the source time stamp, so the set value
  stands for the measured one; the end-to-end acoustic check is task 1.6;
- G computed by ``clarivo.model.dsp_matrix.lobe_to_zone`` from the settings copied into the
  config, with that latency, compared with the measured G per one-third octave. Magnitude is a
  real check of the gain settings; the phase residual only checks the non-delay part (filters),
  because the delay used for the computed G is the measured one.

Across the delays the latency must stay constant: that checks that the crosspoint delay
attribute does what G assumes. Nothing is adjusted to make the two agree (CLAUDE.md §8).
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final
from uuid import UUID

import numpy as np
from numpy.typing import NDArray

from bench.analysis import analyse_run
from bench.config import BenchConfig, ConfigError, GTestSettings
from bench.console import Operator
from bench.devices import DuplexDevice, EmergencyStoppedError
from bench.measure_h import common_metadata, save_run, stimulus
from bench.safe_player import SafeBlockSource
from clarivo.application import OutputPath, SafetyGuard
from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.dsp.bands import band_levels_db, third_octave_bands
from clarivo.model.dsp_matrix import Crosspoint, DspMatrixSettings, lobe_to_zone

# Pass thresholds of the computed-vs-measured G check (decision task-1.3 Q4).
# 0.5 dB is a quarter of the Phase 1 gate's 2 dB threshold budget; 0.05 ms is about 2 samples at
# 48 kHz, far below the 1/12-octave frequency tolerance's equivalent phase error at 8 kHz.
MAX_MAGNITUDE_DEVIATION_DB: Final = 0.5
MAX_LATENCY_SPREAD_MS: Final = 0.05
_MS_PER_S: Final = 1e3
_US_PER_MS: Final = 1e3
# Placeholder ids: G is computed for one zone and one lobe only.
_ZONE: Final = ZoneId(UUID(int=1))
_LOBE: Final = LobeId(UUID(int=2))


@dataclass(frozen=True, slots=True)
class GPathRun:
    """One crosspoint delay setting.

    Attributes:
        crosspoint_delay_ms: Delay set on the crosspoint.
        measured_delay_ms: Delay of the measured G after the loopback.
        latency_ms: ``measured_delay_ms - crosspoint_delay_ms``.
        common_latency_ms: ``latency_ms`` plus the MXA920 -> Tesira Dante latency (B17, Q7).
        max_magnitude_deviation_db: Largest ``| |G_meas| - |G_calc| |`` in dB over the
            one-third-octave bands of the compare band (energy means).
        max_phase_deviation_deg: Largest ``|angle(mean(G_meas / G_calc))|`` over those bands.
    """

    crosspoint_delay_ms: float
    measured_delay_ms: float
    latency_ms: float
    common_latency_ms: float
    max_magnitude_deviation_db: float
    max_phase_deviation_deg: float


@dataclass(frozen=True, slots=True)
class GPathResult:
    """All delay settings of the G test."""

    runs: tuple[GPathRun, ...]

    @property
    def latency_spread_ms(self) -> float:
        """Largest minus smallest latency over the delay settings."""
        latencies = [run.latency_ms for run in self.runs]
        return max(latencies) - min(latencies)

    @property
    def passed(self) -> bool:
        """True if every run is within the magnitude threshold and the latency is constant."""
        return (
            all(run.max_magnitude_deviation_db <= MAX_MAGNITUDE_DEVIATION_DB for run in self.runs)
            and self.latency_spread_ms <= MAX_LATENCY_SPREAD_MS
            and all(run.latency_ms >= 0.0 for run in self.runs)
        )


def computed_g(
    settings: GTestSettings,
    *,
    crosspoint_delay_ms: float,
    latency_ms: float,
    freqs_hz: NDArray[np.float64],
) -> NDArray[np.complex128]:
    """G of the tested crosspoint from the settings copied by hand (``model.dsp_matrix``)."""
    dsp = DspMatrixSettings(
        crosspoints={
            (_ZONE, _LOBE): Crosspoint(
                level_db=settings.crosspoint_level_db, delay_ms=crosspoint_delay_ms
            )
        },
        input_gain_db={_LOBE: settings.input_gain_db},
        master_db=settings.master_db,
        zone_level_db={_ZONE: settings.zone_level_db},
        common_latency_ms=max(latency_ms, 0.0),
    )
    g = lobe_to_zone(dsp, zone_ids=[_ZONE], lobe_ids=[_LOBE], freqs_hz=freqs_hz)
    values: NDArray[np.complex128] = g.values[:, 0, 0]
    return values


def measure_g(
    config: BenchConfig,
    *,
    device: DuplexDevice,
    operator: Operator,
    guard: SafetyGuard,
    out_dir: Path,
    started: datetime,
) -> GPathResult | None:
    """Run the electrical G test for every configured crosspoint delay.

    Args:
        config: Bench configuration with a ``[g_test]`` section and ``g_tap_input``.
        device: Real or simulated full-duplex device.
        operator: The person at the bench.
        guard: Session safety guard.
        out_dir: Directory for the files.
        started: Time stamp for the metadata.

    Returns:
        The result, or None if the operator declined to play.

    Raises:
        ConfigError: If the G test is not configured.
        EmergencyStoppedError: If the E-STOP stopped a stimulus.
    """
    settings = config.g_test
    if settings is None or config.g_tap_input is None:
        msg = "measure-g needs a [g_test] section and channels.g_tap_input"
        raise ConfigError(msg)
    signal = stimulus(config)
    operator.say(
        f"Đo G bằng đường điện: lobe {settings.lobe} -> zone {settings.zone}, "
        f"{len(settings.crosspoint_delays_ms)} giá trị delay điểm giao. "
        "E-STOP: nhấn Enter bất cứ lúc nào khi đang phát."
    )
    operator.wait(
        "Trên Tesira: bỏ chọn mọi đầu ra của CL_MeasRouter (chỉ còn loopback); "
        f"CL_GTestIn đưa DVS vào thay lobe {settings.lobe}; CL_GTestTap lấy zone {settings.zone}; "
        "mute CL_InGain của mọi lobe khác; bypass CL_InFilter và CL_ZonePEQ (G chưa có bộ lọc, "
        f"quyết định 1.2-Q1); InGain {settings.input_gain_db:g} dB, điểm giao "
        f"{settings.crosspoint_level_db:g} dB, CL_Master {settings.master_db:g} dB (bỏ mute), "
        f"ZoneLevel {settings.zone_level_db:g} dB. "
        f"Tín hiệu thử VẪN ra loa của zone {settings.zone}."
    )
    runs = []
    for delay_ms in settings.crosspoint_delays_ms:
        operator.wait(
            f"Đặt delay điểm giao (zone {settings.zone}, lobe {settings.lobe}) = {delay_ms:g} ms."
        )
        if not operator.confirm(
            f"Phát sweep {config.g_test_dbfs:.1f} dBFS đỉnh vào CL_GTestIn (delay {delay_ms:g} ms)?"
        ):
            operator.say("Đã huỷ, không phát gì thêm.")
            return None
        source = SafeBlockSource(
            signal, guard=guard, path=OutputPath.G_TEST, level_dbfs=config.g_test_dbfs
        )
        recording = device.play_and_record(
            source,
            output=config.stimulus_output,
            inputs=[config.loopback_input, config.g_tap_input],
            n_frames=signal.size,
            route=f"g_test:{delay_ms:g}",
            poll_estop=operator.poll_estop,
        )
        if source.stopped:
            raise EmergencyStoppedError(guard.trip_reason or "E-STOP")
        analysis = analyse_run(
            recording,
            played=source.signal,
            channel_names=("g_tap",),
            sweep=config.sweep,
            noise_window_s=config.noise_window_s,
        )
        save_run(
            analysis,
            out_dir=out_dir,
            stem=f"g_delay{delay_ms:g}ms",
            metadata={
                **common_metadata(config, started=started),
                "measurement": "G electrical test path",
                "stimulus_dbfs": config.g_test_dbfs,
                "crosspoint_delay_ms": delay_ms,
                "g_test": dataclasses.asdict(settings),
            },
        )
        runs.append(
            _compare(
                analysis.freqs_hz, analysis.values[:, 0], analysis.delay_s[0], delay_ms, settings
            )
        )
    operator.wait(
        "Trả Tesira về vận hành: CL_GTestIn chọn lobe, mute CL_GTestTap, bỏ bypass bộ lọc."
    )
    return GPathResult(runs=tuple(runs))


def _compare(
    freqs_hz: NDArray[np.float64],
    measured: NDArray[np.complex128],
    measured_delay_s: float,
    delay_ms: float,
    settings: GTestSettings,
) -> GPathRun:
    measured_delay_ms = measured_delay_s * _MS_PER_S
    latency_ms = measured_delay_ms - delay_ms
    calc = computed_g(
        settings, crosspoint_delay_ms=delay_ms, latency_ms=latency_ms, freqs_hz=freqs_hz
    )
    # One-third-octave bands: a per-bin comparison is dominated by the noise of single bins
    # (narrow-band SNR of a sweep falls as 1/f), the band means are not.
    bands = third_octave_bands(*settings.compare_band_hz)
    magnitude_db = band_levels_db(measured, freqs_hz, bands) - band_levels_db(calc, freqs_hz, bands)
    ratio = measured / calc
    phase_deg = [
        np.angle(np.mean(ratio[(freqs_hz >= b.lower_hz) & (freqs_hz < b.upper_hz)]), deg=True)
        for b in bands
    ]
    return GPathRun(
        crosspoint_delay_ms=delay_ms,
        measured_delay_ms=measured_delay_ms,
        latency_ms=latency_ms,
        common_latency_ms=latency_ms + settings.mxa_dante_latency_ms,
        max_magnitude_deviation_db=float(np.max(np.abs(magnitude_db))),
        max_phase_deviation_deg=float(np.max(np.abs(phase_deg))),
    )


def g_report(result: GPathResult, *, settings: GTestSettings, started: datetime) -> str:
    """Format the G test report (Vietnamese, for docs/bench/)."""
    low, high = settings.compare_band_hz
    lines = [
        f"# Đường thử điện của G — {started:%Y-%m-%d %H:%M}",
        "",
        f"- Lobe {settings.lobe} -> zone {settings.zone}; so theo dải 1/3 octave trong "
        f"{low:g}-{high:g} Hz.",
        "- Trễ nhánh = trễ G đo (sau loopback) - delay điểm giao, tức (xử lý nhánh voice lift) - "
        "(xử lý đường loopback). Trễ Dante DVS -> Tesira và Tesira -> DVS triệt tiêu vì loopback "
        "đi cùng đường.",
        "- `common_latency_ms` của G (B17) = trễ nhánh + trễ nhận Dante của luồng MXA920 -> Tesira "
        f"cài trong Dante Controller ({settings.mxa_dante_latency_ms:g} ms; quyết định 1.3-Q7). "
        "Task 1.6 kiểm lại bằng phép đo âm học toàn vòng.",
        "- Pha dư chỉ kiểm phần không phải trễ (bộ lọc), vì G tính dùng chính trễ đo được.",
        f"- Ngưỡng (quyết định 1.3-Q4): |dG| <= {MAX_MAGNITUDE_DEVIATION_DB:g} dB, "
        f"độ lệch trễ nhánh <= {MAX_LATENCY_SPREAD_MS:g} ms.",
        "",
        "| Delay điểm giao (ms) | Trễ G đo (ms) | Trễ nhánh (ms) | common_latency_ms "
        "| max abs(dG) (dB) | max abs(dphase) (°) |",
        "|---|---|---|---|---|---|",
    ]
    lines += [
        f"| {run.crosspoint_delay_ms:g} | {run.measured_delay_ms:.3f} | {run.latency_ms:.3f} "
        f"| {run.common_latency_ms:.3f} | {run.max_magnitude_deviation_db:.3f} "
        f"| {run.max_phase_deviation_deg:.1f} |"
        for run in result.runs
    ]
    lines += [
        "",
        f"- Độ lệch trễ nhánh giữa các delay: {result.latency_spread_ms * _US_PER_MS:.1f} µs.",
        f"- Kết luận: **{'ĐẠT' if result.passed else 'KHÔNG ĐẠT'}**.",
    ]
    if any(run.latency_ms < 0.0 for run in result.runs):
        lines.append("- ⚠️ Trễ nhánh âm: delay điểm giao trên Tesira khác giá trị đã nhập?")
    return "\n".join(lines) + "\n"
