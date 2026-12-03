"""Property tests for the gain ramp planner (task 1.0, CLAUDE.md §6).

The step bound is checked strictly (``<= 3.0``, no tolerance): the planner itself guarantees it
even under floating-point rounding.
"""

import math

from hypothesis import given
from hypothesis import strategies as st

from clarivo.application.safety import (
    FULL_SCALE_DBFS,
    MAX_GAIN_STEP_DB,
    SILENCE_FLOOR_DBFS,
    plan_ramp,
)

levels_dbfs = st.floats(
    min_value=SILENCE_FLOOR_DBFS,
    max_value=FULL_SCALE_DBFS,
    allow_nan=False,
    allow_infinity=False,
)


@given(start=levels_dbfs, target=levels_dbfs)
def test_no_step_is_ever_larger_than_3_db(start: float, target: float) -> None:
    levels = plan_ramp(start, target)

    previous = start
    for level in levels:
        assert abs(level - previous) <= MAX_GAIN_STEP_DB
        previous = level


@given(start=levels_dbfs, target=levels_dbfs)
def test_plan_ends_exactly_at_target(start: float, target: float) -> None:
    levels = plan_ramp(start, target)

    if start == target:
        assert levels == ()
    else:
        assert levels[-1] == target


@given(start=levels_dbfs, target=levels_dbfs)
def test_plan_is_monotonic_and_stays_between_start_and_target(start: float, target: float) -> None:
    levels = plan_ramp(start, target)

    low, high = min(start, target), max(start, target)
    assert all(low <= level <= high for level in levels)
    assert list(levels) == sorted(levels, reverse=target < start)


@given(start=levels_dbfs, target=levels_dbfs)
def test_number_of_steps_is_minimal(start: float, target: float) -> None:
    levels = plan_ramp(start, target)

    minimal = math.ceil(abs(target - start) / MAX_GAIN_STEP_DB)
    # One extra step is allowed when rounding pushes an even split just over 3 dB.
    assert minimal <= len(levels) <= minimal + 1
