"""Unit tests for band levels of a noise recording (task 2.6, workflow step ③)."""

import math

import numpy as np
import pytest

from clarivo.dsp.bands import third_octave_bands
from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.noise import noise_band_levels_dbfs
from dsp_signals import white_noise

FS_HZ = 48_000.0
N = int(5 * FS_HZ)
BANDS = third_octave_bands(100.0, 10_000.0)


# Welch's estimate scatters less in wider bands. Measured over 20 seeds of 5 s white noise: mean
# error within 0.1 dB in every band (no bias); standard deviation 0.37 dB at 100 Hz, 0.15 dB at
# 1 kHz, 0.05 dB at 10 kHz. Tolerance: three standard deviations of the band.
def _tolerance_db(centre_hz: float) -> float:
    return 3 * (0.37 if centre_hz < 500 else 0.2 if centre_hz < 2000 else 0.1)


def test_white_noise_has_its_share_of_power_in_every_band() -> None:
    rms = 10 ** (-70 / 20)
    levels = noise_band_levels_dbfs(white_noise(N, rms=rms, seed=5), fs_hz=FS_HZ, bands=BANDS)
    for band, level in zip(BANDS, levels, strict=True):
        share = (band.upper_hz - band.lower_hz) / (FS_HZ / 2)
        assert level == pytest.approx(
            -70 + 10 * math.log10(share), abs=_tolerance_db(band.center_hz)
        ), band


def test_a_sine_lands_in_its_band_at_its_rms_level() -> None:
    t = np.arange(N) / FS_HZ
    sine = 0.1 * np.sin(2 * np.pi * 1000.0 * t)  # RMS 0.0707: -23.0 dBFS
    levels = noise_band_levels_dbfs(sine, fs_hz=FS_HZ, bands=BANDS)
    at_1k = [b.center_hz for b in BANDS].index(
        min(BANDS, key=lambda b: abs(b.center_hz - 1000)).center_hz
    )
    assert levels[at_1k] == pytest.approx(20 * math.log10(0.1 / math.sqrt(2)), abs=0.1)


def test_silence_is_minus_infinity() -> None:
    levels = noise_band_levels_dbfs(np.zeros(N), fs_hz=FS_HZ, bands=BANDS)
    assert all(level == -math.inf for level in levels)


def test_too_short_a_recording_is_refused() -> None:
    with pytest.raises(InvalidSignalError):
        noise_band_levels_dbfs(np.zeros(100), fs_hz=FS_HZ, bands=BANDS)


def test_a_band_above_nyquist_is_refused() -> None:
    with pytest.raises(InvalidParameterError):
        noise_band_levels_dbfs(
            np.zeros(N), fs_hz=FS_HZ, bands=third_octave_bands(10_000.0, 26_000.0)
        )
