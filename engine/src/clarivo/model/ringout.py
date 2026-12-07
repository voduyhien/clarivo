"""Ring-out prediction: the CL_Master level at which the voice-lift loop starts to ring (task 1.5).

G is linear in the master gain, so raising ``CL_Master`` by ``m`` dB raises every eigenvalue of
``L_z = G·H`` by ``m`` dB. Two predictions of the threshold are given, for G computed at
``CL_Master = 0 dB``:

- **rho (ADR-0010):** ``m* = min_f(-20·log10 rho(L_z(f)))``, the stability margin. It is the
  worst case over phase: the gain at which some eigenvalue reaches ``|lambda| = 1`` whatever its
  phase. This is the figure the design uses.
- **Phase-aware (generalised Nyquist):** the loop rings when a characteristic locus (an
  eigenvalue of ``L_z`` followed across frequency) passes through ``+1`` (A. G. J. MacFarlane and
  I. Postlethwaite, "The generalized Nyquist stability criterion and multivariable root loci",
  Int. J. Control 25(1), 1977). With gain ``g`` that happens first at the smallest ``1/λ`` over
  the points where a locus crosses the positive real axis, so the threshold is
  ``-20·log10 |λ|`` at those crossings. It is never below the rho threshold, and its frequency
  is a phase crossing, which can lie up to half a phase period (``1 / 2τ`` for a loop delay
  ``τ``) from the rho peak. The loop is assumed open-loop stable (FIR paths, no gain ``> 1``
  inside G's own feedback), true for a measured H and a Tesira matrix.

PENDING-DECISION(task-1.5, Q2): which prediction the Phase 1 gate compares with the measured
ring-out; proposed: rho for the level, the phase-aware crossing for the frequency.

Lobe subsets (decision 1.2-N1): with several channels, every lobe open is not the worst case,
so ``rank_lobe_subsets`` evaluates every non-empty subset of open lobes.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
import scipy.optimize
from numpy.typing import NDArray

from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.model.errors import InvalidMatrixError
from clarivo.model.open_loop import analyse_open_loop, open_loop_zone
from clarivo.model.transfer_matrix import TransferMatrix

# Largest number of lobes whose subsets are searched exhaustively: 2^12 - 1 = 4095 subsets, each
# one eigen-decomposition per frequency bin. The Phase 1 bench has 4-8 lobes; a full room
# (up to 80) needs the solver's search (Phase 3).
MAX_SUBSET_SEARCH_LOBES: Final = 12
_DB_PER_DECADE_AMPLITUDE: Final = 20.0


@dataclass(frozen=True, slots=True)
class RingPrediction:
    """Predicted ring-out threshold of one lobe configuration.

    Attributes:
        master_db: CL_Master gain, relative to the G it was computed from, at which the loop
            starts to ring; ``inf`` if it never can.
        frequency_hz: Frequency where it rings first; ``nan`` if it never can.
        open_lobes: Lobes with at least one non-zero crosspoint, in G's column order.
    """

    master_db: float
    frequency_hz: float
    open_lobes: tuple[LobeId, ...]


def _band_limited[R, C](
    matrix: TransferMatrix[R, C], band_hz: tuple[float, float]
) -> TransferMatrix[R, C]:
    in_band = (matrix.freqs_hz >= band_hz[0]) & (matrix.freqs_hz <= band_hz[1])
    if not np.any(in_band):
        msg = f"band {band_hz} contains no frequency of the axis"
        raise InvalidMatrixError(msg)
    return TransferMatrix(
        freqs_hz=matrix.freqs_hz[in_band],
        values=matrix.values[in_band],
        row_ids=matrix.row_ids,
        column_ids=matrix.column_ids,
    )


def _open_lobes(g: TransferMatrix[ZoneId, LobeId]) -> tuple[LobeId, ...]:
    used = np.any(g.values != 0, axis=(0, 1))
    return tuple(lobe for lobe, on in zip(g.column_ids, used, strict=True) if on)


def predict_ring_threshold(
    g: TransferMatrix[ZoneId, LobeId],
    h: TransferMatrix[LobeId, ZoneId],
    *,
    band_hz: tuple[float, float],
) -> RingPrediction:
    """Predict the ring-out threshold from the stability margin (rho, ADR-0010).

    Args:
        g: DSP matrix (zone x lobe) at CL_Master = 0 dB.
        h: Feedback path (lobe x zone), measured, unsmoothed.
        band_hz: Inclusive band where the loop can ring (e.g. the voice-lift band).

    Returns:
        ``master_db`` = smallest margin in the band, at its frequency.

    Raises:
        InvalidMatrixError: If G and H do not match or the band holds no frequency.
    """
    analysis = analyse_open_loop(g, h, band_hz=band_hz)
    if math.isinf(analysis.min_margin_db):
        return RingPrediction(master_db=math.inf, frequency_hz=math.nan, open_lobes=_open_lobes(g))
    return RingPrediction(
        master_db=analysis.min_margin_db,
        frequency_hz=analysis.critical_frequency_hz,
        open_lobes=_open_lobes(g),
    )


def _tracked_eigenvalues(loop: NDArray[np.complex128]) -> NDArray[np.complex128]:
    """Eigenvalues per bin, reordered so column k follows one locus across frequency.

    Neighbouring bins are matched by minimum total distance (Hungarian assignment); fine bins
    (a measured H has ~0.25 Hz resolution) move each eigenvalue very little between bins.
    """
    eig = np.linalg.eigvals(loop)
    if eig.shape[1] == 1:
        return eig
    tracked = eig.copy()
    for i in range(1, eig.shape[0]):
        distance = np.abs(tracked[i - 1][:, None] - eig[i][None, :])
        _, columns = scipy.optimize.linear_sum_assignment(distance)
        tracked[i] = eig[i][columns]
    return tracked


def nyquist_ring_threshold(
    g: TransferMatrix[ZoneId, LobeId],
    h: TransferMatrix[LobeId, ZoneId],
    *,
    band_hz: tuple[float, float],
) -> RingPrediction:
    """Predict the threshold from where a characteristic locus crosses the positive real axis.

    Crossings are found between neighbouring bins and interpolated linearly; the bins must be
    fine enough that the loop phase turns by much less than pi between them.

    Args:
        g: DSP matrix (zone x lobe) at CL_Master = 0 dB, including the Tesira latency.
        h: Feedback path (lobe x zone), measured, unsmoothed.
        band_hz: Inclusive band where the loop can ring.

    Returns:
        The smallest ``-20·log10 λ`` over the crossings; ``inf`` and ``nan`` if none.

    Raises:
        InvalidMatrixError: If G and H do not match or the band holds no frequency.
    """
    g_band = _band_limited(g, band_hz)
    loop = open_loop_zone(g_band, _band_limited(h, band_hz))
    loci = _tracked_eigenvalues(loop.values)
    freqs = g_band.freqs_hz
    best_db, best_hz = math.inf, math.nan
    for locus in loci.T:
        imag = locus.imag
        crossing = np.flatnonzero((imag[:-1] >= 0.0) != (imag[1:] >= 0.0))
        for i in crossing:
            step = imag[i] - imag[i + 1]
            t = 0.0 if step == 0.0 else float(imag[i] / step)
            value = locus[i] + t * (locus[i + 1] - locus[i])
            if value.real <= 0.0:
                continue
            threshold_db = -_DB_PER_DECADE_AMPLITUDE * math.log10(value.real)
            if threshold_db < best_db:
                best_db = threshold_db
                best_hz = float(freqs[i] + t * (freqs[i + 1] - freqs[i]))
    return RingPrediction(master_db=best_db, frequency_hz=best_hz, open_lobes=_open_lobes(g))


def with_open_lobes(
    g: TransferMatrix[ZoneId, LobeId], open_lobes: Sequence[LobeId]
) -> TransferMatrix[ZoneId, LobeId]:
    """Return G with every crosspoint of the closed lobes set to zero (lobe muted or gated off).

    Raises:
        InvalidMatrixError: If no lobe is open or a lobe is not a column of G.
    """
    if not open_lobes:
        msg = "at least one lobe must be open"
        raise InvalidMatrixError(msg)
    unknown = set(open_lobes) - set(g.column_ids)
    if unknown:
        msg = f"unknown lobe ids: {sorted(map(str, unknown))}"
        raise InvalidMatrixError(msg)
    keep = np.array([lobe in set(open_lobes) for lobe in g.column_ids])
    values = np.where(keep[None, None, :], g.values, 0.0)
    return TransferMatrix(
        freqs_hz=g.freqs_hz, values=values, row_ids=g.row_ids, column_ids=g.column_ids
    )


def rank_lobe_subsets(
    g: TransferMatrix[ZoneId, LobeId],
    h: TransferMatrix[LobeId, ZoneId],
    *,
    band_hz: tuple[float, float],
) -> tuple[RingPrediction, ...]:
    """Predict the rho threshold of every non-empty subset of open lobes, worst (lowest) first.

    Ties keep the order of ``itertools.combinations`` by subset size, so smaller subsets come
    first.

    Raises:
        InvalidMatrixError: If G has more than ``MAX_SUBSET_SEARCH_LOBES`` lobes, or as
            ``predict_ring_threshold``.
    """
    lobes = g.column_ids
    if len(lobes) > MAX_SUBSET_SEARCH_LOBES:
        msg = (
            f"exhaustive subset search is limited to {MAX_SUBSET_SEARCH_LOBES} lobes, "
            f"got {len(lobes)}"
        )
        raise InvalidMatrixError(msg)
    g_band = _band_limited(g, band_hz)
    h_band = _band_limited(h, band_hz)
    predictions = [
        predict_ring_threshold(with_open_lobes(g_band, subset), h_band, band_hz=band_hz)
        for size in range(1, len(lobes) + 1)
        for subset in itertools.combinations(lobes, size)
    ]
    return tuple(sorted(predictions, key=lambda p: p.master_db))
