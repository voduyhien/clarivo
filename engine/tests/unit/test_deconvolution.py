"""Unit tests for single-channel sweep deconvolution (Farina 2000), task 1.1."""

import math

import numpy as np
import pytest

from clarivo.dsp.deconvolution import SweepImpulseResponse, deconvolve_sweep
from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.sweep import ExponentialSweep, generate_sweep
from dsp_signals import in_band_error_db, synthetic_room_ir, white_noise

FS_HZ = 48_000.0
SPEC = ExponentialSweep(f_start_hz=50.0, f_end_hz=16_000.0, duration_s=1.0, fs_hz=FS_HZ)
# One octave in from each sweep edge, where the fades no longer shape the response.
BAND_HZ = (2.0 * SPEC.f_start_hz, SPEC.f_end_hz / 2.0)


def _room_ir() -> np.ndarray:
    return synthetic_room_ir(
        fs_hz=FS_HZ, rt60_s=0.4, length_s=0.5, direct_delay_samples=100, seed=11
    )


class TestDeconvolveSweep:
    def test_recovers_room_ir_in_band(self) -> None:
        h = _room_ir()
        sweep = generate_sweep(SPEC)
        recorded = np.convolve(sweep, h)
        sweep_rms = float(np.sqrt(np.mean(sweep**2)))
        recorded += white_noise(len(recorded), rms=sweep_rms * 1e-3, seed=3)  # -60 dB

        result = deconvolve_sweep(recorded, SPEC)

        error_db = in_band_error_db(result.linear_ir[: len(h)], h, FS_HZ, BAND_HZ)
        # Measured -53.7 dB, set by the inverse filter's in-band ripple (noise at -60 dB adds
        # almost nothing). -45 dB leaves margin; a wrong split index or scaling gives > -10 dB.
        assert error_db < -45.0

    def test_output_layout_and_sample_rate(self) -> None:
        recorded = np.convolve(generate_sweep(SPEC), _room_ir())

        result = deconvolve_sweep(recorded, SPEC)

        assert result.fs_hz == FS_HZ
        assert result.linear_ir.shape == (len(recorded),)
        assert result.harmonic_ir.shape == (SPEC.n_samples - 1,)

    def test_harmonic_distortion_lands_before_time_zero(self) -> None:
        sweep = generate_sweep(SPEC)
        distorted = sweep + 0.1 * sweep**2  # 2nd-order distortion, about -26 dB
        # Delay by DELAY samples so the band-limited pulse's pre-ringing stays after time 0.
        delay = 100
        recorded = np.concatenate([np.zeros(delay), distorted])

        result = deconvolve_sweep(recorded, SPEC)

        # Linear part is still a unit pulse at the delay. Measured -35.3 dB with or without the
        # distortion (the limit is truncating the band-limited pulse at 512 samples), so the
        # harmonic did not leak into it; a leak of the -26 dB harmonic would reach about -26 dB.
        pulse = np.zeros(512)
        pulse[delay] = 1.0
        assert in_band_error_db(result.linear_ir[:512], pulse, FS_HZ, BAND_HZ) < -30.0
        # The 2nd-harmonic IR appears L·ln 2 before the linear one (Farina 2000 §4).
        expected_index = len(result.harmonic_ir) + delay - SPEC.rate_s * math.log(2.0) * FS_HZ
        peak_index = int(np.argmax(np.abs(result.harmonic_ir)))
        # Measured 0.1 sample off. 5 samples allows for the argmax of a band-limited pulse; the
        # 3rd harmonic (L·ln 3) or the linear pulse would be thousands of samples away.
        assert abs(peak_index - expected_index) < 5.0

    @pytest.mark.parametrize(
        "bad",
        [np.array([]), np.zeros((10, 2)), np.array([0.0, np.nan, 1.0]), np.array([np.inf])],
    )
    def test_invalid_recording_is_rejected(self, bad: np.ndarray) -> None:
        with pytest.raises(InvalidSignalError):
            deconvolve_sweep(bad, SPEC)

    def test_recording_shorter_than_sweep_is_rejected(self) -> None:
        with pytest.raises(InvalidSignalError, match="shorter than the sweep"):
            deconvolve_sweep(np.ones(10), SPEC)


class TestSweepImpulseResponse:
    def test_arrays_are_read_only(self) -> None:
        result = deconvolve_sweep(np.convolve(generate_sweep(SPEC), _room_ir()), SPEC)
        with pytest.raises(ValueError, match="read-only"):
            result.linear_ir[0] = 1.0

    def test_invalid_sample_rate_is_rejected(self) -> None:
        with pytest.raises(InvalidParameterError):
            SweepImpulseResponse(linear_ir=np.ones(4), harmonic_ir=np.ones(3), fs_hz=0.0)

    def test_two_dimensional_ir_is_rejected(self) -> None:
        with pytest.raises(InvalidSignalError):
            SweepImpulseResponse(linear_ir=np.ones((4, 2)), harmonic_ir=np.ones(3), fs_hz=FS_HZ)
