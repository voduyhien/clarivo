"""Simulated DVS + Tesira + room, so the bench scripts run end to end without hardware.

Every path is a known impulse response: the loopback is a pure fractional delay; a lobe or the
M23 hears each zone through a direct sound plus an exponentially decaying noise tail; the G test
tap returns the stimulus through the configured DSP gain and delays. Background noise of a known
RMS is added, with a new seed for each run, so repeated runs differ only by that noise.

For the MXA920 survey (task 1.4) a scenario can change the room: a route ``"<zone>@<scenario>"``
applies the ``RoomCondition`` of that scenario (lobe gain offsets, an extra reflection whose gain
may vary from run to run). A plain zone route, or a scenario without a condition, is the plain
room.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

import numpy as np
import scipy.signal
from numpy.typing import NDArray

from bench.config import BenchConfig
from bench.safe_player import SafeBlockSource

# Round-trip latency of the loopback path DVS -> Tesira -> DVS (a typical Dante value).
LOOPBACK_DELAY_S: Final = 3.2071e-3
# Voice-lift branch latency of the electrical G path, relative to the loopback.
G_PATH_LATENCY_S: Final = 1.4583e-3
# Acoustic paths: direct sound 4..13 ms after the loopback, -20 dB, tail at -20 dB re direct.
ACOUSTIC_BASE_DELAY_S: Final = 4.0e-3
ACOUSTIC_GAIN: Final = 0.1
TAIL_LEVEL_DB: Final = -20.0
RT60_S: Final = 0.5
# The reverberant tail starts this long after the direct sound (first reflection).
FIRST_REFLECTION_GAP_S: Final = 2.0e-3
TAIL_LENGTH_S: Final = 1.0
# Background noise at the inputs, about -80 dBFS RMS.
NOISE_RMS: Final = 1e-4
# Delay step between the simulated acoustic paths; delays repeat after 13 steps (4..12.4 ms).
_MS_PER_PATH_STEP: Final = 0.7
_PATH_DELAY_STEPS: Final = 13
# Each (zone, receiver) tail gets its own fixed seed: base + zone x stride + receiver index
# (stride larger than any receiver count, so seeds never collide).
_TAIL_SEED_BASE: Final = 1_000
_TAIL_SEED_ZONE_STRIDE: Final = 97
_MS_PER_S: Final = 1e3
# Each run of a jittered reflection gets its own fixed seed: base + run.
_JITTER_SEED_BASE: Final = 5_000
_DB_PER_AMPLITUDE_DECADE: Final = 20.0
# Fractional-delay filter: windowed sinc, +-64 samples, Kaiser beta 8 (sidelobes about -80 dB).
SINC_HALF_WIDTH_SAMPLES: Final = 64
SINC_KAISER_BETA: Final = 8.0


def delayed_impulse(n: int, delay_samples: float) -> NDArray[np.float64]:
    """Band-limited unit impulse delayed by a fractional number of samples.

    Kaiser-windowed sinc over ``SINC_HALF_WIDTH_SAMPLES`` on each side; the whole window must
    fit in ``[0, n)``, so nothing wraps around.
    """
    if not SINC_HALF_WIDTH_SAMPLES <= delay_samples <= n - 1 - SINC_HALF_WIDTH_SAMPLES:
        msg = f"delay {delay_samples} samples does not fit the sinc window in {n} samples"
        raise ValueError(msg)
    k = np.arange(n) - delay_samples
    inside = np.abs(k) <= SINC_HALF_WIDTH_SAMPLES
    window = np.kaiser(2 * SINC_HALF_WIDTH_SAMPLES + 1, SINC_KAISER_BETA)
    # Evaluate the Kaiser window at the fractional positions by interpolating its samples.
    taper = np.interp(
        k[inside], np.arange(-SINC_HALF_WIDTH_SAMPLES, SINC_HALF_WIDTH_SAMPLES + 1), window
    )
    impulse = np.zeros(n)
    impulse[inside] = np.sinc(k[inside]) * taper
    return impulse


@dataclass(frozen=True, slots=True)
class RoomCondition:
    """A change of the simulated room for one survey scenario.

    Attributes:
        lobe_gain_db: Gain offset per receiver name (a lobe or ``M23``), e.g. a lobe gain change.
        zone_gain_db: Gain offset per zone name, on every path from that zone.
        reflection_delay_s: Delay of an extra reflection after the direct sound (an open door).
        reflection_gain: Amplitude of that reflection relative to the direct sound.
        reflection_jitter: Standard deviation of a random change of the reflection amplitude,
            drawn again for every run (people walking); seeded by the run number.
    """

    lobe_gain_db: Mapping[str, float] = field(default_factory=dict)
    zone_gain_db: Mapping[str, float] = field(default_factory=dict)
    reflection_delay_s: float = 0.0
    reflection_gain: float = 0.0
    reflection_jitter: float = 0.0


# Illustrative room changes for the example survey's scenarios under ``--simulate``, so the
# report shows what each kind of change looks like. They are made up, not bench findings.
DEMO_SURVEY_CONDITIONS: Final[Mapping[str, RoomCondition]] = {
    "intellimix_on": RoomCondition(lobe_gain_db={"L1": -3.0, "L2": 2.0, "L3": -1.0}),
    "people_walking": RoomCondition(
        reflection_delay_s=3e-3, reflection_gain=0.2, reflection_jitter=0.2
    ),
    "door_open": RoomCondition(reflection_delay_s=6e-3, reflection_gain=0.3),
}


class SimulatedBench:
    """In-memory ``DuplexDevice`` built from a bench configuration."""

    def __init__(
        self,
        config: BenchConfig,
        *,
        seed: int = 0,
        distortion: float = 0.0,
        conditions: Mapping[str, RoomCondition] | None = None,
    ) -> None:
        """Build the simulated paths.

        Args:
            config: Bench configuration (channels, zones, G test settings).
            seed: Base seed of the background noise; run ``k`` uses ``seed + k``.
            distortion: Coefficient ``a`` of a loudspeaker nonlinearity ``y = x + a·x³`` applied
                to the zone stimulus before the room (not to the loopback or the G path).
            conditions: Room change per survey scenario name.

        Raises:
            ValueError: If a condition names a receiver or zone the configuration lacks.
        """
        self._conditions = dict(conditions or {})
        receivers = {lobe.name for lobe in config.lobes} | {"M23"}
        for name, condition in self._conditions.items():
            unknown = (set(condition.lobe_gain_db) - receivers) | (
                set(condition.zone_gain_db) - set(config.zones)
            )
            if unknown:
                msg = f"condition {name!r} names unknown receivers {sorted(unknown)}"
                raise ValueError(msg)
        self._config = config
        self._seed = seed
        self._distortion = distortion
        self._runs = 0
        self._n_ir = round(TAIL_LENGTH_S * config.fs_hz)
        names = [lobe.name for lobe in config.lobes]
        self._input_names = {lobe.input: lobe.name for lobe in config.lobes}
        self._input_names[config.m23_input] = "M23"
        self._input_names[config.loopback_input] = "loopback"
        if config.g_tap_input is not None:
            self._input_names[config.g_tap_input] = "g_tap"
        self._receivers = [*names, "M23"]

    @property
    def runs(self) -> int:
        """Number of completed play-and-record calls."""
        return self._runs

    def acoustic_delay_s(self, zone: str, receiver: str) -> float:
        """Delay of the direct sound from a zone to a lobe or the M23, after the loopback."""
        step = self._config.zones.index(zone) * len(self._receivers) + self._receivers.index(
            receiver
        )
        return ACOUSTIC_BASE_DELAY_S + (step % _PATH_DELAY_STEPS) * _MS_PER_PATH_STEP / _MS_PER_S

    def acoustic_ir(self, zone: str, receiver: str) -> NDArray[np.float64]:
        """IR from a zone to a lobe or the M23, relative to the loopback (time 0 = loopback)."""
        fs = self._config.fs_hz
        n = self._n_ir
        delay = self.acoustic_delay_s(zone, receiver) * fs
        ir = ACOUSTIC_GAIN * delayed_impulse(n, delay)
        rng = np.random.default_rng(
            _TAIL_SEED_BASE
            + self._config.zones.index(zone) * _TAIL_SEED_ZONE_STRIDE
            + self._receivers.index(receiver)
        )
        t = np.arange(n) / fs
        start = math.ceil(delay + FIRST_REFLECTION_GAP_S * fs)
        decay = np.exp(-6.9078 * (t - t[start]) / RT60_S)  # -60 dB at RT60: ln(10^3) = 6.9078
        tail = rng.standard_normal(n) * decay
        tail[:start] = 0.0
        ir += ACOUSTIC_GAIN * 10 ** (TAIL_LEVEL_DB / 20) * tail
        return ir

    def scenario_ir(
        self, zone: str, receiver: str, scenario: str, *, run: int
    ) -> NDArray[np.float64]:
        """IR from a zone to a receiver in a survey scenario, for run number ``run``."""
        ir = self.acoustic_ir(zone, receiver)
        condition = self._conditions.get(scenario)
        if condition is None:
            return ir
        if condition.reflection_gain or condition.reflection_jitter:
            jitter = np.random.default_rng(_JITTER_SEED_BASE + run).standard_normal()
            gain = condition.reflection_gain + condition.reflection_jitter * jitter
            delay = (self.acoustic_delay_s(zone, receiver) + condition.reflection_delay_s) * (
                self._config.fs_hz
            )
            ir = ir + ACOUSTIC_GAIN * gain * delayed_impulse(ir.size, delay)
        offset_db = condition.lobe_gain_db.get(receiver, 0.0) + condition.zone_gain_db.get(
            zone, 0.0
        )
        return ir * 10 ** (offset_db / _DB_PER_AMPLITUDE_DECADE)

    def g_path_gain(self) -> float:
        """Linear gain of the configured G test path (input + crosspoint + master + zone)."""
        g = self._config.g_test
        if g is None:
            return 0.0
        total_db = g.input_gain_db + g.crosspoint_level_db + g.master_db + g.zone_level_db
        return float(10 ** (total_db / 20))

    def play_and_record(
        self,
        source: SafeBlockSource,
        *,
        output: int,
        inputs: Sequence[int],
        n_frames: int,
        route: str,
        poll_estop: Callable[[], bool],
    ) -> NDArray[np.float64]:
        """Simulate one measurement; see ``DuplexDevice.play_and_record``."""
        del output  # every simulated path starts at the stimulus
        block = self._config.block_frames
        played = np.zeros(n_frames)
        for start in range(0, n_frames, block):
            if poll_estop():
                source.trip("keyboard E-STOP")
            chunk = source.next_block(block)
            stop = min(start + block, n_frames)
            played[start:stop] = chunk[: stop - start]
        rng = np.random.default_rng(self._seed + self._runs)
        run = self._runs
        self._runs += 1
        loopback = scipy.signal.fftconvolve(
            played, delayed_impulse(self._n_ir, LOOPBACK_DELAY_S * self._config.fs_hz)
        )[:n_frames]
        columns = []
        for channel in inputs:
            name = self._input_names[channel]
            if name == "loopback":
                signal = loopback
            else:
                drive = loopback
                if self._distortion and not route.startswith("g_test:"):
                    drive = loopback + self._distortion * loopback**3
                signal = scipy.signal.fftconvolve(drive, self._path_ir(route, name, run))[:n_frames]
            columns.append(signal + rng.normal(0.0, NOISE_RMS, n_frames))
        return np.stack(columns, axis=1)

    def _path_ir(self, route: str, receiver: str, run: int) -> NDArray[np.float64]:
        if route.startswith("g_test:"):
            if receiver != "g_tap":
                return np.zeros(1)
            delay_ms = float(route.removeprefix("g_test:"))
            delay = (G_PATH_LATENCY_S + delay_ms / _MS_PER_S) * self._config.fs_hz
            n = math.ceil(delay) + SINC_HALF_WIDTH_SAMPLES + 1
            return self.g_path_gain() * delayed_impulse(n, delay)
        if receiver == "g_tap":
            return np.zeros(1)
        zone, _, scenario = route.partition("@")
        return self.scenario_ir(zone, receiver, scenario, run=run)
