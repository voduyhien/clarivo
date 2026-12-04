"""Tests for the simulated bench (it must behave like the real one for the safety paths)."""

import math
from pathlib import Path

import numpy as np
import pytest

from bench.config import load_config
from bench.safe_player import SafeBlockSource
from bench.simulate import (
    ACOUSTIC_GAIN,
    LOOPBACK_DELAY_S,
    RoomCondition,
    SimulatedBench,
    delayed_impulse,
)
from clarivo.application import OutputPath, SafetyGuard
from clarivo.dsp.delay import estimate_delay_samples

EXAMPLE = Path(__file__).resolve().parents[1] / "bench.example.toml"
DOUBLE_DB = 20 * math.log10(2.0)  # amplitude x 2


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


class TestRoomConditions:
    def _bench(self, **conditions: RoomCondition) -> SimulatedBench:
        config = load_config(EXAMPLE, guard=SafetyGuard())
        return SimulatedBench(config, seed=1, conditions=conditions)

    def test_no_condition_is_the_plain_room(self) -> None:
        bench = self._bench()
        np.testing.assert_array_equal(
            bench.scenario_ir("Z1", "L2", "ref", run=0), bench.acoustic_ir("Z1", "L2")
        )

    def test_lobe_gain_scales_only_that_lobe(self) -> None:
        bench = self._bench(louder=RoomCondition(lobe_gain_db={"L2": 1.0}))
        np.testing.assert_allclose(
            bench.scenario_ir("Z1", "L2", "louder", run=0),
            10 ** (1.0 / 20) * bench.acoustic_ir("Z1", "L2"),
        )
        np.testing.assert_array_equal(
            bench.scenario_ir("Z1", "L1", "louder", run=0), bench.acoustic_ir("Z1", "L1")
        )

    def test_reflection_adds_a_delayed_copy_of_the_direct_sound(self) -> None:
        bench = self._bench(door=RoomCondition(reflection_delay_s=3e-3, reflection_gain=0.5))
        extra = bench.scenario_ir("Z2", "M23", "door", run=0) - bench.acoustic_ir("Z2", "M23")
        fs = 48_000.0
        delay = (bench.acoustic_delay_s("Z2", "M23") + 3e-3) * fs
        expected = ACOUSTIC_GAIN * 0.5 * delayed_impulse(extra.size, delay)
        np.testing.assert_allclose(extra, expected, atol=1e-15)

    def test_jitter_changes_the_reflection_from_run_to_run_reproducibly(self) -> None:
        walking = RoomCondition(reflection_delay_s=2e-3, reflection_gain=0.3, reflection_jitter=0.1)
        bench = self._bench(walking=walking)
        run0 = bench.scenario_ir("Z1", "L1", "walking", run=0)
        run1 = bench.scenario_ir("Z1", "L1", "walking", run=1)
        assert not np.allclose(run0, run1)
        np.testing.assert_array_equal(run0, bench.scenario_ir("Z1", "L1", "walking", run=0))

    def test_route_selects_the_scenario(self) -> None:
        # Same noise seed, +6 dB on L1: the recorded L1 doubles, apart from the -80 dBFS noise.
        guard = SafetyGuard()
        plain, louder = self._bench(), self._bench(up=RoomCondition(lobe_gain_db={"L1": DOUBLE_DB}))
        recs = []
        for bench, route in ((plain, "Z1@ref"), (louder, "Z1@up")):
            recs.append(
                bench.play_and_record(
                    _source(guard, 48_000),
                    output=0,
                    inputs=[10],
                    n_frames=48_000,
                    route=route,
                    poll_estop=lambda: False,
                )[:, 0]
            )
        ratio = np.sqrt(np.mean(recs[1] ** 2) / np.mean(recs[0] ** 2))
        assert ratio == pytest.approx(2.0, rel=0.01)  # noise is ~40 dB below the signal

    def test_zone_gain_scales_every_path_of_that_zone(self) -> None:
        bench = self._bench(z2=RoomCondition(zone_gain_db={"Z2": -2.0}))
        for receiver in ("L1", "M23"):
            np.testing.assert_allclose(
                bench.scenario_ir("Z2", receiver, "z2", run=0),
                10 ** (-2.0 / 20) * bench.acoustic_ir("Z2", receiver),
            )
            np.testing.assert_array_equal(
                bench.scenario_ir("Z1", receiver, "z2", run=0), bench.acoustic_ir("Z1", receiver)
            )

    def test_unknown_zone_in_a_condition_is_refused(self) -> None:
        with pytest.raises(ValueError, match="Z9"):
            self._bench(bad=RoomCondition(zone_gain_db={"Z9": 1.0}))

    def test_unknown_lobe_in_a_condition_is_refused(self) -> None:
        with pytest.raises(ValueError, match="L9"):
            self._bench(bad=RoomCondition(lobe_gain_db={"L9": 1.0}))
