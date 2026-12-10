"""Unit tests for A and C frequency weightings (IEC 61672-1:2013), task 2.1."""

import math

import numpy as np
import pytest

from clarivo.dsp.errors import InvalidSignalError
from clarivo.dsp.weighting import a_weighting_db, c_weighting_db, weighted_sum_db

# IEC 61672-1:2013 Table 3: design goals of the A and C weightings at the nominal one-third-
# octave frequencies 10 Hz .. 20 kHz, rounded to 0.1 dB. Transcribed from the standard's table;
# TO VERIFY against the text (Hiển). Evaluated at the exact base-10 frequencies 1000·10^(n/10).
NOMINAL_INDEX = range(-20, 14)  # 10 Hz .. 20 kHz
A_TABLE_DB = (
    -70.4, -63.4, -56.7, -50.5, -44.7, -39.4, -34.6, -30.2, -26.2, -22.5,
    -19.1, -16.1, -13.4, -10.9, -8.6, -6.6, -4.8, -3.2, -1.9, -0.8,
    0.0, 0.6, 1.0, 1.2, 1.3, 1.2, 1.0, 0.5, -0.1, -1.1,
    -2.5, -4.3, -6.6, -9.3,
)  # fmt: skip
C_TABLE_DB = (
    -14.3, -11.2, -8.5, -6.2, -4.4, -3.0, -2.0, -1.3, -0.8, -0.5,
    -0.3, -0.2, -0.1, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
    0.0, 0.0, -0.1, -0.2, -0.3, -0.5, -0.8, -1.3, -2.0, -3.0,
    -4.4, -6.2, -8.5, -11.2,
)  # fmt: skip
EXACT_FREQS_HZ = np.array([1_000.0 * 10.0 ** (n / 10.0) for n in NOMINAL_INDEX])
# The table is rounded to 0.1 dB, so a correct formula is within half a step, 0.05 dB; the
# worst case measured is 0.05004 dB (A) because the normalisation constants are themselves
# rounded. 0.051 dB still catches a 0.06 dB error in any constant.
TABLE_TOLERANCE_DB = 0.051


class TestWeightings:
    def test_a_weighting_matches_the_table(self) -> None:
        np.testing.assert_allclose(
            a_weighting_db(EXACT_FREQS_HZ), A_TABLE_DB, atol=TABLE_TOLERANCE_DB
        )

    def test_c_weighting_matches_the_table(self) -> None:
        np.testing.assert_allclose(
            c_weighting_db(EXACT_FREQS_HZ), C_TABLE_DB, atol=TABLE_TOLERANCE_DB
        )

    @pytest.mark.parametrize("weighting", [a_weighting_db, c_weighting_db])
    def test_one_kilohertz_is_zero_db(self, weighting: object) -> None:
        # IEC 61672-1:2013 Annex E: the normalisation constants make 1 kHz 0 dB to 0.001 dB.
        assert callable(weighting)
        assert float(weighting(np.array([1_000.0]))[0]) == pytest.approx(0.0, abs=1e-3)

    @pytest.mark.parametrize("weighting", [a_weighting_db, c_weighting_db])
    def test_zero_hertz_is_minus_infinity(self, weighting: object) -> None:
        assert callable(weighting)
        assert float(weighting(np.array([0.0]))[0]) == -math.inf

    @pytest.mark.parametrize("bad", [np.array([-1.0]), np.array([math.nan]), np.array([])])
    def test_invalid_frequencies_are_refused(self, bad: np.ndarray) -> None:
        with pytest.raises(InvalidSignalError):
            a_weighting_db(bad)


class TestWeightedSum:
    def test_flat_band_levels_sum_by_energy(self) -> None:
        # Three bands at 1 kHz-ish weighted ~0 dB: total = level + 10·lg 3.
        freqs = np.array([1_000.0, 1_000.0, 1_000.0])
        total = weighted_sum_db(np.array([60.0, 60.0, 60.0]), freqs, c_weighting_db)
        assert total == pytest.approx(60.0 + 10.0 * math.log10(3.0), abs=1e-3)

    def test_low_band_counts_less_in_dba(self) -> None:
        # 100 Hz at 60 dB adds 60 - 19.1 = 40.9 dB(A): negligible next to 1 kHz at 60 dB.
        freqs = np.array([100.0, 1_000.0])
        total = weighted_sum_db(np.array([60.0, 60.0]), freqs, a_weighting_db)
        assert total == pytest.approx(60.05, abs=0.01)

    def test_mismatched_shapes_are_refused(self) -> None:
        with pytest.raises(InvalidSignalError):
            weighted_sum_db(np.array([60.0]), np.array([100.0, 200.0]), a_weighting_db)
