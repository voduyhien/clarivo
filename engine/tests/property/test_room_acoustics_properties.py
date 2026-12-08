"""Property tests for ISO 3382-1 band parameters (task 2.1)."""

import contextlib
import math

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from clarivo.dsp.bands import octave_bands
from clarivo.dsp.decay import lundeby
from clarivo.dsp.errors import DspError
from clarivo.dsp.room_acoustics import BandParameters, analyse_ir, decay_parameters
from dsp_signals import exponential_noise_ir

FS_HZ = 48_000.0
BANDS = octave_bands(500.0, 2_000.0)
seeds = st.integers(min_value=0, max_value=2**32 - 1)


def _values(entry: BandParameters) -> list[float | None]:
    return [
        e.value
        for e in (entry.edt_s, entry.t20_s, entry.t30_s, entry.c50_db, entry.c80_db, entry.d50)
    ]


def _exact_decay(t60_s: float, n: int) -> np.ndarray:
    decay: np.ndarray = np.sqrt(10.0 ** (-6.0 * np.arange(n) / FS_HZ / t60_s))
    return decay


@settings(deadline=None, max_examples=20)
@given(
    t_short_s=st.floats(min_value=0.2, max_value=2.0),
    ratio=st.floats(min_value=1.05, max_value=2.0),
)
def test_a_slower_decay_gives_a_longer_reverberation_time(t_short_s: float, ratio: float) -> None:
    n = round(3.0 * t_short_s * ratio * FS_HZ)
    short = decay_parameters(_exact_decay(t_short_s, n), fs_hz=FS_HZ)
    long = decay_parameters(_exact_decay(t_short_s * ratio, n), fs_hz=FS_HZ)
    for a, b in ((short.edt_s, long.edt_s), (short.t20_s, long.t20_s), (short.t30_s, long.t30_s)):
        assert a.value is not None and b.value is not None
        assert b.value > a.value


@settings(deadline=None, max_examples=10)
@given(seed=seeds, log_gain=st.floats(min_value=-3.0, max_value=3.0))
def test_scaling_the_response_changes_no_parameter(seed: int, log_gain: float) -> None:
    # Every ISO 3382-1 parameter is a ratio of energies or a slope of a normalised curve.
    ir = exponential_noise_ir(t60_s=0.8, fs_hz=FS_HZ, length_s=1.6, noise_floor_db=-70.0, seed=seed)
    base = analyse_ir(ir, fs_hz=FS_HZ, bands=BANDS)
    scaled = analyse_ir(ir * 10.0**log_gain, fs_hz=FS_HZ, bands=BANDS)
    for a, b in zip(base.bands, scaled.bands, strict=True):
        # Float rounding through filtering and log/exp only: 1e-6 relative is far below anything
        # acoustic (0.0001 % of a reverberation time).
        np.testing.assert_allclose(
            np.asarray(_values(b), dtype=float), np.asarray(_values(a), dtype=float), rtol=1e-6
        )


@settings(deadline=None, max_examples=10)
@given(seed=seeds, delay=st.integers(min_value=1, max_value=4_800))
def test_leading_silence_shifts_only_the_onset(seed: int, delay: int) -> None:
    ir = exponential_noise_ir(t60_s=0.8, fs_hz=FS_HZ, length_s=1.6, noise_floor_db=-70.0, seed=seed)
    base = analyse_ir(ir, fs_hz=FS_HZ, bands=BANDS)
    shifted = analyse_ir(np.concatenate([np.zeros(delay), ir]), fs_hz=FS_HZ, bands=BANDS)
    assert math.isclose(shifted.onset_s - base.onset_s, delay / FS_HZ, abs_tol=1e-12)
    for a, b in zip(base.bands, shifted.bands, strict=True):
        # Filters are time-invariant and start from rest; same rounding argument as above.
        np.testing.assert_allclose(
            np.asarray(_values(b), dtype=float), np.asarray(_values(a), dtype=float), rtol=1e-6
        )


@settings(deadline=None, max_examples=60)
@given(
    seed=seeds,
    n_samples=st.integers(min_value=5_000, max_value=60_000),
    step_fraction=st.floats(min_value=0.1, max_value=0.99),
    step_db=st.floats(min_value=5.0, max_value=60.0),
)
def test_lundeby_only_ever_raises_dsp_errors(
    seed: int, n_samples: int, step_fraction: float, step_db: float
) -> None:
    # Review of task 2.1, B2: noise with a level step made the old code fail with a bare
    # ValueError in 100 of 400 cases; analyse_ir turns DspError into reasons, so only those
    # may escape.
    signal = np.random.default_rng(seed).standard_normal(n_samples)
    signal[round(step_fraction * n_samples) :] *= 10.0 ** (-step_db / 20.0)
    with contextlib.suppress(DspError):
        lundeby(signal, fs_hz=FS_HZ)
