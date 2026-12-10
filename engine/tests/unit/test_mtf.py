"""Modulation transfer function of an impulse response (IEC 60268-16:2020 indirect method)."""

import itertools
import math

import numpy as np
import pytest

from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.mtf import MODULATION_FREQS_HZ, mtf_from_ir

FS_HZ = 48_000.0
# exp(-13.8 t / T) is a 60 dB energy decay in T seconds: 13.8 = 6·ln(10).
DECAY_CONSTANT = 6.0 * math.log(10.0)


def _exponential_ir(t60_s: float, length_s: float) -> np.ndarray:
    """Deterministic h(t) whose energy h² decays exactly by 60 dB per T."""
    t_s = np.arange(round(length_s * FS_HZ)) / FS_HZ
    return np.exp(-0.5 * DECAY_CONSTANT * t_s / t60_s)


def _analytic_mtf(t60_s: float, freqs_hz: np.ndarray) -> np.ndarray:
    """Schroeder 1981: m(F) = 1 / sqrt(1 + (2πF·T/13.8)²) for an exponential energy decay."""
    return 1.0 / np.sqrt(1.0 + (2.0 * np.pi * freqs_hz * t60_s / DECAY_CONSTANT) ** 2)


def test_there_are_14_modulation_frequencies_from_0_63_to_12_5_hz() -> None:
    # IEC 60268-16:2020: one-third-octave steps from 0.63 Hz to 12.5 Hz (TO VERIFY).
    assert len(MODULATION_FREQS_HZ) == 14
    assert MODULATION_FREQS_HZ[0] == 0.63
    assert MODULATION_FREQS_HZ[-1] == 12.5
    assert all(b > a for a, b in itertools.pairwise(MODULATION_FREQS_HZ))


def test_an_impulse_transfers_every_modulation_fully() -> None:
    ir = np.zeros(4_800)
    ir[123] = 0.5
    np.testing.assert_allclose(mtf_from_ir(ir, fs_hz=FS_HZ), 1.0, atol=1e-12)


@pytest.mark.parametrize("t60_s", [0.3, 0.8, 2.0])
def test_exponential_decay_matches_the_analytic_mtf(t60_s: float) -> None:
    # Sampling at 48 kHz and cutting the decay after 100 dB (5/3 T) leave errors far below
    # 1e-4 (the energy after the cut is 1e-10 of the total); 1e-4 is a safe margin.
    freqs = np.array(MODULATION_FREQS_HZ)
    ir = _exponential_ir(t60_s, length_s=5.0 * t60_s / 3.0)
    np.testing.assert_allclose(mtf_from_ir(ir, fs_hz=FS_HZ), _analytic_mtf(t60_s, freqs), atol=1e-4)


def test_custom_modulation_frequencies_are_used() -> None:
    ir = _exponential_ir(1.0, length_s=2.0)
    freqs = (1.0, 4.0)
    np.testing.assert_allclose(
        mtf_from_ir(ir, fs_hz=FS_HZ, modulation_freqs_hz=freqs),
        _analytic_mtf(1.0, np.array(freqs)),
        atol=1e-4,
    )


def test_amplitude_and_delay_do_not_change_the_mtf() -> None:
    ir = _exponential_ir(0.8, length_s=2.0)
    shifted = np.concatenate([np.zeros(1_000), 3.0 * ir])
    np.testing.assert_allclose(
        mtf_from_ir(shifted, fs_hz=FS_HZ), mtf_from_ir(ir, fs_hz=FS_HZ), atol=1e-12
    )


def test_silence_is_refused() -> None:
    with pytest.raises(InvalidSignalError, match="energy"):
        mtf_from_ir(np.zeros(100), fs_hz=FS_HZ)


@pytest.mark.parametrize("freqs", [(), (0.0, 1.0), (-1.0,), (math.nan,)])
def test_invalid_modulation_frequencies_are_refused(freqs: tuple[float, ...]) -> None:
    with pytest.raises(InvalidParameterError, match="modulation"):
        mtf_from_ir(np.ones(10), fs_hz=FS_HZ, modulation_freqs_hz=freqs)
