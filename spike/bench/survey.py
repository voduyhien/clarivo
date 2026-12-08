"""``survey``: H of every zone under each MXA920 survey scenario (task 1.4).

The operator sets up each scenario by hand (IntelliMix on, people walking, door open, ...), then
the scenario runs ``measure_zones`` at its level and repeat count into ``<out_dir>/<scenario>/``.
Nothing is sent to the MXA920 or Tesira: their commands are not VERIFIED yet. The scenario list
is written to ``survey.json`` first, so ``survey-report`` can rebuild the report from the files.
"""

from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final

from bench.config import BenchConfig, ConfigError, SurveyScenario
from bench.console import Operator
from bench.devices import DuplexDevice
from bench.measure_h import ZoneResult, measure_zones
from clarivo.application import SafetyGuard

SURVEY_FILE: Final = "survey.json"


@dataclass(frozen=True, slots=True)
class ScenarioResult:
    """The runs of every zone under one scenario."""

    scenario: SurveyScenario
    zones: tuple[ZoneResult, ...]


def run_survey(
    config: BenchConfig,
    *,
    device: DuplexDevice,
    operator: Operator,
    guard: SafetyGuard,
    out_dir: Path,
    started: datetime,
) -> tuple[ScenarioResult, ...]:
    """Measure every scenario in order; stop at the first one the operator declines.

    Args:
        config: Bench configuration with a ``[survey]`` section.
        device: Real or simulated full-duplex device.
        operator: The person at the bench.
        guard: Session safety guard; every stimulus goes through it.
        out_dir: Directory of the survey; one subdirectory per scenario.
        started: Time stamp for the metadata.

    Returns:
        The scenarios measured completely, in order (possibly none).

    Raises:
        ConfigError: If the configuration has no survey.
        EmergencyStoppedError: If the E-STOP stopped a stimulus.
    """
    if config.survey is None:
        msg = "survey needs [[survey.scenario]] tables in the configuration"
        raise ConfigError(msg)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / SURVEY_FILE).write_text(
        json.dumps(
            {
                "started": started.isoformat(timespec="seconds"),
                "report_band_hz": list(config.report_band_hz),
                "zones": list(config.zones),
                "scenarios": [dataclasses.asdict(s) for s in config.survey],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    operator.say(
        f"Khảo sát MXA920: {len(config.survey)} kịch bản x {len(config.zones)} zone. "
        f"Kịch bản đầu tiên ({config.survey[0].name}) là tham chiếu. "
        "E-STOP: nhấn Enter bất cứ lúc nào khi đang phát."
    )
    operator.wait(
        "Trên Tesira: mute CL_Master (tắt voice lift), bỏ chọn mọi đầu ra của CL_MeasRouter, "
        f"gain CL_MeasIn = {config.meas_in_gain_db:.1f} dB. Giữ nguyên gain MXA920 và vị trí "
        "lobe trong suốt khảo sát."
    )
    results = []
    for number, scenario in enumerate(config.survey, start=1):
        operator.wait(
            f"Kịch bản {number}/{len(config.survey)} [{scenario.name}]: {scenario.instruction}"
        )
        zones = measure_zones(
            config,
            level_dbfs=scenario.level_dbfs,
            n_repeats=scenario.n_repeats,
            scenario=scenario.name,
            device=device,
            operator=operator,
            guard=guard,
            out_dir=out_dir / scenario.name,
            started=started,
        )
        if zones is None:
            operator.say("Dừng khảo sát; báo cáo chỉ gồm các kịch bản đã đo xong.")
            break
        results.append(ScenarioResult(scenario=scenario, zones=zones))
    operator.wait("Trả MXA920 về cấu hình voice lift: IntelliMix tắt/bypass trên mọi lobe.")
    return tuple(results)
