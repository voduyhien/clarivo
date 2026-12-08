"""Unit tests for the octave and one-third-octave filter bank (task 2.1)."""

import math

import numpy as np
import pytest
from scipy import signal as sps

from clarivo.dsp.bands import Band, octave_bands, third_octave_bands
from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.filterbank import (
    apply_band_filter,
    band_filter_response_db,
    design_band_filter,
)
from dsp_signals import white_noise

FS_HZ = 48_000.0
# IEC 61260-1:2014 clause 5: octave frequency ratio G = 10^(3/10).
G = 10.0**0.3

# IEC 61260-1:2014 Table 1, class 1: minimum relative attenuation of an OCTAVE filter at
# normalised frequency Omega = G^k, k = 1..4 (and symmetrically G^-k). TO VERIFY against the
# standard text (Hiển): values transcribed from memory of the 2014 edition.
OCTAVE_STOPBAND_MIN_DB = {1: 18.0, 2: 42.5, 3: 62.0, 4: 75.0}
# IEC 61260-1:2014 Table 1, class 1: relative attenuation at the mid-band frequency within
# +-0.4 dB. TO VERIFY with the stopband values above.
MIDBAND_TOLERANCE_DB = 0.4
# A Butterworth band-pass is exactly 3.01 dB down at its design edges (10·log10 2). The bilinear
# transform with pre-warping keeps that at the digital edges. 0.05 dB covers float rounding and,
# on the whole chain, the resampler's passband ripple (measured under 0.02 dB up to 0.37 fs).
EDGE_ATTENUATION_DB = 10.0 * math.log10(2.0)
EDGE_TOLERANCE_DB = 0.05


def _attenuation_db(band: Band, freqs_hz: list[float]) -> np.ndarray:
    filt = design_band_filter(band, fs_hz=FS_HZ)
    return -band_filter_response_db(filt, np.asarray(freqs_hz, dtype=np.float64))


class TestDesign:
    @pytest.mark.parametrize(
        "band", octave_bands(63.0, 8_000.0), ids=lambda b: f"{b.center_hz:.0f}"
    )
    def test_octave_filters_meet_the_class_1_mask(self, band: Band) -> None:
        f_m = band.center_hz
        (mid,) = _attenuation_db(band, [f_m])
        assert abs(mid) <= MIDBAND_TOLERANCE_DB
        for k, minimum_db in OCTAVE_STOPBAND_MIN_DB.items():
            freqs = [f_m / G**k] + ([f_m * G**k] if f_m * G**k < FS_HZ / 2 else [])
            assert np.all(_attenuation_db(band, freqs) >= minimum_db), (k, freqs)

    @pytest.mark.parametrize(
        "band",
        [*octave_bands(63.0, 8_000.0), *third_octave_bands(50.0, 10_000.0)],
        ids=lambda b: f"{b.center_hz:.0f}",
    )
    def test_edges_are_3_db_down(self, band: Band) -> None:
        attenuation = _attenuation_db(band, [band.lower_hz, band.upper_hz])
        assert attenuation == pytest.approx(EDGE_ATTENUATION_DB, abs=EDGE_TOLERANCE_DB)

    @pytest.mark.parametrize(
        "band", third_octave_bands(50.0, 10_000.0), ids=lambda b: f"{b.center_hz:.0f}"
    )
    def test_third_octave_filters_reject_one_octave_away_as_well_as_the_octave_mask(
        self, band: Band
    ) -> None:
        # One octave from the centre a third-octave filter must reject at least as much as an
        # octave filter does one band away (18 dB); a 6th-order Butterworth gives about 48 dB.
        freqs = [band.center_hz / G] + (
            [band.center_hz * G] if band.center_hz * G < FS_HZ / 2 else []
        )
        assert np.all(_attenuation_db(band, freqs) >= OCTAVE_STOPBAND_MIN_DB[1])

    def test_third_octave_bank_sums_to_a_flat_power_response(self) -> None:
        # Butterworth bands meeting at their -3 dB edges are close to power-complementary: the
        # summed power over the inner bands stays within 0.5 dB of unity (about +-0.2 dB here).
        bands = third_octave_bands(50.0, 10_000.0)
        freqs = np.geomspace(200.0, 5_000.0, 400)
        power = sum(
            10.0 ** (band_filter_response_db(design_band_filter(b, fs_hz=FS_HZ), freqs) / 10.0)
            for b in bands
        )
        assert np.all(np.abs(10.0 * np.log10(power)) <= 0.5)

    def test_band_reaching_nyquist_is_refused(self) -> None:
        band = Band(center_hz=20_000.0, lower_hz=17_800.0, upper_hz=24_000.0)
        with pytest.raises(InvalidParameterError, match="Nyquist"):
            design_band_filter(band, fs_hz=FS_HZ)

    def test_band_above_the_resampler_limit_is_refused(self) -> None:
        # 16 kHz octave at 48 kHz: upper edge 22.4 kHz = 0.47 fs, where the chain is 6.2 dB down.
        (band,) = octave_bands(15_000.0, 16_000.0)
        with pytest.raises(InvalidParameterError, match="resampler"):
            design_band_filter(band, fs_hz=FS_HZ)

    def test_invalid_sample_rate_is_refused(self) -> None:
        with pytest.raises(InvalidParameterError):
            design_band_filter(octave_bands(1_000.0, 1_000.0)[0], fs_hz=0.0)

    def test_coefficients_are_read_only(self) -> None:
        filt = design_band_filter(octave_bands(1_000.0, 1_000.0)[0], fs_hz=FS_HZ)
        with pytest.raises(ValueError, match="read-only"):
            filt.sos[0, 0] = 1.0


class TestApply:
    @pytest.mark.parametrize(
        "band",
        [*octave_bands(63.0, 8_000.0), *third_octave_bands(50.0, 16_000.0)],
        ids=lambda b: f"{b.center_hz:.0f}",
    )
    def test_whole_chain_is_3_db_down_at_the_edges(self, band: Band) -> None:
        # Resampling included: impulse through apply_band_filter, response read off its FFT
        # (2^16 points, 0.73 Hz bins; linear interpolation between bins is far below 0.05 dB).
        n = 2**16
        impulse = np.zeros(n)
        impulse[n // 2] = 1.0  # centred, so the resampler's non-causal precursor is kept
        response = np.abs(
            np.fft.rfft(apply_band_filter(impulse, design_band_filter(band, fs_hz=FS_HZ)))
        )
        freqs = np.fft.rfftfreq(n, d=1.0 / FS_HZ)
        level_db = 20.0 * np.log10(
            np.interp([band.lower_hz, band.center_hz, band.upper_hz], freqs, response)
        )
        assert -level_db[[0, 2]] == pytest.approx(EDGE_ATTENUATION_DB, abs=EDGE_TOLERANCE_DB)
        assert abs(level_db[1]) <= MIDBAND_TOLERANCE_DB

    def test_forward_filtering_is_sosfilt(self) -> None:
        filt = design_band_filter(octave_bands(1_000.0, 1_000.0)[0], fs_hz=FS_HZ)
        x = white_noise(4_800, rms=1.0, seed=3)
        np.testing.assert_allclose(apply_band_filter(x, filt), sps.sosfilt(np.array(filt.sos), x))

    def test_time_reversed_filtering_runs_the_filter_backwards(self) -> None:
        # Rasmussen, Rindel & Henriksen 1991: filter the reversed IR, then reverse the result.
        filt = design_band_filter(octave_bands(1_000.0, 1_000.0)[0], fs_hz=FS_HZ)
        x = white_noise(4_800, rms=1.0, seed=4)
        expected = sps.sosfilt(np.array(filt.sos), x[::-1])[::-1]
        np.testing.assert_allclose(apply_band_filter(x, filt, time_reversed=True), expected)

    def test_band_energy_of_white_noise_matches_its_bandwidth(self) -> None:
        # White noise has equal power per hertz, so the 1 kHz octave (707..1413 Hz) keeps
        # bandwidth / Nyquist of it. A Butterworth filter of order N has a noise bandwidth of
        # (pi/2N) / sin(pi/2N) times its -3 dB bandwidth: 1.047 for N = 3. 1 s of noise has a
        # power-estimate scatter of a few tenths of a dB in this band, so 0.5 dB.
        (band,) = octave_bands(1_000.0, 1_000.0)
        filt = design_band_filter(band, fs_hz=FS_HZ)
        x = white_noise(round(FS_HZ), rms=1.0, seed=5)
        y = apply_band_filter(x, filt)
        expected = (
            (band.upper_hz - band.lower_hz) * (math.pi / 6) / math.sin(math.pi / 6) / (FS_HZ / 2)
        )
        assert 10 * math.log10(np.mean(y**2) / expected) == pytest.approx(0.0, abs=0.5)

    def test_band_near_nyquist_is_oversampled_and_meets_the_mask_on_real_signals(self) -> None:
        # The 8 kHz octave at 48 kHz misses the class 1 skirt by 1.2 dB without oversampling;
        # check the whole chain (resampling included) with sines, after the filter has settled.
        (band,) = octave_bands(7_900.0, 8_000.0)
        filt = design_band_filter(band, fs_hz=FS_HZ)
        assert filt.oversampling == 2
        t_s = np.arange(round(FS_HZ * 0.5)) / FS_HZ
        steady = slice(round(FS_HZ * 0.1), round(FS_HZ * 0.4))

        def gain_db(freq_hz: float) -> float:
            x = np.sin(2 * np.pi * freq_hz * t_s)
            y = apply_band_filter(x, filt)
            return float(10 * np.log10(np.mean(y[steady] ** 2) / np.mean(x[steady] ** 2)))

        assert abs(gain_db(band.center_hz)) <= MIDBAND_TOLERANCE_DB
        assert -gain_db(band.center_hz / G**2) >= OCTAVE_STOPBAND_MIN_DB[2]

    def test_oversampled_output_keeps_the_input_length(self) -> None:
        filt = design_band_filter(octave_bands(7_900.0, 8_000.0)[0], fs_hz=FS_HZ)
        for time_reversed in (False, True):
            assert (
                apply_band_filter(np.ones(1_001), filt, time_reversed=time_reversed).size == 1_001
            )

    def test_output_is_a_new_array(self) -> None:
        filt = design_band_filter(octave_bands(1_000.0, 1_000.0)[0], fs_hz=FS_HZ)
        x = white_noise(100, rms=1.0, seed=6)
        before = x.copy()
        apply_band_filter(x, filt, time_reversed=True)
        np.testing.assert_array_equal(x, before)

    @pytest.mark.parametrize("bad", [np.array([]), np.array([1.0, np.nan]), np.ones((2, 2))])
    def test_invalid_signal_is_refused(self, bad: np.ndarray) -> None:
        filt = design_band_filter(octave_bands(1_000.0, 1_000.0)[0], fs_hz=FS_HZ)
        with pytest.raises(InvalidSignalError):
            apply_band_filter(bad, filt)
