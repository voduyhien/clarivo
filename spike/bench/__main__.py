"""Command line: ``uv run --project ../engine python -m bench <command> --config <file>``.

Run from ``spike/``. Commands: ``measure-h`` (H and S at the M23, every zone),
``measure-g`` (electrical G test path), ``survey`` (MXA920 survey, task 1.4) and
``survey-report --dir <survey directory>`` (rebuild a survey's report from its files, no sound)
and ``ringout`` (task 1.5; simulated loop only until the TTP commands are VERIFIED).
``--simulate`` replaces the DVS by the simulated bench, so the whole flow can be tried without
hardware. ``ringout --scarlett`` rings out a software loop on the Scarlett dry-run bench
(``bench.scarlett_loop``; real sound, not gate evidence).
"""

from __future__ import annotations

import argparse
import dataclasses
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Final

import numpy as np

from bench.config import BenchConfig, ConfigError, RingoutSettings, load_config
from bench.console import ConsoleOperator, Operator, safe_state_banner, software_loop_banner
from bench.devices import DuplexDevice, EmergencyStoppedError, RecordingError
from bench.dvs_io import DvsDevice
from bench.loop_sim import SimulatedLoop
from bench.measure_g import g_report, measure_g
from bench.measure_h import measure_h
from bench.report import h_report
from bench.ringout import PREDICTION_FREQ_STEP_HZ, RingoutResult, h_matrix, run_ringouts
from bench.ringout_report import RingoutBench, ringout_report, save_results
from bench.runs_io import SurveyFilesError, load_survey
from bench.scarlett_loop import LoopError, ScarlettLoop, measure_loop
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
_MS_PER_S: Final = 1e3


def main(argv: list[str] | None = None, *, operator: Operator | None = None) -> int:
    """Parse the command line and run one bench command.

    Args:
        argv: Arguments (default: the process's).
        operator: The person at the bench (default: this terminal); tests pass a scripted one.
    """
    parser = argparse.ArgumentParser(prog="bench", description="Phase 1 bench measurements")
    parser.add_argument(
        "command", choices=["measure-h", "measure-g", "survey", "survey-report", "ringout"]
    )
    parser.add_argument("--config", type=Path, help="bench TOML file (measuring commands)")
    parser.add_argument("--dir", type=Path, help="survey directory (survey-report)")
    rigs = parser.add_mutually_exclusive_group()
    rigs.add_argument("--simulate", action="store_true", help="use the simulated bench")
    rigs.add_argument(
        "--scarlett", action="store_true", help="ringout: software loop on the Scarlett bench"
    )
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
    suffix = "-sim" if args.simulate else "-scarlett" if args.scarlett else ""
    out_dir = config.output_dir / f"{started:%Y%m%d-%H%M%S}-{args.command}{suffix}"
    if args.scarlett and args.command != "ringout":
        parser.error("--scarlett is for ringout only")
    if args.command == "ringout":
        return _ringout(
            config,
            simulate=args.simulate,
            scarlett=args.scarlett,
            seed=args.seed,
            operator=operator,
            guard=guard,
            out_dir=out_dir,
            started=started,
        )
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
    return _finish(report, path=out_dir / "report.md", operator=operator)


def _finish(report: str | None, *, path: Path, operator: Operator) -> int:
    """Write and show the report; EXIT_ABORTED if there is none (the operator declined)."""
    if report is None:
        return EXIT_ABORTED
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report, encoding="utf-8")
    operator.say(report)
    operator.say(f"Dữ liệu và báo cáo: {path.parent}")
    return EXIT_OK


def _ringout(
    config: BenchConfig,
    *,
    simulate: bool,
    scarlett: bool,
    seed: int,
    operator: Operator,
    guard: SafetyGuard,
    out_dir: Path,
    started: datetime,
) -> int:
    """Ring out the simulated or Scarlett loop (task 1.5) and write ``validation-<date>.md``."""
    if scarlett:
        return _ringout_scarlett(
            config, operator=operator, guard=guard, out_dir=out_dir, started=started
        )
    if not simulate:
        operator.say(
            "ringout trên Tesira thật cần các lệnh TTP nhóm A và G đã VERIFIED và kết nối TTP an "
            "toàn (task 1.5). Hiện chỉ chạy được với --simulate."
        )
        return EXIT_ABORTED
    if config.ringout is None:
        operator.say("Cấu hình không có mục [ringout].")
        return EXIT_ABORTED
    settings = config.ringout
    rig = SimulatedLoop.from_config(config, common_latency_ms=settings.common_latency_ms, seed=seed)
    lobes = tuple(lobe.name for lobe in config.lobes)
    low, high = settings.band_hz
    freqs = np.arange(low, high + PREDICTION_FREQ_STEP_HZ, PREDICTION_FREQ_STEP_HZ)
    h = h_matrix(rig.room_response(freqs), freqs_hz=freqs, lobes=lobes, zones=config.zones)
    try:
        results = run_ringouts(
            settings, h=h, lobes=lobes, zones=config.zones, rig=rig, operator=operator, guard=guard
        )
    except (EmergencyStoppedError, KeyboardInterrupt):
        guard.trip("E-STOP or Ctrl+C")
        operator.say(safe_state_banner("ringout", reason="E-STOP"))
        return EXIT_ESTOP
    except Exception as exc:
        # CLAUDE.md §6: the ring-out has muted CL_Master; trip, show the safe state, re-raise.
        guard.trip(f"error: {exc!r}")
        operator.say(safe_state_banner("ringout", reason=f"LỖI: {exc}"))
        raise
    if not results:
        return EXIT_ABORTED
    save_results(results, out_dir=out_dir)
    return _finish(
        ringout_report(
            results, started=started, bench=RingoutBench.SIMULATED, step_db=settings.step_db
        ),
        path=out_dir / f"validation-{started:%Y%m%d}.md",
        operator=operator,
    )


def _ringout_scarlett(
    config: BenchConfig,
    *,
    operator: Operator,
    guard: SafetyGuard,
    out_dir: Path,
    started: datetime,
) -> int:
    """Measure H and the round trip, then ring out the software loop on the Scarlett."""
    if config.ringout is None:
        operator.say("Cấu hình không có mục [ringout].")
        return EXIT_ABORTED
    try:
        rig = ScarlettLoop(config, guard=guard)
    except LoopError as exc:
        operator.say(f"Không chạy được vòng Scarlett: {exc}")
        return EXIT_ABORTED
    operator.wait(
        "Vòng Scarlett: giữ nguyên núm Monitor, volume loa và gain mic như lúc đo H; mic L1 và "
        "loa ở chỗ cố định. Vòng chạy trong phần mềm: E-STOP (Enter) làm loa im ở block kế "
        "tiếp. Nếu loa vẫn kêu, vặn nhỏ núm Monitor."
    )
    try:
        with rig:
            session = _scarlett_session(
                config,
                config.ringout,
                rig=rig,
                operator=operator,
                guard=guard,
                out_dir=out_dir,
                started=started,
            )
    except (EmergencyStoppedError, KeyboardInterrupt):
        guard.trip("E-STOP or Ctrl+C")
        operator.say(software_loop_banner(reason=f"E-STOP ({guard.trip_reason})"))
        return EXIT_ESTOP
    except (LoopError, RecordingError) as exc:
        guard.trip(f"error: {exc!r}")
        operator.say(software_loop_banner(reason=f"LỖI: {exc}"))
        return EXIT_ABORTED
    except Exception as exc:
        # CLAUDE.md §6: the stream was muted and closed on the way out; show it and re-raise.
        guard.trip(f"error: {exc!r}")
        operator.say(software_loop_banner(reason=f"LỖI: {exc}"))
        raise
    if session is None or not session[0]:
        return EXIT_ABORTED
    results, step_db, round_trip = session
    save_results(results, out_dir=out_dir)
    return _finish(
        ringout_report(
            results,
            started=started,
            bench=RingoutBench.SCARLETT,
            step_db=step_db,
            notes=(round_trip,),
        ),
        path=out_dir / f"validation-{started:%Y%m%d}.md",
        operator=operator,
    )


def _scarlett_session(
    config: BenchConfig,
    ringout: RingoutSettings,
    *,
    rig: ScarlettLoop,
    operator: Operator,
    guard: SafetyGuard,
    out_dir: Path,
    started: datetime,
) -> tuple[tuple[RingoutResult, ...], float, str] | None:
    """On the open stream: measure H and the round trip, then ring out.

    Returns:
        The ring-outs, the CL_Master step and a note on the round trip; None if the operator
        declined the measurement.
    """
    measured = measure_loop(
        config, rig=rig, operator=operator, guard=guard, out_dir=out_dir, started=started
    )
    if measured is None:
        return None
    # The round trip plays the role of B17's common latency: everything between the output
    # and input sample indices that is not acoustic.
    settings = dataclasses.replace(ringout, common_latency_ms=measured.round_trip_s * _MS_PER_S)
    low, high = settings.band_hz
    band = (measured.freqs_hz >= low) & (measured.freqs_hz <= high)
    lobes = tuple(lobe.name for lobe in config.lobes)
    h = h_matrix(
        measured.h[band], freqs_hz=measured.freqs_hz[band], lobes=lobes, zones=config.zones
    )
    round_trip = (
        "Trễ khứ hồi Scarlett (loopback, đo trong cùng stream): "
        f"{measured.round_trip_s * _MS_PER_S:.2f} ms; dùng làm `common_latency_ms` của G."
    )
    operator.say(round_trip)
    results = run_ringouts(
        settings, h=h, lobes=lobes, zones=config.zones, rig=rig, operator=operator, guard=guard
    )
    return results, settings.step_db, round_trip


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
