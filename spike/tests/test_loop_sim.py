"""The simulated voice-lift loop (task 1.5)."""

from pathlib import Path

import numpy as np
import pytest

from bench.loop_sim import LOOP_NOISE_RMS, LoopSimulationError, SimulatedLoop
from clarivo.application import SafetyGuard
from tests.ringout_fixtures import small_ringout_config

FS_HZ = 48_000.0


def _impulse_loop(**kwargs: float) -> SimulatedLoop:
    """1 lobe, 1 zone; the room is a unit impulse after 300 samples, the M23 hears nothing."""
    room = np.zeros(1_024)
    room[300] = 1.0
    irs = {("L1", "Z1"): room, ("M23", "Z1"): np.zeros(1_024)}
    return SimulatedLoop(irs, lobes=["L1"], zones=["Z1"], fs_hz=FS_HZ, **kwargs)  # type: ignore[arg-type]


def test_a_muted_loop_records_only_room_noise(tmp_path: Path) -> None:
    config = small_ringout_config(SafetyGuard(), tmp_path)
    loop = SimulatedLoop.from_config(config, common_latency_ms=6.0)
    recording = loop.record(48_000)
    assert recording.shape == (48_000, 3)  # L1, L2, M23
    # 48 000 samples of white noise: the RMS estimate is within 2 % (about 6 standard errors).
    np.testing.assert_allclose(recording.std(axis=0), LOOP_NOISE_RMS, rtol=0.02)


def test_the_loop_is_the_model_below_threshold() -> None:
    # Loop gain g with a 300 + 288 sample delay: each echo of a noise sample comes back
    # attenuated by g, so the steady power is the noise power / (1 - g^2) (geometric series).
    loop = _impulse_loop(common_latency_ms=6.0, seed=1)
    loop.apply_crosspoints({("Z1", "L1"): (-6.0, 0.0)})
    loop.set_master_db(0.0)
    loop.record(48_000)  # settle
    power = float(np.mean(loop.record(5 * 48_000)[:, 0] ** 2))
    g = 10 ** (-6 / 20)
    # 240 000 samples: the power estimate has a relative standard error under 1 %; 3 % margin.
    assert power == pytest.approx(LOOP_NOISE_RMS**2 / (1 - g**2), rel=0.03)


def test_above_unity_the_loop_grows_by_its_gain_per_round_trip() -> None:
    loop = _impulse_loop(common_latency_ms=6.0, seed=2)
    loop.apply_crosspoints({("Z1", "L1"): (1.0, 0.0)})
    loop.set_master_db(0.0)
    first = float(np.max(np.abs(loop.record(24_000))))
    later = float(np.max(np.abs(loop.record(24_000))))
    # 24 000 samples = 40.8 round trips of 588 samples at +1 dB: about +41 dB.
    assert 20 * np.log10(later / first) == pytest.approx(40.8, abs=3.0)


def test_muting_opens_the_loop() -> None:
    loop = _impulse_loop(common_latency_ms=6.0)
    loop.apply_crosspoints({("Z1", "L1"): (1.0, 0.0)})
    loop.set_master_db(0.0)
    loop.record(24_000)
    loop.mute_master()
    loop.record(4_800)  # the last echoes leave within one round trip
    quiet = loop.record(4_800)
    # Room noise only again: within 10 % of its RMS (4 800 samples, ~1 % standard error).
    assert float(quiet.std()) == pytest.approx(LOOP_NOISE_RMS, rel=0.1)
    assert loop.master_history == [0.0, None]


def test_a_loop_shorter_than_a_block_is_refused() -> None:
    with pytest.raises(LoopSimulationError, match="shortest loop delay"):
        _impulse_loop(common_latency_ms=0.0, block_frames=512)


def test_a_delay_off_the_sample_grid_is_refused() -> None:
    with pytest.raises(LoopSimulationError, match="whole number"):
        _impulse_loop(common_latency_ms=6.01)
    loop = _impulse_loop(common_latency_ms=6.0)
    with pytest.raises(LoopSimulationError, match="whole number"):
        loop.apply_crosspoints({("Z1", "L1"): (0.0, 0.01)})


def test_unknown_names_and_missing_paths_are_refused() -> None:
    loop = _impulse_loop(common_latency_ms=6.0)
    with pytest.raises(LoopSimulationError, match="unknown"):
        loop.apply_crosspoints({("Z9", "L1"): (0.0, 0.0)})
    with pytest.raises(LoopSimulationError, match="missing"):
        SimulatedLoop({}, lobes=["L1"], zones=["Z1"], fs_hz=FS_HZ, common_latency_ms=6.0)


def test_the_room_response_is_the_fourier_transform_of_the_room() -> None:
    loop = _impulse_loop(common_latency_ms=6.0)
    freqs = np.array([0.0, 100.0, 1_000.0])
    response = loop.room_response(freqs)
    # rfft convention: a 300-sample delay is exp(-j 2 pi f 300 / fs).
    np.testing.assert_allclose(response[:, 0, 0], np.exp(-2j * np.pi * freqs * 300 / FS_HZ))
