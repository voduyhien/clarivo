"""Unit tests for the feedback detector: it trips the SafetyGuard when the loop rings, and on
nothing else (CLAUDE.md §6, ADR-0016).

Two kinds of signals: synthetic ones (white noise at -60 dBFS as the room, a sine growing at a
known rate, steady or bursting tones) and a simulated feedback loop with a known threshold
(``loop_fixtures``: threshold at 0 dB loop gain).
"""

import dataclasses
import math
import threading

import numpy as np
import pytest
from loop_fixtures import RESONANCE_HZ, simulate_loop

from clarivo.application import SafetyGuard
from clarivo.application.feedback_detector import (
    DEFAULT_DETECTOR_SETTINGS,
    Detection,
    DetectionKind,
    FeedbackDetector,
)

FS_HZ = 48_000.0
BLOCK = 512
NOISE_RMS = 1e-3  # -60 dBFS white noise: a quiet room at the bench's mic gain


def _noise(seconds: float, channels: int = 2, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return NOISE_RMS * rng.standard_normal((round(seconds * FS_HZ), channels))


def _tone(seconds: float, freq_hz: float, level_db: np.ndarray | float) -> np.ndarray:
    t = np.arange(round(seconds * FS_HZ)) / FS_HZ
    return 10 ** (np.asarray(level_db) / 20) * np.sin(2 * np.pi * freq_hz * t)


def _run(signal: np.ndarray, block: int = BLOCK) -> tuple[Detection | None, SafetyGuard, float]:
    """Feed the signal block by block; return the detection, the guard and its time in s."""
    guard = SafetyGuard()
    detector = FeedbackDetector(guard, fs_hz=FS_HZ, n_channels=signal.shape[1])
    for start in range(0, signal.shape[0], block):
        detection = detector.feed(signal[start : start + block])
        if detection is not None:
            return detection, guard, (start + block) / FS_HZ
    return None, guard, math.inf


def test_a_quiet_room_does_not_trip() -> None:
    detection, guard, _ = _run(_noise(5.0))
    assert detection is None
    assert not guard.is_tripped()


def test_a_steady_hum_does_not_trip() -> None:
    # Prominent (40 dB above the noise) but not growing.
    signal = _noise(4.0)
    signal[:, 0] += _tone(4.0, 100.0, -40.0)
    assert _run(signal)[0] is None


def test_speech_like_bursts_do_not_trip() -> None:
    # A tone switched on and off 4 times a second (syllable rate): prominent, but its level does
    # not fit a rising line.
    t = np.arange(round(4.0 * FS_HZ)) / FS_HZ
    gate = (np.sin(2 * np.pi * 4.0 * t) > 0).astype(float)
    signal = _noise(4.0)
    signal[:, 1] += gate * _tone(4.0, 800.0, -35.0)
    assert _run(signal)[0] is None


def test_a_level_step_does_not_trip() -> None:
    # A tone that jumps by 10 dB (someone starts whistling louder): correlation with a ramp is at
    # most √3/2 = 0.87, below the 0.95 asked.
    t = np.arange(round(4.0 * FS_HZ)) / FS_HZ
    level = np.where(t < 2.0, -45.0, -35.0)
    signal = _noise(4.0)
    signal[:, 0] += _tone(4.0, 1_200.0, level)
    assert _run(signal)[0] is None


def test_growing_feedback_trips_at_its_frequency() -> None:
    # A loop 0.5 dB over unity with a 25 ms delay grows at 20 dB/s. Starting 10 dB below the
    # noise it is prominent after about 1 s and fills the 1 s growth window by about 2 s, while
    # still about 20 dB under the -20 dBFS ceiling, so the growth rule (not the ceiling) trips.
    t = np.arange(round(4.0 * FS_HZ)) / FS_HZ
    signal = _noise(4.0)
    signal[:, 1] += _tone(4.0, 1_003.0, -80.0 + 20.0 * t)
    detection, guard, at_s = _run(signal)
    assert detection is not None
    assert detection.kind is DetectionKind.GROWING_PEAK
    assert detection.channel == 1
    # Quadratic peak interpolation, 0.1 bin (see test_feedback_dsp).
    assert detection.frequency_hz == pytest.approx(1_003.0, abs=0.1 * FS_HZ / 4_096)
    # The fit runs over the last 1 s, partly while the sine is still emerging from the noise,
    # which flattens the start of the line; 2 dB/s (10 %) covers that bias.
    assert detection.growth_db_per_s == pytest.approx(20.0, abs=2.0)
    assert at_s < 2.5
    assert detection.level_dbfs < DEFAULT_DETECTOR_SETTINGS.ceiling_dbfs
    assert guard.is_tripped()
    assert "1003 Hz" in (guard.trip_reason or "")


def test_a_level_above_the_ceiling_trips_at_once() -> None:
    signal = _noise(0.5)
    signal[1_000, 0] = 0.2  # -14 dBFS, one sample
    detection, guard, at_s = _run(signal)
    assert detection is not None
    assert detection.kind is DetectionKind.LEVEL_CEILING
    assert detection.channel == 0
    assert detection.level_dbfs == pytest.approx(20 * math.log10(0.2))
    assert at_s == (1_000 // BLOCK + 1) * BLOCK / FS_HZ  # the block that holds the sample
    assert guard.is_tripped()


def test_the_result_does_not_depend_on_the_block_size() -> None:
    t = np.arange(round(4.0 * FS_HZ)) / FS_HZ
    signal = _noise(4.0)
    signal[:, 0] += _tone(4.0, 2_500.0, -80.0 + 20.0 * t)
    detections = [_run(signal, block)[0] for block in (64, 333, 4_096)]
    assert all(d is not None for d in detections)
    assert len({(d.channel, d.frequency_hz) for d in detections if d is not None}) == 1


def test_a_trip_from_the_audio_thread_is_seen_by_the_main_thread() -> None:
    guard = SafetyGuard()
    detector = FeedbackDetector(guard, fs_hz=FS_HZ, n_channels=1)
    loud = np.full((BLOCK, 1), 0.5)
    worker = threading.Thread(target=detector.feed, args=(loud,))
    worker.start()
    worker.join()
    assert guard.is_tripped()


def test_after_a_detection_it_keeps_reporting_it() -> None:
    guard = SafetyGuard()
    detector = FeedbackDetector(guard, fs_hz=FS_HZ, n_channels=1)
    first = detector.feed(np.full((BLOCK, 1), 0.5))
    assert detector.feed(np.zeros((BLOCK, 1))) is first
    assert detector.detection is first


def test_wrong_block_shape_is_refused() -> None:
    detector = FeedbackDetector(SafetyGuard(), fs_hz=FS_HZ, n_channels=2)
    with pytest.raises(ValueError, match="channels"):
        detector.feed(np.zeros((BLOCK, 3)))


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"n_fft": 0}, "n_fft"),
        ({"hop_samples": 0}, "hop_samples"),
        ({"hop_samples": 8_192}, "hop_samples"),
        ({"min_prominence_db": 0.0}, "prominence"),
        ({"min_rise_db": 0.0}, "rise"),
        ({"growth_window_s": 0.0}, "window"),
        ({"min_correlation": 1.5}, "correlation"),
        ({"ceiling_dbfs": 1.0}, "ceiling"),
        ({"band_hz": (1_000.0, 500.0)}, "band"),
        ({"max_candidates": 0}, "candidates"),
        ({"baseline_s": 0.0}, "baseline"),
        ({"new_peak_rise_db": 0.0}, "new_peak"),
        ({"sustain_s": 0.0}, "sustain"),
    ],
)
def test_invalid_settings_are_refused(change: dict[str, object], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        dataclasses.replace(DEFAULT_DETECTOR_SETTINGS, **change)  # type: ignore[arg-type]


def test_settings_must_fit_the_sample_rate() -> None:
    with pytest.raises(ValueError, match="window"):
        FeedbackDetector(
            SafetyGuard(),
            fs_hz=FS_HZ,
            n_channels=1,
            settings=dataclasses.replace(DEFAULT_DETECTOR_SETTINGS, growth_window_s=0.01),
        )


def test_invalid_rate_or_channel_count_is_refused() -> None:
    with pytest.raises(ValueError, match="n_channels"):
        FeedbackDetector(SafetyGuard(), fs_hz=FS_HZ, n_channels=0)
    with pytest.raises(ValueError, match="fs_hz"):
        FeedbackDetector(SafetyGuard(), fs_hz=math.nan, n_channels=1)


def test_an_empty_block_is_accepted() -> None:
    detector = FeedbackDetector(SafetyGuard(), fs_hz=FS_HZ, n_channels=2)
    assert detector.feed(np.zeros((0, 2))) is None
    assert detector.feed(np.zeros((BLOCK, 2))) is None  # digital silence


def test_a_non_finite_sample_trips_explicitly() -> None:
    signal = _noise(0.5)
    signal[700, 1] = np.nan
    detection, guard, _ = _run(signal)
    assert detection is not None
    assert detection.kind is DetectionKind.NON_FINITE
    assert detection.channel == 1
    assert guard.is_tripped()


def test_slow_growth_is_caught_by_the_new_sustained_peak_rule() -> None:
    # 3 dB/s (a loop 0.1 dB over unity with a 34 ms delay) never rises 6 dB within the 1 s growth
    # window; it is caught once it stays 20 dB above its baseline, still far below the ceiling.
    # The noise reads about -88 dBFS per bin, so the sine (from -90 dBFS at 3 s) is 20 dB above
    # its baseline at about 10.6 s and has stayed there 2 s later.
    t = np.arange(round(16.0 * FS_HZ)) / FS_HZ
    signal = _noise(16.0)
    signal[:, 0] += np.where(t < 3.0, 0.0, 1.0) * _tone(16.0, 1_500.0, -90.0 + 3.0 * (t - 3.0))
    detection, _, at_s = _run(signal)
    assert detection is not None
    assert detection.kind is DetectionKind.NEW_SUSTAINED_PEAK
    assert detection.frequency_hz == pytest.approx(1_500.0, abs=0.1 * FS_HZ / 4_096)
    assert detection.level_dbfs < -40.0
    assert 11.0 < at_s < 14.0


def test_a_howl_held_steady_by_a_limiter_is_caught() -> None:
    # A tone that appears after the baseline and stays at -40 dBFS, under the -20 dBFS ceiling:
    # what a zone limiter makes of a howl. It trips 2 s (the sustain time) after it appears.
    t = np.arange(round(8.0 * FS_HZ)) / FS_HZ
    signal = _noise(8.0)
    signal[:, 1] += np.where(t < 3.0, 0.0, 1.0) * _tone(8.0, 2_000.0, -40.0)
    detection, _, at_s = _run(signal)
    assert detection is not None
    assert detection.kind is DetectionKind.NEW_SUSTAINED_PEAK
    assert detection.channel == 1
    assert 5.0 <= at_s <= 5.3  # 3 s onset + 2 s sustain + up to one frame and one block


def _run_loop(steps: list[tuple[float, float]], seed: int = 0) -> tuple[Detection | None, float]:
    guard = SafetyGuard()
    detector = FeedbackDetector(guard, fs_hz=FS_HZ, n_channels=1)
    elapsed = 0.0
    for block in simulate_loop(steps, seed=seed):
        elapsed += block.shape[0] / FS_HZ
        detection = detector.feed(block)
        if detection is not None:
            return detection, elapsed
    return None, elapsed


@pytest.mark.parametrize("gain_db", [-3.0, -1.0, -0.2])
def test_a_stable_loop_does_not_trip(gain_db: float) -> None:
    # Measured on the simulated loop: the resonance stands 10-13 dB over its baseline at -1 dB
    # and 17-20 dB at -0.2 dB, under the 20 dB of the sustained-peak rule.
    assert _run_loop([(14.0, gain_db)])[0] is None


@pytest.mark.parametrize("seed", [0, 1, 2, 3])
def test_stepping_the_gain_trips_within_one_step_of_the_threshold(seed: int) -> None:
    # 0.5 dB steps of 3 s from -5 dB, as the ring-out does; the threshold is 0 dB. The trip comes
    # during the 0 dB or the +0.5 dB step: the measured threshold is within one step.
    step_s = 3.0
    gains = [float(g) for g in np.arange(-5.0, 2.01, 0.5)]
    detection, at_s = _run_loop([(step_s, g) for g in gains], seed=seed)
    assert detection is not None
    assert gains[int(at_s // step_s)] in (0.0, 0.5)
    # It rings at a phase crossing near the resonance: within 1/12 octave (the gate tolerance).
    assert abs(math.log2(detection.frequency_hz / RESONANCE_HZ)) <= 1 / 12
