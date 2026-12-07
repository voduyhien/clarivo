"""Bench configuration (TOML) for the task 1.3 measurement scripts.

Channel numbers in the file are 1-based DVS channels as Dante Controller shows them; inside the
code they are zero-based. Levels are authorised by the SafetyGuard when the file is loaded, so a
configuration above a ceiling is refused before anything plays.
"""

from __future__ import annotations

import math
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from bench.analysis import linear_ir_length
from clarivo.application import OutputPath, SafetyGuard
from clarivo.application.safety import MAX_GAIN_STEP_DB
from clarivo.dsp.errors import DspError
from clarivo.dsp.sweep import ExponentialSweep

# Dante Virtual Soundcard has at most 64 channels per direction, and one measurement records
# lobes + loopback + M23 (docs/spec/tesira-template.md §1).
MAX_DVS_CHANNELS: Final = 64
# Repeatability needs at least two runs; the phase file asks for three.
MIN_REPEATS: Final = 2
# Largest total gain of the voice-lift branch during the G test (input + crosspoint + master +
# zone level); decision task-1.3 Q8 (docs/decisions/2026-12-04-task-1.3-open-questions.md).
# The G test plays through the zone's loudspeakers with CL_Master open; 0 dB keeps the Tesira
# side from raising the DVS level the guard allowed.
MAX_G_TEST_BRANCH_GAIN_DB: Final = 0.0
_MS_PER_S: Final = 1e3
# PENDING-DECISION(task-1.5, Q4): the ring-out never raises CL_Master more than this above the
# predicted threshold; beyond +2 dB the gate has already failed.
MAX_RINGOUT_OVERSHOOT_DB: Final = 4.0
# PENDING-DECISION(task-1.5, Q4): absolute ceiling of CL_Master during a ring-out, whatever the
# prediction says (a wrong H could put master* anywhere); +12 dB is the top of a Tesira level
# control.
MAX_RINGOUT_MASTER_DB: Final = 12.0
# A crosspoint left out of a G configuration (TOML has no null).
CROSSPOINT_OFF: Final = "off"
# A scenario name names a directory and is joined to the zone in the device route with "@".
SCENARIO_NAME: Final = re.compile(r"[A-Za-z0-9_-]+")


class ConfigError(ValueError):
    """The bench configuration is invalid."""


@dataclass(frozen=True, slots=True)
class LobeChannel:
    """One MXA920 lobe and the zero-based DVS input that records it."""

    name: str
    input: int


@dataclass(frozen=True, slots=True)
class GTestSettings:
    """DSP settings copied by hand from Tesira for the electrical G test (B17).

    ``mxa_dante_latency_ms`` is the receive latency of the MXA920 -> Tesira Dante flow as set in
    Dante Controller (decision task-1.3 Q7); it completes ``common_latency_ms``.
    """

    lobe: str
    zone: str
    input_gain_db: float
    crosspoint_level_db: float
    crosspoint_delays_ms: tuple[float, ...]
    master_db: float
    zone_level_db: float
    compare_band_hz: tuple[float, float]
    mxa_dante_latency_ms: float

    @property
    def branch_gain_db(self) -> float:
        """Total gain of the tested branch: input + crosspoint + master + zone level."""
        return self.input_gain_db + self.crosspoint_level_db + self.master_db + self.zone_level_db


@dataclass(frozen=True, slots=True)
class SurveyScenario:
    """One condition of the MXA920 survey (task 1.4), set by hand before its measurements.

    Attributes:
        name: Plain word; names the scenario's directory.
        instruction: What the operator sets up (Vietnamese), shown before the measurements.
        level_dbfs: Peak stimulus level, ``zone_stimulus_dbfs`` plus a non-positive offset,
            authorised by the guard.
        n_repeats: Runs per zone.
        in_budget: The scenario counts towards the uncertainty budget.
    """

    name: str
    instruction: str
    level_dbfs: float
    n_repeats: int
    in_budget: bool


@dataclass(frozen=True, slots=True)
class GConfiguration:
    """One DSP matrix setting for the ring-out, at CL_Master = 0 dB (task 1.5).

    Attributes:
        name: Plain word; names the configuration in the report.
        crosspoints: ``(zone, lobe) -> (level_db, delay_ms)`` of every active crosspoint.
    """

    name: str
    crosspoints: Mapping[tuple[str, str], tuple[float, float]]


@dataclass(frozen=True, slots=True)
class RingoutSettings:
    """The ring-out procedure (task 1.5); see ``bench.ringout``.

    Attributes:
        configs: G configurations to ring out, in order.
        common_latency_ms: Dante receive + Tesira processing latency inside G (B17).
        band_hz: Band where the loop may ring; prediction and detector band.
        start_offset_db: First CL_Master level, this far under the predicted threshold.
        step_db: CL_Master step, at most the SafetyGuard's ramp step.
        dwell_s: Time at each step while the detector listens.
        max_overshoot_db: CL_Master never goes above the predicted threshold plus this.
        max_master_db: Absolute ceiling of CL_Master, whatever the prediction.
        n_worst_subsets: Lobe subsets with the lowest predicted threshold rung out besides
            every lobe open and each lobe alone (decision 1.2-N1).
    """

    configs: tuple[GConfiguration, ...]
    common_latency_ms: float
    band_hz: tuple[float, float]
    start_offset_db: float
    step_db: float
    dwell_s: float
    max_overshoot_db: float
    max_master_db: float
    n_worst_subsets: int


@dataclass(frozen=True, slots=True)
class BenchConfig:
    """Everything a bench measurement needs. Channels are zero-based."""

    device_name: str
    fs_hz: float
    block_frames: int
    dante_latency_s: float
    stimulus_output: int
    loopback_input: int
    m23_input: int
    g_tap_input: int | None
    lobes: tuple[LobeChannel, ...]
    zones: tuple[str, ...]
    sweep: ExponentialSweep
    tail_s: float
    zone_stimulus_dbfs: float
    g_test_dbfs: float
    n_repeats: int
    noise_window_s: float
    report_band_hz: tuple[float, float]
    output_dir: Path
    meas_in_gain_db: float
    g_test: GTestSettings | None
    survey: tuple[SurveyScenario, ...] | None = None
    ringout: RingoutSettings | None = None


def load_config(path: Path, *, guard: SafetyGuard) -> BenchConfig:
    """Read and validate a bench configuration file.

    Args:
        path: TOML file.
        guard: Safety guard that authorises the configured levels.

    Returns:
        The validated configuration.

    Raises:
        ConfigError: If the file is invalid.
        LevelAboveCeilingError: If a level is above its ceiling.
    """
    with path.open("rb") as f:
        try:
            data = tomllib.load(f)
        except tomllib.TOMLDecodeError as exc:
            msg = f"{path}: {exc}"
            raise ConfigError(msg) from exc
    return parse_config(data, guard=guard)


def parse_config(data: dict[str, Any], *, guard: SafetyGuard) -> BenchConfig:
    """Validate parsed TOML data; see ``load_config``."""
    device = _section(data, "device")
    channels = _section(data, "channels")
    sweep_data = _section(data, "sweep")
    levels = _section(data, "levels")
    measurement = _section(data, "measurement")
    fs_hz = _number(device, "fs_hz")

    lobes = tuple(
        LobeChannel(name=str(name), input=_channel(_section(data, "lobes"), str(name)))
        for name in _section(data, "lobes")
    )
    if not lobes:
        msg = "[lobes] is empty"
        raise ConfigError(msg)
    loopback = _channel(channels, "loopback_input")
    m23 = _channel(channels, "m23_input")
    g_tap = _channel(channels, "g_tap_input") if "g_tap_input" in channels else None
    inputs = [loopback, m23, *(lobe.input for lobe in lobes)]
    if g_tap is not None:
        inputs.append(g_tap)
    if len(set(inputs)) != len(inputs):
        msg = "an input channel is used more than once in [channels] and [lobes]"
        raise ConfigError(msg)
    if len(lobes) + 2 > MAX_DVS_CHANNELS:
        msg = f"{len(lobes)} lobes + loopback + M23 exceed {MAX_DVS_CHANNELS} DVS channels"
        raise ConfigError(msg)

    zones = tuple(str(z) for z in _value(_section(data, "zones"), "names", list))
    if not zones or len(set(zones)) != len(zones):
        msg = "[zones] names must be non-empty and unique"
        raise ConfigError(msg)

    try:
        sweep = ExponentialSweep(
            f_start_hz=_number(sweep_data, "f_start_hz"),
            f_end_hz=_number(sweep_data, "f_end_hz"),
            duration_s=_number(sweep_data, "duration_s"),
            fs_hz=fs_hz,
        )
    except DspError as exc:
        msg = f"invalid [sweep]: {exc}"
        raise ConfigError(msg) from exc

    zone_dbfs = guard.authorise_level(
        OutputPath.ZONE_STIMULUS, _number(levels, "zone_stimulus_dbfs")
    )
    g_test_dbfs = guard.authorise_level(OutputPath.G_TEST, _number(levels, "g_test_dbfs"))

    block_frames = _value(device, "block_frames", int)
    if block_frames <= 0:
        msg = f"block_frames must be > 0, got {block_frames}"
        raise ConfigError(msg)
    sweep_band = (sweep.f_start_hz, sweep.f_end_hz)
    report_band = _band(measurement, "report_band_hz", within=sweep_band)
    tail_s = _positive(sweep_data, "tail_s")
    noise_window_s = _positive(measurement, "noise_window_s")
    _require_noise_window_after_decay(sweep, tail_s=tail_s, noise_window_s=noise_window_s)

    n_repeats = _value(measurement, "n_repeats", int)
    if n_repeats < MIN_REPEATS:
        msg = f"n_repeats must be >= {MIN_REPEATS}, got {n_repeats}"
        raise ConfigError(msg)

    return BenchConfig(
        device_name=_value(device, "name", str),
        fs_hz=fs_hz,
        block_frames=block_frames,
        dante_latency_s=_non_negative(device, "dante_latency_ms") / _MS_PER_S,
        stimulus_output=_channel(channels, "stimulus_output"),
        loopback_input=loopback,
        m23_input=m23,
        g_tap_input=g_tap,
        lobes=lobes,
        zones=zones,
        sweep=sweep,
        tail_s=tail_s,
        zone_stimulus_dbfs=zone_dbfs,
        g_test_dbfs=g_test_dbfs,
        n_repeats=n_repeats,
        noise_window_s=noise_window_s,
        report_band_hz=report_band,
        output_dir=Path(_value(measurement, "output_dir", str)).expanduser(),
        meas_in_gain_db=_number(measurement, "meas_in_gain_db"),
        g_test=_g_test(data, lobes=lobes, zones=zones, sweep_band=sweep_band),
        survey=_survey(data, guard=guard, zone_dbfs=zone_dbfs, default_repeats=n_repeats),
        ringout=_ringout(data, lobes=tuple(lobe.name for lobe in lobes), zones=zones),
    )


def _ringout(
    data: dict[str, Any], *, lobes: tuple[str, ...], zones: tuple[str, ...]
) -> RingoutSettings | None:
    if "ringout" not in data:
        return None
    section = _section(data, "ringout")
    items = _value(section, "config", list)
    if not items or not all(isinstance(item, dict) for item in items):
        msg = "[ringout] needs at least one [[ringout.config]] table"
        raise ConfigError(msg)
    configs = tuple(_g_configuration(item, lobes=lobes, zones=zones) for item in items)
    names = [config.name for config in configs]
    if len(set(names)) != len(names):
        msg = "[[ringout.config]] names must be unique"
        raise ConfigError(msg)
    step_db = _positive(section, "step_db")
    if step_db > MAX_GAIN_STEP_DB:
        msg = f"step_db {step_db:g} dB is above the SafetyGuard ramp step {MAX_GAIN_STEP_DB:g} dB"
        raise ConfigError(msg)
    overshoot_db = _non_negative(section, "max_overshoot_db")
    if overshoot_db > MAX_RINGOUT_OVERSHOOT_DB:
        msg = (
            f"max_overshoot_db {overshoot_db:g} dB is above the limit "
            f"{MAX_RINGOUT_OVERSHOOT_DB:g} dB"
        )
        raise ConfigError(msg)
    max_master_db = _number(section, "max_master_db")
    if max_master_db > MAX_RINGOUT_MASTER_DB:
        msg = f"max_master_db {max_master_db:g} dB is above the limit {MAX_RINGOUT_MASTER_DB:g} dB"
        raise ConfigError(msg)
    n_worst = _value(section, "n_worst_subsets", int)
    if n_worst < 0:
        msg = f"n_worst_subsets must be >= 0, got {n_worst}"
        raise ConfigError(msg)
    low, high = (float(f) for f in _value(section, "band_hz", list))
    if not (math.isfinite(low) and math.isfinite(high) and 0.0 < low < high):
        msg = f"[ringout] band_hz must satisfy 0 < low < high, got {[low, high]!r}"
        raise ConfigError(msg)
    return RingoutSettings(
        configs=configs,
        common_latency_ms=_non_negative(section, "common_latency_ms"),
        band_hz=(low, high),
        start_offset_db=_positive(section, "start_offset_db"),
        step_db=step_db,
        dwell_s=_positive(section, "dwell_s"),
        max_overshoot_db=overshoot_db,
        max_master_db=max_master_db,
        n_worst_subsets=n_worst,
    )


def _g_configuration(
    item: dict[str, Any], *, lobes: tuple[str, ...], zones: tuple[str, ...]
) -> GConfiguration:
    name = _value(item, "name", str)
    if not SCENARIO_NAME.fullmatch(name):
        msg = f"[[ringout.config]] name {name!r} must use only letters, digits, _ and -"
        raise ConfigError(msg)
    levels = _matrix(item, "levels_db", lobes=lobes, zones=zones, name=name)
    delays = (
        _matrix(item, "delays_ms", lobes=lobes, zones=zones, name=name)
        if "delays_ms" in item
        else [[0.0] * len(lobes) for _ in zones]
    )
    crosspoints: dict[tuple[str, str], tuple[float, float]] = {}
    for z, zone in enumerate(zones):
        for k, lobe in enumerate(lobes):
            level = levels[z][k]
            if level == CROSSPOINT_OFF:
                continue
            delay = delays[z][k]
            if not isinstance(delay, float) or delay < 0.0:
                msg = f"ringout config {name!r}: delay of ({zone}, {lobe}) must be >= 0 ms"
                raise ConfigError(msg)
            if not isinstance(level, float):
                msg = f"ringout config {name!r}: level of ({zone}, {lobe}) must be dB or 'off'"
                raise ConfigError(msg)
            crosspoints[(zone, lobe)] = (level, delay)
    if not crosspoints:
        msg = f"ringout config {name!r} has no crosspoint on"
        raise ConfigError(msg)
    return GConfiguration(name=name, crosspoints=crosspoints)


def _matrix(
    item: dict[str, Any],
    key: str,
    *,
    lobes: tuple[str, ...],
    zones: tuple[str, ...],
    name: str,
) -> list[list[float | str]]:
    """A zones x lobes table of numbers (ints become floats) or ``"off"``."""
    rows = _value(item, key, list)
    if len(rows) != len(zones) or not all(
        isinstance(row, list) and len(row) == len(lobes) for row in rows
    ):
        msg = (
            f"ringout config {name!r}: {key} must be a {len(zones)} x {len(lobes)} table "
            "(zones x lobes)"
        )
        raise ConfigError(msg)
    table: list[list[float | str]] = []
    for row in rows:
        cells: list[float | str] = []
        for cell in row:
            if isinstance(cell, str) and cell == CROSSPOINT_OFF:
                cells.append(cell)
            elif isinstance(cell, int | float) and not isinstance(cell, bool):
                if not math.isfinite(cell):
                    msg = f"ringout config {name!r}: {key} values must be finite"
                    raise ConfigError(msg)
                cells.append(float(cell))
            else:
                msg = f"ringout config {name!r}: {key} values must be numbers or 'off'"
                raise ConfigError(msg)
        table.append(cells)
    return table


def _survey(
    data: dict[str, Any], *, guard: SafetyGuard, zone_dbfs: float, default_repeats: int
) -> tuple[SurveyScenario, ...] | None:
    if "survey" not in data:
        return None
    items = _value(_section(data, "survey"), "scenario", list)
    if not items or not all(isinstance(item, dict) for item in items):
        msg = "[survey] needs at least one [[survey.scenario]] table"
        raise ConfigError(msg)
    scenarios = []
    for item in items:
        name = _value(item, "name", str)
        if not SCENARIO_NAME.fullmatch(name):
            msg = f"[[survey.scenario]] name {name!r} must use only letters, digits, _ and -"
            raise ConfigError(msg)
        offset_db = _number(item, "level_offset_db") if "level_offset_db" in item else 0.0
        if offset_db > 0.0:
            msg = f"scenario {name!r}: level_offset_db must be <= 0, got {offset_db:g}"
            raise ConfigError(msg)
        n_repeats = _value(item, "n_repeats", int) if "n_repeats" in item else default_repeats
        if n_repeats < MIN_REPEATS:
            msg = f"scenario {name!r}: n_repeats must be >= {MIN_REPEATS}, got {n_repeats}"
            raise ConfigError(msg)
        scenarios.append(
            SurveyScenario(
                name=name,
                instruction=_value(item, "instruction", str),
                level_dbfs=guard.authorise_level(OutputPath.ZONE_STIMULUS, zone_dbfs + offset_db),
                n_repeats=n_repeats,
                in_budget=_flag(item, "in_budget"),
            )
        )
    names = [scenario.name for scenario in scenarios]
    if len(set(names)) != len(names):
        msg = "[[survey.scenario]] names must be unique"
        raise ConfigError(msg)
    return tuple(scenarios)


def _require_noise_window_after_decay(
    sweep: ExponentialSweep, *, tail_s: float, noise_window_s: float
) -> None:
    """The PNR noise window must start after the room has decayed (``tail_s`` >= 2 x RT60)."""
    n_samples = round((sweep.duration_s + tail_s) * sweep.fs_hz)
    linear_s = linear_ir_length(n_samples, sweep) / sweep.fs_hz
    if linear_s - noise_window_s < tail_s:
        msg = (
            f"noise window {noise_window_s} s does not fit after the {tail_s} s room decay in the "
            f"{linear_s:.2f} s linear IR: lengthen tail_s or shorten noise_window_s"
        )
        raise ConfigError(msg)


def _g_test(
    data: dict[str, Any],
    *,
    lobes: tuple[LobeChannel, ...],
    zones: tuple[str, ...],
    sweep_band: tuple[float, float],
) -> GTestSettings | None:
    if "g_test" not in data:
        return None
    section = _section(data, "g_test")
    lobe = _value(section, "lobe", str)
    zone = _value(section, "zone", str)
    if lobe not in {item.name for item in lobes}:
        msg = f"[g_test] lobe {lobe!r} is not in [lobes]"
        raise ConfigError(msg)
    if zone not in zones:
        msg = f"[g_test] zone {zone!r} is not in [zones]"
        raise ConfigError(msg)
    delays = tuple(float(d) for d in _value(section, "crosspoint_delays_ms", list))
    if not delays or not all(math.isfinite(d) and d >= 0.0 for d in delays):
        msg = "[g_test] crosspoint_delays_ms must be a non-empty list of delays >= 0"
        raise ConfigError(msg)
    settings = GTestSettings(
        lobe=lobe,
        zone=zone,
        input_gain_db=_number(section, "input_gain_db"),
        crosspoint_level_db=_number(section, "crosspoint_level_db"),
        crosspoint_delays_ms=delays,
        master_db=_number(section, "master_db"),
        zone_level_db=_number(section, "zone_level_db"),
        compare_band_hz=_band(section, "compare_band_hz", within=sweep_band),
        mxa_dante_latency_ms=_positive(section, "mxa_dante_latency_ms"),
    )
    if settings.branch_gain_db > MAX_G_TEST_BRANCH_GAIN_DB:
        msg = (
            f"[g_test] branch gain {settings.branch_gain_db:g} dB (input + crosspoint + master + "
            f"zone) is above {MAX_G_TEST_BRANCH_GAIN_DB:g} dB; refused"
        )
        raise ConfigError(msg)
    return settings


def _section(data: dict[str, Any], name: str) -> dict[str, Any]:
    section = data.get(name)
    if not isinstance(section, dict):
        msg = f"missing section [{name}]"
        raise ConfigError(msg)
    return section


def _value[T](section: dict[str, Any], key: str, kind: type[T]) -> T:
    if key not in section:
        msg = f"missing key {key!r}"
        raise ConfigError(msg)
    value = section[key]
    if not isinstance(value, kind) or isinstance(value, bool):
        msg = f"{key!r} must be {kind.__name__}, got {value!r}"
        raise ConfigError(msg)
    return value


def _flag(section: dict[str, Any], key: str) -> bool:
    value = section.get(key)
    if not isinstance(value, bool):
        msg = f"{key!r} must be true or false, got {value!r}"
        raise ConfigError(msg)
    return value


def _number(section: dict[str, Any], key: str) -> float:
    if key in section and isinstance(section[key], int) and not isinstance(section[key], bool):
        return float(section[key])
    value = _value(section, key, float)
    if not math.isfinite(value):
        msg = f"{key!r} must be finite, got {value!r}"
        raise ConfigError(msg)
    return value


def _non_negative(section: dict[str, Any], key: str) -> float:
    """A value >= 0; 0 is meaningful (e.g. no Dante hop on a dry-run interface)."""
    value = _number(section, key)
    if value < 0.0:
        msg = f"{key!r} must be >= 0, got {value}"
        raise ConfigError(msg)
    return value


def _positive(section: dict[str, Any], key: str) -> float:
    value = _number(section, key)
    if value <= 0.0:
        msg = f"{key!r} must be > 0, got {value}"
        raise ConfigError(msg)
    return value


def _channel(section: dict[str, Any], key: str) -> int:
    number = _value(section, key, int)
    if not 1 <= number <= MAX_DVS_CHANNELS:
        msg = f"{key!r} must be a DVS channel 1..{MAX_DVS_CHANNELS}, got {number}"
        raise ConfigError(msg)
    return number - 1


def _band(section: dict[str, Any], key: str, *, within: tuple[float, float]) -> tuple[float, float]:
    values = _value(section, key, list)
    if len(values) != 2:  # noqa: PLR2004 - a band is (low, high)
        msg = f"{key!r} must be [low_hz, high_hz]"
        raise ConfigError(msg)
    low, high = (float(v) for v in values)
    if not (math.isfinite(low) and math.isfinite(high) and 0.0 < low < high):
        msg = f"{key!r} must satisfy 0 < low < high, got {values!r}"
        raise ConfigError(msg)
    if low < within[0] or high > within[1]:
        msg = f"{key!r} {values!r} must lie inside the sweep band {list(within)!r}"
        raise ConfigError(msg)
    return low, high
