"""Unit tests for decay analysis: onset, Schroeder integration, Lundeby truncation (task 2.1)."""

import math

import numpy as np
import pytest

from clarivo.dsp.decay import (
    LundebyResult,
    _crossing_samples,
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
    ResponseTooShortError,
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
        edc = schroeder_decay_db(np.sqrt(energy), truncation_samples=n, tail_energy=tail)
        expected = -10.0 * K_PER_SAMPLE * np.arange(n) / math.log(10.0)
        np.testing.assert_allclose(edc, expected, atol=1e-9)

    def test_curve_starts_at_zero_db_and_never_rises(self) -> None:
        ir = exponential_noise_ir(t60_s=0.4, fs_hz=FS_HZ, length_s=1.0, seed=1)
        edc = schroeder_decay_db(ir, truncation_samples=ir.size, tail_energy=0.0)
        assert edc[0] == pytest.approx(0.0, abs=1e-12)
        assert np.all(np.diff(edc) <= 0.0)

    def test_truncation_shortens_the_curve(self) -> None:
        ir = exponential_noise_ir(t60_s=0.4, fs_hz=FS_HZ, length_s=1.0, seed=1)
        assert schroeder_decay_db(ir, truncation_samples=1_000, tail_energy=0.0).size == 1_000

    def test_silent_response_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError, match="no energy"):
            schroeder_decay_db(np.zeros(10), truncation_samples=10, tail_energy=0.0)

    @pytest.mark.parametrize(("truncation_samples", "tail"), [(0, 0.0), (10, -1.0), (11, 0.0)])
    def test_invalid_parameters_are_refused(self, truncation_samples: int, tail: float) -> None:
        with pytest.raises(InvalidParameterError):
            schroeder_decay_db(np.ones(10), truncation_samples=truncation_samples, tail_energy=tail)


class TestDecayTime:
    @pytest.mark.parametrize(("start_db", "end_db"), [(0.0, -10.0), (-5.0, -25.0), (-5.0, -35.0)])
    def test_straight_line_gives_the_exact_time(self, start_db: float, end_db: float) -> None:
        n = 48_000
        tail = float(np.exp(-K_PER_SAMPLE * n) / (1.0 - np.exp(-K_PER_SAMPLE)))
        edc = schroeder_decay_db(np.sqrt(_exact_energy(n)), truncation_samples=n, tail_energy=tail)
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

    def test_a_rounding_size_slope_is_flat_too(self) -> None:
        # A flat curve fitted with another BLAS (macOS CI) gave a slope of about -1e-13 dB/s and
        # a reverberation time of ~1e14 s instead of a refusal; this reproduces it on any OS.
        edc = np.array([0.0, -5.0, -5.0 - 1e-12, -5.0 - 2e-12, -36.0])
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
        # Tail at 0 dB decays 60 dB per T60 into a floor at -60 dB: they meet at t = T60. Over 30
        # seeds per T60 the truncation error was at most 1.1 % (task 2.1 review); 3 % leaves
        # margin for seed-to-seed scatter without hiding a misplaced crossing.
        ir = exponential_noise_ir(
            t60_s=t60_s, fs_hz=FS_HZ, length_s=3.0 * t60_s, noise_floor_db=-60.0, seed=2
        )
        result = lundeby(ir, fs_hz=FS_HZ)
        assert isinstance(result, LundebyResult)
        assert result.truncation_samples / FS_HZ == pytest.approx(t60_s, rel=0.03)
        assert result.noise_level_db == pytest.approx(-60.0, abs=1.0)
        assert result.inr_db == pytest.approx(60.0, abs=2.0)

    def test_compensated_t30_beats_integrating_the_noise(self) -> None:
        # Median over 20 seeds, so the test does not rest on one lucky realisation. Measured over
        # 40 seeds (task 2.1 review): compensated error +1.1 % median (sd 0.4 %), the residue of
        # the noise before the truncation (open question A7); naive error +233 % (min +203 %).
        errors = [self._t30_errors(seed) for seed in range(20)]
        compensated = float(np.median([c for c, _ in errors]))
        naive = float(np.median([n for _, n in errors]))
        assert abs(compensated) < 0.02
        assert abs(naive) > 2.0 * abs(compensated)

    @staticmethod
    def _t30_errors(seed: int) -> tuple[float, float]:
        ir = exponential_noise_ir(
            t60_s=0.8, fs_hz=FS_HZ, length_s=3.0, noise_floor_db=-50.0, seed=seed
        )
        result = lundeby(ir, fs_hz=FS_HZ)
        compensated = decay_time_s(
            schroeder_decay_db(
                ir, truncation_samples=result.truncation_samples, tail_energy=result.tail_energy
            ),
            fs_hz=FS_HZ,
            start_db=-5.0,
            end_db=-35.0,
        )
        naive = decay_time_s(
            schroeder_decay_db(ir, truncation_samples=ir.size, tail_energy=0.0),
            fs_hz=FS_HZ,
            start_db=-5.0,
            end_db=-35.0,
        )
        return compensated / 0.8 - 1.0, naive / 0.8 - 1.0

    def test_noise_free_decay_reports_the_decay_range_it_holds(self) -> None:
        # 1 s at T = 0.5 s holds a 120 dB decay: the end of the decay is taken as the "noise",
        # so the INR is finite and about the range held (never infinite: review of task 2.1).
        ir = np.sqrt(_exact_energy(round(FS_HZ)))
        result = lundeby(ir, fs_hz=FS_HZ)
        assert 100.0 < result.inr_db < 125.0
        edc = schroeder_decay_db(
            ir, truncation_samples=result.truncation_samples, tail_energy=result.tail_energy
        )
        t = decay_time_s(edc, fs_hz=FS_HZ, start_db=-5.0, end_db=-35.0)
        # The tail term restores the cut end exactly; 0.5 % covers the interval averaging.
        assert t == pytest.approx(T_EXACT_S, rel=0.005)

    def test_short_noise_free_response_reports_a_small_inr(self) -> None:
        # 0.2 s at T = 0.5 s holds 24 dB of decay: the INR says so, so T20/T30 are gated off.
        result = lundeby(np.sqrt(_exact_energy(round(0.2 * FS_HZ))), fs_hz=FS_HZ)
        assert 18.0 < result.inr_db < 26.0

    def test_zero_padding_changes_nothing(self) -> None:
        # Exact zeros after the response (padding of an exported IR) are not noise.
        ir = np.sqrt(_exact_energy(round(FS_HZ)))
        padded = lundeby(np.concatenate([ir, np.zeros(round(FS_HZ))]), fs_hz=FS_HZ)
        assert padded == lundeby(ir, fs_hz=FS_HZ)

    def test_tail_energy_is_the_sum_of_the_cut_decay(self) -> None:
        # Exact exponential energy plus a flat floor 60 dB down (deterministic, no scatter): the
        # tail term must equal sum_{m >= N} exp(-k m) = exp(-k N) / (1 - exp(-k)) at the
        # truncation N. The late slope is fitted on noise-subtracted interval levels, so only
        # the interval averaging remains: measured 0.5 %, 1 % allowed.
        n = round(1.5 * FS_HZ)
        ir = np.sqrt(_exact_energy(n) + 10.0 ** (-60.0 / 10.0))
        result = lundeby(ir, fs_hz=FS_HZ)
        expected = math.exp(-K_PER_SAMPLE * result.truncation_samples) / -math.expm1(-K_PER_SAMPLE)
        assert result.tail_energy == pytest.approx(expected, rel=0.01)
        assert result.late_decay_db_per_s == pytest.approx(-60.0 / T_EXACT_S, rel=0.01)
        # The decay meets the floor after 60 dB, i.e. at T.
        assert result.truncation_samples / FS_HZ == pytest.approx(T_EXACT_S, rel=0.01)

    def test_compensation_restores_a_cut_decay(self) -> None:
        # 0.4 s at T = 0.5 s, no noise: Lundeby cuts near the end and the tail term restores the
        # missing 50+ dB of decay. Measured: T30 -0.25 % with the tail, -0.97 % without.
        ir = np.sqrt(_exact_energy(round(0.4 * FS_HZ)))
        result = lundeby(ir, fs_hz=FS_HZ)

        def t30(tail: float) -> float:
            edc = schroeder_decay_db(
                ir, truncation_samples=result.truncation_samples, tail_energy=tail
            )
            return decay_time_s(edc, fs_hz=FS_HZ, start_db=-5.0, end_db=-35.0)

        compensated = abs(t30(result.tail_energy) / T_EXACT_S - 1.0)
        uncompensated = abs(t30(0.0) / T_EXACT_S - 1.0)
        assert compensated < 0.005
        assert compensated < uncompensated / 2.0

    def test_shallow_late_slope_never_leaves_too_few_intervals(self) -> None:
        # Review of task 2.1, B2: noise with a -29.1 dB step gave a late slope so shallow that
        # the refined interval exceeded the response and np.argmax saw an empty array.
        rng = np.random.default_rng(9)
        signal = rng.standard_normal(36_315)
        signal[22_777:] *= 10.0 ** (-29.1 / 20.0)
        # A dynamic-range reason, which analyse_ir reports, instead of a bare ValueError.
        with pytest.raises(InsufficientDynamicRangeError):
            lundeby(signal, fs_hz=FS_HZ)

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


def test_a_decay_too_flat_to_meet_the_noise_is_refused() -> None:
    # A slope this small passes the "is it a decay" check in the fit, but the crossing point
    # overflows; it must become a dynamic-range reason, not an OverflowError in round().
    with pytest.raises(InsufficientDynamicRangeError, match="too flat"):
        _crossing_samples(-60.0, -1e-320, 0.0)


def test_a_response_too_short_raises_its_own_error() -> None:
    # Callers (STI) treat "too short" as "no noise tail"; it must not be any InvalidSignalError.
    with pytest.raises(ResponseTooShortError, match="too short"):
        lundeby(np.ones(100), fs_hz=FS_HZ)
