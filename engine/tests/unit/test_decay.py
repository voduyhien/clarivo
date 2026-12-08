"""Unit tests for decay analysis: onset, Schroeder integration, Lundeby truncation (task 2.1)."""

import math

import numpy as np
import pytest

from clarivo.dsp.decay import (
    LundebyResult,
    curvature_percent,
    decay_time_s,
    find_onset,
    lundeby,
    schroeder_decay_db,
)
from clarivo.dsp.errors import (
    InsufficientDynamicRangeError,
    InvalidParameterError,
    InvalidSignalError,
)
from dsp_signals import exponential_noise_ir

FS_HZ = 48_000.0
# Energy decay constant per sample of a pure exponential with T = 0.5 s: 60 dB in T.
T_EXACT_S = 0.5
K_PER_SAMPLE = 6.0 * math.log(10.0) / (T_EXACT_S * FS_HZ)


def _exact_energy(n: int) -> np.ndarray:
    return np.exp(-K_PER_SAMPLE * np.arange(n))


class TestFindOnset:
    def test_onset_is_the_first_sample_20_db_below_the_peak(self) -> None:
        # ISO 3382-1:2009 A.3.4 (clause to verify): the IR starts where it first rises to 20 dB
        # below its maximum, before the maximum.
        ir = np.full(2_000, 1e-4)  # -80 dB floor
        ir[1_000] = 0.05  # -26 dB: below the threshold, ignored
        ir[1_200] = 0.2  # -14 dB: first above -20 dB
        ir[1_300] = 1.0
        assert find_onset(ir) == 1_200

    def test_onset_of_an_impulse_is_the_impulse(self) -> None:
        ir = np.zeros(100)
        ir[37] = -1.0
        assert find_onset(ir) == 37

    def test_zero_signal_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError, match="zero"):
            find_onset(np.zeros(10))


class TestSchroeder:
    def test_exact_exponential_gives_a_straight_line(self) -> None:
        # Schroeder 1965: for e(n) = exp(-k n), sum_{m >= n} e(m) = exp(-k n) / (1 - exp(-k)), so
        # with the exact tail beyond the truncation the curve is -10·k·n/ln 10 dB exactly.
        n = 24_000
        energy = _exact_energy(n)
        tail = float(np.exp(-K_PER_SAMPLE * n) / (1.0 - np.exp(-K_PER_SAMPLE)))
        edc = schroeder_decay_db(np.sqrt(energy), truncation=n, tail_energy=tail)
        expected = -10.0 * K_PER_SAMPLE * np.arange(n) / math.log(10.0)
        np.testing.assert_allclose(edc, expected, atol=1e-9)

    def test_curve_starts_at_zero_db_and_never_rises(self) -> None:
        ir = exponential_noise_ir(t60_s=0.4, fs_hz=FS_HZ, length_s=1.0, seed=1)
        edc = schroeder_decay_db(ir, truncation=ir.size, tail_energy=0.0)
        assert edc[0] == pytest.approx(0.0, abs=1e-12)
        assert np.all(np.diff(edc) <= 0.0)

    def test_truncation_shortens_the_curve(self) -> None:
        ir = exponential_noise_ir(t60_s=0.4, fs_hz=FS_HZ, length_s=1.0, seed=1)
        assert schroeder_decay_db(ir, truncation=1_000, tail_energy=0.0).size == 1_000

    def test_silent_response_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError, match="no energy"):
            schroeder_decay_db(np.zeros(10), truncation=10, tail_energy=0.0)

    @pytest.mark.parametrize(("truncation", "tail"), [(0, 0.0), (10, -1.0), (11, 0.0)])
    def test_invalid_parameters_are_refused(self, truncation: int, tail: float) -> None:
        with pytest.raises(InvalidParameterError):
            schroeder_decay_db(np.ones(10), truncation=truncation, tail_energy=tail)


class TestDecayTime:
    @pytest.mark.parametrize(("start_db", "end_db"), [(0.0, -10.0), (-5.0, -25.0), (-5.0, -35.0)])
    def test_straight_line_gives_the_exact_time(self, start_db: float, end_db: float) -> None:
        n = 48_000
        tail = float(np.exp(-K_PER_SAMPLE * n) / (1.0 - np.exp(-K_PER_SAMPLE)))
        edc = schroeder_decay_db(np.sqrt(_exact_energy(n)), truncation=n, tail_energy=tail)
        t = decay_time_s(edc, fs_hz=FS_HZ, start_db=start_db, end_db=end_db)
        # Least squares on an exact line: only float rounding.
        assert t == pytest.approx(T_EXACT_S, rel=1e-9)

    def test_curve_that_does_not_reach_the_end_level_is_refused(self) -> None:
        edc = np.linspace(0.0, -30.0, 1_000)
        with pytest.raises(InsufficientDynamicRangeError, match="-35"):
            decay_time_s(edc, fs_hz=FS_HZ, start_db=-5.0, end_db=-35.0)

    def test_too_few_points_in_the_range_are_refused(self) -> None:
        edc = np.array([0.0, -6.0, -40.0])
        with pytest.raises(InsufficientDynamicRangeError, match="too few"):
            decay_time_s(edc, fs_hz=FS_HZ, start_db=-5.0, end_db=-35.0)

    def test_flat_curve_over_the_range_is_refused(self) -> None:
        edc = np.array([0.0, -5.0, -5.0, -5.0, -36.0])
        with pytest.raises(InsufficientDynamicRangeError, match="does not decay"):
            decay_time_s(edc, fs_hz=FS_HZ, start_db=-5.0, end_db=-35.0)

    def test_invalid_range_is_refused(self) -> None:
        with pytest.raises(InvalidParameterError):
            decay_time_s(np.linspace(0.0, -60.0, 100), fs_hz=FS_HZ, start_db=-25.0, end_db=-5.0)


class TestCurvature:
    def test_curvature_is_the_t30_to_t20_excess_in_percent(self) -> None:
        # ISO 3382-2:2008 Annex B: C = 100 · (T30 / T20 - 1) %.
        assert curvature_percent(t20_s=1.0, t30_s=1.1) == pytest.approx(10.0)

    def test_non_positive_times_are_refused(self) -> None:
        with pytest.raises(InvalidParameterError):
            curvature_percent(t20_s=0.0, t30_s=1.0)


class TestLundeby:
    @pytest.mark.parametrize("t60_s", [0.3, 0.6, 1.2, 2.0])
    def test_truncation_is_where_the_decay_meets_the_noise(self, t60_s: float) -> None:
        # Tail at 0 dB decays 60 dB per T60 into a floor at -60 dB: they meet at t = T60. Lundeby
        # et al. 1995 report the crossing point within a few intervals; 10 % is that scale.
        ir = exponential_noise_ir(
            t60_s=t60_s, fs_hz=FS_HZ, length_s=3.0 * t60_s, noise_floor_db=-60.0, seed=2
        )
        result = lundeby(ir, fs_hz=FS_HZ)
        assert isinstance(result, LundebyResult)
        assert result.truncation / FS_HZ == pytest.approx(t60_s, rel=0.10)
        assert result.noise_level_db == pytest.approx(-60.0, abs=1.0)
        assert result.inr_db == pytest.approx(60.0, abs=2.0)

    def test_compensated_t30_beats_integrating_the_noise(self) -> None:
        ir = exponential_noise_ir(
            t60_s=0.8, fs_hz=FS_HZ, length_s=3.0, noise_floor_db=-50.0, seed=3
        )
        result = lundeby(ir, fs_hz=FS_HZ)
        compensated = decay_time_s(
            schroeder_decay_db(ir, truncation=result.truncation, tail_energy=result.tail_energy),
            fs_hz=FS_HZ,
            start_db=-5.0,
            end_db=-35.0,
        )
        naive = decay_time_s(
            schroeder_decay_db(ir, truncation=ir.size, tail_energy=0.0),
            fs_hz=FS_HZ,
            start_db=-5.0,
            end_db=-35.0,
        )
        assert abs(compensated / 0.8 - 1.0) < 0.02
        assert abs(naive / 0.8 - 1.0) > 2.0 * abs(compensated / 0.8 - 1.0)

    def test_noise_free_decay_truncates_at_the_end(self) -> None:
        ir = np.sqrt(_exact_energy(round(FS_HZ)))
        result = lundeby(ir, fs_hz=FS_HZ)
        assert result.truncation == ir.size
        edc = schroeder_decay_db(ir, truncation=result.truncation, tail_energy=result.tail_energy)
        t = decay_time_s(edc, fs_hz=FS_HZ, start_db=-5.0, end_db=-35.0)
        # The late slope fitted on the last decay extends the curve exactly; 0.5 % covers the
        # interval averaging of the fit.
        assert t == pytest.approx(T_EXACT_S, rel=0.005)

    def test_zero_padding_is_not_mistaken_for_noise(self) -> None:
        # An exported IR padded with exact zeros has no noise floor: same result as unpadded.
        ir = np.sqrt(_exact_energy(round(FS_HZ)))
        padded = np.concatenate([ir, np.zeros(round(FS_HZ))])
        result = lundeby(padded, fs_hz=FS_HZ)
        assert not result.noise_floor_found
        assert result.truncation == ir.size
        assert result.tail_energy == pytest.approx(lundeby(ir, fs_hz=FS_HZ).tail_energy)

    def test_silence_is_refused(self) -> None:
        with pytest.raises(InsufficientDynamicRangeError, match="no energy"):
            lundeby(np.zeros(round(FS_HZ)), fs_hz=FS_HZ)

    def test_rising_response_is_refused(self) -> None:
        rising = np.sqrt(_exact_energy(round(FS_HZ)))[::-1].copy()
        with pytest.raises(InsufficientDynamicRangeError):
            lundeby(rising, fs_hz=FS_HZ)

    def test_noise_only_is_refused(self) -> None:
        noise = np.random.default_rng(4).standard_normal(round(FS_HZ))
        with pytest.raises(InsufficientDynamicRangeError):
            lundeby(noise, fs_hz=FS_HZ)

    def test_too_short_signal_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError, match="short"):
            lundeby(np.ones(100), fs_hz=FS_HZ)
