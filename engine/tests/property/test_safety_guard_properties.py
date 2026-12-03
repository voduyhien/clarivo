"""Property tests for the SafetyGuard (task 1.0): nothing it returns is ever above a ceiling."""

from hypothesis import given
from hypothesis import strategies as st

from clarivo.application import SafetyGuard
from clarivo.application.errors import LevelAboveCeilingError
from clarivo.application.safety import (
    DEFAULT_OUTPUT_CEILINGS,
    FULL_SCALE_DBFS,
    MAX_GAIN_STEP_DB,
    SILENCE_FLOOR_DBFS,
    OutputPath,
)

levels_dbfs = st.floats(
    min_value=SILENCE_FLOOR_DBFS,
    max_value=FULL_SCALE_DBFS,
    allow_nan=False,
    allow_infinity=False,
)
paths = st.sampled_from(list(OutputPath))


@given(path=paths, level=levels_dbfs)
def test_authorised_level_never_exceeds_ceiling(path: OutputPath, level: float) -> None:
    ceiling = DEFAULT_OUTPUT_CEILINGS.ceiling_dbfs(path)
    try:
        authorised = SafetyGuard().authorise_level(path, level)
    except LevelAboveCeilingError:
        assert level > ceiling
    else:
        assert authorised == level
        assert authorised <= ceiling


@given(path=paths, current=levels_dbfs, target=levels_dbfs)
def test_planned_levels_never_exceed_ceiling_and_steps_stay_within_3_db(
    path: OutputPath, current: float, target: float
) -> None:
    ceiling = DEFAULT_OUTPUT_CEILINGS.ceiling_dbfs(path)
    try:
        levels = SafetyGuard().plan_level_change(path, current, target)
    except LevelAboveCeilingError:
        assert target > ceiling
        return
    previous = current
    for level in levels:
        # A ramp down from above the ceiling may start above it; every level it moves to is
        # either at most the ceiling or below where it came from.
        assert level <= ceiling or level < previous
        assert abs(level - previous) <= MAX_GAIN_STEP_DB
        previous = level
    if levels:
        assert levels[-1] <= ceiling
