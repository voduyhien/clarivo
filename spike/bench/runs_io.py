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
        loaded = _load_scenario(survey_dir / scenario["name"], scenario, zones)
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
    n_runs = int(scenario["n_repeats"])
    paths = [[directory / f"{zone}_run{k + 1}.npz" for zone in zones] for k in range(n_runs)]
    if not all(path.exists() for row in paths for path in row):
        return None
    h_runs, pnr_runs = [], []
    freqs = None
    lobes: tuple[str, ...] = ()
    for row in paths:
        h_zones, pnr_zones = [], []
        for path in row:
            with np.load(path) as data:
                names = [str(name) for name in data["channel_names"]]
                lobe_index = [k for k, name in enumerate(names) if name != M23_NAME]
                lobes = tuple(names[k] for k in lobe_index)
                freqs = np.asarray(data["freqs_hz"], dtype=np.float64)
                h_zones.append(np.asarray(data["values"])[:, lobe_index])
                pnr_zones.append(np.asarray(data["pnr_db"])[lobe_index])
        h_runs.append(np.stack(h_zones, axis=-1))
        pnr_runs.append(np.stack(pnr_zones, axis=-1))
    assert freqs is not None  # n_runs >= 1 and every path exists
    return ScenarioRuns(
        name=str(scenario["name"]),
        in_budget=bool(scenario["in_budget"]),
        level_dbfs=float(scenario["level_dbfs"]),
        freqs_hz=freqs,
        lobes=lobes,
        zones=tuple(zones),
        h=np.stack(h_runs).astype(np.complex128),
        pnr_db=np.stack(pnr_runs).astype(np.float64),
    )
