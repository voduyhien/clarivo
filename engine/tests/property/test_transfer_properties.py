"""Property tests for the two-channel transfer function (task 1.1)."""

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from clarivo.dsp.sweep import ExponentialSweep, generate_sweep
from clarivo.dsp.transfer import Regularisation, transfer_function
from dsp_signals import white_noise

FS_HZ = 48_000.0
# Short sweeps keep each example fast; the properties do not depend on the length.
DURATION_S = 0.25
seeds = st.integers(min_value=0, max_value=2**32 - 1)
f_starts = st.floats(min_value=50.0, max_value=400.0)
octaves = st.floats(min_value=3.0, max_value=7.0)


def _sweep_reference(f_start_hz: float, n_octaves: float) -> tuple[np.ndarray, Regularisation]:
    f_end_hz = min(f_start_hz * 2.0**n_octaves, 20_000.0)
    spec = ExponentialSweep(
        f_start_hz=f_start_hz, f_end_hz=f_end_hz, duration_s=DURATION_S, fs_hz=FS_HZ
    )
    reference = np.concatenate([generate_sweep(spec), np.zeros(2_048)])
    return reference, Regularisation(band_hz=(f_start_hz, f_end_hz))


@settings(deadline=None, max_examples=30)
@given(f_start_hz=f_starts, n_octaves=octaves)
def test_reference_against_itself_is_unity_in_band(f_start_hz: float, n_octaves: float) -> None:
    reference, reg = _sweep_reference(f_start_hz, n_octaves)

    tf = transfer_function(reference, reference, FS_HZ, reg)

    f_low, f_high = reg.band_hz
    band = (tf.freqs_hz >= 2.0 * f_low) & (tf.freqs_hz <= f_high / 2.0)
    # Bias |X|^2 / (|X|^2 + eps) with eps at -60 dB re max|X|^2: the pink sweep spectrum is at most
    # ~25 dB below its maximum inside this band, so the bias stays under ~0.03 dB.
    gain_db = 20.0 * np.log10(np.abs(tf.values[band, 0]))
    assert np.max(np.abs(gain_db)) < 0.05
    assert np.max(np.abs(np.angle(tf.values[band, 0]))) < 1e-9


@settings(deadline=None, max_examples=30)
@given(seed=seeds, a=st.floats(-10.0, 10.0), b=st.floats(-10.0, 10.0))
def test_linear_in_measured(seed: int, a: float, b: float) -> None:
    reference, reg = _sweep_reference(100.0, 6.0)
    m1 = white_noise(len(reference), rms=1.0, seed=seed)
    m2 = white_noise(len(reference), rms=1.0, seed=seed + 1)

    combined = transfer_function(a * m1 + b * m2, reference, FS_HZ, reg).values
    separate = (
        a * transfer_function(m1, reference, FS_HZ, reg).values
        + b * transfer_function(m2, reference, FS_HZ, reg).values
    )

    # Linear algebra on FFTs: rounding only, scaled by the largest value involved.
    scale = max(1.0, float(np.max(np.abs(separate))))
    np.testing.assert_allclose(combined, separate, rtol=0.0, atol=1e-9 * scale)


@settings(deadline=None, max_examples=20)
@given(seed=seeds, permutation=st.permutations(range(4)))
def test_permuting_channels_permutes_columns(seed: int, permutation: list[int]) -> None:
    reference, reg = _sweep_reference(100.0, 6.0)
    measured = np.stack(
        [white_noise(len(reference), rms=1.0, seed=seed + i) for i in range(4)], axis=1
    )

    original = transfer_function(measured, reference, FS_HZ, reg).values
    permuted = transfer_function(measured[:, permutation], reference, FS_HZ, reg).values

    np.testing.assert_array_equal(permuted, original[:, permutation])
