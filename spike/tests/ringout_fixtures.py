"""A small ring-out configuration (2 lobes, 1 zone, one G) so the simulated ring-outs run fast."""

import tomllib
from pathlib import Path
from typing import Any

import numpy as np

from bench.config import BenchConfig, parse_config
from bench.loop_sim import SimulatedLoop
from bench.ringout import PREDICTION_FREQ_STEP_HZ, h_matrix
from clarivo.application import SafetyGuard
from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.model.transfer_matrix import TransferMatrix
from tests.bench_fixtures import EXAMPLE


def small_ringout_data(out_dir: Path) -> dict[str, Any]:
    with EXAMPLE.open("rb") as f:
        data: dict[str, Any] = tomllib.load(f)
    data["lobes"] = {"L1": 11, "L2": 12}
    data["zones"]["names"] = ["Z1"]
    data["measurement"]["output_dir"] = str(out_dir)
    del data["g_test"]
    del data["survey"]
    data["ringout"].update({"start_offset_db": 3.0, "n_worst_subsets": 0})
    data["ringout"]["config"] = [{"name": "uniform", "levels_db": [[0.0, 0.0]]}]
    return data


def small_ringout_config(guard: SafetyGuard, out_dir: Path) -> BenchConfig:
    return parse_config(small_ringout_data(out_dir), guard=guard)


def loop_and_h(
    config: BenchConfig, *, seed: int = 0, gain_error_db: float = 0.0
) -> tuple[SimulatedLoop, TransferMatrix[LobeId, ZoneId]]:
    assert config.ringout is not None
    loop = SimulatedLoop.from_config(
        config,
        common_latency_ms=config.ringout.common_latency_ms,
        seed=seed,
        gain_error_db=gain_error_db,
    )
    low, high = config.ringout.band_hz
    freqs = np.arange(low, high + PREDICTION_FREQ_STEP_HZ, PREDICTION_FREQ_STEP_HZ)
    lobes = tuple(lobe.name for lobe in config.lobes)
    return loop, h_matrix(
        loop.room_response(freqs), freqs_hz=freqs, lobes=lobes, zones=config.zones
    )
