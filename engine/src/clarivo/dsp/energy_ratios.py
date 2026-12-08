"""Early-to-late energy ratios of an impulse response: clarity C50, C80 and definition D50.

Source: ISO 3382-1:2009 Annex A (A.2.4 clarity, A.2.5 definition; clause numbers to verify):

    ``C_te = 10·lg( sum_{n < Ne} h² / sum_{Ne <= n < N} h² )`` dB
    ``D_te = sum_{n < Ne} h² / sum_{n < N} h²``

with ``Ne = round(te · fs)`` samples after the onset and ``N`` the truncation point (Lundeby et
al. 1995). No noise is subtracted (open question A4); energy after the truncation is left out.
"""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray

from clarivo.dsp.errors import InsufficientDynamicRangeError, InvalidParameterError
from clarivo.dsp.signals import require_finite_1d, require_valid_sample_rate

_MS_PER_S = 1_000.0


def clarity_db(
    ir: NDArray[np.float64], *, fs_hz: float, early_ms: float, truncation_samples: int
) -> float:
    """Clarity ``C_te``: early-to-late energy ratio in dB (C50 for speech, C80 for music).

    Args:
        ir: Impulse response from its onset (forward band-filtered for a band value).
        fs_hz: Sample rate.
        early_ms: Early time limit ``te`` (50 or 80 ms).
        truncation_samples: Number of samples to use (Lundeby truncation point).

    Returns:
        Clarity in dB.

    Raises:
        InvalidParameterError: If a parameter is out of range.
        InsufficientDynamicRangeError: If the truncation lies inside the early window, so the
            late energy is unknown.
    """
    early, late = _early_late_energy(
        ir, fs_hz=fs_hz, early_ms=early_ms, truncation_samples=truncation_samples
    )
    if early <= 0.0 or late <= 0.0:
        msg = "clarity needs energy both before and after the early time limit"
        raise InsufficientDynamicRangeError(msg)
    return 10.0 * math.log10(early / late)


def definition(
    ir: NDArray[np.float64], *, fs_hz: float, early_ms: float, truncation_samples: int
) -> float:
    """Definition ``D_te``: early energy as a fraction of the total (D50 for speech).

    Args:
        ir: Impulse response from its onset (forward band-filtered for a band value).
        fs_hz: Sample rate.
        early_ms: Early time limit ``te`` (50 ms).
        truncation_samples: Number of samples to use (Lundeby truncation point).

    Returns:
        Fraction in ``[0, 1]``.

    Raises:
        InvalidParameterError: If a parameter is out of range.
        InsufficientDynamicRangeError: If the truncation lies inside the early window or the
            response has no energy.
    """
    early, late = _early_late_energy(
        ir, fs_hz=fs_hz, early_ms=early_ms, truncation_samples=truncation_samples
    )
    total = early + late
    if total <= 0.0:
        msg = "the impulse response has no energy"
        raise InsufficientDynamicRangeError(msg)
    return early / total


def _early_late_energy(
    ir: NDArray[np.float64], *, fs_hz: float, early_ms: float, truncation_samples: int
) -> tuple[float, float]:
    require_finite_1d(ir, "ir")
    require_valid_sample_rate(fs_hz)
    if not (math.isfinite(early_ms) and early_ms > 0.0):
        msg = f"early_ms must be finite and > 0, got {early_ms!r}"
        raise InvalidParameterError(msg)
    if not 1 <= truncation_samples <= ir.size:
        msg = f"truncation_samples must be in 1..{ir.size}, got {truncation_samples}"
        raise InvalidParameterError(msg)
    n_early = round(early_ms / _MS_PER_S * fs_hz)
    if truncation_samples <= n_early:
        truncation_ms = truncation_samples / fs_hz * _MS_PER_S
        msg = (
            f"the response is truncated at {truncation_ms:.1f} ms, inside the "
            f"{early_ms:g} ms early window (noise too high)"
        )
        raise InsufficientDynamicRangeError(msg)
    energy = ir[:truncation_samples] ** 2
    return float(np.sum(energy[:n_early])), float(np.sum(energy[n_early:]))
