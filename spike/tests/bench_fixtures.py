"""Shared test helpers: a short bench configuration and a scripted operator."""

import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from bench.config import BenchConfig, parse_config
from clarivo.application import SafetyGuard

EXAMPLE = Path(__file__).resolve().parents[1] / "bench.example.toml"


def short_config(guard: SafetyGuard, out_dir: Path, **sweep: float) -> BenchConfig:
    """The example configuration with a 1 s sweep and 1 s tail, so tests run fast."""
    with EXAMPLE.open("rb") as f:
        data: dict[str, Any] = tomllib.load(f)
    data["sweep"].update({"duration_s": 1.0, "tail_s": 1.0, **sweep})
    data["measurement"]["output_dir"] = str(out_dir)
    return parse_config(data, guard=guard)


class UnexpectedConfirmationError(AssertionError):
    """A script asked for a confirmation the test did not plan: possibly an unasked play."""


class ScriptedOperator:
    """Answers confirmations from a script and records what it was told.

    Fail-safe: a confirmation beyond the scripted answers raises, so an extra play cannot slip
    through a test.
    """

    def __init__(self, *, answers: list[bool], estop_after_polls: int = -1) -> None:
        self._answers: Iterator[bool] = iter(answers)
        self._estop_after = estop_after_polls
        self._polls = 0
        self.lines: list[str] = []
        self.questions: list[str] = []

    def say(self, text: str) -> None:
        self.lines.append(text)

    def wait(self, instruction: str) -> None:
        self.lines.append(instruction)

    def confirm(self, question: str) -> bool:
        self.questions.append(question)
        try:
            return next(self._answers)
        except StopIteration:
            raise UnexpectedConfirmationError(question) from None

    def poll_estop(self) -> bool:
        self._polls += 1
        return self._polls == self._estop_after
