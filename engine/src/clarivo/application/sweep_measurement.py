"""One sweep from one source to several DVS inputs, as linear IRs against the DVS stimulus.

Route, play through the guard (``play_guarded``), divide every input by the loopback
(``dsp.transfer``, ADR-0002: two-channel measurement), cut the linear IR (``dsp.windowing``)
and give each input's peak-to-noise ratio (decision task-1.3 Q3). No smoothing (CLAUDE.md §4).
"""

from __future__ import annotations

import dataclasses
import logging
import math
from dataclasses import dataclass
from typing import Final

from clarivo.application.guarded_audio import play_guarded
from clarivo.application.measurement_rig import (
    FIRST_CHANNEL,
    LOOPBACK_REFERENCE,
    MEASUREMENT_GATE_OPEN_DB,
    MEASUREMENT_MUTE,
    MeasurementRig,
)
from clarivo.application.safety import OutputPath
from clarivo.dsp.quality import ir_peak_to_noise_db
from clarivo.dsp.sweep import ExponentialSweep, generate_sweep
from clarivo.dsp.transfer import Regularisation, impulse_response, transfer_function
from clarivo.dsp.windowing import LinearIr, extract_linear_ir
from clarivo.ports.audio import PlayRecordRequest
from clarivo.ports.cancellation import CancelToken, ProgressCallback
from clarivo.ports.dsp_controller import MeasurementMuteLayout, MeasurementRoute
from clarivo.ports.errors import InvalidPortValueError

_LOGGER = logging.getLogger(__name__)

# Proposal L5 of task 2.6: a 3 s sweep over 20 Hz-20 kHz.
SWEEP_LOW_HZ: Final = 20.0
SWEEP_HIGH_HZ: Final = 20_000.0
SWEEP_DURATION_S: Final = 3.0
# Proposal L5: zones and outputs play at -20 dBFS peak, 8 dB under their -12 dBFS ceiling.
ZONE_SWEEP_LEVEL_DBFS: Final = -20.0
# Recorded after the sweep ends: the room's decay and the noise window.
DEFAULT_TAIL_S: Final = 2.0
# Proposal L6: the linear IR is kept for at least 2 x RT60, and 1 s at least; before the first
# H measurement gives RT60, 1.5 s covers rooms up to RT60 = 0.75 s.
DEFAULT_IR_LENGTH_S: Final = 1.5
# Decision L6: the IR lasts at least 2 x RT60 (CLAUDE.md §4), and never less than 1 s.
MIN_IR_LENGTH_S: Final = 1.0
RT60_WINDOW_FACTOR: Final = 2.0
# The recording runs this much past the kept IR, so the IR's end is not cut by the circular
# deconvolution (dsp.windowing keeps at most what precedes the harmonic region).
TAIL_AFTER_IR_S: Final = 0.5
# The last part of the kept IR is taken as noise (PNR, first arrival).
DEFAULT_NOISE_WINDOW_S: Final = 0.5
# Two-channel regularisation band (decision 1.1-Q3), inside the sweep band.
REGULARISATION_BAND_HZ: Final = (50.0, 16_000.0)
_DEFAULT_REGULARISATION: Final = Regularisation(band_hz=REGULARISATION_BAND_HZ)
_DB_AMPLITUDE: Final = 20.0


@dataclass(frozen=True, slots=True)
class SweepSettings:
    """How one sweep is played and analysed.

    Attributes:
        sweep: The sweep.
        level_dbfs: Its peak level.
        path: Output path, for the SafetyGuard ceiling.
        tail_s: Recording time after the sweep.
        ir_length_s: Causal part of the linear IR kept (>= 2 x RT60).
        noise_window_s: End of the kept IR taken as noise.
        regularisation: Two-channel regularisation.
    """

    sweep: ExponentialSweep
    level_dbfs: float
    path: OutputPath
    tail_s: float = DEFAULT_TAIL_S
    ir_length_s: float = DEFAULT_IR_LENGTH_S
    noise_window_s: float = DEFAULT_NOISE_WINDOW_S
    regularisation: Regularisation = _DEFAULT_REGULARISATION

    @classmethod
    def for_zones(cls, fs_hz: float) -> SweepSettings:
        """The defaults of proposal L5 for zone and output sweeps."""
        sweep = ExponentialSweep(SWEEP_LOW_HZ, SWEEP_HIGH_HZ, SWEEP_DURATION_S, fs_hz)
        return cls(sweep=sweep, level_dbfs=ZONE_SWEEP_LEVEL_DBFS, path=OutputPath.ZONE_STIMULUS)

    @classmethod
    def for_talker(cls, fs_hz: float, level_dbfs: float) -> SweepSettings:
        """The L5 sweep on the talker simulator, at ``level_dbfs`` (from its calibration)."""
        sweep = ExponentialSweep(SWEEP_LOW_HZ, SWEEP_HIGH_HZ, SWEEP_DURATION_S, fs_hz)
        return cls(sweep=sweep, level_dbfs=level_dbfs, path=OutputPath.TALKER_SIMULATOR)

    def with_ir_length(self, ir_length_s: float) -> SweepSettings:
        """The same sweep, keeping ``ir_length_s`` of IR; the tail grows to hold it.

        Raises:
            InvalidPortValueError: If the length is not positive and finite.
        """
        if not (math.isfinite(ir_length_s) and ir_length_s > 0.0):
            msg = f"ir_length_s must be finite and > 0, got {ir_length_s!r}"
            raise InvalidPortValueError(msg)
        tail_s = max(self.tail_s, ir_length_s + TAIL_AFTER_IR_S)
        return dataclasses.replace(self, ir_length_s=ir_length_s, tail_s=tail_s)


@dataclass(frozen=True, slots=True)
class SweepResult:
    """Linear IRs of one sweep, one column per requested input.

    Attributes:
        ir: The IRs, FS/FS against the DVS stimulus: the loopback with ``CL_LoopbackRef``'s gain
            taken out (review of PR 3, as in task 1.5 Q9).
        pnr_db: Peak-to-noise ratio of each column.
        level_dbfs: Peak level the sweep was played at.
        loopback_gain_db: ``CL_LoopbackRef`` gain during the sweep.
    """

    ir: LinearIr
    pnr_db: tuple[float, ...]
    level_dbfs: float
    loopback_gain_db: float


def ir_length_for_rt60_s(rt60_s: float) -> float:
    """IR length for a room of this RT60: ``2 x RT60``, at least ``MIN_IR_LENGTH_S`` (L6)."""
    return max(RT60_WINDOW_FACTOR * rt60_s, MIN_IR_LENGTH_S)


def measure_sweep(
    rig: MeasurementRig,
    settings: SweepSettings,
    route: MeasurementRoute,
    inputs: tuple[int, ...],
    *,
    mute_layout: MeasurementMuteLayout,
    cancel: CancelToken,
    progress: ProgressCallback,
) -> SweepResult:
    """Route the stimulus, open its ``CL_MeasMute`` channel, play one sweep, close it again.

    Only the routed channel of ``CL_MeasMute`` is opened, with a ramp (decision P5), and only
    for this sweep (ADR-0017, L12). On an error the caller's ``measuring`` recalls the safe
    preset, which mutes every channel.

    Args:
        rig: The bench, already in measurement state (``measuring``).
        settings: The sweep.
        route: Where ``CL_MeasRouter`` sends the stimulus.
        inputs: DVS inputs to record (the loopback is added).
        mute_layout: The channels of ``CL_MeasMute`` in this project.
        cancel: Stops the run.
        progress: Progress of the playback.

    Returns:
        One IR column and one PNR per input, in the order of ``inputs``.

    Raises:
        InvalidPortValueError: If ``route`` has no ``CL_MeasMute`` channel.
        See also ``play_guarded``.
    """
    channel = mute_layout.channel_for(route)
    # The loopback passes CL_LoopbackRef, which is not on the measured path: its gain is taken
    # out, or a loopback 6 dB low would read every path 6 dB high (task 1.5 Q9, PR 3 review B1).
    loopback_gain_db = rig.dsp.get_level(LOOPBACK_REFERENCE, FIRST_CHANNEL)
    rig.dsp.route_measurement(route)
    fs_hz = settings.sweep.fs_hz
    request = PlayRecordRequest(
        rig.layout.stimulus_output, (rig.layout.loopback_input, *inputs), fs_hz, settings.tail_s
    )
    # The channel is closed here on every path, not only by the caller's safe preset: a cancel
    # does not trip, and the preset itself may fail (review of L12, S1). Muting is a step down,
    # always allowed.
    try:
        rig.ramp.unmute_ramped(
            rig.dsp, MEASUREMENT_MUTE, channel, target_db=MEASUREMENT_GATE_OPEN_DB, cancel=cancel
        )
        recording = play_guarded(
            rig.audio,
            rig.guard,
            stimulus=generate_sweep(settings.sweep),
            path=settings.path,
            level_dbfs=settings.level_dbfs,
            request=request,
            cancel=cancel,
            progress=progress,
            extra_latency_s=rig.extra_latency_s,
        )
    except BaseException:
        _mute_quietly(rig, channel)
        raise
    rig.dsp.set_mute(MEASUREMENT_MUTE, channel, muted=True)
    samples = recording.samples
    tf = transfer_function(samples[:, 1:], samples[:, 0], fs_hz, settings.regularisation)
    referred = extract_linear_ir(
        impulse_response(tf), settings.sweep, max_length_s=settings.ir_length_s
    )
    linear = LinearIr(
        referred.samples * 10.0 ** (loopback_gain_db / _DB_AMPLITUDE),
        time_zero_sample=referred.time_zero_sample,
        fs_hz=referred.fs_hz,
    )
    pnr = tuple(
        ir_peak_to_noise_db(
            linear.samples[:, k], fs_hz=fs_hz, noise_window_s=settings.noise_window_s
        )
        for k in range(len(inputs))
    )
    return SweepResult(
        ir=linear, pnr_db=pnr, level_dbfs=settings.level_dbfs, loopback_gain_db=loopback_gain_db
    )


def _mute_quietly(rig: MeasurementRig, channel: int) -> None:
    try:
        rig.dsp.set_mute(MEASUREMENT_MUTE, channel, muted=True)
    except Exception:  # reason: the original error is re-raised; the caller's preset follows
        _LOGGER.exception("could not mute CL_MeasMute channel %d after a failed sweep", channel)
