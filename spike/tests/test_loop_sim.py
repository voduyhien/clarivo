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
    # 24 000 samples = 40.8 round trips of 588 samples at +1 dB: +40.8 dB. Each peak is the
    # maximum over 0.5 s of a noise-driven, growing signal; its level relative to the envelope
    # varies by a few dB from one window to the next, hence 3 dB.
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


def _reference_loop(
    irs: dict[tuple[str, str], np.ndarray],
    *,
    gains: np.ndarray,
    delays: np.ndarray,
    latency: int,
    masters: list[float | None],
    noise: np.ndarray,
) -> np.ndarray:
    """The loop sample by sample, straight from its definition (slow; for a few thousand samples).

    mic[m, n] = noise[m, n] + sum_z sum_k room[m, z, k] u[z, n - latency - k];
    u[z, n] = master(n) sum_l gains[z, l] mic[l, n - delays[z, l]].
    """
    mics = ("L1", "L2", "L3", "M23")
    zones = ("Z1", "Z2")
    room = np.stack([np.stack([irs[(m, z)] for z in zones]) for m in mics])
    n_total = noise.shape[1]
    mic = np.zeros_like(noise)
    u = np.zeros((len(zones), n_total))
    for n in range(n_total):
        for m in range(len(mics)):
            acc = noise[m, n]
            for z in range(len(zones)):
                lo = max(0, n - latency - room.shape[-1] + 1)
                hi = n - latency
                if hi >= lo:
                    past = u[z, lo : hi + 1][::-1]
                    acc += float(np.dot(room[m, z, : past.size], past))
            mic[m, n] = acc
        master = masters[n]
        if master is not None:
            for z in range(len(zones)):
                for k in range(3):
                    d = int(delays[z, k])
                    if n - d >= 0:
                        u[z, n] += 10 ** (master / 20) * gains[z, k] * mic[k, n - d]
    return mic


def test_a_mimo_loop_with_crosspoint_delays_matches_its_definition() -> None:
    # 3 lobes + M23, 2 zones, random 200-tap rooms after 40 samples, latency 96 samples,
    # crosspoint delays up to 100 samples (longer than the 64-sample block, so the delay memory
    # grows), CL_Master changed and muted during the run. Exact to rounding.
    rng = np.random.default_rng(7)
    block, latency, n_total = 64, 96, 1_280
    irs = {}
    for m in ("L1", "L2", "L3", "M23"):
        for z in ("Z1", "Z2"):
            room = np.zeros(240)
            room[40:] = 0.3 * rng.standard_normal(200) * np.exp(-np.arange(200) / 40)
            irs[(m, z)] = room
    levels = np.array([[0.0, -3.0, -100.0], [-6.0, 0.0, -2.0]])
    delays = np.array([[0, 5, 100], [100, 0, 30]])
    crosspoints = {
        (z, lobe): (float(levels[i, k]), delays[i, k] / FS_HZ * 1e3)
        for i, z in enumerate(("Z1", "Z2"))
        for k, lobe in enumerate(("L1", "L2", "L3"))
    }
    loop = SimulatedLoop(
        irs,
        lobes=["L1", "L2", "L3"],
        zones=["Z1", "Z2"],
        fs_hz=FS_HZ,
        common_latency_ms=latency / FS_HZ * 1e3,
        seed=3,
        block_frames=block,
    )
    loop.apply_crosspoints(crosspoints)
    masters: list[float | None] = []
    out = []
    for n_block, master in enumerate([-2.0] * 8 + [1.0] * 6 + [None] * 6):
        if master is None:
            loop.mute_master()
        else:
            loop.set_master_db(master)
        out.append(loop.record(block))
        masters += [master] * block
        assert n_block * block < n_total
    simulated = np.concatenate(out).T
    # The same noise: the loop draws one (block, channel) array per block from its generator.
    noise_rng = np.random.default_rng(3)
    noise = np.concatenate(
        [noise_rng.normal(0.0, LOOP_NOISE_RMS, (4, block)) for _ in range(n_total // block)],
        axis=1,
    )
    reference = _reference_loop(
        irs, gains=10 ** (levels / 20), delays=delays, latency=latency, masters=masters, noise=noise
    )
    np.testing.assert_allclose(simulated, reference, atol=1e-15, rtol=1e-9)


def test_the_room_response_on_the_prediction_grid_equals_the_direct_transform() -> None:
    loop = _impulse_loop(common_latency_ms=6.0)
    grid = np.arange(100.0, 120.0, 0.25)  # the rfft path
    off_grid = np.array([101.1, 117.3])  # the direct path
    for freqs in (grid, off_grid):
        np.testing.assert_allclose(
            loop.room_response(freqs)[:, 0, 0], np.exp(-2j * np.pi * freqs * 300 / FS_HZ)
        )
