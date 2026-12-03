"""Unit tests for the exponential sine sweep and its inverse filter (Farina 2000), task 1.1."""

import itertools
import math

import numpy as np
import pytest
from scipy.signal import hilbert

from clarivo.dsp.errors import InvalidParameterError
from clarivo.dsp.sweep import (
    DEFAULT_FADE_IN_S,
    DEFAULT_FADE_OUT_S,
    ExponentialSweep,
    generate_sweep,
    inverse_filter,
)

FS_HZ = 48_000.0
# Short sweep so the tests run fast; long enough for clean octave statistics above 100 Hz.
SPEC = ExponentialSweep(f_start_hz=50.0, f_end_hz=16_000.0, duration_s=1.0, fs_hz=FS_HZ)


def _octave_band_energies_db(
    signal: np.ndarray, fs_hz: float, f_low_hz: float, f_high_hz: float
) -> np.ndarray:
    spectrum = np.abs(np.fft.rfft(signal)) ** 2
    freqs = np.fft.rfftfreq(len(signal), d=1.0 / fs_hz)
    edges = f_low_hz * 2.0 ** np.arange(0, math.floor(math.log2(f_high_hz / f_low_hz)) + 1)
    energies = [
        spectrum[(freqs >= lo) & (freqs < hi)].sum() for lo, hi in itertools.pairwise(edges)
    ]
    return 10.0 * np.log10(np.asarray(energies))


class TestSpec:
    def test_defaults_are_the_proposed_fades(self) -> None:
        # PENDING-DECISION(task-1.1, Q1): change only when Hiển decides.
        assert DEFAULT_FADE_IN_S == 0.05
        assert DEFAULT_FADE_OUT_S == 0.01
        assert SPEC.fade_in_s == DEFAULT_FADE_IN_S
        assert SPEC.fade_out_s == DEFAULT_FADE_OUT_S

    def test_rate_is_farina_l(self) -> None:
        # Farina 2000: L = T / ln(f2 / f1).
        assert SPEC.rate_s == pytest.approx(1.0 / math.log(16_000.0 / 50.0), rel=1e-15)

    def test_length_in_samples(self) -> None:
        assert SPEC.n_samples == 48_000

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"f_start_hz": 0.0},
            {"f_start_hz": -10.0},
            {"f_start_hz": 20_000.0, "f_end_hz": 10_000.0},
            {"f_end_hz": 24_000.0},  # at Nyquist
            {"f_end_hz": math.nan},
            {"duration_s": 0.0},
            {"duration_s": math.inf},
            {"fs_hz": 0.0},
            {"fade_in_s": -0.01},
            {"fade_in_s": 0.6, "fade_out_s": 0.6},  # fades longer than the sweep
        ],
    )
    def test_invalid_parameters_are_rejected(self, kwargs: dict[str, float]) -> None:
        params = {
            "f_start_hz": 50.0,
            "f_end_hz": 16_000.0,
            "duration_s": 1.0,
            "fs_hz": FS_HZ,
        } | kwargs
        with pytest.raises(InvalidParameterError):
            ExponentialSweep(**params)


class TestGenerateSweep:
    def test_sweep_shorter_than_two_samples_is_rejected(self) -> None:
        with pytest.raises(InvalidParameterError, match="2 samples"):
            ExponentialSweep(
                f_start_hz=50.0,
                f_end_hz=16_000.0,
                duration_s=1.0 / FS_HZ,
                fs_hz=FS_HZ,
                fade_in_s=0.0,
                fade_out_s=0.0,
            )

    def test_without_fades_the_last_sample_is_not_silent(self) -> None:
        spec = ExponentialSweep(
            f_start_hz=50.0,
            f_end_hz=16_000.0,
            duration_s=1.0,
            fs_hz=FS_HZ,
            fade_in_s=0.0,
            fade_out_s=0.0,
        )
        sweep = generate_sweep(spec)
        # sin(0) = 0 at the start regardless; the end stops wherever the phase is.
        assert sweep[0] == 0.0
        assert sweep[-1] != 0.0

    def test_length_peak_and_faded_ends(self) -> None:
        sweep = generate_sweep(SPEC)

        assert sweep.shape == (48_000,)
        assert sweep.dtype == np.float64
        assert np.max(np.abs(sweep)) <= 1.0
        # A full-scale sweep reaches its peak; tiny shortfall only from sampling the sine.
        assert np.max(np.abs(sweep)) > 0.999
        assert sweep[0] == 0.0
        assert sweep[-1] == 0.0

    def test_instantaneous_frequency_follows_exponential_law(self) -> None:
        sweep = generate_sweep(SPEC)
        phase = np.unwrap(np.angle(hilbert(sweep)))
        inst_freq_hz = np.diff(phase) * FS_HZ / (2.0 * math.pi)
        t_mid_s = (np.arange(len(inst_freq_hz)) + 0.5) / FS_HZ
        expected_hz = SPEC.f_start_hz * np.exp(t_mid_s / SPEC.rate_s)

        # Skip the fades and the Hilbert transform's edge effects (10 % at each end).
        inner = slice(len(inst_freq_hz) // 10, len(inst_freq_hz) * 9 // 10)
        relative_error = np.abs(inst_freq_hz[inner] / expected_hz[inner] - 1.0)
        # Measured 0.033 % (Hilbert-estimate ripple). 0.2 % leaves margin; a wrong rate or start
        # frequency (e.g. using f_end/f_start in place of its log) is off by percent or more.
        assert np.max(relative_error) < 0.002

    def test_spectrum_is_pink_equal_energy_per_octave(self) -> None:
        energies_db = _octave_band_energies_db(generate_sweep(SPEC), FS_HZ, 200.0, 8_000.0)

        # An exponential sweep spends equal time per octave, so each octave has equal energy
        # (-3 dB/octave density). Measured spread 0.007 dB; 0.1 dB leaves margin, while a linear
        # sweep would differ by 3 dB per octave.
        assert np.ptp(energies_db) < 0.1


class TestInverseFilter:
    def test_sweep_convolved_with_inverse_is_flat_in_band(self) -> None:
        sweep = generate_sweep(SPEC)
        inverse = inverse_filter(SPEC)
        n_fft = len(sweep) + len(inverse) - 1
        response = np.fft.rfft(sweep, n_fft) * np.fft.rfft(inverse, n_fft)
        freqs = np.fft.rfftfreq(n_fft, d=1.0 / FS_HZ)
        band = (freqs >= 2.0 * SPEC.f_start_hz) & (freqs <= SPEC.f_end_hz / 2.0)
        magnitude_db = 20.0 * np.log10(np.abs(response[band]))

        # Normalised to 0 dB at mid-band (Farina 2000 §3). One octave in from each edge the
        # fades no longer matter. Measured 0.07 dB (Fresnel ripple of a 1 s sweep); 0.2 dB leaves
        # margin, while a missing or wrong envelope tilts the response by 3-6 dB per octave.
        assert np.max(np.abs(magnitude_db)) < 0.2

    def test_sweep_convolved_with_inverse_peaks_at_sweep_length(self) -> None:
        sweep = generate_sweep(SPEC)
        pulse = np.convolve(sweep, inverse_filter(SPEC))

        assert int(np.argmax(np.abs(pulse))) == SPEC.n_samples - 1

    def test_inverse_has_sweep_length(self) -> None:
        assert inverse_filter(SPEC).shape == (SPEC.n_samples,)


class TestInverseFilterEdgeCases:
    def test_no_bin_in_normalisation_band_is_rejected_not_nan(self) -> None:
        # Four samples at 8 kHz: no FFT bin falls in the 1/3 octave around sqrt(1500 * 1600).
        spec = ExponentialSweep(
            f_start_hz=1_500.0,
            f_end_hz=1_600.0,
            duration_s=4.0 / 8_000.0,
            fs_hz=8_000.0,
            fade_in_s=0.0,
            fade_out_s=0.0,
        )
        with pytest.raises(InvalidParameterError, match="normalisation"):
            inverse_filter(spec)
