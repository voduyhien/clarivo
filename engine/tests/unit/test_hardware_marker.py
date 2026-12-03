"""The root conftest must mark every test under tests/hardware/ as ``hardware`` (CLAUDE.md §5, §6).

This is a safety net: a bench test that forgets ``@pytest.mark.hardware`` must still never run in
the CI selection ``-m "not hardware"``, because it could drive real loudspeakers.
"""

from pathlib import Path

import pytest

ROOT_CONFTEST_PATH = Path(__file__).resolve().parents[1] / "conftest.py"

UNMARKED_BENCH_TEST = """
def test_forgot_the_hardware_marker():
    pass
"""


@pytest.fixture
def project_with_unmarked_bench_test(pytester: pytest.Pytester) -> pytest.Pytester:
    pytester.makeconftest(ROOT_CONFTEST_PATH.read_text(encoding="utf-8"))
    pytester.makeini("[pytest]\nmarkers =\n    hardware: needs real hardware\n")
    bench_dir = pytester.mkdir("hardware")
    (bench_dir / "test_bench.py").write_text(UNMARKED_BENCH_TEST, encoding="utf-8")
    (pytester.path / "test_pure.py").write_text("def test_pure():\n    pass\n", encoding="utf-8")
    return pytester


def test_ci_selection_deselects_unmarked_bench_test(
    project_with_unmarked_bench_test: pytest.Pytester,
) -> None:
    result = project_with_unmarked_bench_test.runpytest("-m", "not hardware")

    result.assert_outcomes(passed=1, deselected=1)


def test_hardware_selection_runs_only_bench_test(
    project_with_unmarked_bench_test: pytest.Pytester,
) -> None:
    result = project_with_unmarked_bench_test.runpytest("-m", "hardware")

    result.assert_outcomes(passed=1, deselected=1)
