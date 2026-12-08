"""Unit tests for the spectral tools of the feedback detector (dsp.feedback).

Synthetic signals with known answers: a full-scale sine on a bin centre reads exactly its level;
an exponentially growing sine is a straight line in dB.
"""

import math

import numpy as np
import pytest

from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.feedback import (
    frame_levels_db,
    frame_spectra_db,
    growth_fit,
    hann_window,
    peak_frequency_hz,
)

FS_HZ = 48_000.0
N_FFT = 4_096
HOP = 1_024
BIN_HZ = FS_HZ / N_FFT  # 11.71875 Hz


def _sine(freq_hz: float, amplitude: float, seconds: float) -> np.ndarray:
    t = np.arange(round(seconds * FS_HZ)) / FS_HZ
    return amplitude * np.sin(2 * np.pi * freq_hz * t)


def test_a_sine_on_a_bin_centre_reads_its_peak_level() -> None:
    # Amplitude-calibrated window sum: a sine of amplitude 0.5 reads 20·log10(0.5) = -6.02 dBFS
    # exactly on its bin (no scalloping loss on a bin centre).
    spectra = frame_spectra_db(
        _sine(85 * BIN_HZ, 0.5, 0.5), fs_hz=FS_HZ, n_fft=N_FFT, hop_samples=HOP
    )
    assert spectra.levels_db.shape[1] == N_FFT // 2 + 1
    np.testing.assert_allclose(spectra.levels_db[:, 85], 20 * math.log10(0.5), atol=1e-6)
    assert spectra.freqs_hz[85] == pytest.approx(85 * BIN_HZ)
    assert spectra.frame_period_s == pytest.approx(HOP / FS_HZ)
    n_frames = 1 + (round(0.5 * FS_HZ) - N_FFT) // HOP
    assert spectra.levels_db.shape[0] == n_frames


def test_peak_frequency_is_interpolated_between_bins() -> None:
    # Quadratic interpolation of a Hann-windowed peak in dB is biased by at most ~0.05 bin
    # (J. O. Smith, "Spectral Audio Signal Processing", 2011, "Quadratic Interpolation of
    # Spectral Peaks"); 0.1 bin = 1.2 Hz keeps a 2x margin.
    freq = 1_003.0
    spectra = frame_spectra_db(_sine(freq, 0.1, 0.2), fs_hz=FS_HZ, n_fft=N_FFT, hop_samples=HOP)
    frame = spectra.levels_db[0]
    k = int(np.argmax(frame))
    assert peak_frequency_hz(frame, k, spectra.freqs_hz) == pytest.approx(freq, abs=0.1 * BIN_HZ)
    # At the edge of the axis there is no neighbour: the bin centre is returned.
    assert peak_frequency_hz(frame, 0, spectra.freqs_hz) == 0.0


def test_a_steady_exponential_growth_is_a_straight_line() -> None:
    rng = np.random.default_rng(1)
    t = np.arange(40) * 0.02
    levels = -60.0 + 20.0 * t + rng.normal(0.0, 0.2, t.size)
    slope, r = growth_fit(levels, frame_period_s=0.02)
    # 0.2 dB noise over 0.8 s gives a slope standard error of about 0.2 / (0.8·√(40/12)) =
    # 0.14 dB/s; 0.5 dB/s is a 3.5-sigma bound.
    assert slope == pytest.approx(20.0, abs=0.5)
    assert r > 0.99


def test_a_level_step_is_not_a_steady_growth() -> None:
    # A centred step correlates with a ramp at r = √3/2 = 0.866 (point-biserial correlation),
    # below the 0.95 the detector asks for.
    levels = np.concatenate([np.full(20, -60.0), np.full(20, -50.0)])
    slope, r = growth_fit(levels, frame_period_s=0.02)
    assert slope > 0.0
    assert r == pytest.approx(math.sqrt(3) / 2, abs=0.01)


def test_a_flat_level_has_no_growth() -> None:
    slope, r = growth_fit(np.full(10, -40.0), frame_period_s=0.02)
    assert slope == 0.0
    assert r == 0.0


def test_invalid_inputs_are_refused() -> None:
    with pytest.raises(InvalidSignalError):
        frame_spectra_db(np.zeros(100), fs_hz=FS_HZ, n_fft=N_FFT, hop_samples=HOP)
    with pytest.raises(InvalidParameterError, match="hop_samples"):
        frame_spectra_db(np.zeros(N_FFT), fs_hz=FS_HZ, n_fft=N_FFT, hop_samples=0)
    with pytest.raises(InvalidParameterError, match="n_fft"):
        frame_spectra_db(np.zeros(N_FFT), fs_hz=FS_HZ, n_fft=1, hop_samples=HOP)
    with pytest.raises(InvalidParameterError, match="frames"):
        growth_fit(np.array([-40.0]), frame_period_s=0.02)
    with pytest.raises(InvalidParameterError, match="frame_period_s"):
        growth_fit(np.array([-40.0, -39.0]), frame_period_s=0.0)


def test_several_channels_are_analysed_at_once() -> None:
    frames = np.stack([_sine(85 * BIN_HZ, 0.5, N_FFT / FS_HZ), np.zeros(N_FFT)], axis=1)
    levels = frame_levels_db(frames, hann_window(N_FFT))
    assert levels.shape == (2, N_FFT // 2 + 1)
    assert levels[0, 85] == pytest.approx(20 * math.log10(0.5), abs=1e-6)
    assert np.all(levels[1] < -200.0)  # silence floor
    with pytest.raises(InvalidSignalError, match="shape"):
        frame_levels_db(frames[:100], hann_window(N_FFT))
