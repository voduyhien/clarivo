"""Command-line runs on the simulated bench, with a scripted operator."""

from pathlib import Path

import pytest

from bench.__main__ import EXIT_ABORTED, EXIT_OK, main
from tests.bench_fixtures import EXAMPLE, ScriptedOperator


def _config_file(tmp_path: Path) -> Path:
    """The example with a 1 s sweep and 1 s tail, writing into ``tmp_path``."""
    text = EXAMPLE.read_text(encoding="utf-8")
    text = text.replace("duration_s = 5.0", "duration_s = 1.0")
    text = text.replace("tail_s = 3.0", "tail_s = 1.0")
    text = text.replace('output_dir = "~/ClarivoBench"', f'output_dir = "{tmp_path.as_posix()}"')
    path = tmp_path / "bench.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_survey_runs_end_to_end_and_writes_a_report(tmp_path: Path) -> None:
    # 5 scenarios x 2 zones, one confirmation each.
    operator = ScriptedOperator(answers=[True] * 10)
    code = main(
        ["survey", "--config", str(_config_file(tmp_path)), "--simulate"], operator=operator
    )
    assert code == EXIT_OK
    (run_dir,) = [p for p in tmp_path.iterdir() if p.is_dir()]
    assert run_dir.name.endswith("-survey-sim")
    report = (run_dir / "report.md").read_text(encoding="utf-8")
    assert "Khảo sát MXA920" in report
    for name in ("ref", "intellimix_on", "people_walking", "door_open", "level_minus_10"):
        assert f"`{name}`" in report
        assert (run_dir / name / "Z1_run1.npz").exists()
    assert (run_dir / "survey.json").exists()


def test_measure_h_runs_end_to_end(tmp_path: Path) -> None:
    operator = ScriptedOperator(answers=[True, True])
    code = main(
        ["measure-h", "--config", str(_config_file(tmp_path)), "--simulate"], operator=operator
    )
    assert code == EXIT_OK


def test_declining_the_first_play_aborts(tmp_path: Path) -> None:
    operator = ScriptedOperator(answers=[False])
    code = main(
        ["survey", "--config", str(_config_file(tmp_path)), "--simulate"], operator=operator
    )
    assert code == EXIT_ABORTED


def test_survey_report_rebuilds_the_same_report(tmp_path: Path) -> None:
    config = _config_file(tmp_path)
    main(
        ["survey", "--config", str(config), "--simulate"],
        operator=ScriptedOperator(answers=[True] * 10),
    )
    (run_dir,) = [p for p in tmp_path.iterdir() if p.is_dir()]
    live = (run_dir / "report.md").read_text(encoding="utf-8")
    (run_dir / "report.md").unlink()
    code = main(["survey-report", "--dir", str(run_dir)], operator=ScriptedOperator(answers=[]))
    assert code == EXIT_OK
    assert (run_dir / "report.md").read_text(encoding="utf-8") == live


def test_survey_report_of_an_empty_directory_aborts(tmp_path: Path) -> None:
    code = main(["survey-report", "--dir", str(tmp_path)], operator=ScriptedOperator(answers=[]))
    assert code == EXIT_ABORTED


def test_missing_arguments_are_refused(tmp_path: Path) -> None:
    for argv in (["survey"], ["survey-report"]):
        with pytest.raises(SystemExit):
            main(argv, operator=ScriptedOperator(answers=[]))


def test_survey_report_with_inconsistent_files_aborts_cleanly(tmp_path: Path) -> None:
    config = _config_file(tmp_path)
    main(
        ["survey", "--config", str(config), "--simulate"],
        operator=ScriptedOperator(answers=[True] * 10),
    )
    (run_dir,) = [p for p in tmp_path.iterdir() if p.is_dir()]
    (run_dir / "survey.json").write_text("{}", encoding="utf-8")
    operator = ScriptedOperator(answers=[])
    code = main(["survey-report", "--dir", str(run_dir)], operator=operator)
    assert code == EXIT_ABORTED
    assert any("Không dựng được" in line for line in operator.lines)


def test_scarlett_profile_runs_the_survey_end_to_end(tmp_path: Path) -> None:
    # One zone and one lobe: the smallest H (1 x 1) the analysis must handle.
    scarlett = EXAMPLE.with_name("bench.scarlett.example.toml")
    text = scarlett.read_text(encoding="utf-8")
    text = text.replace("duration_s = 5.0", "duration_s = 1.0").replace(
        "tail_s = 3.0", "tail_s = 1.0"
    )
    text = text.replace('output_dir = "~/ClarivoBench"', f'output_dir = "{tmp_path.as_posix()}"')
    config = tmp_path / "scarlett.toml"
    config.write_text(text, encoding="utf-8")
    code = main(
        ["survey", "--config", str(config), "--simulate"],
        operator=ScriptedOperator(answers=[True] * 4),  # 4 scenarios x 1 zone
    )
    assert code == EXIT_OK
    (run_dir,) = [p for p in tmp_path.iterdir() if p.is_dir()]
    assert "`people_walking`" in (run_dir / "report.md").read_text(encoding="utf-8")
