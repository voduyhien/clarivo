"""Unit tests for cutting the linear IR out of a circular sweep IR (Farina 2000)."""

import math

import numpy as np
import pytest

from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.sweep import ExponentialSweep
from clarivo.dsp.windowing import (
    HARMONIC_GUARD_ORDER,
    PRE_RINGING_SHARE,
    LinearIr,
    extract_linear_ir,
    linear_ir_length,
    pre_ringing_length,
)
from dsp_signals import bandlimited_pulse

FS_HZ = 48_000.0
SWEEP = ExponentialSweep(20.0, 20_000.0, 3.0, FS_HZ)
N = 2**18  # circular IR length: the sweep (144 000 samples) plus a tail
# Where the k-th harmonic IR lands in the circular IR: L·ln k before time 0 (Farina 2000).
L_SAMPLES = SWEEP.rate_s * FS_HZ


def _harmonic_index(order: int) -> int:
    return N - round(L_SAMPLES * math.log(order))


class TestLengths:
    def test_linear_length_stops_before_the_highest_guarded_harmonic(self) -> None:
        guard = math.ceil(L_SAMPLES * math.log(HARMONIC_GUARD_ORDER))
        assert linear_ir_length(N, SWEEP) == N - guard
        assert linear_ir_length(N, SWEEP) < _harmonic_index(HARMONIC_GUARD_ORDER)

    def test_pre_ringing_window_is_half_way_to_the_second_harmonic(self) -> None:
        assert pre_ringing_length(SWEEP) == math.floor(PRE_RINGING_SHARE * L_SAMPLES * math.log(2))
        assert N - pre_ringing_length(SWEEP) > _harmonic_index(2)

    def test_too_short_a_recording_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError):
            linear_ir_length(1_000, SWEEP)


class TestExtractLinearIr:
    @staticmethod
    def _circular() -> np.ndarray:
        ir = np.zeros(N)
        ir[100] = 1.0  # the direct sound, 100 samples after time 0
        ir[N - 10] = 0.25  # linear pre-ringing, 10 samples before time 0
        ir[_harmonic_index(2)] = 0.5  # 2nd harmonic
        ir[_harmonic_index(7)] = 0.5  # 7th harmonic
        return ir

    def test_keeps_pre_ringing_and_causal_part_and_drops_harmonics(self) -> None:
        linear = extract_linear_ir(self._circular(), SWEEP)
        zero = linear.time_zero_sample
        assert zero == pre_ringing_length(SWEEP)
        assert linear.samples[zero + 100, 0] == 1.0
        assert linear.samples[zero - 10, 0] == 0.25
        # Only the direct sound and the pre-ringing are left: both harmonics are gone.
        assert np.count_nonzero(linear.samples) == 2
        assert linear.fs_hz == FS_HZ

    def test_every_channel_is_cut_the_same_way(self) -> None:
        ir = np.stack([self._circular(), -2.0 * self._circular()], axis=1)
        linear = extract_linear_ir(ir, SWEEP)
        assert linear.samples.shape[1] == 2
        assert np.array_equal(linear.samples[:, 1], -2.0 * linear.samples[:, 0])

    def test_causal_part_is_limited_to_the_requested_length(self) -> None:
        linear = extract_linear_ir(self._circular(), SWEEP, max_length_s=0.5)
        assert linear.samples.shape[0] == linear.time_zero_sample + round(0.5 * FS_HZ)

    def test_a_longer_request_than_the_linear_part_keeps_the_linear_part(self) -> None:
        linear = extract_linear_ir(self._circular(), SWEEP, max_length_s=100.0)
        assert linear.samples.shape[0] == linear.time_zero_sample + linear_ir_length(N, SWEEP)

    def test_time_axis_starts_before_time_zero(self) -> None:
        linear = extract_linear_ir(self._circular(), SWEEP)
        t = linear.times_s()
        assert t[linear.time_zero_sample] == 0.0
        assert t[0] == pytest.approx(-linear.time_zero_sample / FS_HZ)

    def test_result_is_read_only(self) -> None:
        linear = extract_linear_ir(self._circular(), SWEEP)
        with pytest.raises(ValueError, match="read-only"):
            linear.samples[0, 0] = 1.0

    @pytest.mark.parametrize("length_s", [0.0, -1.0, math.nan])
    def test_length_must_be_positive(self, length_s: float) -> None:
        with pytest.raises(InvalidParameterError):
            extract_linear_ir(self._circular(), SWEEP, max_length_s=length_s)

    def test_non_finite_ir_is_refused(self) -> None:
        ir = self._circular()
        ir[5] = math.nan
        with pytest.raises(InvalidSignalError):
            extract_linear_ir(ir, SWEEP)

    def test_three_dimensional_input_is_refused(self) -> None:
        with pytest.raises(InvalidSignalError):
            extract_linear_ir(np.zeros((N, 1, 1)), SWEEP)


class TestPreRingingWindow:
    def test_the_low_frequency_pre_ringing_is_kept(self) -> None:
        # A zero-phase pulse band-limited from 20 Hz sits at time 0 and rings for tens of
        # milliseconds on both sides, as the regularised two-channel IR does. The window keeps
        # its 25-50 Hz level to 0.0001 dB (measured); a window 50 times shorter (share 0.01)
        # loses 0.32 dB there, the size of the 0.34 dB bias seen in the spike. 0.01 dB lies
        # between the two.
        pulse = bandlimited_pulse(N, 0.0, FS_HZ, (20.0, 20_000.0))
        linear = extract_linear_ir(pulse, SWEEP)
        restored = np.zeros(N)
        restored[: linear.samples.shape[0]] = linear.samples[:, 0]
        restored = np.roll(restored, -linear.time_zero_sample)
        freqs = np.fft.rfftfreq(N, 1 / FS_HZ)
        band = (freqs >= 25.0) & (freqs < 50.0)

        def level_db(x: np.ndarray) -> float:
            return float(10 * np.log10(np.mean(np.abs(np.fft.rfft(x)[band]) ** 2)))

        assert level_db(restored) == pytest.approx(level_db(pulse), abs=0.01)


class TestLinearIrValue:
    def test_samples_are_copied_and_read_only(self) -> None:
        data = np.zeros((8, 1))
        linear = LinearIr(samples=data, time_zero_sample=2, fs_hz=FS_HZ)
        data[0, 0] = 1.0
        assert linear.samples[0, 0] == 0.0
        with pytest.raises(ValueError, match="read-only"):
            linear.samples[0, 0] = 1.0

    @pytest.mark.parametrize("shape", [(8,), (8, 1, 1)])
    def test_samples_are_two_dimensional(self, shape: tuple[int, ...]) -> None:
        with pytest.raises(InvalidSignalError):
            LinearIr(samples=np.zeros(shape), time_zero_sample=0, fs_hz=FS_HZ)

    def test_samples_are_finite(self) -> None:
        data = np.zeros((8, 1))
        data[3, 0] = math.inf
        with pytest.raises(InvalidSignalError):
            LinearIr(samples=data, time_zero_sample=0, fs_hz=FS_HZ)

    @pytest.mark.parametrize("zero", [-1, 9])
    def test_time_zero_lies_in_the_ir(self, zero: int) -> None:
        with pytest.raises(InvalidParameterError):
            LinearIr(samples=np.zeros((8, 1)), time_zero_sample=zero, fs_hz=FS_HZ)

    def test_sample_rate_is_positive(self) -> None:
        with pytest.raises(InvalidParameterError):
            LinearIr(samples=np.zeros((8, 1)), time_zero_sample=0, fs_hz=0.0)

    def test_a_length_shorter_than_one_sample_is_refused(self) -> None:
        with pytest.raises(InvalidParameterError):
            extract_linear_ir(np.zeros(N), SWEEP, max_length_s=1e-6)
