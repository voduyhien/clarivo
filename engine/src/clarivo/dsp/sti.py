"""Speech transmission index (STI) from modulation transfer, speech and noise levels.

Implements the calculation of IEC 60268-16:2020 (edition 5) for the male speech spectrum. The
author did not have the standard text: every table and clause below is **TO VERIFY** against
it (decision file ``docs/decisions/2026-12-10-task-2.2-open-questions.md``). Steps, per octave
band ``k`` (125 Hz .. 8 kHz) and modulation frequency ``f``:

1. Intensities ``I_k`` of speech and ``I_N,k`` of noise from the band levels in dB SPL.
2. Auditory masking by the band below (level-dependent slope ``amdB`` of the level
   ``L_{k-1}`` of speech plus noise): ``I_am,k = (I_{k-1} + I_N,k-1)·10^(amdB/10)``.
3. Absolute speech reception threshold ``I_rt,k``.
4. Corrected modulation index ``m'_{k,f} = m_{k,f} · I_k / (I_k + I_N,k + I_am,k + I_rt,k)``,
   where ``m_{k,f}`` is the noise-free transfer (``clarivo.dsp.mtf``).
5. Effective SNR ``10·lg(m'/(1 - m'))`` clipped to ±15 dB; transmission index
   ``TI = (SNR + 15)/30``; modulation transfer index ``MTI_k`` = mean of TI over the 14
   modulation frequencies.
6. ``STI = sum_k alpha_k·MTI_k - sum_k beta_k·sqrt(MTI_k·MTI_{k+1})``.

Levels are absolute (dB SPL): the glossary keeps dB SPL for STI and reports only.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.dsp.bands import Band, octave_bands
from clarivo.dsp.decay import find_onset, lundeby
from clarivo.dsp.errors import (
    InconsistentTableError,
    InsufficientDynamicRangeError,
    InvalidParameterError,
    InvalidSignalError,
    ResponseTooShortError,
)
from clarivo.dsp.filterbank import apply_band_filter, design_band_filter
from clarivo.dsp.mtf import mtf_from_ir
from clarivo.dsp.signals import read_only, require_finite_1d, require_valid_sample_rate

# IEC 60268-16: seven octave bands, 125 Hz to 8 kHz (IEC 61260-1 base-10 centres).
STI_BANDS: Final[tuple[Band, ...]] = octave_bands(125.0, 8_000.0)
N_STI_BANDS: Final = len(STI_BANDS)
# IEC 60268-16:2020 Annex A (TO VERIFY): male weighting factors, alpha per band and beta per pair
# of adjacent bands; sum(alpha) - sum(beta) = 1.
MALE_ALPHA: Final = (0.085, 0.127, 0.230, 0.233, 0.309, 0.224, 0.173)
MALE_BETA: Final = (0.085, 0.078, 0.065, 0.011, 0.047, 0.095)
# IEC 60268-16:2020 Annex A (TO VERIFY): absolute speech reception threshold, dB SPL per band.
RECEPTION_THRESHOLD_DBSPL: Final = (46.0, 27.0, 12.0, 6.5, 7.5, 8.0, 12.0)
# IEC 60268-16:2020 Annex A (TO VERIFY): male speech spectrum, octave levels re the A-weighted
# speech level.
MALE_SPEECH_RELATIVE_DB: Final = (2.9, 2.9, -0.8, -6.8, -12.8, -18.8, -24.8)
# IEC 60268-16:2020 Annex A (TO VERIFY): level-dependent auditory masking slope amdB(L), dB,
# piecewise linear in the level L of the band below: 0.5·L - 65 below 63 dB, 1.8·L - 146.9 up
# to 67 dB, 0.5·L - 59.8 up to 100 dB, then -10 dB.
_MASKING_PIECES: Final = (
    (63.0, 0.5, -65.0),
    (67.0, 1.8, -146.9),
    (100.0, 0.5, -59.8),
)
MASKING_ABOVE_100_DB: Final = -10.0
# IEC 60268-16: the effective SNR is clipped to ±15 dB before the transmission index.
SNR_CLIP_DB: Final = 15.0
# Modulation indices are a (band, modulation frequency) array.
INDEX_ARRAY_NDIM: Final = 2
# Floating-point rounding allowed when checking that STI lies in [0, 1].
STI_ROUNDING: Final = 1e-12


@dataclass(frozen=True, slots=True, eq=False)
class StiResult:
    """STI and its intermediate values.

    Attributes:
        sti: Speech transmission index in ``[0, 1]``.
        mti: Modulation transfer index per band, shape ``(7,)``, read-only.
        modulation_indices: Corrected modulation indices ``m'``, shape ``(7, 14)``, read-only.
    """

    sti: float
    mti: NDArray[np.float64]
    modulation_indices: NDArray[np.float64]


def male_speech_band_levels_dbspl(level_dba: float) -> NDArray[np.float64]:
    """Octave-band levels of male speech with the given A-weighted level.

    Args:
        level_dba: A-weighted speech level at the listener, dB SPL (e.g. 60 dBA at 1 m for
            normal vocal effort, ADR-0012).

    Returns:
        Levels in dB SPL for the seven STI bands, shape ``(7,)``.

    Raises:
        InvalidParameterError: If the level is not finite.
    """
    if not math.isfinite(level_dba):
        msg = f"level_dba must be finite, got {level_dba!r}"
        raise InvalidParameterError(msg)
    return level_dba + np.array(MALE_SPEECH_RELATIVE_DB, dtype=np.float64)


def auditory_masking_db(level_dbspl: float) -> float:
    """Level-dependent auditory masking slope ``amdB`` of a band on the band above it.

    Source: IEC 60268-16 Annex A (values of edition 4, 2011; unchanged in edition 5 TO VERIFY).
    The pieces join at 63 and 67 dB; at 100 dB the published constant -10 dB follows
    ``0.5·L - 59.8`` = -9.8 dB, a 0.2 dB step kept as published.

    Args:
        level_dbspl: Level of the masking band (speech plus noise), dB SPL.

    Returns:
        Masking slope in dB: the masking intensity is the band intensity times ``10^(amdB/10)``.
    """
    for upper_dbspl, slope, offset_db in _MASKING_PIECES:
        if level_dbspl < upper_dbspl:
            return slope * level_dbspl + offset_db
    return MASKING_ABOVE_100_DB


def sti_from_mtf(
    mtf: NDArray[np.float64],
    *,
    speech_band_dbspl: NDArray[np.float64],
    noise_band_dbspl: NDArray[np.float64] | None = None,
) -> StiResult:
    """STI from the noise-free modulation transfer and the speech and noise band levels.

    Applies noise, auditory masking and the reception threshold (steps 1-4 of the module
    docstring), then ``sti_from_modulation_indices``.

    Args:
        mtf: Noise-free modulation transfer ``m_{k,f}``, shape ``(7, n)`` with ``n`` modulation
            frequencies (14 for the full method, 2 per band for STIPA), values in ``[0, 1]``.
        speech_band_dbspl: Speech level per band at the listener, dB SPL, shape ``(7,)``.
        noise_band_dbspl: Background noise per band, dB SPL, shape ``(7,)``; ``None`` for none.

    Returns:
        STI, MTI per band and the corrected modulation indices.

    Raises:
        InvalidSignalError: If a shape is wrong, a level is not finite or an MTF value lies
            outside ``[0, 1]``.
        InconsistentTableError: If the weighting tables give an STI outside ``[0, 1]``.
    """
    _require_indices(mtf, "mtf")
    speech = _band_intensities(speech_band_dbspl, "speech_band_dbspl")
    noise = (
        np.zeros(N_STI_BANDS)
        if noise_band_dbspl is None
        else _band_intensities(noise_band_dbspl, "noise_band_dbspl")
    )
    total = speech + noise
    masking = np.zeros(N_STI_BANDS)
    for k in range(1, N_STI_BANDS):
        level_below_dbspl = 10.0 * math.log10(total[k - 1])
        masking[k] = total[k - 1] * 10.0 ** (auditory_masking_db(level_below_dbspl) / 10.0)
    threshold = 10.0 ** (np.array(RECEPTION_THRESHOLD_DBSPL) / 10.0)
    factor = speech / (total + masking + threshold)
    return sti_from_modulation_indices(mtf * factor[:, np.newaxis])


def sti_from_modulation_indices(modulation_indices: NDArray[np.float64]) -> StiResult:
    """STI from modulation indices that already include noise, masking and threshold.

    Steps 5-6 of the module docstring: effective SNR clipped to ±15 dB, transmission index,
    MTI per band and the alpha/beta weighting. Used directly by STIPA when the band levels are
    unknown (no level-dependent corrections).

    Args:
        modulation_indices: Indices ``m'``, shape ``(7, n)``, ``n >= 1``, values in ``[0, 1]``.

    Returns:
        STI, MTI per band and the indices.

    Raises:
        InvalidSignalError: If the shape is wrong or a value lies outside ``[0, 1]``.
        InconsistentTableError: If the weighting tables give an STI outside ``[0, 1]``.
    """
    _require_indices(modulation_indices, "modulation_indices")
    with np.errstate(divide="ignore"):
        snr_db = 10.0 * np.log10(modulation_indices / (1.0 - modulation_indices))
    ti = (np.clip(snr_db, -SNR_CLIP_DB, SNR_CLIP_DB) + SNR_CLIP_DB) / (2.0 * SNR_CLIP_DB)
    mti = np.mean(ti, axis=1)
    sti = float(np.dot(MALE_ALPHA, mti) - np.dot(MALE_BETA, np.sqrt(mti[:-1] * mti[1:])))
    # With every MTI in [0, 1] the weights keep STI in [0, 1] (each alpha_k exceeds half its
    # neighbouring betas); only rounding can step outside, so anything more is a table error.
    if not -STI_ROUNDING <= sti <= 1.0 + STI_ROUNDING:
        msg = f"STI {sti!r} outside [0, 1]: the weighting tables are inconsistent"
        raise InconsistentTableError(msg)
    return StiResult(
        sti=min(1.0, max(0.0, sti)),
        mti=read_only(mti),
        modulation_indices=read_only(np.array(modulation_indices, dtype=np.float64)),
    )


def sti_indirect(
    ir: NDArray[np.float64],
    *,
    fs_hz: float,
    speech_band_dbspl: NDArray[np.float64],
    noise_band_dbspl: NDArray[np.float64] | None = None,
) -> StiResult:
    """STI by the indirect method from an impulse response (IEC 60268-16:2020 Annex A, TO VERIFY).

    The onset is found on the broadband response; each STI band is filtered forward (proposal
    S8: the MTF follows the energy envelope in time, as C50 does) and cut at
    its Lundeby truncation point, so the noise tail of a measured response does not count as
    reverberation (decision S3). The background noise enters only through ``noise_band_dbspl``.
    A band response too short for Lundeby has no noise tail and is used whole. Lundeby's tail
    compensation is not added: the energy of the decay below the noise is left out, which raises
    the MTF slightly (STI within 0.005 of a clean response at a -25 dB noise floor, task 2.2).

    Args:
        ir: Broadband impulse response, any leading silence.
        fs_hz: Sample rate; the 8 kHz band needs ``fs_hz`` >= 28.2 kHz (filter bank limit).
        speech_band_dbspl: Speech level per band at the listener, dB SPL, shape ``(7,)``.
        noise_band_dbspl: Background noise per band, dB SPL, shape ``(7,)``; ``None`` for none.

    Returns:
        STI, MTI per band and the corrected modulation indices.

    Raises:
        InvalidSignalError: If the response or a level is invalid.
        InvalidParameterError: If the sample rate is invalid or too low for the 8 kHz band.
        InsufficientDynamicRangeError: If no decay is found in a band (the band is named).
        InconsistentTableError: If the weighting tables give an STI outside ``[0, 1]``.
    """
    require_finite_1d(ir, "ir")
    require_valid_sample_rate(fs_hz)
    onset = find_onset(ir)
    rows = []
    for band in STI_BANDS:
        band_ir = apply_band_filter(ir, design_band_filter(band, fs_hz=fs_hz))[onset:]
        try:
            truncation = lundeby(band_ir, fs_hz=fs_hz).truncation_samples
        except InsufficientDynamicRangeError as error:
            msg = f"{band.center_hz:.0f} Hz band: {error}"
            raise InsufficientDynamicRangeError(msg) from error
        except ResponseTooShortError:
            truncation = band_ir.size  # too short for Lundeby: no noise tail to remove
        rows.append(mtf_from_ir(band_ir[:truncation], fs_hz=fs_hz))
    return sti_from_mtf(
        np.array(rows), speech_band_dbspl=speech_band_dbspl, noise_band_dbspl=noise_band_dbspl
    )


def _require_indices(values: NDArray[np.float64], what: str) -> None:
    if (
        values.ndim != INDEX_ARRAY_NDIM
        or values.shape[0] != N_STI_BANDS
        or values.shape[1] == 0
        or not np.all(np.isfinite(values))
        or np.any((values < 0.0) | (values > 1.0))
    ):
        msg = f"{what} must have shape ({N_STI_BANDS}, n >= 1) with values in [0, 1]"
        raise InvalidSignalError(msg)


def _band_intensities(levels_db: NDArray[np.float64], what: str) -> NDArray[np.float64]:
    if levels_db.shape != (N_STI_BANDS,) or not np.all(np.isfinite(levels_db)):
        msg = f"{what} must hold {N_STI_BANDS} finite levels, got {levels_db!r}"
        raise InvalidSignalError(msg)
    return np.asarray(10.0 ** (levels_db / 10.0), dtype=np.float64)
