"""Unit tests for the analysis of one run: linear-IR window and signed delays."""

import math

import numpy as np
import pytest

from bench.analysis import (
    analyse_run,
    linear_ir_length,
    peak_rise_db,
    pre_ringing_length,
    window_linear,
)
from clarivo.dsp.sweep import ExponentialSweep, generate_sweep

SWEEP = ExponentialSweep(f_start_hz=20.0, f_end_hz=20_000.0, duration_s=5.0, fs_hz=48_000.0)


def test_linear_length_stops_before_the_20th_harmonic() -> None:
    # Farina 2000: the k-th harmonic IR starts L·ln k before time 0.
    guard = math.ceil(SWEEP.rate_s * math.log(20.0) * SWEEP.fs_hz)
    assert linear_ir_length(384_000, SWEEP) == 384_000 - guard


def test_pre_ringing_window_is_half_way_to_the_2nd_harmonic() -> None:
    assert pre_ringing_length(SWEEP) == math.floor(0.5 * SWEEP.rate_s * math.log(2.0) * 48_000)


def test_window_zeroes_only_the_harmonic_region() -> None:
    ir = np.ones((100, 2))
    windowed = window_linear(ir, 60, 10)
    np.testing.assert_array_equal(windowed[:60], 1.0)
    np.testing.assert_array_equal(windowed[60:90], 0.0)
    np.testing.assert_array_equal(windowed[90:], 1.0)
    np.testing.assert_array_equal(ir, 1.0)  # input untouched


def test_too_short_recording_is_refused() -> None:
    with pytest.raises(ValueError, match="too short"):
        linear_ir_length(1_000, SWEEP)


def _shifted_recording(shifts_samples: tuple[int, ...]) -> tuple[np.ndarray, np.ndarray]:
    """Played stimulus and a recording whose columns are the stimulus delayed by each shift.

    Column 0 is the loopback. A 1 s silent tail makes the circular shift a plain delay.
    """
    sweep = ExponentialSweep(f_start_hz=20.0, f_end_hz=20_000.0, duration_s=1.0, fs_hz=48_000.0)
    played = np.concatenate([generate_sweep(sweep), np.zeros(48_000)])
    recording = np.stack([np.roll(played, s) for s in shifts_samples], axis=1)
    return played, recording


@pytest.mark.parametrize("offset_samples", [100, -16])
def test_delay_after_the_loopback_is_signed(offset_samples: int) -> None:
    # A channel that arrives before the loopback (e.g. a converter path with less latency) lies
    # in the pre-ringing window at the end of the circular IR: its delay is negative, not close
    # to the IR length. Task 1.1 accuracy (0.1 sample) applies.
    sweep = ExponentialSweep(f_start_hz=20.0, f_end_hz=20_000.0, duration_s=1.0, fs_hz=48_000.0)
    loopback_shift = 200
    played, recording = _shifted_recording((loopback_shift, loopback_shift + offset_samples))
    run = analyse_run(
        recording, played=played, channel_names=("A",), sweep=sweep, noise_window_s=0.1
    )
    assert run.delay_s[0] == pytest.approx(offset_samples / 48_000.0, abs=0.1 / 48_000.0)
    assert run.loopback_delay_s == pytest.approx(loopback_shift / 48_000.0, abs=0.1 / 48_000.0)


def test_peak_rise_compares_each_run_with_the_median_of_the_others() -> None:
    # Survey ref, 2026-12-07: run 3 peaked 4.7 dB above runs 1-2 (a noise event).
    rise = peak_rise_db(np.array([-19.5, -19.5, -14.8]))
    np.testing.assert_allclose(rise, [-2.35, -2.35, 4.7])


def test_peak_rise_works_per_column_and_needs_two_runs() -> None:
    peaks = np.array([[-10.0, -20.0], [-14.0, -20.0]])
    np.testing.assert_allclose(peak_rise_db(peaks), [[4.0, 0.0], [-4.0, 0.0]])
    np.testing.assert_array_equal(peak_rise_db(np.array([[-10.0, -20.0]])), [[0.0, 0.0]])


def test_pnr_does_not_depend_on_the_sign_of_the_delay() -> None:
    # A channel 1 ms ahead of the loopback peaks in the pre-ringing window; its PNR must use that
    # peak. Same noise in both cases: deconvolution is linear, so the noise IR is identical, and
    # an integer shift keeps the peak value. Only the regularisation tail inside the noise window
    # moves (by 96 samples), so the two PNRs agree closely; 0.5 dB is far below the 43 dB that a
    # causal-only peak search lost here.
    sweep = ExponentialSweep(f_start_hz=20.0, f_end_hz=20_000.0, duration_s=1.0, fs_hz=48_000.0)
    noise = np.random.default_rng(7).normal(0.0, 1e-4, 96_000)
    pnr = {}
    for offset in (48, -48):
        played, recording = _shifted_recording((200, 200 + offset))
        recording[:, 1] += noise
        run = analyse_run(
            recording, played=played, channel_names=("A",), sweep=sweep, noise_window_s=0.1
        )
        pnr[offset] = float(run.pnr_db[0])
    assert pnr[-48] == pytest.approx(pnr[48], abs=0.5)
