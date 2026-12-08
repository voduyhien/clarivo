"""Unit tests for fractional-octave band levels (task 1.3 repeatability report)."""

import itertools
import math

import numpy as np
import pytest

from clarivo.dsp.bands import (
    Band,
    band_levels_db,
    band_minimum,
    octave_bands,
    third_octave_bands,
)
from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError

FS_HZ = 48_000.0
N_FFT = 48_000  # 1 Hz bins, so band edges fall between bins at predictable places
FREQS_HZ = np.fft.rfftfreq(N_FFT, d=1.0 / FS_HZ)


class TestThirdOctaveBands:
    def test_centres_are_base_ten_exact_midband_frequencies(self) -> None:
        # IEC 61260-1:2014 clause 5: f_m = 1000 · 10^(n/10) for 1/3-octave bands (G = 10^(3/10)).
        bands = third_octave_bands(1_000.0, 2_000.0)
        centres = [b.center_hz for b in bands]
        expected = [1_000.0 * 10 ** (n / 10) for n in range(4)]
        assert centres == pytest.approx(expected, rel=1e-12)

    def test_edges_are_a_twentieth_decade_from_the_centre(self) -> None:
        # IEC 61260-1:2014 clause 5: f_1,2 = f_m · G^(∓1/6) with G = 10^(3/10), i.e. 10^(∓1/20).
        (band,) = third_octave_bands(1_000.0, 1_000.0)
        assert band.lower_hz == pytest.approx(1_000.0 * 10 ** (-1 / 20), rel=1e-12)
        assert band.upper_hz == pytest.approx(1_000.0 * 10 ** (1 / 20), rel=1e-12)

    def test_adjacent_bands_share_edges(self) -> None:
        bands = third_octave_bands(100.0, 10_000.0)
        for low, high in itertools.pairwise(bands):
            assert high.lower_hz == pytest.approx(low.upper_hz, rel=1e-12)

    def test_range_selects_bands_whose_centre_lies_inside(self) -> None:
        # 125 Hz .. 8 kHz nominal: centres 125.89 .. 7943.3 Hz -> n = -9 .. 9, 19 bands.
        bands = third_octave_bands(125.0, 8_000.0)
        assert len(bands) == 19
        assert bands[0].center_hz == pytest.approx(125.89, abs=0.01)
        assert bands[-1].center_hz == pytest.approx(7_943.3, abs=0.1)

    @pytest.mark.parametrize(("low", "high"), [(0.0, 100.0), (200.0, 100.0), (math.nan, 1e3)])
    def test_invalid_range_is_refused(self, low: float, high: float) -> None:
        with pytest.raises(InvalidParameterError):
            third_octave_bands(low, high)

    def test_range_without_any_centre_is_refused(self) -> None:
        with pytest.raises(InvalidParameterError, match="no band"):
            third_octave_bands(1_010.0, 1_020.0)

    def test_band_rejects_unordered_edges(self) -> None:
        with pytest.raises(InvalidParameterError):
            Band(center_hz=1_000.0, lower_hz=1_100.0, upper_hz=900.0)


class TestOctaveBands:
    def test_centres_are_base_ten_exact_midband_frequencies(self) -> None:
        # IEC 61260-1:2014 clause 5: f_m = 1000 · G^n with G = 10^(3/10) for octave bands.
        bands = octave_bands(63.0, 8_000.0)
        centres = [b.center_hz for b in bands]
        expected = [1_000.0 * 10 ** (3 * n / 10) for n in range(-4, 4)]
        assert centres == pytest.approx(expected, rel=1e-12)

    def test_edges_are_half_a_band_from_the_centre(self) -> None:
        # IEC 61260-1:2014 clause 5: f_1,2 = f_m · G^(∓1/2), G = 10^(3/10).
        (band,) = octave_bands(1_000.0, 1_000.0)
        assert band.lower_hz == pytest.approx(1_000.0 * 10 ** (-3 / 20), rel=1e-12)
        assert band.upper_hz == pytest.approx(1_000.0 * 10 ** (3 / 20), rel=1e-12)

    def test_adjacent_bands_share_edges(self) -> None:
        bands = octave_bands(63.0, 8_000.0)
        for low, high in itertools.pairwise(bands):
            assert high.lower_hz == pytest.approx(low.upper_hz, rel=1e-12)

    def test_octave_centres_are_every_third_third_octave_centre(self) -> None:
        octaves = [b.center_hz for b in octave_bands(125.0, 4_000.0)]
        thirds = [b.center_hz for b in third_octave_bands(125.0, 4_000.0)][::3]
        assert octaves == pytest.approx(thirds, rel=1e-12)

    @pytest.mark.parametrize(("low", "high"), [(0.0, 100.0), (200.0, 100.0), (math.inf, 1e9)])
    def test_invalid_range_is_refused(self, low: float, high: float) -> None:
        with pytest.raises(InvalidParameterError):
            octave_bands(low, high)

    def test_range_without_any_centre_is_refused(self) -> None:
        with pytest.raises(InvalidParameterError, match="no band centre"):
            octave_bands(1_100.0, 1_900.0)


class TestBandLevels:
    def test_flat_unit_response_is_zero_db_in_every_band(self) -> None:
        values = np.ones(FREQS_HZ.size, dtype=np.complex128)
        levels = band_levels_db(values, FREQS_HZ, third_octave_bands(100.0, 10_000.0))
        np.testing.assert_allclose(levels, 0.0, atol=1e-12)

    def test_level_is_the_energy_mean_of_the_bins(self) -> None:
        # Within the 1 kHz band, |H| = 2 (+6.02 dB) on bins below 1 kHz and 1 above.
        (band,) = third_octave_bands(1_000.0, 1_000.0)
        values = np.where(FREQS_HZ < 1_000.0, 2.0, 1.0).astype(np.complex128)
        inside = (band.lower_hz <= FREQS_HZ) & (band.upper_hz > FREQS_HZ)
        n_low = np.count_nonzero(inside & (FREQS_HZ < 1_000.0))
        n_high = np.count_nonzero(inside) - n_low
        expected_db = 10 * math.log10((4.0 * n_low + 1.0 * n_high) / (n_low + n_high))
        (level,) = band_levels_db(values, FREQS_HZ, (band,))
        assert level == pytest.approx(expected_db, abs=1e-12)

    def test_multichannel_input_gives_one_column_per_channel(self) -> None:
        values = np.stack([np.ones(FREQS_HZ.size), 0.5 * np.ones(FREQS_HZ.size)], axis=1)
        levels = band_levels_db(
            values.astype(np.complex128), FREQS_HZ, third_octave_bands(1e3, 2e3)
        )
        assert levels.shape == (4, 2)
        np.testing.assert_allclose(levels[:, 1], 20 * math.log10(0.5), atol=1e-12)

    def test_zero_response_is_minus_infinity(self) -> None:
        values = np.zeros(FREQS_HZ.size, dtype=np.complex128)
        (level,) = band_levels_db(values, FREQS_HZ, third_octave_bands(1e3, 1e3))
        assert level == -math.inf

    def test_band_without_bins_is_refused(self) -> None:
        # 8 bins over 0..24 kHz (3 kHz apart): the 1 kHz band (891..1122 Hz) holds none.
        coarse = np.fft.rfftfreq(16, d=1.0 / FS_HZ)
        values = np.ones(coarse.size, dtype=np.complex128)
        with pytest.raises(InvalidParameterError, match="no frequency bin"):
            band_levels_db(values, coarse, third_octave_bands(1e3, 1e3))

    def test_shape_mismatch_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError):
            band_levels_db(np.ones(10, dtype=np.complex128), FREQS_HZ, third_octave_bands(1e3, 1e3))

    def test_non_finite_values_are_refused(self) -> None:
        values = np.ones(FREQS_HZ.size, dtype=np.complex128)
        values[5] = np.nan
        with pytest.raises(InvalidSignalError):
            band_levels_db(values, FREQS_HZ, third_octave_bands(1e3, 1e3))


class TestBandMinimum:
    def test_returns_the_smallest_bin_value_of_each_band(self) -> None:
        # A margin curve of 10 everywhere with one dip of 3 at 1003 Hz (inside the 1 kHz band) and
        # one of 7 at 1250 Hz (inside the 1.25 kHz band).
        values = np.full(FREQS_HZ.size, 10.0)
        values[1_003] = 3.0
        values[1_250] = 7.0
        bands = third_octave_bands(1_000.0, 1_600.0)
        result = band_minimum(values, FREQS_HZ, bands)
        np.testing.assert_array_equal(result, [3.0, 7.0, 10.0])

    def test_works_per_column(self) -> None:
        values = np.stack([np.full(FREQS_HZ.size, 1.0), np.full(FREQS_HZ.size, 2.0)], axis=1)
        values[1_000, 1] = -5.0
        (band,) = third_octave_bands(1_000.0, 1_000.0)
        np.testing.assert_array_equal(band_minimum(values, FREQS_HZ, (band,)), [[1.0, -5.0]])

    def test_band_edges_are_lower_inclusive_upper_exclusive(self) -> None:
        band = Band(center_hz=1_000.0, lower_hz=999.0, upper_hz=1_001.0)
        values = np.zeros(FREQS_HZ.size)
        values[999] = -1.0  # on the lower edge: inside
        values[1_001] = -9.0  # on the upper edge: outside
        np.testing.assert_array_equal(band_minimum(values, FREQS_HZ, (band,)), [-1.0])

    def test_empty_band_is_refused(self) -> None:
        band = Band(center_hz=1_000.5, lower_hz=1_000.2, upper_hz=1_000.8)
        with pytest.raises(InvalidParameterError, match="no frequency bin"):
            band_minimum(np.zeros(FREQS_HZ.size), FREQS_HZ, (band,))

    def test_non_finite_values_are_refused(self) -> None:
        values = np.zeros(FREQS_HZ.size)
        values[5] = np.nan
        with pytest.raises(InvalidSignalError):
            band_minimum(values, FREQS_HZ, third_octave_bands(1_000.0, 1_000.0))

    def test_complex_values_are_refused(self) -> None:
        # numpy orders complex numbers lexicographically, which is no minimum of a margin.
        with pytest.raises(InvalidSignalError, match="real"):
            band_minimum(
                np.zeros(FREQS_HZ.size, dtype=np.complex128),
                FREQS_HZ,
                third_octave_bands(1_000.0, 1_000.0),
            )

    def test_shape_mismatch_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError):
            band_minimum(np.zeros(10), FREQS_HZ, third_octave_bands(1_000.0, 1_000.0))
