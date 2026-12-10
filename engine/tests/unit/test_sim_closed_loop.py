"""Closed voice-lift loop in the time domain (task 2.4)."""

import math
import uuid

import numpy as np
import pytest

from clarivo.adapters.sim.closed_loop import ClosedLoop, rings, simulated_ring_threshold_db
from clarivo.adapters.sim.errors import InvalidSimulationParameterError
from clarivo.adapters.sim.virtual_room import ImpulseResponses
from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.model.dsp_matrix import Crosspoint, DspMatrixSettings

FS_HZ = 48_000.0
LOBES = (LobeId(uuid.uuid4()), LobeId(uuid.uuid4()))
ZONES = (ZoneId(uuid.uuid4()), ZoneId(uuid.uuid4()))
# 0.5 ms common latency = 24 samples; 1 ms crosspoint delay = 48 samples.
LATENCY_MS = 0.5
LATENCY = 24


def _random_h(seed: int = 0, first: int = 40, taps: int = 300) -> ImpulseResponses[LobeId, ZoneId]:
    rng = np.random.default_rng(seed)
    samples = np.zeros((2, 2, taps))
    samples[..., first:] = (
        0.3 * rng.standard_normal((2, 2, taps - first)) * np.exp(-np.arange(taps - first) / 60.0)
    )
    return ImpulseResponses(samples, FS_HZ, LOBES, ZONES)


def _settings(master_db: float = -6.0) -> DspMatrixSettings:
    return DspMatrixSettings(
        crosspoints={
            (ZONES[0], LOBES[1]): Crosspoint(level_db=-3.0, delay_ms=1.0),
            (ZONES[1], LOBES[0]): Crosspoint(level_db=0.0, delay_ms=0.0),
        },
        master_db=master_db,
        common_latency_ms=LATENCY_MS,
    )


def test_block_loop_matches_its_sample_by_sample_definition() -> None:
    h = _random_h()
    settings = _settings()
    loop = ClosedLoop(h, settings)
    rng = np.random.default_rng(1)
    n = 40 * loop.block_frames
    excitation = rng.standard_normal((n, 2))
    got = loop.run(excitation)

    # lobe[l, t] = excitation + sum_z sum_k h[l, z, k] * zone[z, t - LATENCY - k]
    # zone[z, t] = sum_l g[z, l] * lobe[l, t - delay[z, l]]
    master = 10 ** (-6.0 / 20)
    g = {(0, 1): (master * 10 ** (-3.0 / 20), 48), (1, 0): (master, 0)}
    lobe = np.zeros((2, n))
    zone = np.zeros((2, n))
    taps = h.samples.shape[-1]
    for t in range(n):
        for li in range(2):
            acc = excitation[t, li]
            for z in range(2):
                for k in range(taps):
                    j = t - LATENCY - k
                    if j < 0:
                        break
                    acc += h.samples[li, z, k] * zone[z, j]
            lobe[li, t] = acc
        for (z, li), (gain, delay) in g.items():
            if t - delay >= 0:
                zone[z, t] += gain * lobe[li, t - delay]
    # Same arithmetic in another order (FFT); 1e-9 is far below any signal here.
    assert np.allclose(got, lobe.T, atol=1e-9)


def test_block_follows_the_shortest_loop() -> None:
    # First tap 40 + latency 24 = 64 samples: the largest power of two not above it.
    assert ClosedLoop(_random_h(), _settings()).block_frames == 64


@pytest.mark.parametrize(
    ("settings", "match"),
    [
        (
            DspMatrixSettings({(ZONES[0], LOBES[0]): Crosspoint(0.0, 0.01)}, common_latency_ms=0.5),
            "whole number",
        ),
        (
            DspMatrixSettings(
                {(ZoneId(uuid.uuid4()), LOBES[0]): Crosspoint(0.0, 0.0)}, common_latency_ms=0.5
            ),
            "not in H",
        ),
    ],
)
def test_refuses_bad_settings(settings: DspMatrixSettings, match: str) -> None:
    with pytest.raises(InvalidSimulationParameterError, match=match):
        ClosedLoop(_random_h(), settings)


def test_refuses_gains_for_unknown_lobes_or_zones() -> None:
    # lobe_to_zone refuses them; a silent ignore would make G differ from the prediction.
    settings = DspMatrixSettings(
        _settings().crosspoints,
        input_gain_db={LobeId(uuid.uuid4()): 0.0},
        common_latency_ms=LATENCY_MS,
    )
    with pytest.raises(InvalidSimulationParameterError, match="not in H"):
        ClosedLoop(_random_h(), settings)


def test_refuses_a_loop_shorter_than_one_block() -> None:
    with pytest.raises(InvalidSimulationParameterError, match="under one block"):
        ClosedLoop(_random_h(first=2), _settings(), block_frames=64)


def _pure_delay(gain: float, delay: int) -> ImpulseResponses[LobeId, ZoneId]:
    samples = np.zeros((1, 1, delay + 1))
    samples[0, 0, delay] = gain
    return ImpulseResponses(samples, FS_HZ, LOBES[:1], ZONES[:1])


def test_pure_delay_loop_rings_exactly_above_unity_loop_gain() -> None:
    # Loop gain 0.5 · master: unity at master = +6.02 dB, a known answer for every frequency.
    h = _pure_delay(0.5, 480)
    settings = DspMatrixSettings({(ZONES[0], LOBES[0]): Crosspoint(0.0, 0.0)})
    assert not rings(h, DspMatrixSettings(settings.crosspoints, master_db=5.8))
    assert rings(h, DspMatrixSettings(settings.crosspoints, master_db=6.2))
    threshold = simulated_ring_threshold_db(h, settings, low_db=0.0, high_db=12.0)
    # The bisection stops at 0.05 dB; the decision itself is exact for a pure delay.
    assert threshold == pytest.approx(20 * math.log10(2.0), abs=0.05)


def test_a_bracket_that_does_not_bracket_is_refused() -> None:
    h = _pure_delay(0.5, 480)
    settings = DspMatrixSettings({(ZONES[0], LOBES[0]): Crosspoint(0.0, 0.0)})
    with pytest.raises(InvalidSimulationParameterError, match="bracket"):
        simulated_ring_threshold_db(h, settings, low_db=8.0, high_db=12.0)


def test_runs_only_whole_blocks_of_the_right_width() -> None:
    loop = ClosedLoop(_random_h(), _settings())
    with pytest.raises(InvalidSimulationParameterError, match="whole blocks"):
        loop.run(np.zeros((loop.block_frames + 1, 2)))
    with pytest.raises(InvalidSimulationParameterError, match="excitation"):
        loop.run(np.zeros((loop.block_frames, 3)))


class TestZonesAndScale:
    def test_zone_signals_are_g_applied_to_the_lobes(self) -> None:
        loop = ClosedLoop(_random_h(), _settings())
        rng = np.random.default_rng(3)
        n = 20 * loop.block_frames
        lobes, zones = loop.run_with_zones(rng.standard_normal((n, 2)))
        master = 10 ** (-6.0 / 20)
        expected = np.zeros((n, 2))
        expected[48:, 0] = master * 10 ** (-3.0 / 20) * lobes[:-48, 1]
        expected[:, 1] = master * lobes[:, 0]
        # Same products, no FFT in between: rounding only.
        assert np.allclose(zones, expected, atol=1e-12)

    def test_a_zero_scale_opens_the_loop_from_that_block(self) -> None:
        # The E-STOP mutes CL_Master mid-run: from that block the zones carry nothing.
        loop = ClosedLoop(_random_h(), _settings(master_db=0.0))
        block = loop.block_frames
        n = 20 * block
        excitation = np.random.default_rng(4).standard_normal((n, 2))
        scale = np.ones(20)
        scale[8:] = 0.0
        _, zones = loop.run_with_zones(excitation, block_scale=scale)
        assert np.any(zones[: 8 * block])
        assert not np.any(zones[8 * block :])

    def test_zone_limit_clips_like_a_converter_at_full_scale(self) -> None:
        loop = ClosedLoop(_pure_delay(0.5, 480), _single(master_db=12.0), zone_limit=1.0)
        n = 400 * loop.block_frames
        excitation = np.zeros((n, 1))
        excitation[0, 0] = 1.0
        lobes, zones = loop.run_with_zones(excitation)
        assert np.max(np.abs(zones)) <= 1.0
        assert np.all(np.isfinite(lobes))

    def test_rejects_a_scale_of_the_wrong_length(self) -> None:
        loop = ClosedLoop(_random_h(), _settings())
        with pytest.raises(InvalidSimulationParameterError, match="block_scale"):
            loop.run_with_zones(np.zeros((2 * loop.block_frames, 2)), block_scale=np.ones(3))


def _single(master_db: float) -> DspMatrixSettings:
    return DspMatrixSettings({(ZONES[0], LOBES[0]): Crosspoint(0.0, 0.0)}, master_db=master_db)
