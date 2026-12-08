"""Analysis of the MXA920 survey (task 1.4): H repeatability, change and margin change.

For every scenario, over the lobes only (the M23 is not part of H) and the report band:

- **Repeatability**: spread ``max - min`` of |H| across the runs of the scenario, per
  one-third-octave band and per FFT bin, summarised by its 95th percentile and maximum over all
  (lobe, zone, band). The gate asks for H repeatable within 0.5 dB.
- **Change against the reference** (the first scenario): mean band level of the scenario minus
  that of the reference, per (lobe, zone, band).
- **Margin change**: the stability margin ``-20·log10 rho(G·H)`` of each run with a reference
  G (every crosspoint 0 dB, no delay), reduced to its minimum per band (the loop rings at its
  worst bin), minus the mean of the reference runs. The uniform G is ``g·1_K·1_Lᵀ`` (rank one),
  so ``G·H`` has a single non-zero eigenvalue ``g·Σ_{l,z} H_lz`` and the margin is exactly
  ``-20·log10 |g·Σ H|``: the coherent sum of every path, the "everything to everything, no
  mix-minus" case. A common gain or phase ``g`` cancels in the change; unlike |H| the change
  still sees the relative phase between paths (``model/open_loop.py``). It weights paths
  differently from a real mix-minus G and cannot tell lobes from zones: task 1.5 recomputes the
  margin change with the real G configurations, from the H measured here.

H_k is assembled from run k of every zone. The zones are measured one after the other, not at
the same time.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final
from uuid import UUID

import numpy as np
from numpy.typing import NDArray

from bench.analysis import NO_SIGNAL_PNR_DB, NOISE_EVENT_RISE_DB, peak_rise_db
from bench.config import SurveyScenario
from bench.measure_h import ZoneResult
from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.dsp.bands import Band, band_levels_db, band_minimum, third_octave_bands
from clarivo.dsp.quality import level_spread_db, spread_summary_db
from clarivo.model.dsp_matrix import Crosspoint, DspMatrixSettings, lobe_to_zone
from clarivo.model.open_loop import stability_margin_db
from clarivo.model.transfer_matrix import TransferMatrix

# PENDING-DECISION(task-1.4, Q1): the gate's "H repeatable within 0.5 dB" is read as the 95th
# percentile of the run-to-run spread over every (lobe, zone, one-third-octave band) in the
# report band; the maximum and the narrow-band spread are reported for information.
REPEATABILITY_LIMIT_DB: Final = 0.5
# PENDING-DECISION(task-1.4, Q2): the proposed uncertainty budget is the largest margin change
# over the in-budget scenarios, rounded up to a multiple of this step (and at least one step).
BUDGET_STEP_DB: Final = 0.5
M23_NAME: Final = "M23"
_DB_PER_DECADE_AMPLITUDE: Final = 20.0
# Placeholder ids of the reference G: zones from 1, lobes from 1001 (G only needs them unique).
_ZONE_ID_BASE: Final = 1
_LOBE_ID_BASE: Final = 1_001


class SurveyAnalysisError(ValueError):
    """The scenarios cannot be compared (different lobes, zones or frequency axes)."""


@dataclass(frozen=True, slots=True)
class ScenarioRuns:
    """The measured H of one scenario, ready for analysis.

    Attributes:
        name: Scenario name.
        in_budget: Counts towards the uncertainty budget.
        level_dbfs: Peak stimulus level.
        freqs_hz: Frequency axis, shape ``(n_freqs,)``.
        lobes: Lobe names, in column order of ``h``'s lobe axis.
        zones: Zone names.
        h: H per run, shape ``(n_runs, n_freqs, n_lobes, n_zones)`` (rows = lobes, ADR-0010).
        pnr_db: Peak-to-noise ratio per run, shape ``(n_runs, n_lobes, n_zones)``.
        peak_dbfs: Peak of each raw recording, same shape as ``pnr_db``.
    """

    name: str
    in_budget: bool
    level_dbfs: float
    freqs_hz: NDArray[np.float64]
    lobes: tuple[str, ...]
    zones: tuple[str, ...]
    h: NDArray[np.complex128]
    pnr_db: NDArray[np.float64]
    peak_dbfs: NDArray[np.float64]


@dataclass(frozen=True, slots=True)
class NoiseEvent:
    """A run whose recording peak stands out from the other runs (possible noise event).

    Attributes:
        lobe: Lobe name.
        zone: Zone name.
        run: Run number, from 1.
        rise_db: Peak minus the median peak of the other runs (``analysis.peak_rise_db``).
    """

    lobe: str
    zone: str
    run: int
    rise_db: float


@dataclass(frozen=True, slots=True)
class LobeZoneDetail:
    """Repeatability and change of one (lobe, zone) path."""

    lobe: str
    zone: str
    repeat_p95_db: float
    change_max_db: float | None


@dataclass(frozen=True, slots=True)
class ScenarioSummary:
    """Results of one scenario; see the module docstring.

    Attributes:
        change_p95_db, change_max_db: |change| against the reference; None for the reference.
        margin_change_db: Mean margin change per band over the runs, shape ``(n_bands,)``.
        margin_change_max_db: Signed margin change of largest magnitude over runs and bands.
        margin_change_at_hz: Centre of the band where it occurs.
        noise_events: Runs flagged as a possible noise event, in (lobe, zone, run) order.
    """

    name: str
    in_budget: bool
    level_dbfs: float
    n_runs: int
    repeat_third_p95_db: float
    repeat_third_max_db: float
    repeat_narrow_p95_db: float
    repeat_narrow_max_db: float
    change_p95_db: float | None
    change_max_db: float | None
    margin_change_db: NDArray[np.float64]
    margin_change_max_db: float
    margin_change_at_hz: float
    pnr_median_db: float
    details: tuple[LobeZoneDetail, ...]
    noise_events: tuple[NoiseEvent, ...]

    @property
    def repeatable(self) -> bool:
        """True if the run-to-run spread meets the gate (95th percentile within the limit)."""
        return self.repeat_third_p95_db <= REPEATABILITY_LIMIT_DB


@dataclass(frozen=True, slots=True)
class SurveyAnalysis:
    """All scenarios; the first is the reference."""

    band_hz: tuple[float, float]
    band_centres_hz: tuple[float, ...]
    scenarios: tuple[ScenarioSummary, ...]
    budget_db: float | None


def scenario_runs(scenario: SurveyScenario, zones: Sequence[ZoneResult]) -> ScenarioRuns:
    """Assemble H_k (lobes x zones) from run k of every zone."""
    first = zones[0].runs[0]
    lobe_index = [k for k, name in enumerate(first.channel_names) if name != M23_NAME]
    n_runs = len(zones[0].runs)
    h = np.stack(
        [
            np.stack([zone.runs[k].values[:, lobe_index] for zone in zones], axis=-1)
            for k in range(n_runs)
        ]
    )
    pnr = np.stack(
        [
            np.stack([zone.runs[k].pnr_db[lobe_index] for zone in zones], axis=-1)
            for k in range(n_runs)
        ]
    )
    # peak_dbfs has the loopback in column 0, so channel k is column k + 1.
    peaks = np.stack(
        [
            np.stack(
                [zone.runs[k].peak_dbfs[[i + 1 for i in lobe_index]] for zone in zones], axis=-1
            )
            for k in range(n_runs)
        ]
    )
    return ScenarioRuns(
        name=scenario.name,
        in_budget=scenario.in_budget,
        level_dbfs=scenario.level_dbfs,
        freqs_hz=first.freqs_hz,
        lobes=tuple(first.channel_names[k] for k in lobe_index),
        zones=tuple(zone.zone for zone in zones),
        h=h,
        pnr_db=pnr,
        peak_dbfs=peaks,
    )


def proposed_budget_db(margin_changes_db: Sequence[float]) -> float | None:
    """Largest |margin change|, rounded up to ``BUDGET_STEP_DB`` (at least one step).

    Returns:
        The proposal, or None if no scenario counts towards the budget.
    """
    if not margin_changes_db:
        return None
    worst = max(abs(change) for change in margin_changes_db)
    return max(BUDGET_STEP_DB, math.ceil(worst / BUDGET_STEP_DB) * BUDGET_STEP_DB)


def analyse_survey(runs: Sequence[ScenarioRuns], *, band_hz: tuple[float, float]) -> SurveyAnalysis:
    """Analyse every scenario against the first one.

    Args:
        runs: Scenarios in survey order, at least one; the first is the reference.
        band_hz: Report band (200 Hz - 8 kHz by default).

    Raises:
        SurveyAnalysisError: If the scenarios differ in lobes, zones or frequency axis.
    """
    reference = runs[0]
    for other in runs[1:]:
        if (
            other.lobes != reference.lobes
            or other.zones != reference.zones
            or not np.array_equal(other.freqs_hz, reference.freqs_hz)
        ):
            msg = f"scenario {other.name!r} does not match the reference {reference.name!r}"
            raise SurveyAnalysisError(msg)
    bands = third_octave_bands(*band_hz)
    freqs = reference.freqs_hz
    in_band = (freqs >= bands[0].lower_hz) & (freqs < bands[-1].upper_hz)
    g = _reference_g(reference, freqs[in_band])
    third = {r.name: _third_octave_levels(r, bands) for r in runs}
    margins = {r.name: _margin_per_band(r, g, in_band, bands) for r in runs}
    ref_third = third[reference.name].mean(axis=0)
    ref_margin = margins[reference.name].mean(axis=0)
    summaries = tuple(
        _summarise(
            r,
            third=third[r.name],
            ref_third=None if r is reference else ref_third,
            margin_change=margins[r.name] - ref_margin,
            in_band=in_band,
            band_centres=np.array([b.center_hz for b in bands]),
        )
        for r in runs
    )
    return SurveyAnalysis(
        band_hz=band_hz,
        band_centres_hz=tuple(b.center_hz for b in bands),
        scenarios=summaries,
        budget_db=proposed_budget_db([s.margin_change_max_db for s in summaries if s.in_budget]),
    )


def _reference_g(
    reference: ScenarioRuns, freqs_hz: NDArray[np.float64]
) -> TransferMatrix[ZoneId, LobeId]:
    zone_ids = [ZoneId(UUID(int=_ZONE_ID_BASE + k)) for k in range(len(reference.zones))]
    lobe_ids = [LobeId(UUID(int=_LOBE_ID_BASE + k)) for k in range(len(reference.lobes))]
    settings = DspMatrixSettings(
        crosspoints={
            (zone, lobe): Crosspoint(level_db=0.0, delay_ms=0.0)
            for zone in zone_ids
            for lobe in lobe_ids
        }
    )
    return lobe_to_zone(settings, zone_ids=zone_ids, lobe_ids=lobe_ids, freqs_hz=freqs_hz)


def _third_octave_levels(runs: ScenarioRuns, bands: tuple[Band, ...]) -> NDArray[np.float64]:
    """Band levels per run, shape ``(n_runs, n_bands, n_lobes * n_zones)``."""
    n_runs, n_freqs = runs.h.shape[:2]
    flat = runs.h.reshape(n_runs, n_freqs, -1)
    return np.stack([band_levels_db(run, runs.freqs_hz, bands) for run in flat])


def _margin_per_band(
    runs: ScenarioRuns,
    g: TransferMatrix[ZoneId, LobeId],
    in_band: NDArray[np.bool_],
    bands: tuple[Band, ...],
) -> NDArray[np.float64]:
    """Minimum stability margin per band and run, shape ``(n_runs, n_bands)``."""
    result = []
    for run in runs.h:
        h = TransferMatrix(
            freqs_hz=g.freqs_hz, values=run[in_band], row_ids=g.column_ids, column_ids=g.row_ids
        )
        result.append(band_minimum(stability_margin_db(g, h), g.freqs_hz, bands))
    return np.stack(result)


def _summarise(
    runs: ScenarioRuns,
    *,
    third: NDArray[np.float64],
    ref_third: NDArray[np.float64] | None,
    margin_change: NDArray[np.float64],
    in_band: NDArray[np.bool_],
    band_centres: NDArray[np.float64],
) -> ScenarioSummary:
    n_runs = runs.h.shape[0]
    spread = level_spread_db(third)  # (n_bands, n_paths)
    third_max, third_p95 = spread_summary_db(spread.reshape(-1))
    _, path_p95 = spread_summary_db(spread)
    # Floor at the smallest normal float so an exactly-zero bin cannot abort the analysis.
    magnitude = np.maximum(np.abs(runs.h[:, in_band]), np.finfo(np.float64).tiny)
    narrow_db = _DB_PER_DECADE_AMPLITUDE * np.log10(magnitude)
    narrow_max, narrow_p95 = spread_summary_db(level_spread_db(narrow_db.reshape(n_runs, -1)))
    change_p95: float | None = None
    change_max: float | None = None
    path_change: NDArray[np.float64] | None = None
    if ref_third is not None:
        change = np.abs(third.mean(axis=0) - ref_third)  # (n_bands, n_paths)
        change_max_arr, change_p95_arr = spread_summary_db(change.reshape(-1))
        change_max, change_p95 = float(change_max_arr), float(change_p95_arr)
        path_change = np.max(change, axis=0)
    worst = np.unravel_index(np.argmax(np.abs(margin_change)), margin_change.shape)
    n_zones = len(runs.zones)
    details = tuple(
        LobeZoneDetail(
            lobe=lobe,
            zone=zone,
            repeat_p95_db=float(path_p95[i * n_zones + j]),
            change_max_db=None if path_change is None else float(path_change[i * n_zones + j]),
        )
        for i, lobe in enumerate(runs.lobes)
        for j, zone in enumerate(runs.zones)
    )
    return ScenarioSummary(
        name=runs.name,
        in_budget=runs.in_budget,
        level_dbfs=runs.level_dbfs,
        n_runs=n_runs,
        repeat_third_p95_db=float(third_p95),
        repeat_third_max_db=float(third_max),
        repeat_narrow_p95_db=float(narrow_p95),
        repeat_narrow_max_db=float(narrow_max),
        change_p95_db=change_p95,
        change_max_db=change_max,
        margin_change_db=margin_change.mean(axis=0),
        margin_change_max_db=float(margin_change[worst]),
        margin_change_at_hz=float(band_centres[worst[1]]),
        pnr_median_db=float(np.median(runs.pnr_db)),
        details=details,
        noise_events=_noise_events(runs),
    )


def _noise_events(runs: ScenarioRuns) -> tuple[NoiseEvent, ...]:
    rise = peak_rise_db(runs.peak_dbfs)  # (n_runs, n_lobes, n_zones)
    # A path without signal in any run is an empty input: its peaks are noise, as in measure-h.
    has_signal = np.max(runs.pnr_db, axis=0) >= NO_SIGNAL_PNR_DB
    return tuple(
        NoiseEvent(lobe=lobe, zone=zone, run=k + 1, rise_db=float(rise[k, i, j]))
        for i, lobe in enumerate(runs.lobes)
        for j, zone in enumerate(runs.zones)
        for k in range(rise.shape[0])
        if has_signal[i, j] and rise[k, i, j] > NOISE_EVENT_RISE_DB
    )
