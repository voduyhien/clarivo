"""``measure-h``: H (zone -> lobe) and S at the M23, zone by zone, repeated (task 1.3).

For each zone the operator routes ``CL_MeasRouter`` by hand, confirms, and the sweep plays
``n_repeats`` times while every lobe, the M23 and the loopback are recorded on one stream. Each
run is analysed against the loopback and saved (IR as float32 WAV, H(f) as npz); the report
gives delays, peak-to-noise ratios, recording peaks and run-to-run spread.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import scipy.io.wavfile
from numpy.typing import NDArray

from bench.analysis import RunAnalysis, analyse_run
from bench.config import BenchConfig
from bench.console import Operator
from bench.devices import DuplexDevice, EmergencyStoppedError
from bench.safe_player import SafeBlockSource
from clarivo.application import OutputPath, SafetyGuard
from clarivo.dsp.sweep import generate_sweep


@dataclass(frozen=True, slots=True)
class ZoneResult:
    """All runs of one zone."""

    zone: str
    runs: tuple[RunAnalysis, ...]


def stimulus(config: BenchConfig) -> NDArray[np.float64]:
    """The sweep followed by ``tail_s`` of silence, so the room decays inside the recording."""
    tail = np.zeros(round(config.tail_s * config.fs_hz))
    return np.concatenate([generate_sweep(config.sweep), tail])


def measure_h(
    config: BenchConfig,
    *,
    device: DuplexDevice,
    operator: Operator,
    guard: SafetyGuard,
    out_dir: Path,
    started: datetime,
) -> tuple[ZoneResult, ...] | None:
    """Run the H measurement for every zone; see the module docstring.

    Args:
        config: Bench configuration.
        device: Real or simulated full-duplex device.
        operator: The person at the bench.
        guard: Session safety guard; every stimulus goes through it.
        out_dir: Directory for the IRs, H(f) files and report (created if needed).
        started: Time stamp written into the metadata.

    Returns:
        Results per zone, or None if the operator declined to play.

    Raises:
        EmergencyStoppedError: If the E-STOP stopped a stimulus.
    """
    operator.say(
        f"Đo H: {len(config.zones)} zone x {config.n_repeats} lần, sweep "
        f"{config.zone_stimulus_dbfs:.1f} dBFS đỉnh. "
        "E-STOP: nhấn Enter bất cứ lúc nào khi đang phát."
    )
    operator.wait(
        "Trên Tesira: mute CL_Master (tắt voice lift), bỏ chọn mọi đầu ra của CL_MeasRouter, "
        f"gain CL_MeasIn = {config.meas_in_gain_db:.1f} dB. Trên MXA920: IntelliMix tắt/bypass."
    )
    return measure_zones(
        config,
        level_dbfs=config.zone_stimulus_dbfs,
        n_repeats=config.n_repeats,
        scenario=None,
        device=device,
        operator=operator,
        guard=guard,
        out_dir=out_dir,
        started=started,
    )


def measure_zones(
    config: BenchConfig,
    *,
    level_dbfs: float,
    n_repeats: int,
    scenario: str | None,
    device: DuplexDevice,
    operator: Operator,
    guard: SafetyGuard,
    out_dir: Path,
    started: datetime,
) -> tuple[ZoneResult, ...] | None:
    """Measure H zone by zone: route by hand, confirm, play ``n_repeats`` times, save each run.

    Args:
        config: Bench configuration.
        level_dbfs: Peak stimulus level; authorised again by the guard for every run.
        n_repeats: Runs per zone.
        scenario: Survey scenario name (task 1.4), stored in the metadata and passed to the
            device as ``"<zone>@<scenario>"``; None for a plain ``measure-h``.
        device: Real or simulated full-duplex device.
        operator: The person at the bench.
        guard: Session safety guard.
        out_dir: Directory for the files.
        started: Time stamp for the metadata.

    Returns:
        Results per zone, or None if the operator declined to play.

    Raises:
        EmergencyStoppedError: If the E-STOP stopped a stimulus.
    """
    signal = stimulus(config)
    inputs = [config.loopback_input, config.m23_input, *(lobe.input for lobe in config.lobes)]
    names = ("M23", *(lobe.name for lobe in config.lobes))
    results = []
    for zone in config.zones:
        operator.wait(f"Trên CL_MeasRouter: chỉ chọn zone {zone}.")
        question = f"Phát sweep {level_dbfs:.1f} dBFS đỉnh tới zone {zone}, {n_repeats} lần?"
        if not operator.confirm(question):
            operator.say("Đã huỷ, không phát gì thêm.")
            return None
        runs = []
        for run in range(n_repeats):
            source = SafeBlockSource(
                signal,
                guard=guard,
                path=OutputPath.ZONE_STIMULUS,
                level_dbfs=level_dbfs,
            )
            recording = device.play_and_record(
                source,
                output=config.stimulus_output,
                inputs=inputs,
                n_frames=signal.size,
                route=zone if scenario is None else f"{zone}@{scenario}",
                poll_estop=operator.poll_estop,
            )
            if source.stopped:
                raise EmergencyStoppedError(guard.trip_reason or "E-STOP")
            analysis = analyse_run(
                recording,
                played=source.signal,
                channel_names=names,
                sweep=config.sweep,
                noise_window_s=config.noise_window_s,
            )
            save_run(
                analysis,
                out_dir=out_dir,
                stem=f"{zone}_run{run + 1}",
                metadata=h_metadata(
                    config, started=started, zone=zone, level_dbfs=level_dbfs, scenario=scenario
                ),
            )
            runs.append(analysis)
            operator.say(f"  zone {zone}, lần {run + 1}/{n_repeats}: xong")
        results.append(ZoneResult(zone=zone, runs=tuple(runs)))
        operator.wait(f"Trên CL_MeasRouter: bỏ chọn zone {zone}.")
    return tuple(results)


def save_run(analysis: RunAnalysis, *, out_dir: Path, stem: str, metadata: dict[str, Any]) -> None:
    """Save the linear IRs (float32 WAV, one channel per measured channel) and H(f) (npz).

    The WAV starts with the pre-ringing window; time 0 is at sample ``time_zero_sample`` (stored
    in the npz), so H recomputed from the WAV matches the stored ``values``.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    scipy.io.wavfile.write(
        out_dir / f"{stem}.wav", round(metadata["fs_hz"]), analysis.linear_ir.astype(np.float32)
    )
    np.savez(
        out_dir / f"{stem}.npz",
        freqs_hz=analysis.freqs_hz,
        values=analysis.values,
        channel_names=np.array(analysis.channel_names),
        delay_s=analysis.delay_s,
        pnr_db=analysis.pnr_db,
        peak_dbfs=analysis.peak_dbfs,
        time_zero_sample=analysis.time_zero_sample,
        metadata=json.dumps(metadata),
    )


def common_metadata(config: BenchConfig, *, started: datetime) -> dict[str, Any]:
    """Settings stored with every measurement: sweep, sample rate, manual gains, time."""
    return {
        "started": started.isoformat(timespec="seconds"),
        "fs_hz": config.fs_hz,
        "sweep": {
            "f_start_hz": config.sweep.f_start_hz,
            "f_end_hz": config.sweep.f_end_hz,
            "duration_s": config.sweep.duration_s,
            "fade_in_s": config.sweep.fade_in_s,
            "fade_out_s": config.sweep.fade_out_s,
            "tail_s": config.tail_s,
        },
        "meas_in_gain_db": config.meas_in_gain_db,
        "reference": "loopback (CL_LoopbackRef)",
    }


def h_metadata(
    config: BenchConfig,
    *,
    started: datetime,
    zone: str,
    level_dbfs: float,
    scenario: str | None = None,
) -> dict[str, Any]:
    """Metadata of one H run: the common settings, the zone, its level and the scenario."""
    return {
        **common_metadata(config, started=started),
        "measurement": "H",
        "zone": zone,
        "stimulus_dbfs": level_dbfs,
        "scenario": scenario,
    }
