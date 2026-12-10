"""Property tests for the speech transmission index (task 2.2)."""

import math

import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.extra.numpy import arrays

from clarivo.dsp.errors import InsufficientDynamicRangeError
from clarivo.dsp.mtf import MODULATION_FREQS_HZ
from clarivo.dsp.sti import male_speech_band_levels_dbspl, sti_from_mtf, sti_indirect
from dsp_signals import exponential_noise_ir

FS_HZ = 48_000.0
N_BANDS = 7
FREQS = np.array(MODULATION_FREQS_HZ)
DECAY_CONSTANT = 6.0 * math.log(10.0)
SPEECH = male_speech_band_levels_dbspl(60.0)


def _analytic_mtf(t60_s: float) -> np.ndarray:
    m = 1.0 / np.sqrt(1.0 + (2.0 * np.pi * FREQS * t60_s / DECAY_CONSTANT) ** 2)
    return np.tile(m, (N_BANDS, 1))


@settings(deadline=None, max_examples=50)
@given(
    t_short_s=st.floats(min_value=0.05, max_value=5.0),
    ratio=st.floats(min_value=1.05, max_value=3.0),
)
def test_more_reverberation_never_raises_the_sti(t_short_s: float, ratio: float) -> None:
    short = sti_from_mtf(_analytic_mtf(t_short_s), speech_band_dbspl=SPEECH).sti
    long = sti_from_mtf(_analytic_mtf(t_short_s * ratio), speech_band_dbspl=SPEECH).sti
    assert long <= short


@settings(deadline=None, max_examples=50)
@given(
    snr_db=st.floats(min_value=-40.0, max_value=40.0),
    step_db=st.floats(min_value=0.5, max_value=20.0),
)
def test_a_higher_snr_never_lowers_the_sti(snr_db: float, step_db: float) -> None:
    mtf = _analytic_mtf(0.6)
    low = sti_from_mtf(mtf, speech_band_dbspl=SPEECH, noise_band_dbspl=SPEECH - snr_db).sti
    high = sti_from_mtf(
        mtf, speech_band_dbspl=SPEECH, noise_band_dbspl=SPEECH - snr_db - step_db
    ).sti
    assert high >= low


@settings(deadline=None, max_examples=100)
@given(
    mtf=arrays(np.float64, (N_BANDS, len(MODULATION_FREQS_HZ)), elements=st.floats(0.0, 1.0)),
    speech=arrays(np.float64, (N_BANDS,), elements=st.floats(-20.0, 120.0)),
    noise=arrays(np.float64, (N_BANDS,), elements=st.floats(-20.0, 120.0)),
)
def test_sti_and_mti_lie_in_0_1(mtf: np.ndarray, speech: np.ndarray, noise: np.ndarray) -> None:
    result = sti_from_mtf(mtf, speech_band_dbspl=speech, noise_band_dbspl=noise)
    assert 0.0 <= result.sti <= 1.0
    assert np.all((result.mti >= 0.0) & (result.mti <= 1.0))


@settings(deadline=None, max_examples=5)
@given(
    scale=st.floats(min_value=1e-3, max_value=1e3),
    seed=st.integers(min_value=0, max_value=2**32 - 1),
)
def test_scaling_the_response_does_not_change_the_sti(scale: float, seed: int) -> None:
    # Levels are given in dB SPL per band, so the response amplitude carries no level; the
    # arithmetic is scale-free up to rounding (1e-9). A response where Lundeby finds no decay in
    # some band (about 1 in 400 bands) must fail the same way at every scale.
    ir = exponential_noise_ir(t60_s=0.6, fs_hz=FS_HZ, length_s=1.5, seed=seed)
    outcomes: list[float | None] = []
    for response in (ir, scale * ir):
        try:
            outcomes.append(sti_indirect(response, fs_hz=FS_HZ, speech_band_dbspl=SPEECH).sti)
        except InsufficientDynamicRangeError:
            outcomes.append(None)
    a, b = outcomes
    if a is None or b is None:
        assert a is None and b is None
    else:
        assert abs(b - a) < 1e-9
