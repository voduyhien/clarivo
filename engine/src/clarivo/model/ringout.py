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
  ``-20·log10 |λ|`` at those crossings. It is never below the rho threshold. Its frequency is a
  phase crossing; around a single smooth peak of ``|λ|`` that crossing lies within half a phase
  period (``1 / 2τ`` for a loop delay ``τ``) of the rho peak, but in general a lower peak whose
  phase happens to be zero can ring first, far from the rho frequency. The loop is assumed
  open-loop stable (FIR paths, no gain ``> 1`` inside G's own feedback), true for a measured H
  and a Tesira matrix.

PENDING-DECISION(task-1.5, Q2): which prediction the Phase 1 gate compares with the measured
ring-out; proposed: rho for the level, the phase-aware crossing for the frequency.

Lobe subsets (decision 1.2-N1): with several channels, every lobe open is not the worst case,
so ``rank_lobe_subsets`` evaluates every non-empty subset of open lobes.
"""

from __future__ import annotations

import itertools
import logging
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
# Largest turn of an eigenvalue's phase between neighbouring bins that the crossing search
# accepts at the loop's peak |λ|. A linear chord between two bins understates |λ| by at most
# cos(Δφ/2): 0.69 dB at π/4, 0.0045 dB for a 10 ms loop on 1 Hz bins. The check scales with
# |λ|: near a notch the phase turns fast but the locus is far inside the circle, so a chord
# sag |λ|·(1 - cos(Δφ/2)) up to rho_max·(1 - cos(π/8)) is accepted. A small, fast-turning
# locus can still set the threshold when the dominant one never reaches the positive axis;
# its chord error is then at most that sag relative to rho_max. A turn beyond π aliases and
# cannot be seen at all. A pure delay τ on bins of 1/window turns by 2π·τ/window, but a
# reverberant H also turns quickly around its peaks: on the window's own grid an eigenvalue
# can turn by nearly π between bins (seen on a simulated 0.25 s room on 1 Hz bins). Compute H
# from the zero-padded IR on a grid about 4 times finer (task 1.5 spike: 0.25 Hz).
MAX_PHASE_STEP_RAD: Final = math.pi / 4

_logger = logging.getLogger(__name__)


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


def _check_phase_steps(locus: NDArray[np.complex128], rho_max: float) -> None:
    steps = np.abs(np.angle(locus[1:] * np.conj(locus[:-1])))
    sag = np.minimum(np.abs(locus[1:]), np.abs(locus[:-1])) * (1.0 - np.cos(steps / 2))
    limit = rho_max * (1.0 - math.cos(MAX_PHASE_STEP_RAD / 2))
    if sag.size and float(np.max(sag)) > limit:
        worst = int(np.argmax(sag))
        msg = (
            f"frequency grid too coarse: an eigenvalue turns by {float(steps[worst]):.2f} rad "
            f"between neighbouring bins (limit {MAX_PHASE_STEP_RAD:.2f} rad at the peak |λ|)"
        )
        raise InvalidMatrixError(msg)


def _crossings(
    locus: NDArray[np.complex128], freqs: NDArray[np.float64]
) -> list[tuple[complex, float]]:
    """Points where one tracked locus crosses the real axis, interpolated linearly."""
    imag = locus.imag
    found: list[tuple[complex, float]] = []
    for i in np.flatnonzero((imag[:-1] >= 0.0) != (imag[1:] >= 0.0)):
        step = imag[i] - imag[i + 1]
        t = 0.0 if step == 0.0 else float(imag[i] / step)
        value = complex(locus[i] + t * (locus[i + 1] - locus[i]))
        found.append((value, float(freqs[i] + t * (freqs[i + 1] - freqs[i]))))
    return found


def _near_axis(
    locus: NDArray[np.complex128], steps: NDArray[np.float64], freqs: NDArray[np.float64]
) -> list[tuple[complex, float]]:
    """Bins where a locus touches the positive real axis and turns back without crossing it.

    Catches the crossings that tracking can miss: where two eigenvalues coincide on the axis
    the assignment may swap them, so each tracked locus touches the axis and turns back. A bin
    counts when it lies within half its local phase step of the axis and both neighbours are
    on the same side; ``|λ|`` there is taken as the crossing value (conservative: a touch counts
    as a crossing). True crossings are left to ``_crossings``, which interpolates them.
    """
    local = np.maximum(steps[:-1], steps[1:])
    middle = locus[1:-1]
    above = locus.imag >= 0.0
    touch = (np.abs(np.angle(middle)) <= local / 2) & (above[:-2] == above[2:])
    return [(complex(abs(middle[i])), float(freqs[i + 1])) for i in np.flatnonzero(touch)]


def nyquist_ring_threshold(
    g: TransferMatrix[ZoneId, LobeId],
    h: TransferMatrix[LobeId, ZoneId],
    *,
    band_hz: tuple[float, float],
) -> RingPrediction:
    """Predict the threshold from where a characteristic locus crosses the positive real axis.

    Crossings are found between neighbouring bins and interpolated linearly, and also taken at
    any bin where an eigenvalue lies within half a phase step of the positive real axis, so a
    swap of two eigenvalues by the tracking cannot hide a crossing. The interpolation error is
    at most ``-20·log10 cos(Δφ/2)`` dB for a phase step ``Δφ`` per bin.

    Args:
        g: DSP matrix (zone x lobe) at CL_Master = 0 dB, including the Tesira latency.
        h: Feedback path (lobe x zone), measured, unsmoothed.
        band_hz: Inclusive band where the loop can ring.

    Returns:
        The smallest ``-20·log10 λ`` over the crossings; ``inf`` and ``nan`` if none.

    Raises:
        InvalidMatrixError: If G and H do not match, the band holds no frequency, or an
            eigenvalue turns by more than ``MAX_PHASE_STEP_RAD`` between neighbouring bins.
    """
    g_band = _band_limited(g, band_hz)
    loop = open_loop_zone(g_band, _band_limited(h, band_hz))
    loci = _tracked_eigenvalues(loop.values)
    freqs = g_band.freqs_hz
    best_db, best_hz = math.inf, math.nan
    rho_max = float(np.max(np.abs(loci), initial=0.0))
    for locus in loci.T:
        _check_phase_steps(locus, rho_max)
        steps = np.abs(np.angle(locus[1:] * np.conj(locus[:-1])))
        for value, frequency_hz in _crossings(locus, freqs) + _near_axis(locus, steps, freqs):
            if value.real <= 0.0:
                continue
            threshold_db = -_DB_PER_DECADE_AMPLITUDE * math.log10(value.real)
            if threshold_db < best_db:
                best_db, best_hz = threshold_db, frequency_hz
    if math.isinf(best_db) and np.any(loop.values != 0):
        _logger.warning(
            "no characteristic locus reaches the positive real axis in %s Hz; "
            "the loop never rings by the Nyquist test, check the latency in G",
            band_hz,
        )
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
    """Predict the rho threshold of every non-empty subset of lobes, worst (lowest) first.

    Each subset's open loop is ``G[:, S]·H[S, :]``; ``open_lobes`` of each prediction is the
    subset itself. Ties keep the order of ``itertools.combinations`` by subset size, so smaller
    subsets come first.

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
    open_loop_zone(g_band, h_band)  # validates G against H; raises if they do not match
    h_values = h_band.reordered(row_ids=g.column_ids, column_ids=g.row_ids).values
    freqs = g_band.freqs_hz
    predictions: list[RingPrediction] = []
    for size in range(1, len(lobes) + 1):
        for subset in itertools.combinations(range(len(lobes)), size):
            columns = list(subset)
            loop = g_band.values[:, :, columns] @ h_values[:, columns, :]
            rho = np.max(np.abs(np.linalg.eigvals(loop)), axis=-1)
            worst = int(np.argmax(rho))
            silent = rho[worst] == 0.0
            predictions.append(
                RingPrediction(
                    master_db=math.inf
                    if silent
                    else -_DB_PER_DECADE_AMPLITUDE * math.log10(float(rho[worst])),
                    frequency_hz=math.nan if silent else float(freqs[worst]),
                    open_lobes=tuple(lobes[i] for i in columns),
                )
            )
    return tuple(sorted(predictions, key=lambda p: p.master_db))
