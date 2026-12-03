"""Unit tests for the gain ramp planner (task 1.0, CLAUDE.md §6: no step > 3 dB)."""

import math

import pytest

from clarivo.application.errors import InvalidLevelError
from clarivo.application.safety import MAX_GAIN_STEP_DB, MAX_RAMP_SPAN_DB, plan_ramp


def _steps(start_db: float, levels: tuple[float, ...]) -> list[float]:
    previous = (start_db, *levels[:-1])
    return [abs(b - a) for a, b in zip(previous, levels, strict=True)]


class TestPlanRamp:
    def test_max_step_is_3_db(self) -> None:
        assert MAX_GAIN_STEP_DB == 3.0

    def test_no_change_gives_empty_plan(self) -> None:
        assert plan_ramp(-20.0, -20.0) == ()

    def test_exactly_one_max_step_is_a_single_step(self) -> None:
        assert plan_ramp(-20.0, -17.0) == (-17.0,)

    def test_small_change_is_a_single_step(self) -> None:
        assert plan_ramp(-20.0, -19.0) == (-19.0,)

    def test_just_over_max_step_is_split_into_two_equal_steps(self) -> None:
        levels = plan_ramp(-20.0, -16.99)

        assert len(levels) == 2
        # Two equal steps of 1.505 dB; one subtraction/division rounds by far less than 1e-12 dB.
        assert levels[0] == pytest.approx(-18.495, abs=1e-12)
        assert levels[-1] == -16.99

    def test_decrease_is_ramped_too(self) -> None:
        levels = plan_ramp(-10.0, -20.0)

        assert len(levels) == 4
        assert all(step <= MAX_GAIN_STEP_DB for step in _steps(-10.0, levels))
        assert levels == tuple(sorted(levels, reverse=True))
        assert levels[-1] == -20.0

    def test_ramp_up_from_silence_floor(self) -> None:
        levels = plan_ramp(-100.0, -20.0)

        # 80 dB / 3 dB = 26.7 -> 27 steps.
        assert len(levels) == 27
        assert all(step <= MAX_GAIN_STEP_DB for step in _steps(-100.0, levels))
        assert levels[-1] == -20.0

    def test_rounding_never_pushes_a_step_over_the_limit(self) -> None:
        # Found by a random search: delta is a hair over 57 dB (19 x 3 dB), and the even split's
        # intermediate levels round so that one step is 3 dB + 1 ulp. The planner adds a step.
        start, target = -93.04846214691527, -36.04846214691528

        levels = plan_ramp(start, target)

        assert all(step <= MAX_GAIN_STEP_DB for step in _steps(start, levels))
        assert levels[-1] == target
        minimal = math.ceil(abs(target - start) / MAX_GAIN_STEP_DB)
        assert len(levels) in {minimal, minimal + 1}

    @pytest.mark.parametrize(
        ("start", "target"), [(math.nan, -20.0), (-20.0, math.inf), (-math.inf, -20.0)]
    )
    def test_non_finite_levels_are_rejected(self, start: float, target: float) -> None:
        with pytest.raises(InvalidLevelError):
            plan_ramp(start, target)

    def test_span_at_limit_is_planned(self) -> None:
        levels = plan_ramp(0.0, MAX_RAMP_SPAN_DB)
        assert levels[-1] == MAX_RAMP_SPAN_DB

    @pytest.mark.parametrize(
        ("start", "target"),
        # Just over the limit, a huge but finite span, and one whose difference overflows to inf.
        [(0.0, MAX_RAMP_SPAN_DB + 0.001), (0.0, 3e6), (-1e308, 1e308)],
    )
    def test_span_above_limit_is_rejected(self, start: float, target: float) -> None:
        with pytest.raises(InvalidLevelError, match="span"):
            plan_ramp(start, target)
