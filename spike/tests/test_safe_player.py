"""Tests for the E-STOP-gated stimulus source (CLAUDE.md §6, ADR-0016)."""

import math
import threading

import numpy as np
import pytest

from bench.safe_player import (
    ESTOP_AUDIO_BUDGET_S,
    LatencyBudgetError,
    SafeBlockSource,
    check_latency_budget,
)
from clarivo.application import OutputPath, SafetyGuard
from clarivo.application.errors import EmergencyStopActiveError, LevelAboveCeilingError

FS_HZ = 48_000.0
BLOCK = 256


def _stimulus(n: int = 10 * BLOCK) -> np.ndarray:
    t = np.arange(n) / FS_HZ
    return 0.3 * np.sin(2 * np.pi * 1_000.0 * t)


def _source(guard: SafetyGuard, level_dbfs: float = -20.0) -> SafeBlockSource:
    return SafeBlockSource(
        _stimulus(), guard=guard, path=OutputPath.ZONE_STIMULUS, level_dbfs=level_dbfs
    )


class TestLevel:
    def test_peak_is_scaled_to_the_authorised_level(self) -> None:
        source = _source(SafetyGuard(), level_dbfs=-20.0)
        played = np.concatenate([source.next_block(BLOCK) for _ in range(10)])
        assert 20 * math.log10(np.max(np.abs(played))) == pytest.approx(-20.0, abs=1e-9)

    def test_level_above_ceiling_is_refused_before_any_block(self) -> None:
        # Zone stimulus ceiling is -12 dBFS (decision 1.0-Q1).
        with pytest.raises(LevelAboveCeilingError):
            _source(SafetyGuard(), level_dbfs=-6.0)

    def test_tripped_guard_refuses_a_new_source(self) -> None:
        guard = SafetyGuard()
        guard.trip("test")
        with pytest.raises(EmergencyStopActiveError):
            _source(guard)

    def test_silent_stimulus_is_refused(self) -> None:
        with pytest.raises(ValueError, match="silent"):
            SafeBlockSource(
                np.zeros(100), guard=SafetyGuard(), path=OutputPath.G_TEST, level_dbfs=-30.0
            )


class TestEstop:
    def test_trip_silences_the_next_block_and_every_block_after(self) -> None:
        guard = SafetyGuard()
        source = _source(guard)
        assert np.any(source.next_block(BLOCK) != 0.0)
        guard.trip("E-STOP")
        for _ in range(5):
            np.testing.assert_array_equal(source.next_block(BLOCK), 0.0)

    def test_stays_silent_after_reset(self) -> None:
        # A tripped source never resumes; a new measurement needs a new source.
        guard = SafetyGuard()
        source = _source(guard)
        guard.trip("E-STOP")
        source.next_block(BLOCK)
        guard.reset()
        np.testing.assert_array_equal(source.next_block(BLOCK), 0.0)
        assert source.stopped

    def test_trip_from_another_thread_is_seen_at_the_next_block(self) -> None:
        guard = SafetyGuard()
        source = _source(guard)
        source.next_block(BLOCK)
        worker = threading.Thread(target=guard.trip, args=("E-STOP from keyboard thread",))
        worker.start()
        worker.join()
        np.testing.assert_array_equal(source.next_block(BLOCK), 0.0)

    def test_error_while_filling_trips_and_outputs_silence(self) -> None:
        guard = SafetyGuard()
        source = _source(guard)
        out = np.ones((BLOCK, 4))
        with pytest.raises(IndexError):
            source.fill(out, channel=7)  # no such output channel
        assert guard.is_tripped()
        np.testing.assert_array_equal(out, 0.0)

    def test_trip_from_the_device_loop(self) -> None:
        guard = SafetyGuard()
        source = _source(guard)
        source.trip("keyboard E-STOP")
        assert guard.trip_reason == "keyboard E-STOP"
        np.testing.assert_array_equal(source.next_block(BLOCK), 0.0)


class TestFill:
    def test_stimulus_goes_to_one_channel_others_silent(self) -> None:
        source = _source(SafetyGuard())
        out = np.ones((BLOCK, 4))
        source.fill(out, channel=2)
        np.testing.assert_array_equal(out[:, [0, 1, 3]], 0.0)
        assert np.any(out[:, 2] != 0.0)

    def test_end_of_stimulus_is_padded_with_silence(self) -> None:
        source = SafeBlockSource(
            _stimulus(BLOCK + 10), guard=SafetyGuard(), path=OutputPath.G_TEST, level_dbfs=-30.0
        )
        source.next_block(BLOCK)
        block = source.next_block(BLOCK)
        np.testing.assert_array_equal(block[10:], 0.0)
        assert source.finished


class TestLatencyBudget:
    def test_budget_is_adr_0016(self) -> None:
        assert ESTOP_AUDIO_BUDGET_S == 0.050

    def test_small_block_and_latency_pass(self) -> None:
        # 1024 frames at 48 kHz = 21.3 ms, plus 10 ms device latency.
        check_latency_budget(block_frames=1024, fs_hz=FS_HZ, output_latency_s=0.010)

    def test_over_budget_is_refused(self) -> None:
        # 2048 frames = 42.7 ms, plus 10 ms > 50 ms.
        with pytest.raises(LatencyBudgetError, match="50"):
            check_latency_budget(block_frames=2048, fs_hz=FS_HZ, output_latency_s=0.010)

    @pytest.mark.parametrize(("frames", "latency_s"), [(0, 0.01), (256, -0.001), (256, math.nan)])
    def test_invalid_values_are_refused(self, frames: int, latency_s: float) -> None:
        with pytest.raises(ValueError):
            check_latency_budget(block_frames=frames, fs_hz=FS_HZ, output_latency_s=latency_s)
