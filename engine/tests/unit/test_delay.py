"""Unit tests for sub-sample delay estimation (task 1.1: 123.4 samples to within 0.1 sample)."""

import math

import numpy as np
import pytest

from clarivo.dsp.delay import estimate_delay_s, estimate_delay_samples
from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.sweep import ExponentialSweep, generate_sweep
from clarivo.dsp.transfer import Regularisation, impulse_response, transfer_function
from dsp_signals import bandlimited_pulse, fractional_delay, synthetic_room_ir, white_noise

FS_HZ = 48_000.0
BAND_HZ = (20.0, 20_000.0)
N = 8_192
# Task 1.1 requirement (docs/phases/phase-1-bench-proof.md).
REQUIRED_ACCURACY_SAMPLES = 0.1


class TestEstimateDelay:
    # Measured worst error over 600 random delays at 44.1/48/96 kHz: 0.0003 sample, so the
    # 0.1-sample requirement is met with a wide margin; tests use the requirement itself.

    def test_fractional_delay_123_4_samples(self) -> None:
        ir = bandlimited_pulse(N, 123.4, FS_HZ, BAND_HZ)
        assert estimate_delay_samples(ir) == pytest.approx(123.4, abs=REQUIRED_ACCURACY_SAMPLES)

    def test_fractional_delay_with_noise_at_40_db_snr(self) -> None:
        # Noise RMS 40 dB below the pulse peak.
        ir = bandlimited_pulse(N, 123.4, FS_HZ, BAND_HZ) + white_noise(N, rms=0.01, seed=7)
        assert estimate_delay_samples(ir) == pytest.approx(123.4, abs=REQUIRED_ACCURACY_SAMPLES)

    @pytest.mark.parametrize("delay", [0.0, 1.0, 1000.0])
    def test_integer_delays(self, delay: float) -> None:
        ir = bandlimited_pulse(N, delay, FS_HZ, BAND_HZ)
        assert estimate_delay_samples(ir) == pytest.approx(delay, abs=REQUIRED_ACCURACY_SAMPLES)

    def test_negative_polarity_is_found(self) -> None:
        ir = -bandlimited_pulse(N, 500.7, FS_HZ, BAND_HZ)
        assert estimate_delay_samples(ir) == pytest.approx(500.7, abs=REQUIRED_ACCURACY_SAMPLES)

    def test_weaker_reflection_does_not_move_the_estimate(self) -> None:
        ir = bandlimited_pulse(N, 123.4, FS_HZ, BAND_HZ) + 0.5 * bandlimited_pulse(
            N, 300.0, FS_HZ, BAND_HZ
        )  # reflection 6 dB down
        assert estimate_delay_samples(ir) == pytest.approx(123.4, abs=REQUIRED_ACCURACY_SAMPLES)

    def test_seconds(self) -> None:
        ir = bandlimited_pulse(N, 480.0, FS_HZ, BAND_HZ)
        assert estimate_delay_s(ir, FS_HZ) == pytest.approx(0.010, abs=0.1 / FS_HZ)

    def test_full_chain_sweep_to_delay(self) -> None:
        # Sweep through a room whose direct sound is 123.4 samples late; H from mic/loopback;
        # the IR peak must sit at 123.4 samples (the measured system latency in task 1.3).
        spec = ExponentialSweep(f_start_hz=50.0, f_end_hz=16_000.0, duration_s=1.0, fs_hz=FS_HZ)
        reference = np.concatenate([generate_sweep(spec), np.zeros(24_000)])
        # Tail RMS -20 dB: its largest sample stays below the direct sound. At -10 dB a noise
        # sample of the tail would be the strongest arrival and the peak would move there
        # (PENDING-DECISION(task-1.1, Q4): peak vs. onset).
        room = synthetic_room_ir(
            fs_hz=FS_HZ,
            rt60_s=0.3,
            length_s=0.4,
            direct_delay_samples=0,
            seed=9,
            tail_level_db=-20.0,
        )
        measured = fractional_delay(np.convolve(reference, room)[: len(reference)], 123.4)
        measured = measured[: len(reference)]
        sweep_rms = float(np.sqrt(np.mean(generate_sweep(spec) ** 2)))
        measured += white_noise(len(measured), rms=sweep_rms * 1e-3, seed=10)

        tf = transfer_function(measured, reference, FS_HZ, Regularisation(band_hz=(50.0, 16_000.0)))

        delay = estimate_delay_samples(impulse_response(tf)[:, 0])
        assert delay == pytest.approx(123.4, abs=REQUIRED_ACCURACY_SAMPLES)

    @pytest.mark.parametrize(
        "bad", [np.array([]), np.zeros(10), np.zeros((10, 2)), np.array([1.0, math.nan])]
    )
    def test_invalid_ir_is_rejected(self, bad: np.ndarray) -> None:
        with pytest.raises(InvalidSignalError):
            estimate_delay_samples(bad)

    @pytest.mark.parametrize("fs_hz", [0.0, -48_000.0, math.nan, math.inf])
    def test_invalid_sample_rate_is_rejected(self, fs_hz: float) -> None:
        with pytest.raises(InvalidParameterError):
            estimate_delay_s(bandlimited_pulse(N, 10.0, FS_HZ, BAND_HZ), fs_hz)
