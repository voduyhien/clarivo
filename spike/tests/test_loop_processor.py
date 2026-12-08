"""The audio-callback side of the Scarlett software loop, driven block by block (no thread)."""

import numpy as np
import pytest

from bench.devices import EmergencyStoppedError
from bench.safe_player import SafeBlockSource
from bench.scarlett_loop import LoopError, LoopProcessor
from clarivo.application import OutputPath, SafetyGuard

BLOCK = 64
# Device columns: 0 = M23, 1 = lobe L1, 2 = loopback; output channel 1.
LOBE_COLUMNS = (1,)
RECORD_COLUMNS = (2, 0, 1)
OUTPUT = 1
N_OUT = 2
CEILING_DBFS = -12.0
LAG_LIMIT_FRAMES = 4 * BLOCK
MUTED_BACKLOG_FRAMES = 2 * BLOCK


def _processor(guard: SafetyGuard) -> LoopProcessor:
    return LoopProcessor(
        guard=guard,
        lobe_columns=LOBE_COLUMNS,
        record_columns=RECORD_COLUMNS,
        output_channel=OUTPUT,
        output_ceiling_dbfs=CEILING_DBFS,
        lag_limit_frames=LAG_LIMIT_FRAMES,
        muted_backlog_frames=MUTED_BACKLOG_FRAMES,
    )


def _block(lobe: np.ndarray, *, m23: float = 0.5, loopback: float = 0.25) -> np.ndarray:
    data = np.empty((lobe.size, 3), dtype=np.float32)
    data[:, 0] = m23
    data[:, 1] = lobe
    data[:, 2] = loopback
    return data


def _run(processor: LoopProcessor, lobe: np.ndarray, *, status: str = "") -> np.ndarray:
    outdata = np.full((lobe.size, N_OUT), 9.0, dtype=np.float32)
    processor.callback(_block(lobe), outdata, lobe.size, None, status)
    return outdata


def _impulse(at: int = 0, value: float = 0.01) -> np.ndarray:
    lobe = np.zeros(BLOCK)
    lobe[at] = value
    return lobe


def test_idle_outputs_silence_and_records_nothing() -> None:
    processor = _processor(SafetyGuard())
    out = _run(processor, _impulse())
    np.testing.assert_array_equal(out, 0.0)
    assert processor.backlog_frames == 0


def test_loop_output_is_master_times_crosspoint_times_delayed_lobe() -> None:
    processor = _processor(SafetyGuard())
    processor.set_crosspoints(gains=np.array([10 ** (-6 / 20)]), delays_samples=np.array([3]))
    processor.set_master_db(-20.0)
    _run(processor, np.zeros(BLOCK))  # the gain fades in over this block
    lobe = np.random.default_rng(0).normal(0.0, 0.01, BLOCK)
    out = _run(processor, lobe)
    expected = np.concatenate([np.zeros(3), lobe[:-3]]) * 10 ** (-26 / 20)
    # float32 output buffer: 6e-8 relative.
    np.testing.assert_allclose(out[:, OUTPUT], expected, rtol=1e-6, atol=1e-9)
    np.testing.assert_array_equal(out[:, 0], 0.0)


def test_delay_reaches_across_blocks() -> None:
    processor = _processor(SafetyGuard())
    processor.set_crosspoints(gains=np.array([1.0]), delays_samples=np.array([BLOCK + 5]))
    processor.set_master_db(0.0)
    _run(processor, np.zeros(BLOCK))
    _run(processor, _impulse(at=10))
    out = _run(processor, np.zeros(BLOCK))
    expected = np.zeros(BLOCK)
    expected[15] = 0.01
    np.testing.assert_allclose(out[:, OUTPUT], expected, atol=1e-9)


def test_unmute_fades_in_over_one_block_and_mute_is_immediate() -> None:
    processor = _processor(SafetyGuard())
    processor.set_crosspoints(gains=np.array([1.0]), delays_samples=np.array([0]))
    processor.set_master_db(0.0)
    ones = np.full(BLOCK, 0.01)
    first = _run(processor, ones)[:, OUTPUT]
    np.testing.assert_allclose(first, 0.01 * np.arange(1, BLOCK + 1) / BLOCK, rtol=1e-6)
    processor.mute()
    np.testing.assert_array_equal(_run(processor, ones), 0.0)


def test_level_change_crossfades_over_one_block() -> None:
    processor = _processor(SafetyGuard())
    processor.set_crosspoints(gains=np.array([1.0]), delays_samples=np.array([0]))
    processor.set_master_db(-6.0)
    ones = np.full(BLOCK, 0.01)
    _run(processor, ones)
    processor.set_master_db(0.0)
    out = _run(processor, ones)[:, OUTPUT]
    low = 10 ** (-6 / 20)
    ramp = low + (1.0 - low) * np.arange(1, BLOCK + 1) / BLOCK
    np.testing.assert_allclose(out, 0.01 * ramp, rtol=1e-6)


def test_trip_silences_at_once_and_stays_muted_after_a_reset() -> None:
    guard = SafetyGuard()
    processor = _processor(guard)
    processor.set_crosspoints(gains=np.array([1.0]), delays_samples=np.array([0]))
    processor.set_master_db(0.0)
    ones = np.full(BLOCK, 0.01)
    _run(processor, ones)
    guard.trip("test")
    np.testing.assert_array_equal(_run(processor, ones), 0.0)
    guard.reset()
    # A reset never reopens the loop by itself: only a new set_master_db does.
    np.testing.assert_array_equal(_run(processor, ones), 0.0)
    assert processor.muted


def test_output_above_the_ceiling_trips_instead_of_clipping() -> None:
    guard = SafetyGuard()
    processor = _processor(guard)
    processor.set_crosspoints(gains=np.array([1.0]), delays_samples=np.array([0]))
    processor.set_master_db(0.0)
    _run(processor, np.zeros(BLOCK))
    loud = np.full(BLOCK, 10 ** (-11 / 20))  # 1 dB over the ceiling
    out = _run(processor, loud)
    np.testing.assert_array_equal(out, 0.0)
    assert guard.is_tripped()
    assert "ceiling" in (guard.trip_reason or "")


def test_device_problem_while_the_loop_is_open_trips() -> None:
    guard = SafetyGuard()
    processor = _processor(guard)
    processor.set_crosspoints(gains=np.array([1.0]), delays_samples=np.array([0]))
    processor.set_master_db(-30.0)
    out = _run(processor, np.full(BLOCK, 0.01), status="input overflow")
    np.testing.assert_array_equal(out, 0.0)
    assert "input overflow" in (guard.trip_reason or "")
    assert processor.problems == ["input overflow"]


def test_device_problem_while_muted_is_kept_but_does_not_trip() -> None:
    guard = SafetyGuard()
    processor = _processor(guard)
    processor.set_crosspoints(gains=np.array([1.0]), delays_samples=np.array([0]))
    _run(processor, np.zeros(BLOCK), status="output underflow")
    assert not guard.is_tripped()
    assert processor.problems == ["output underflow"]


def test_records_the_chosen_columns_in_order() -> None:
    processor = _processor(SafetyGuard())
    processor.set_crosspoints(gains=np.array([1.0]), delays_samples=np.array([0]))
    _run(processor, np.full(BLOCK, 0.125))
    recorded = processor.take(BLOCK, timeout_s=0.1)
    np.testing.assert_array_equal(recorded[:, 0], 0.25)  # loopback
    np.testing.assert_array_equal(recorded[:, 1], 0.5)  # M23
    np.testing.assert_array_equal(recorded[:, 2], 0.125)  # lobe


def test_take_splits_and_joins_blocks() -> None:
    processor = _processor(SafetyGuard())
    processor.set_crosspoints(gains=np.array([1.0]), delays_samples=np.array([0]))
    _run(processor, np.arange(BLOCK) / BLOCK)
    _run(processor, 1.0 + np.arange(BLOCK) / BLOCK)
    first = processor.take(BLOCK // 2, timeout_s=0.1)
    second = processor.take(BLOCK, timeout_s=0.1)
    np.testing.assert_allclose(first[:, 2], np.arange(BLOCK // 2) / BLOCK, rtol=1e-6)
    np.testing.assert_allclose(
        second[:, 2], (np.arange(BLOCK // 2, BLOCK + BLOCK // 2)) / BLOCK, rtol=1e-6
    )


def test_muted_backlog_keeps_only_the_newest_blocks() -> None:
    processor = _processor(SafetyGuard())
    processor.set_crosspoints(gains=np.array([1.0]), delays_samples=np.array([0]))
    for k in range(5):
        _run(processor, np.full(BLOCK, float(k)))
    assert processor.backlog_frames == MUTED_BACKLOG_FRAMES
    recorded = processor.take(BLOCK, timeout_s=0.1)
    np.testing.assert_array_equal(recorded[:, 2], 3.0)


def test_unmute_drops_what_was_recorded_while_muted() -> None:
    processor = _processor(SafetyGuard())
    processor.set_crosspoints(gains=np.array([1.0]), delays_samples=np.array([0]))
    _run(processor, np.full(BLOCK, 1.0))
    processor.set_master_db(-40.0)
    assert processor.backlog_frames == 0
    _run(processor, np.full(BLOCK, 2.0))
    np.testing.assert_array_equal(processor.take(BLOCK, timeout_s=0.1)[:, 2], 2.0)


def test_a_reader_falling_behind_an_open_loop_trips() -> None:
    guard = SafetyGuard()
    processor = _processor(guard)
    processor.set_crosspoints(gains=np.array([1.0]), delays_samples=np.array([0]))
    processor.set_master_db(-40.0)
    for _ in range(LAG_LIMIT_FRAMES // BLOCK):
        _run(processor, np.zeros(BLOCK))
    assert not guard.is_tripped()
    out = _run(processor, np.full(BLOCK, 0.01))
    np.testing.assert_array_equal(out, 0.0)
    assert "behind" in (guard.trip_reason or "")


def test_take_times_out_when_no_block_arrives() -> None:
    guard = SafetyGuard()
    processor = _processor(guard)
    with pytest.raises(LoopError, match="stopped delivering"):
        processor.take(BLOCK, timeout_s=0.01)
    assert guard.trip_reason == "audio stream stalled"


def test_probe_plays_the_source_and_records() -> None:
    guard = SafetyGuard()
    processor = _processor(guard)
    stimulus = np.sin(np.arange(3 * BLOCK) / 5.0)
    source = SafeBlockSource(stimulus, guard=guard, path=OutputPath.ZONE_STIMULUS, level_dbfs=-20.0)
    processor.start_probe(source)
    outs = [_run(processor, np.zeros(BLOCK))[:, OUTPUT] for _ in range(3)]
    np.testing.assert_allclose(np.concatenate(outs), source.signal, rtol=1e-6, atol=1e-9)
    assert processor.take(3 * BLOCK, timeout_s=0.1).shape == (3 * BLOCK, 3)
    processor.idle()
    np.testing.assert_array_equal(_run(processor, np.zeros(BLOCK)), 0.0)


def test_error_in_the_callback_trips_silences_and_is_kept() -> None:
    guard = SafetyGuard()
    processor = _processor(guard)
    processor.set_crosspoints(gains=np.array([1.0]), delays_samples=np.array([0]))
    processor.set_master_db(0.0)
    outdata = np.full((BLOCK, N_OUT), 9.0, dtype=np.float32)
    # Two input columns where three are read: the loopback column does not exist.
    with pytest.raises(IndexError):
        processor.callback(np.zeros((BLOCK, 2)), outdata, BLOCK, None, "")
    np.testing.assert_array_equal(outdata, 0.0)
    assert guard.is_tripped()
    assert isinstance(processor.error, IndexError)
    with pytest.raises(LoopError, match="callback"):
        processor.take(BLOCK, timeout_s=0.01)


def test_refuses_crosspoints_of_the_wrong_shape_or_negative_delay() -> None:
    processor = _processor(SafetyGuard())
    with pytest.raises(LoopError, match="one gain and one delay per lobe"):
        processor.set_crosspoints(gains=np.array([1.0, 1.0]), delays_samples=np.array([0, 0]))
    with pytest.raises(LoopError, match=">= 0"):
        processor.set_crosspoints(gains=np.array([1.0]), delays_samples=np.array([-1]))


def test_refuses_to_unmute_while_tripped_or_outside_the_loop() -> None:
    guard = SafetyGuard()
    processor = _processor(guard)
    with pytest.raises(LoopError, match="crosspoints"):
        processor.set_master_db(-40.0)
    processor.set_crosspoints(gains=np.array([1.0]), delays_samples=np.array([0]))
    guard.trip("test")
    with pytest.raises(EmergencyStoppedError, match="test"):
        processor.set_master_db(-40.0)
    assert processor.muted


def test_a_longer_delay_set_while_running_keeps_the_delay_line_valid() -> None:
    # The callback sizes its own delay memory, so switching from 5 samples to more than a
    # block between two callbacks can never leave the memory shorter than the delay.
    processor = _processor(SafetyGuard())
    processor.set_crosspoints(gains=np.array([1.0]), delays_samples=np.array([5]))
    processor.set_master_db(0.0)
    _run(processor, np.zeros(BLOCK))
    processor.set_crosspoints(gains=np.array([1.0]), delays_samples=np.array([BLOCK + 20]))
    processor.set_master_db(0.0)
    _run(processor, _impulse(at=1))
    out = _run(processor, np.zeros(BLOCK))[:, OUTPUT]
    expected = np.zeros(BLOCK)
    expected[21] = 0.01
    np.testing.assert_allclose(out, expected, atol=1e-9)


def test_a_device_problem_after_the_latency_is_locked_trips_even_muted() -> None:
    guard = SafetyGuard()
    processor = _processor(guard)
    processor.set_crosspoints(gains=np.array([1.0]), delays_samples=np.array([0]))
    processor.lock_latency()
    _run(processor, np.zeros(BLOCK), status="input overflow")
    assert "input overflow" in (guard.trip_reason or "")
