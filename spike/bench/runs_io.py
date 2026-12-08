"""Read a stored survey back (``survey.json`` and the npz files of ``save_run``).

``survey-report`` uses this to rebuild the report without measuring again, e.g. after the
analysis changed. A scenario whose files are not all there (the operator declined part of it) is
left out, as it is from the live report.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bench.config import SCENARIO_NAME
from bench.survey import SURVEY_FILE
from bench.survey_analysis import M23_NAME, ScenarioRuns


class SurveyFilesError(ValueError):
    """The directory does not hold a readable survey."""


@dataclass(frozen=True, slots=True)
class StoredSurvey:
    """A survey read from disk.

    Attributes:
        started: Time stamp of the survey.
        report_band_hz: Report band of the configuration used.
        runs: Complete scenarios, in survey order.
        incomplete: Names of the scenarios left out because files are missing.
    """

    started: datetime
    report_band_hz: tuple[float, float]
    runs: tuple[ScenarioRuns, ...]
    incomplete: tuple[str, ...]


def load_survey(survey_dir: Path) -> StoredSurvey:
    """Read every complete scenario of a survey directory.

    Raises:
        SurveyFilesError: If ``survey.json`` is missing or invalid, or no scenario is complete.
    """
    index_path = survey_dir / SURVEY_FILE
    try:
        index: dict[str, Any] = json.loads(index_path.read_text(encoding="utf-8"))
        zones = [str(zone) for zone in index["zones"]]
        low, high = (float(f) for f in index["report_band_hz"])
        started = datetime.fromisoformat(index["started"])
        scenarios = list(index["scenarios"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        msg = f"cannot read {index_path}: {exc}"
        raise SurveyFilesError(msg) from exc
    runs, incomplete = [], []
    for scenario in scenarios:
        try:
            loaded = _load_scenario(survey_dir / str(scenario["name"]), scenario, zones)
        except (KeyError, TypeError, ValueError) as exc:
            if isinstance(exc, SurveyFilesError):
                raise
            msg = f"invalid scenario entry in {index_path}: {exc!r}"
            raise SurveyFilesError(msg) from exc
        if loaded is None:
            incomplete.append(str(scenario["name"]))
        else:
            runs.append(loaded)
    if not runs:
        msg = f"no complete scenario in {survey_dir}"
        raise SurveyFilesError(msg)
    return StoredSurvey(
        started=started,
        report_band_hz=(low, high),
        runs=tuple(runs),
        incomplete=tuple(incomplete),
    )


def _load_scenario(
    directory: Path, scenario: dict[str, Any], zones: list[str]
) -> ScenarioRuns | None:
    """Read one scenario; None if a file is missing.

    Every file must have the channel names and frequency axis of the first one, and metadata
    that agrees with its file name and ``survey.json``; otherwise H could be assembled with
    swapped columns without any error.
    """
    name = str(scenario["name"])
    if not SCENARIO_NAME.fullmatch(name):
        msg = f"invalid scenario name {name!r} in {SURVEY_FILE}"
        raise SurveyFilesError(msg)
    n_runs = int(scenario["n_repeats"])
    level_dbfs = float(scenario["level_dbfs"])
    if n_runs < 1:
        msg = f"scenario {name!r}: n_repeats must be >= 1, got {n_runs}"
        raise SurveyFilesError(msg)
    paths = [[directory / f"{zone}_run{k + 1}.npz" for zone in zones] for k in range(n_runs)]
    if not all(path.exists() for row in paths for path in row):
        return None
    first = _read_run(paths[0][0])
    lobe_index = [k for k, channel in enumerate(first.channel_names) if channel != M23_NAME]
    h_runs, pnr_runs, peak_runs = [], [], []
    for row in paths:
        h_zones, pnr_zones, peak_zones = [], [], []
        for zone, path in zip(zones, row, strict=True):
            run = _read_run(path)
            if run.channel_names != first.channel_names:
                msg = f"{path}: channel names {run.channel_names} differ from {first.channel_names}"
                raise SurveyFilesError(msg)
            if not np.array_equal(run.freqs_hz, first.freqs_hz):
                msg = f"{path}: freqs_hz differs from {paths[0][0].name}"
                raise SurveyFilesError(msg)
            expected = {"zone": zone, "scenario": name, "stimulus_dbfs": level_dbfs}
            for key, value in expected.items():
                if run.metadata.get(key) != value:
                    msg = f"{path}: metadata {key}={run.metadata.get(key)!r}, expected {value!r}"
                    raise SurveyFilesError(msg)
            h_zones.append(run.values[:, lobe_index])
            pnr_zones.append(run.pnr_db[lobe_index])
            peak_zones.append(run.peak_dbfs[[k + 1 for k in lobe_index]])  # loopback first
        h_runs.append(np.stack(h_zones, axis=-1))
        pnr_runs.append(np.stack(pnr_zones, axis=-1))
        peak_runs.append(np.stack(peak_zones, axis=-1))
    return ScenarioRuns(
        name=name,
        in_budget=bool(scenario["in_budget"]),
        level_dbfs=level_dbfs,
        freqs_hz=first.freqs_hz,
        lobes=tuple(first.channel_names[k] for k in lobe_index),
        zones=tuple(zones),
        h=np.stack(h_runs),
        pnr_db=np.stack(pnr_runs),
        peak_dbfs=np.stack(peak_runs),
    )


@dataclass(frozen=True, slots=True)
class _StoredRun:
    channel_names: tuple[str, ...]
    freqs_hz: NDArray[np.float64]
    values: NDArray[np.complex128]
    pnr_db: NDArray[np.float64]
    peak_dbfs: NDArray[np.float64]
    metadata: dict[str, Any]


def _read_run(path: Path) -> _StoredRun:
    try:
        with np.load(path) as data:
            return _StoredRun(
                channel_names=tuple(str(c) for c in data["channel_names"]),
                freqs_hz=np.asarray(data["freqs_hz"], dtype=np.float64),
                values=np.asarray(data["values"], dtype=np.complex128),
                pnr_db=np.asarray(data["pnr_db"], dtype=np.float64),
                peak_dbfs=np.asarray(data["peak_dbfs"], dtype=np.float64),
                metadata=dict(json.loads(str(data["metadata"]))),
            )
    except (OSError, ValueError, KeyError, TypeError) as exc:
        msg = f"cannot read {path}: {exc!r}"
        raise SurveyFilesError(msg) from exc
