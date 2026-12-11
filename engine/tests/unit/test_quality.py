"""Unit tests for measurement quality figures (task 1.3 report: SNR, repeatability, peak)."""

import math

import numpy as np
import pytest

from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.bands import third_octave_bands
from clarivo.dsp.quality import (
    repeatability,
    ir_peak_to_noise_db,
    level_spread_db,
    peak_dbfs,
    spread_summary_db,
)
from numpy.typing import NDArray

from dsp_signals import bandlimited_pulse, white_noise

FS_HZ = 48_000.0


class TestPeakToNoise:
    def test_impulse_over_known_noise(self) -> None:
        # Unit impulse over white noise of RMS 1e-3: PNR = 10·log10(1 / 1e-6) = 60 dB. The noise
        # window holds 24 000 samples, so its mean square has a relative standard deviation of
        # sqrt(2 / 24 000) ≈ 0.9 % (0.04 dB); the peak sample is 1 ± 0.003 (0.03 dB). 0.2 dB
        # leaves a wide margin over both.
        n = 96_000
        ir = white_noise(n, rms=1e-3, seed=3)
        ir[100] += 1.0
        pnr = ir_peak_to_noise_db(ir, fs_hz=FS_HZ, noise_window_s=0.5)
        assert pnr == pytest.approx(60.0, abs=0.2)

    def test_negative_peak_counts(self) -> None:
        ir = white_noise(48_000, rms=1e-2, seed=4)
        ir[10] = -1.0
        assert ir_peak_to_noise_db(ir, fs_hz=FS_HZ, noise_window_s=0.25) == pytest.approx(
            40.0, abs=0.3
        )

    def test_silent_noise_window_is_infinite(self) -> None:
        ir = np.zeros(4_800)
        ir[0] = 1.0
        assert ir_peak_to_noise_db(ir, fs_hz=FS_HZ, noise_window_s=0.05) == math.inf

    @pytest.mark.parametrize("window_s", [0.0, -1.0, math.nan, 1.0])
    def test_invalid_noise_window_is_refused(self, window_s: float) -> None:
        # 1.0 s is longer than the 0.1 s IR.
        with pytest.raises(InvalidParameterError):
            ir_peak_to_noise_db(np.ones(4_800), fs_hz=FS_HZ, noise_window_s=window_s)

    def test_all_zero_ir_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError, match="silent"):
            ir_peak_to_noise_db(np.zeros(4_800), fs_hz=FS_HZ, noise_window_s=0.05)


class TestLevelSpread:
    def test_identical_runs_have_zero_spread(self) -> None:
        run = np.linspace(-10.0, 5.0, 20)
        spread = level_spread_db(np.stack([run, run, run]))
        np.testing.assert_array_equal(spread, 0.0)

    def test_spread_is_max_minus_min_per_point(self) -> None:
        runs = np.zeros((3, 4))
        runs[1, 2] = 0.3
        runs[2, 2] = -0.1
        np.testing.assert_allclose(level_spread_db(runs), [0.0, 0.0, 0.4, 0.0], atol=1e-12)

    def test_multichannel_spread_keeps_channel_axis(self) -> None:
        runs = np.zeros((3, 5, 2))
        runs[0, :, 1] = 1.0
        spread = level_spread_db(runs)
        assert spread.shape == (5, 2)
        np.testing.assert_allclose(spread[:, 1], 1.0)

    def test_needs_at_least_two_runs(self) -> None:
        with pytest.raises(InvalidSignalError, match="two runs"):
            level_spread_db(np.zeros((1, 5)))

    def test_non_finite_levels_are_refused(self) -> None:
        # A band with no energy (-inf dB) has no meaningful spread: the caller fixes the band.
        runs = np.zeros((3, 4))
        runs[0, 0] = -math.inf
        with pytest.raises(InvalidSignalError):
            level_spread_db(runs)


class TestSpreadSummary:
    def test_max_and_95th_percentile(self) -> None:
        spread = np.arange(101, dtype=np.float64) / 100.0  # 0.00 .. 1.00 dB
        max_db, p95_db = spread_summary_db(spread)
        assert max_db == pytest.approx(1.0)
        assert p95_db == pytest.approx(0.95)

    def test_per_channel_summary(self) -> None:
        spread = np.stack([np.zeros(10), np.full(10, 0.5)], axis=1)
        max_db, p95_db = spread_summary_db(spread)
        np.testing.assert_allclose(max_db, [0.0, 0.5])
        np.testing.assert_allclose(p95_db, [0.0, 0.5])

    def test_negative_spread_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError):
            spread_summary_db(np.array([0.1, -0.2]))


class TestPeakDbfs:
    def test_sine_at_minus_6_dbfs(self) -> None:
        t = np.arange(4_800) / FS_HZ
        peak = 10 ** (-6 / 20)
        signal = peak * np.sin(2 * np.pi * 1_000.0 * t)
        assert peak_dbfs(signal) == pytest.approx(-6.0, abs=1e-9)

    def test_per_channel_and_silence(self) -> None:
        signal = np.zeros((100, 2))
        signal[5, 0] = -0.5
        levels = peak_dbfs(signal)
        assert levels[0] == pytest.approx(20 * math.log10(0.5))
        assert levels[1] == -math.inf

    def test_non_finite_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError):
            peak_dbfs(np.array([0.0, math.nan]))


class TestRepeatability:
    FS = 48_000.0
    N = 16_384
    BANDS = third_octave_bands(125.0, 8_000.0)

    def _run(self, delay_samples: float, gain: float = 1.0) -> NDArray[np.float64]:
        pulse: NDArray[np.float64] = gain * bandlimited_pulse(
            self.N, delay_samples, self.FS, (50.0, 16_000.0)
        )
        return pulse

    def test_identical_runs_have_no_spread(self) -> None:
        runs = np.stack([self._run(100.0), self._run(100.0)], axis=0)

        result = repeatability(runs, fs_hz=self.FS, bands=self.BANDS)

        assert result.max_spread_db == pytest.approx(0.0, abs=1e-9)
        assert result.p95_spread_db == pytest.approx(0.0, abs=1e-9)
        assert result.delay_spread_s == pytest.approx(0.0, abs=1e-9)

    def test_a_run_1_db_louder_spreads_every_band_by_1_db(self) -> None:
        runs = np.stack(
            [self._run(100.0), self._run(100.0, 10 ** (1.0 / 20.0)), self._run(100.0)], axis=0
        )

        result = repeatability(runs, fs_hz=self.FS, bands=self.BANDS)

        # A pure gain: every band moves by exactly 1 dB (float rounding only).
        assert result.max_spread_db == pytest.approx(1.0, abs=1e-9)
        assert result.p95_spread_db == pytest.approx(1.0, abs=1e-9)

    def test_a_run_shifted_by_a_quarter_sample_shows_in_the_delay_spread(self) -> None:
        # Shifted in the frequency domain: same magnitude (the pulse helper is peak-normalised,
        # which a fractional delay would change).
        first = self._run(100.0)
        freqs = np.fft.rfftfreq(self.N, d=1.0 / self.FS)
        shifted = np.fft.irfft(
            np.fft.rfft(first) * np.exp(-2j * np.pi * freqs * 0.25 / self.FS), self.N
        )
        runs = np.stack([first, shifted], axis=0)

        result = repeatability(runs, fs_hz=self.FS, bands=self.BANDS)

        # dsp.delay interpolates the peak to well under 0.01 sample on such a pulse.
        assert result.delay_spread_s == pytest.approx(0.25 / self.FS, abs=0.01 / self.FS)
        # A delay leaves the band levels alone.
        assert result.max_spread_db == pytest.approx(0.0, abs=1e-6)

    def test_one_run_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError):
            repeatability(self._run(100.0)[np.newaxis, :], fs_hz=self.FS, bands=self.BANDS)
