"""Open-loop matrix, stability margin and regeneration of a multichannel voice-lift loop.

Definitions (ADR-0010, CLAUDE.md §1):

- Open loop, zone side ``L_z = G·H`` (K x K); lobe side ``L_l = H·G`` (N x N). Their non-zero
  eigenvalues are equal (Sylvester's determinant identity), so the margin is computed on ``L_z``.
- Stability margin(f) = ``-20·log10 rho(L_z(f))``, rho the spectral radius. ``rho < 1`` at every
  frequency is a sufficient (conservative, small-gain style) condition for stability; the
  margin is the extra common gain before some eigenvalue can reach ``|lambda| = 1`` under the
  worst common phase (generalised Nyquist criterion, A. G. J. MacFarlane and I. Postlethwaite,
  "The generalized Nyquist stability criterion and multivariable root loci", Int. J. Control
  25(1), 1977). It is invariant to a phase *common* to every path (e.g. the Tesira latency),
  but not to *relative* phases between paths: a crosspoint delay, or people moving and air
  temperature changing in the room, change rho. That variation belongs in the uncertainty
  budget measured in task 1.4.
- Regeneration(f) = ``20·log10 sigma_max((I - L_z)^-1)`` (2-norm, zone side), computed as
  ``-20·log10 sigma_min(I - L_z)``, which needs no explicit inverse. Reference value
  ``-20·log10(1 - rho)``.

No smoothing is applied (CLAUDE.md §4): the frequency resolution is that of H.
"""

from __future__ import annotations

from collections.abc import Hashable
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.model.errors import InvalidMatrixError
from clarivo.model.transfer_matrix import TransferMatrix, matmul


def _aligned_h(
    g: TransferMatrix[ZoneId, LobeId], h: TransferMatrix[LobeId, ZoneId]
) -> TransferMatrix[LobeId, ZoneId]:
    """Return H with rows in G's lobe order and columns in G's zone order.

    Both orders matter: the inner product needs the lobes aligned, and the loop only closes
    if H feeds back into the same zones G drives.
    """
    if g.freqs_hz.shape != h.freqs_hz.shape or not np.array_equal(g.freqs_hz, h.freqs_hz):
        msg = "G and H must share the same frequency axis"
        raise InvalidMatrixError(msg)
    return h.reordered(row_ids=g.column_ids, column_ids=g.row_ids)


def open_loop_zone(
    g: TransferMatrix[ZoneId, LobeId], h: TransferMatrix[LobeId, ZoneId]
) -> TransferMatrix[ZoneId, ZoneId]:
    """Return ``L_z = G·H`` at every frequency, shape ``(n_freqs, K, K)``.

    H is aligned to G by id, so the two may list lobes and zones in different orders.

    Raises:
        InvalidMatrixError: If the frequency axes differ or the id sets do not match.
    """
    return matmul(g, _aligned_h(g, h))


def open_loop_lobe(
    g: TransferMatrix[ZoneId, LobeId], h: TransferMatrix[LobeId, ZoneId]
) -> TransferMatrix[LobeId, LobeId]:
    """Return ``L_l = H·G``, shape ``(n_freqs, N, N)``; same non-zero eigenvalues as ``L_z``.

    Raises:
        InvalidMatrixError: As ``open_loop_zone``.
    """
    return matmul(_aligned_h(g, h), g)


def spectral_radius[Id: Hashable](loop: TransferMatrix[Id, Id]) -> NDArray[np.float64]:
    """Return ``rho(L(f)) = max |eigenvalue|`` at every frequency.

    Raises:
        InvalidMatrixError: If the matrix is not square.
    """
    if loop.n_rows != loop.n_columns:
        msg = f"spectral radius needs a square matrix, got {loop.n_rows} x {loop.n_columns}"
        raise InvalidMatrixError(msg)
    rho: NDArray[np.float64] = np.max(np.abs(np.linalg.eigvals(loop.values)), axis=-1)
    return rho


def _db_of_reciprocal(x: NDArray[np.float64]) -> NDArray[np.float64]:
    """``-20·log10(x)``, +inf where x is 0."""
    with np.errstate(divide="ignore"):
        result: NDArray[np.float64] = -20.0 * np.log10(x)
    return result


def _margin_from_radius(rho: NDArray[np.float64]) -> NDArray[np.float64]:
    return _db_of_reciprocal(rho)


def _regeneration(
    loop: TransferMatrix[ZoneId, ZoneId], rho: NDArray[np.float64]
) -> NDArray[np.float64]:
    identity = np.eye(loop.n_rows, dtype=np.complex128)
    sigma_min = np.linalg.svd(identity - loop.values, compute_uv=False)[..., -1]
    regeneration = _db_of_reciprocal(sigma_min)
    # (I - L)^-1 describes a steady state only for a stable loop; an unstable one rings up.
    regeneration[rho >= 1.0] = np.inf
    return regeneration


def _regeneration_from_radius(rho: NDArray[np.float64]) -> NDArray[np.float64]:
    with np.errstate(divide="ignore", invalid="ignore"):
        result = np.where(rho < 1.0, -20.0 * np.log10(1.0 - rho), np.inf)
    regeneration: NDArray[np.float64] = result.astype(np.float64)
    return regeneration


def stability_margin_db(
    g: TransferMatrix[ZoneId, LobeId], h: TransferMatrix[LobeId, ZoneId]
) -> NDArray[np.float64]:
    """Return ``-20·log10 rho(G·H)`` at every frequency, in dB.

    +inf where the loop is open (rho = 0, e.g. every crosspoint off); negative where unstable.
    """
    return _margin_from_radius(spectral_radius(open_loop_zone(g, h)))


def regeneration_db(
    g: TransferMatrix[ZoneId, LobeId], h: TransferMatrix[LobeId, ZoneId]
) -> NDArray[np.float64]:
    """Return ``20·log10 sigma_max((I - G·H)^-1)`` at every frequency, in dB.

    Computed as ``-20·log10 sigma_min(I - G·H)``. +inf where ``I - G·H`` is singular and where
    the loop is unstable (rho >= 1), where the closed-loop gain has no steady-state meaning.
    For a non-normal loop it can exceed ``-20·log10(1 - rho)``; both are reported.
    """
    loop = open_loop_zone(g, h)
    return _regeneration(loop, spectral_radius(loop))


def regeneration_from_radius_db(
    g: TransferMatrix[ZoneId, LobeId], h: TransferMatrix[LobeId, ZoneId]
) -> NDArray[np.float64]:
    """Return the reference value ``-20·log10(1 - rho)``; +inf where rho >= 1 (unstable)."""
    return _regeneration_from_radius(spectral_radius(open_loop_zone(g, h)))


@dataclass(frozen=True, slots=True, eq=False)
class OpenLoopAnalysis:
    """Stability margin and regeneration over frequency, with the most dangerous frequency.

    Attributes:
        freqs_hz: Frequency axis.
        stability_margin_db: ``-20·log10 rho(L_z)``.
        regeneration_db: ``20·log10 sigma_max((I - L_z)^-1)``; +inf where unstable.
        regeneration_from_radius_db: ``-20·log10(1 - rho)``, reference only.
        critical_frequency_hz: Frequency of the smallest margin inside the searched band.
        min_margin_db: Smallest margin inside the searched band.
    """

    freqs_hz: NDArray[np.float64]
    stability_margin_db: NDArray[np.float64]
    regeneration_db: NDArray[np.float64]
    regeneration_from_radius_db: NDArray[np.float64]
    critical_frequency_hz: float
    min_margin_db: float


def analyse_open_loop(
    g: TransferMatrix[ZoneId, LobeId],
    h: TransferMatrix[LobeId, ZoneId],
    *,
    band_hz: tuple[float, float] | None = None,
) -> OpenLoopAnalysis:
    """Compute margin and regeneration, and find the most dangerous frequency.

    ``L_z`` and its spectral radius are computed once and shared by every result.

    Args:
        g: DSP matrix (zone x lobe).
        h: Feedback path (lobe x zone), measured.
        band_hz: ``(f_low, f_high)``, inclusive, where to look for the smallest margin; the
            whole axis when None (PENDING-DECISION(task-1.2, Q2)). The whole axis includes the
            DC and Nyquist bins, where a measured H carries no reliable information, so callers
            should pass the band they trust (e.g. the voice-lift band). Margin and regeneration
            are always returned over the whole axis.

    Raises:
        InvalidMatrixError: If G and H do not match, or the band contains no frequency.
    """
    loop = open_loop_zone(g, h)
    rho = spectral_radius(loop)
    margin = _margin_from_radius(rho)
    freqs = g.freqs_hz
    in_band = (
        np.ones(freqs.shape, dtype=bool)
        if band_hz is None
        else (freqs >= band_hz[0]) & (freqs <= band_hz[1])
    )
    if not np.any(in_band):
        msg = f"band {band_hz} contains no frequency of the axis"
        raise InvalidMatrixError(msg)
    candidates = np.flatnonzero(in_band)
    critical = int(candidates[np.argmin(margin[candidates])])
    regeneration = _regeneration(loop, rho)
    from_radius = _regeneration_from_radius(rho)
    for result in (margin, regeneration, from_radius):
        result.setflags(write=False)
    return OpenLoopAnalysis(
        freqs_hz=freqs,
        stability_margin_db=margin,
        regeneration_db=regeneration,
        regeneration_from_radius_db=from_radius,
        critical_frequency_hz=float(freqs[critical]),
        min_margin_db=float(margin[critical]),
    )
