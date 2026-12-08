"""Command line: ``uv run --project ../engine python -m bench <command> --config <file>``.

Run from ``spike/``. Commands: ``measure-h`` (H and S at the M23, every zone),
``measure-g`` (electrical G test path), ``survey`` (MXA920 survey, task 1.4) and
``survey-report --dir <survey directory>`` (rebuild a survey's report from its files, no sound).
``--simulate`` replaces the DVS by the simulated bench, so the whole flow can be tried without
hardware.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Final

from bench.config import BenchConfig, ConfigError, load_config
from bench.console import ConsoleOperator, Operator, safe_state_banner
from bench.devices import DuplexDevice, EmergencyStoppedError
from bench.dvs_io import DvsDevice
from bench.measure_g import g_report, measure_g
from bench.measure_h import measure_h
from bench.report import h_report
from bench.runs_io import SurveyFilesError, load_survey
from bench.simulate import DEMO_SURVEY_CONDITIONS, RoomCondition, SimulatedBench
from bench.survey import run_survey
from bench.survey_analysis import SurveyAnalysisError, analyse_survey, scenario_runs
from bench.survey_report import survey_report
from clarivo.application import SafetyGuard
from clarivo.application.errors import SafetyError
from clarivo.dsp.errors import DspError

# Exit codes: 0 done, 1 declined or invalid input, 2 E-STOP.
EXIT_OK: Final = 0
EXIT_ABORTED: Final = 1
EXIT_ESTOP: Final = 2


def main(argv: list[str] | None = None, *, operator: Operator | None = None) -> int:
    """Parse the command line and run one bench command.

    Args:
        argv: Arguments (default: the process's).
        operator: The person at the bench (default: this terminal); tests pass a scripted one.
    """
    parser = argparse.ArgumentParser(prog="bench", description="Phase 1 bench measurements")
    parser.add_argument("command", choices=["measure-h", "measure-g", "survey", "survey-report"])
    parser.add_argument("--config", type=Path, help="bench TOML file (measuring commands)")
    parser.add_argument("--dir", type=Path, help="survey directory (survey-report)")
    parser.add_argument("--simulate", action="store_true", help="use the simulated bench")
    parser.add_argument("--seed", type=int, default=0, help="noise seed of the simulation")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    operator = operator or ConsoleOperator()
    if args.command == "survey-report":
        if args.dir is None:
            parser.error("survey-report needs --dir")
        return _rebuild_survey_report(args.dir, operator=operator)
    if args.config is None:
        parser.error(f"{args.command} needs --config")
    guard = SafetyGuard()
    try:
        config = load_config(args.config, guard=guard)
    except (ConfigError, SafetyError) as exc:
        operator.say(f"Cấu hình không hợp lệ: {exc}")
        return EXIT_ABORTED
    started = datetime.now().astimezone()
    suffix = "-sim" if args.simulate else ""
    out_dir = config.output_dir / f"{started:%Y%m%d-%H%M%S}-{args.command}{suffix}"
    device: DuplexDevice = (
        SimulatedBench(
            config,
            seed=args.seed,
            conditions=_demo_conditions(config) if args.command == "survey" else None,
        )
        if args.simulate
        else DvsDevice(
            name=config.device_name,
            fs_hz=config.fs_hz,
            block_frames=config.block_frames,
            dante_latency_s=config.dante_latency_s,
        )
    )
    try:
        report = _run(
            args.command,
            config,
            device=device,
            operator=operator,
            guard=guard,
            out_dir=out_dir,
            started=started,
        )
    except (EmergencyStoppedError, KeyboardInterrupt):
        guard.trip("E-STOP or Ctrl+C")
        operator.say(safe_state_banner(args.command, reason="E-STOP"))
        return EXIT_ESTOP
    except ConfigError as exc:
        operator.say(f"Cấu hình không hợp lệ: {exc}")
        return EXIT_ABORTED
    except Exception as exc:
        # CLAUDE.md §6: on an unhandled error the stimulus stops and Tesira returns to a safe
        # state. The error is shown and re-raised, never swallowed.
        guard.trip(f"error: {exc!r}")
        operator.say(safe_state_banner(args.command, reason=f"LỖI: {exc}"))
        raise
    if report is None:
        return EXIT_ABORTED
    (out_dir / "report.md").write_text(report, encoding="utf-8")
    operator.say(report)
    operator.say(f"Dữ liệu và báo cáo: {out_dir}")
    return EXIT_OK


def _demo_conditions(config: BenchConfig) -> dict[str, RoomCondition]:
    """The illustrative room changes for the scenarios this configuration actually has."""
    names = {scenario.name for scenario in config.survey or ()}
    return {name: c for name, c in DEMO_SURVEY_CONDITIONS.items() if name in names}


def _rebuild_survey_report(survey_dir: Path, *, operator: Operator) -> int:
    """Rebuild ``report.md`` of a stored survey; plays nothing."""
    try:
        stored = load_survey(survey_dir)
        analysis = analyse_survey(stored.runs, band_hz=stored.report_band_hz)
    except (SurveyFilesError, SurveyAnalysisError, DspError) as exc:
        operator.say(f"Không dựng được báo cáo khảo sát: {exc}")
        return EXIT_ABORTED
    report = survey_report(analysis, started=stored.started)
    (survey_dir / "report.md").write_text(report, encoding="utf-8")
    operator.say(report)
    if stored.incomplete:
        operator.say(f"Bỏ qua các kịch bản chưa đo xong: {', '.join(stored.incomplete)}")
    operator.say(f"Báo cáo: {survey_dir / 'report.md'}")
    return EXIT_OK


def _run(
    command: str,
    config: BenchConfig,
    *,
    device: DuplexDevice,
    operator: Operator,
    guard: SafetyGuard,
    out_dir: Path,
    started: datetime,
) -> str | None:
    """Run one command and return its report, or None if the operator declined."""
    if command == "survey":
        results = run_survey(
            config, device=device, operator=operator, guard=guard, out_dir=out_dir, started=started
        )
        if not results:
            return None
        analysis = analyse_survey(
            [scenario_runs(r.scenario, r.zones) for r in results], band_hz=config.report_band_hz
        )
        return survey_report(analysis, started=started)
    if command == "measure-g":
        g_result = measure_g(
            config, device=device, operator=operator, guard=guard, out_dir=out_dir, started=started
        )
        if g_result is None or config.g_test is None:
            return None
        return g_report(g_result, settings=config.g_test, started=started)
    h_results = measure_h(
        config, device=device, operator=operator, guard=guard, out_dir=out_dir, started=started
    )
    if h_results is None:
        return None
    return h_report(h_results, config=config, started=started)


if __name__ == "__main__":
    sys.exit(main())
