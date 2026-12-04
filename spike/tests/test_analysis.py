"""Unit tests for the linear-IR window of one run (harmonic cut, pre-ringing kept)."""

import math

import numpy as np
import pytest

from bench.analysis import linear_ir_length, pre_ringing_length, window_linear
from clarivo.dsp.sweep import ExponentialSweep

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
