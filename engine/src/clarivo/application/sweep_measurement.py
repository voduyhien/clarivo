"""One sweep from one source to several DVS inputs, as linear IRs against the loopback.

Route, play through the guard (``play_guarded``), divide every input by the loopback
(``dsp.transfer``, ADR-0002: two-channel measurement), cut the linear IR (``dsp.windowing``)
and give each input's peak-to-noise ratio (decision task-1.3 Q3). No smoothing (CLAUDE.md §4).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Final

from clarivo.application.guarded_audio import play_guarded
from clarivo.application.measurement_rig import (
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
# The last part of the kept IR is taken as noise (PNR, first arrival).
DEFAULT_NOISE_WINDOW_S: Final = 0.5
# Two-channel regularisation band (decision 1.1-Q3), inside the sweep band.
REGULARISATION_BAND_HZ: Final = (50.0, 16_000.0)
_DEFAULT_REGULARISATION: Final = Regularisation(band_hz=REGULARISATION_BAND_HZ)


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


@dataclass(frozen=True, slots=True)
class SweepResult:
    """Linear IRs of one sweep, one column per requested input.

    Attributes:
        ir: The IRs, FS/FS against the loopback.
        pnr_db: Peak-to-noise ratio of each column.
    """

    ir: LinearIr
    pnr_db: tuple[float, ...]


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
    linear = extract_linear_ir(
        impulse_response(tf), settings.sweep, max_length_s=settings.ir_length_s
    )
    pnr = tuple(
        ir_peak_to_noise_db(
            linear.samples[:, k], fs_hz=fs_hz, noise_window_s=settings.noise_window_s
        )
        for k in range(len(inputs))
    )
    return SweepResult(ir=linear, pnr_db=pnr)


def _mute_quietly(rig: MeasurementRig, channel: int) -> None:
    try:
        rig.dsp.set_mute(MEASUREMENT_MUTE, channel, muted=True)
    except Exception:  # reason: the original error is re-raised; the caller's preset follows
        _LOGGER.exception("could not mute CL_MeasMute channel %d after a failed sweep", channel)
