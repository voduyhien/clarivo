"""Bench configuration (TOML) for the task 1.3 measurement scripts.

Channel numbers in the file are 1-based DVS channels as Dante Controller shows them; inside the
code they are zero-based. Levels are authorised by the SafetyGuard when the file is loaded, so a
configuration above a ceiling is refused before anything plays.
"""

from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from clarivo.application import OutputPath, SafetyGuard
from clarivo.dsp.errors import DspError
from clarivo.dsp.sweep import ExponentialSweep

# Dante Virtual Soundcard has at most 64 channels per direction, and one measurement records
# lobes + loopback + M23 (docs/spec/tesira-template.md §1).
MAX_DVS_CHANNELS: Final = 64
# Repeatability needs at least two runs; the phase file asks for three.
MIN_REPEATS: Final = 2


class ConfigError(ValueError):
    """The bench configuration is invalid."""


@dataclass(frozen=True, slots=True)
class LobeChannel:
    """One MXA920 lobe and the zero-based DVS input that records it."""

    name: str
    input: int


@dataclass(frozen=True, slots=True)
class GTestSettings:
    """DSP settings copied by hand from Tesira for the electrical G test (B17)."""

    lobe: str
    zone: str
    input_gain_db: float
    crosspoint_level_db: float
    crosspoint_delays_ms: tuple[float, ...]
    master_db: float
    zone_level_db: float
    compare_band_hz: tuple[float, float]


@dataclass(frozen=True, slots=True)
class BenchConfig:
    """Everything a bench measurement needs. Channels are zero-based."""

    device_name: str
    fs_hz: float
    block_frames: int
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

    n_repeats = _value(measurement, "n_repeats", int)
    if n_repeats < MIN_REPEATS:
        msg = f"n_repeats must be >= {MIN_REPEATS}, got {n_repeats}"
        raise ConfigError(msg)

    return BenchConfig(
        device_name=_value(device, "name", str),
        fs_hz=fs_hz,
        block_frames=_value(device, "block_frames", int),
        stimulus_output=_channel(channels, "stimulus_output"),
        loopback_input=loopback,
        m23_input=m23,
        g_tap_input=g_tap,
        lobes=lobes,
        zones=zones,
        sweep=sweep,
        tail_s=_positive(sweep_data, "tail_s"),
        zone_stimulus_dbfs=zone_dbfs,
        g_test_dbfs=g_test_dbfs,
        n_repeats=n_repeats,
        noise_window_s=_positive(measurement, "noise_window_s"),
        report_band_hz=_band(measurement, "report_band_hz"),
        output_dir=Path(_value(measurement, "output_dir", str)).expanduser(),
        meas_in_gain_db=_number(measurement, "meas_in_gain_db"),
        g_test=_g_test(data, lobes=lobes, zones=zones),
    )


def _g_test(
    data: dict[str, Any], *, lobes: tuple[LobeChannel, ...], zones: tuple[str, ...]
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
    return GTestSettings(
        lobe=lobe,
        zone=zone,
        input_gain_db=_number(section, "input_gain_db"),
        crosspoint_level_db=_number(section, "crosspoint_level_db"),
        crosspoint_delays_ms=delays,
        master_db=_number(section, "master_db"),
        zone_level_db=_number(section, "zone_level_db"),
        compare_band_hz=_band(section, "compare_band_hz"),
    )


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


def _number(section: dict[str, Any], key: str) -> float:
    if key in section and isinstance(section[key], int) and not isinstance(section[key], bool):
        return float(section[key])
    value = _value(section, key, float)
    if not math.isfinite(value):
        msg = f"{key!r} must be finite, got {value!r}"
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


def _band(section: dict[str, Any], key: str) -> tuple[float, float]:
    values = _value(section, key, list)
    if len(values) != 2:  # noqa: PLR2004 - a band is (low, high)
        msg = f"{key!r} must be [low_hz, high_hz]"
        raise ConfigError(msg)
    low, high = (float(v) for v in values)
    if not (math.isfinite(low) and math.isfinite(high) and 0.0 < low < high):
        msg = f"{key!r} must satisfy 0 < low < high, got {values!r}"
        raise ConfigError(msg)
    return low, high
