"""Unit tests for display smoothing, phase and group delay (task 2.1)."""

import math

import numpy as np
import pytest

from clarivo.dsp.bands import octave_bands
from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.filterbank import apply_band_filter, design_band_filter
from clarivo.dsp.phase import group_delay_s, remove_delay_phase_rad, unwrapped_phase_rad
from clarivo.dsp.smoothing import smooth_fractional_octave_db

FS_HZ = 48_000.0
N_FFT = 48_000  # 1 Hz bins
FREQS_HZ = np.fft.rfftfreq(N_FFT, d=1.0 / FS_HZ)


class TestSmoothing:
    def test_flat_response_stays_flat(self) -> None:
        values = np.ones(FREQS_HZ.size, dtype=np.complex128)
        smoothed = smooth_fractional_octave_db(values, FREQS_HZ, fraction=3)
        np.testing.assert_allclose(smoothed, 0.0, atol=1e-12)

    def test_power_is_averaged_over_one_nth_of_an_octave(self) -> None:
        # A single bin raised to power 1 + X spreads over the bins of every window that holds
        # it: at 1 kHz the 1/3-octave window is 1000·2^(-1/6) .. 1000·2^(1/6) = 890.9 .. 1122.5 Hz,
        # i.e. bins 891..1122, 232 bins, so the smoothed power there is 1 + X / 232.
        power = np.ones(FREQS_HZ.size)
        power[1_000] += 231.0
        values = np.sqrt(power).astype(np.complex128)
        smoothed = smooth_fractional_octave_db(values, FREQS_HZ, fraction=3)
        assert smoothed[1_000] == pytest.approx(10.0 * math.log10(1.0 + 231.0 / 232.0), abs=1e-12)

    def test_phase_does_not_matter(self) -> None:
        rng = np.random.default_rng(1)
        magnitude = rng.uniform(0.5, 2.0, FREQS_HZ.size)
        rotated = magnitude * np.exp(1j * rng.uniform(-np.pi, np.pi, FREQS_HZ.size))
        with_phase = smooth_fractional_octave_db(
            rotated.astype(np.complex128), FREQS_HZ, fraction=6
        )
        without = smooth_fractional_octave_db(magnitude.astype(np.complex128), FREQS_HZ, fraction=6)
        np.testing.assert_allclose(with_phase, without)

    def test_columns_are_smoothed_independently(self) -> None:
        values = np.stack([np.ones(FREQS_HZ.size), 2.0 * np.ones(FREQS_HZ.size)], axis=1)
        smoothed = smooth_fractional_octave_db(values.astype(np.complex128), FREQS_HZ, fraction=3)
        assert smoothed.shape == (FREQS_HZ.size, 2)
        np.testing.assert_allclose(smoothed[:, 1] - smoothed[:, 0], 20.0 * math.log10(2.0))

    @pytest.mark.parametrize("fraction", [0, -3])
    def test_invalid_fraction_is_refused(self, fraction: int) -> None:
        with pytest.raises(InvalidParameterError):
            smooth_fractional_octave_db(
                np.ones(4, dtype=np.complex128), FREQS_HZ[:4], fraction=fraction
            )

    def test_shape_mismatch_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError):
            smooth_fractional_octave_db(np.ones(4, dtype=np.complex128), FREQS_HZ[:5], fraction=3)


class TestSmoothingInputs:
    @pytest.mark.parametrize(
        "freqs_hz",
        [np.array([100.0, 300.0, 200.0]), np.array([-10.0, 100.0, 200.0])],
        ids=["unsorted", "negative"],
    )
    def test_frequencies_must_increase_from_zero_or_above(self, freqs_hz: np.ndarray) -> None:
        with pytest.raises(InvalidSignalError, match="freqs_hz"):
            smooth_fractional_octave_db(np.ones(3, dtype=np.complex128), freqs_hz, fraction=3)


class TestRemoveDelayInputs:
    def test_length_mismatch_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError, match="do not match"):
            remove_delay_phase_rad(np.zeros(4), np.arange(3.0), delay_s=0.001)

    def test_non_finite_phase_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError):
            remove_delay_phase_rad(np.array([0.0, np.nan]), np.arange(2.0), delay_s=0.0)

    def test_non_finite_delay_is_refused(self) -> None:
        with pytest.raises(InvalidParameterError, match="delay_s"):
            remove_delay_phase_rad(np.zeros(2), np.arange(2.0), delay_s=math.inf)


class TestPhase:
    def test_pure_delay_has_a_linear_phase_with_negative_slope(self) -> None:
        # CLAUDE.md §4: rfft kernel e^(-j2πft), so a delay d gives phase -2π·f·d/fs.
        delay = 37
        ir = np.zeros(N_FFT)
        ir[delay] = 1.0
        phase = unwrapped_phase_rad(np.fft.rfft(ir))
        np.testing.assert_allclose(phase, -2.0 * np.pi * FREQS_HZ * delay / FS_HZ, atol=1e-9)

    def test_removing_the_delay_leaves_zero_phase(self) -> None:
        delay = 37
        ir = np.zeros(N_FFT)
        ir[delay] = 1.0
        phase = unwrapped_phase_rad(np.fft.rfft(ir))
        residual = remove_delay_phase_rad(phase, FREQS_HZ, delay_s=delay / FS_HZ)
        np.testing.assert_allclose(residual, 0.0, atol=1e-9)


class TestGroupDelay:
    def test_pure_delay_has_constant_group_delay(self) -> None:
        delay = 120
        ir = np.zeros(4_800)
        ir[delay] = 0.5
        freqs, tau = group_delay_s(ir, fs_hz=FS_HZ)
        assert freqs.size == tau.size == 4_800 // 2 + 1
        np.testing.assert_allclose(tau, delay / FS_HZ, atol=1e-12)

    def test_matches_the_phase_derivative_of_a_band_filter(self) -> None:
        # Group delay = -dφ/dω. Inside the 1 kHz octave the phase is smooth, so a central
        # difference over 1 Hz bins agrees with the exact formula to well under 1 µs.
        (band,) = octave_bands(1_000.0, 1_000.0)
        impulse = np.zeros(N_FFT)
        impulse[0] = 1.0
        ir = apply_band_filter(impulse, design_band_filter(band, fs_hz=FS_HZ))
        freqs, tau = group_delay_s(ir, fs_hz=FS_HZ)
        phase = unwrapped_phase_rad(np.fft.rfft(ir))
        inside = slice(round(band.lower_hz), round(band.upper_hz))
        derivative = -np.gradient(phase, 2.0 * np.pi * freqs)
        np.testing.assert_allclose(tau[inside], derivative[inside], atol=1e-6)

    def test_bins_without_energy_are_not_a_number(self) -> None:
        # A two-tap comb 1 + z^-2 has a zero at fs/4: no phase there, so no group delay.
        ir = np.zeros(16)
        ir[0] = 1.0
        ir[2] = 1.0
        _, tau = group_delay_s(ir, fs_hz=FS_HZ)
        assert math.isnan(tau[4])
        assert np.all(np.isfinite(np.delete(tau, 4)))

    def test_zero_padding_to_a_longer_fft(self) -> None:
        ir = np.zeros(100)
        ir[10] = 1.0
        freqs, tau = group_delay_s(ir, fs_hz=FS_HZ, n_fft=1_000)
        assert freqs.size == 501
        np.testing.assert_allclose(tau, 10 / FS_HZ, atol=1e-12)

    def test_too_short_fft_is_refused(self) -> None:
        with pytest.raises(InvalidParameterError):
            group_delay_s(np.ones(100), fs_hz=FS_HZ, n_fft=50)
