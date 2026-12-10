"""Modulation transfer function (MTF) of an impulse response, for the STI indirect method.

The MTF of a linear channel at modulation frequency ``F`` is the normalised Fourier transform of
the squared impulse response (M. R. Schroeder, "Modulation transfer functions: definition and
measurement", Acustica 49, 1981, pp. 179-182; IEC 60268-16:2020 Annex A, indirect method from
the impulse response, clause numbers TO VERIFY):

    ``m(F) = | sum_n h²[n]·e^(-j2πF·n/fs) | / sum_n h²[n]``

It is applied per octave band to the band-filtered response; noise, auditory masking and the
reception threshold are applied afterwards (``clarivo.dsp.sti``). The result does not depend on
the amplitude or the delay of the response.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.dsp.errors import InvalidParameterError, InvalidSignalError
from clarivo.dsp.signals import require_finite_1d, require_valid_sample_rate

# IEC 60268-16:2020 (TO VERIFY): 14 modulation frequencies in one-third-octave steps, nominal
# values as published.
MODULATION_FREQS_HZ: Final = (
    0.63,
    0.8,
    1.0,
    1.25,
    1.6,
    2.0,
    2.5,
    3.15,
    4.0,
    5.0,
    6.3,
    8.0,
    10.0,
    12.5,
)


def mtf_from_ir(
    ir: NDArray[np.float64],
    *,
    fs_hz: float,
    modulation_freqs_hz: Sequence[float] = MODULATION_FREQS_HZ,
) -> NDArray[np.float64]:
    """Modulation transfer of a (band-filtered) impulse response, without noise.

    Args:
        ir: Impulse response, already band-filtered for a band value and truncated where the
            noise begins (the noise is accounted for separately).
        fs_hz: Sample rate.
        modulation_freqs_hz: Modulation frequencies, each finite and > 0.

    Returns:
        Modulation transfer factors in ``[0, 1]``, one per modulation frequency.

    Raises:
        InvalidSignalError: If the response is empty, not finite or has no energy.
        InvalidParameterError: If the sample rate or a modulation frequency is invalid.
    """
    require_finite_1d(ir, "ir")
    require_valid_sample_rate(fs_hz)
    freqs = tuple(modulation_freqs_hz)
    if not freqs or not all(math.isfinite(f) and f > 0.0 for f in freqs):
        msg = f"modulation frequencies must be finite and > 0, got {freqs!r}"
        raise InvalidParameterError(msg)
    energy = ir**2
    total = float(np.sum(energy))
    if total <= 0.0:
        msg = "the impulse response has no energy"
        raise InvalidSignalError(msg)
    t_s = np.arange(ir.size) / fs_hz
    # One frequency at a time: a (14, n) complex kernel would need ~0.3 GB for a 10 s response.
    values = [abs(complex(np.dot(np.exp(-2j * np.pi * f * t_s), energy))) / total for f in freqs]
    return np.array(values, dtype=np.float64)
