"""Tests for the simulated bench (it must behave like the real one for the safety paths)."""

from pathlib import Path

import numpy as np
import pytest

from bench.config import load_config
from bench.safe_player import SafeBlockSource
from bench.simulate import LOOPBACK_DELAY_S, SimulatedBench, delayed_impulse
from clarivo.application import OutputPath, SafetyGuard
from clarivo.dsp.delay import estimate_delay_samples

EXAMPLE = Path(__file__).resolve().parents[1] / "bench.example.toml"


def _bench() -> tuple[SimulatedBench, SafetyGuard]:
    guard = SafetyGuard()
    config = load_config(EXAMPLE, guard=guard)
    return SimulatedBench(config, seed=1), guard


def _source(guard: SafetyGuard, n: int = 4_800) -> SafeBlockSource:
    rng = np.random.default_rng(0)
    return SafeBlockSource(
        rng.standard_normal(n), guard=guard, path=OutputPath.ZONE_STIMULUS, level_dbfs=-20.0
    )


def test_delayed_impulse_peaks_at_the_fractional_delay() -> None:
    # Same requirement as task 1.1: within 0.1 sample.
    assert estimate_delay_samples(delayed_impulse(1_024, 300.37)) == pytest.approx(300.37, abs=0.1)


def test_delayed_impulse_refuses_a_delay_that_would_wrap() -> None:
    with pytest.raises(ValueError, match="sinc window"):
        delayed_impulse(1_024, 10.0)


def test_loopback_is_the_stimulus_delayed() -> None:
    bench, guard = _bench()
    played = _source(guard).next_block(4_800)  # the same samples the measured source plays
    recording = bench.play_and_record(
        _source(guard), output=0, inputs=[0], n_frames=9_600, route="Z1", poll_estop=lambda: False
    )
    lag = int(np.argmax(np.correlate(recording[:, 0], played, mode="full"))) - (played.size - 1)
    assert lag == round(LOOPBACK_DELAY_S * 48_000)


def test_estop_key_silences_the_rest_of_the_stimulus() -> None:
    bench, guard = _bench()
    source = _source(guard, n=48_000)
    polls = iter([False, False, True])
    recording = bench.play_and_record(
        source,
        output=0,
        inputs=[0],
        n_frames=48_000,
        route="Z1",
        poll_estop=lambda: next(polls, False),
    )
    assert guard.is_tripped()
    assert source.stopped
    # Two blocks of 1024 played, then silence (plus the -80 dBFS simulated noise).
    late = recording[2 * 1_024 + 1_000 :, 0]
    assert np.max(np.abs(late)) < 1e-3
