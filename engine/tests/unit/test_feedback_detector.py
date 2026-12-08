"""Unit tests for the feedback detector: it trips the SafetyGuard when the loop rings, and on
nothing else (CLAUDE.md §6, ADR-0016).

Two kinds of signals: synthetic ones (white noise at -60 dBFS as the room, a sine growing at a
known rate, steady or bursting tones) and a simulated feedback loop with a known threshold
(``loop_fixtures``: threshold at 0 dB loop gain).
"""

import dataclasses
import math
import threading
from typing import Final

import numpy as np
import pytest
from loop_fixtures import RESONANCE_HZ, simulate_loop

from clarivo.application import SafetyGuard
from clarivo.application.feedback_detector import (
    DEFAULT_DETECTOR_SETTINGS,
    Detection,
    DetectionKind,
    FeedbackDetector,
    FeedbackDetectorSettings,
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


# Rule 4 (peak in the baseline) switched off, to test rules 2 and 3 on tones that are already
# there while the baseline is taken.
WITHOUT_BASELINE_CHECK: Final = dataclasses.replace(
    DEFAULT_DETECTOR_SETTINGS, baseline_max_prominence_db=1_000.0
)


def _run(
    signal: np.ndarray,
    block: int = BLOCK,
    settings: FeedbackDetectorSettings = DEFAULT_DETECTOR_SETTINGS,
) -> tuple[Detection | None, SafetyGuard, float]:
    """Feed the signal block by block; return the detection, the guard and its time in s."""
    guard = SafetyGuard()
    detector = FeedbackDetector(guard, fs_hz=FS_HZ, n_channels=signal.shape[1], settings=settings)
    for start in range(0, signal.shape[0], block):
        detection = detector.feed(signal[start : start + block])
        if detection is not None:
            return detection, guard, (start + block) / FS_HZ
    return None, guard, math.inf


def test_a_quiet_room_does_not_trip() -> None:
    detection, guard, _ = _run(_noise(5.0))
    assert detection is None
    assert not guard.is_tripped()


def test_a_steady_hum_does_not_trip_the_growth_rules() -> None:
    # Prominent (40 dB above the noise) but not growing.
    signal = _noise(4.0)
    signal[:, 0] += _tone(4.0, 100.0, -40.0)
    assert _run(signal, settings=WITHOUT_BASELINE_CHECK)[0] is None


def test_a_steady_hum_in_the_baseline_stops_the_ring_out() -> None:
    # The same hum trips rule 4 when the baseline completes: a tone already there cannot be told
    # from a howl held by a limiter (safe side; the documented price of rule 4).
    signal = _noise(4.0)
    signal[:, 0] += _tone(4.0, 100.0, -40.0)
    detection, _, at_s = _run(signal)
    assert detection is not None
    assert detection.kind is DetectionKind.PEAK_IN_BASELINE
    assert detection.frequency_hz == pytest.approx(100.0, abs=0.5 * FS_HZ / 4_096)
    assert at_s <= 2.2


def test_speech_like_bursts_do_not_trip() -> None:
    # A tone switched on and off 4 times a second (syllable rate): prominent, but its level does
    # not fit a rising line.
    t = np.arange(round(4.0 * FS_HZ)) / FS_HZ
    gate = (np.sin(2 * np.pi * 4.0 * t) > 0).astype(float)
    signal = _noise(4.0)
    signal[:, 1] += gate * _tone(4.0, 800.0, -35.0)
    assert _run(signal, settings=WITHOUT_BASELINE_CHECK)[0] is None


def test_a_level_step_does_not_trip() -> None:
    # A tone that jumps by 10 dB (someone starts whistling louder): correlation with a ramp is at
    # most √3/2 = 0.87, below the 0.95 asked.
    t = np.arange(round(4.0 * FS_HZ)) / FS_HZ
    level = np.where(t < 2.0, -45.0, -35.0)
    signal = _noise(4.0)
    signal[:, 0] += _tone(4.0, 1_200.0, level)
    assert _run(signal, settings=WITHOUT_BASELINE_CHECK)[0] is None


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
        ({"baseline_max_prominence_db": 0.0}, "baseline_max_prominence"),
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


def test_a_band_without_enough_bins_is_refused() -> None:
    # 50-55 Hz holds no bin centre on 11.7 Hz bins (46.9 and 58.6 Hz).
    narrow = dataclasses.replace(DEFAULT_DETECTOR_SETTINGS, band_hz=(50.0, 55.0))
    with pytest.raises(ValueError, match="FFT bins"):
        FeedbackDetector(SafetyGuard(), fs_hz=FS_HZ, n_channels=1, settings=narrow)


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


def _run_loop(
    steps: list[tuple[float, float]], *, limiter_amplitude: float | None = None, seed: int = 0
) -> tuple[Detection | None, float]:
    guard = SafetyGuard()
    detector = FeedbackDetector(guard, fs_hz=FS_HZ, n_channels=1)
    elapsed = 0.0
    for block in simulate_loop(steps, limiter_amplitude=limiter_amplitude, seed=seed):
        elapsed += block.shape[0] / FS_HZ
        detection = detector.feed(block)
        if detection is not None:
            return detection, elapsed
    return None, elapsed


# The ring-out takes its baseline 10 dB under the prediction; the tests below do the same.
BASELINE_STEP: Final = (4.0, -10.0)


@pytest.mark.parametrize("seed", [0, 1, 2, 3])
@pytest.mark.parametrize("gain_db", [-3.0, -1.0, -0.5])
def test_a_stable_loop_does_not_trip(gain_db: float, seed: int) -> None:
    # Measured on the simulated loop (60 runs per step length, see the module docstring): no trip
    # while the gain stays 0.5 dB or more under the threshold, even held for 14 s.
    assert _run_loop([BASELINE_STEP, (14.0, gain_db)], seed=seed)[0] is None


@pytest.mark.parametrize("seed", [0, 1, 2, 3])
def test_stepping_the_gain_trips_within_one_step_of_the_threshold(seed: int) -> None:
    # 0.5 dB steps of 3 s from -5 dB after the baseline, as the ring-out does; the threshold is
    # 0 dB. Over 200 simulated runs with 3 s steps trips lay between -0.5 and +0.7 dB of it (a
    # review saw -0.9 dB on other seeds: a statistic, not a bound); for seeds 0-3 on this grid
    # the trip comes during the 0 dB or the +0.5 dB step.
    step_s = 3.0
    gains = [float(g) for g in np.arange(-5.0, 2.01, 0.5)]
    detection, at_s = _run_loop([BASELINE_STEP, *((step_s, g) for g in gains)], seed=seed)
    assert detection is not None
    assert gains[int((at_s - BASELINE_STEP[0]) // step_s)] in (0.0, 0.5)
    # It rings at a phase crossing near the resonance: within 1/12 octave (the gate tolerance).
    assert abs(math.log2(detection.frequency_hz / RESONANCE_HZ)) <= 1 / 12


def test_a_limiter_held_howl_after_the_baseline_is_caught() -> None:
    # A jump to +6 dB: the howl is clamped by the limiter (-50 dBFS) within a fraction of a second,
    # too fast for the 1 s growth fit, then held. Rule 3 catches it after its 2 s sustain time.
    detection, at_s = _run_loop([BASELINE_STEP, (6.0, 6.0)], limiter_amplitude=0.003)
    assert detection is not None
    assert detection.kind is DetectionKind.NEW_SUSTAINED_PEAK
    assert at_s - BASELINE_STEP[0] < 3.0  # 2 s sustain + build-up + one frame
    assert abs(math.log2(detection.frequency_hz / RESONANCE_HZ)) <= 1 / 12


def _run_from_steady_howl(
    gain_db: float, limiter_amplitude: float, seed: int
) -> tuple[Detection | None, float]:
    """Start the detector 3 s into a ringing, limited loop: the howl is steady from the start."""
    detector = FeedbackDetector(SafetyGuard(), fs_hz=FS_HZ, n_channels=1)
    elapsed, skip_s = 0.0, 3.0
    for block in simulate_loop([(9.0, gain_db)], limiter_amplitude=limiter_amplitude, seed=seed):
        elapsed += block.shape[0] / FS_HZ
        if elapsed <= skip_s:
            continue
        detection = detector.feed(block)
        if detection is not None:
            return detection, elapsed - skip_s
    return None, elapsed - skip_s


@pytest.mark.parametrize("seed", [0, 1, 2, 3])
@pytest.mark.parametrize(
    ("gain_db", "limiter_amplitude"),
    [(3.0, 0.01), (3.0, 0.003), (1.0, 0.003), (0.5, 0.003), (0.25, 0.002)],
)
def test_a_howl_already_there_during_the_baseline_is_caught(
    gain_db: float, limiter_amplitude: float, seed: int
) -> None:
    # The first level already rings and a limiter holds the howl steady before the detector
    # starts: rules 2 and 3 cannot see it (no growth; it is part of the baseline). Rule 4 trips
    # when the baseline completes, at 2 s plus one frame (16 of 16 seeds in simulation for these
    # cases). A limiter at the room-noise RMS (0.001) is a known gap, see the module docstring.
    detection, at_s = _run_from_steady_howl(gain_db, limiter_amplitude, seed)
    assert detection is not None
    assert detection.kind is DetectionKind.PEAK_IN_BASELINE
    assert at_s <= 2.2
    assert abs(math.log2(detection.frequency_hz / RESONANCE_HZ)) <= 1 / 12


@pytest.mark.parametrize("seed", [0, 1, 2, 3])
@pytest.mark.parametrize(("gain_db", "limiter_amplitude"), [(3.0, 0.003), (0.5, 0.003)])
def test_a_howl_starting_with_the_detector_is_caught(
    gain_db: float, limiter_amplitude: float, seed: int
) -> None:
    # The loop rings from the first sample fed: some rule (growth, or rule 4) trips within 3 s.
    detection, at_s = _run_loop([(6.0, gain_db)], limiter_amplitude=limiter_amplitude, seed=seed)
    assert detection is not None
    assert at_s <= 3.0
    assert abs(math.log2(detection.frequency_hz / RESONANCE_HZ)) <= 1 / 12


def test_a_stable_loop_close_to_threshold_during_the_baseline_does_not_trip() -> None:
    # Taken at -1 dB the baseline's resonance stands 9 dB over its neighbourhood, under 15 dB.
    detection, _ = _run_loop([(2.5, -1.0)])
    assert detection is None
