"""Use case: background noise at the M23 and every lobe (workflow step ③, spec 00-overview).

Nothing is played: ``CL_MeasMute`` stays muted, ``CL_Master`` is muted, the MXA920 are in
measurement mode (B19). The inputs are recorded with ``AudioIO.monitor`` for a fixed time, kept
as a ``NOISE`` record, and reduced to one-third-octave levels (``dsp.noise``). Later steps use
them to choose sweep levels and to model noise in STI.
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.application.measurement_rig import (
    FIRST_CHANNEL,
    MEASUREMENT_INPUT,
    MeasurementRig,
    measuring,
    require_not_tripped,
)
from clarivo.domain.room import Room
from clarivo.dsp.bands import Band, third_octave_bands
from clarivo.dsp.noise import noise_band_levels_dbfs
from clarivo.dsp.windowing import LinearIr
from clarivo.ports.cancellation import CancelToken, Progress, ProgressCallback
from clarivo.ports.dsp_controller import MeasurementMuteLayout
from clarivo.ports.errors import DeviceConnectionError, InvalidPortValueError
from clarivo.ports.measurement_store import (
    LobeReceiver,
    MeasurementId,
    MeasurementKind,
    MeasurementRecord,
    Receiver,
)
from clarivo.ports.placement import MicAtPoint, MicAtSeat

# Bench practice (2026-12): 15 s gives a steady estimate and shows intermittent noise.
DEFAULT_NOISE_DURATION_S: Final = 15.0
# Speech bands that matter for STI and the sweep level (IEC 60268-16:2020 uses 125 Hz-8 kHz).
NOISE_BANDS: Final = third_octave_bands(100.0, 10_000.0)
# Progress is reported this often (fraction of the recording), not on every audio block.
_PROGRESS_STEP: Final = 0.01


@dataclass(frozen=True, slots=True)
class NoiseFloorResult:
    """Background noise of every receiver.

    Attributes:
        bands: The one-third-octave bands.
        levels_dbfs: Per receiver (M23 first, then the lobes), the RMS level in each band.
        receivers: The receivers, in the order of ``levels_dbfs``.
        measurement_id: The stored recording.
    """

    bands: tuple[Band, ...]
    levels_dbfs: tuple[tuple[float, ...], ...]
    receivers: tuple[Receiver, ...]
    measurement_id: MeasurementId


class MeasureNoiseFloor:
    """Records the background noise with nothing playing."""

    def __init__(self, rig: MeasurementRig, duration_s: float = DEFAULT_NOISE_DURATION_S) -> None:
        """Create the use case.

        Args:
            rig: The bench.
            duration_s: Recording time.

        Raises:
            InvalidPortValueError: If ``duration_s`` is not positive.
        """
        if not (math.isfinite(duration_s) and duration_s > 0.0):
            msg = f"duration_s must be > 0, got {duration_s!r}"
            raise InvalidPortValueError(msg)
        self._rig = rig
        self._duration_s = duration_s

    def run(
        self,
        room: Room,
        mic: MicAtSeat | MicAtPoint,
        *,
        cancel: CancelToken,
        progress: ProgressCallback,
    ) -> NoiseFloorResult:
        """Place the M23, record every input for the set time, store and analyse it.

        Args:
            room: The room; its mapped lobes are recorded with the M23.
            mic: Where the M23 is put.
            cancel: Stops the recording within one block; nothing is stored.
            progress: Progress of the recording, in steps of about 1 %.

        Returns:
            The band levels and the id of the stored recording.

        Raises:
            OperationCancelledError: If cancelled (the safe preset is recalled).
            DeviceConnectionError: If the sound card delivered less than the set time.
            EmergencyStopActiveError: See ``measuring``.
        """
        rig = self._rig
        lobe_ids = [lobe.id for _, lobe in room.lobes if lobe.id in rig.layout.lobe_inputs]
        channels = (rig.layout.mic_input, *(rig.layout.lobe_inputs[lid] for lid in lobe_ids))
        fs_hz = rig.audio.fs_hz
        wanted = math.ceil(self._duration_s * fs_hz)
        require_not_tripped(rig.guard)
        rig.operator.request_placement(mic, cancel=cancel)
        with measuring(
            rig,
            MeasurementMuteLayout.for_room(room),
            cancel=cancel,
            open_measurement_path=False,
        ):
            meas_in_gain_db = rig.dsp.get_level(MEASUREMENT_INPUT, FIRST_CHANNEL)
            samples = self._record(channels, wanted, cancel=cancel, progress=progress)
        receivers: tuple[Receiver, ...] = (mic, *(LobeReceiver(lid) for lid in lobe_ids))
        record = MeasurementRecord(
            id=MeasurementId(uuid.uuid4()),
            room_id=room.id,
            kind=MeasurementKind.NOISE,
            source=None,
            receivers=receivers,
            ir=LinearIr(samples, time_zero_sample=0, fs_hz=fs_hz),
            pnr_db=(-math.inf,) * len(receivers),
            stimulus_level_dbfs=None,
            measured_at=rig.now(),
            meas_in_gain_db=meas_in_gain_db,
        )
        rig.store.add(record)
        levels = tuple(
            noise_band_levels_dbfs(samples[:, k], fs_hz=fs_hz, bands=NOISE_BANDS)
            for k in range(len(receivers))
        )
        return NoiseFloorResult(NOISE_BANDS, levels, receivers, record.id)

    def _record(
        self,
        channels: tuple[int, ...],
        wanted: int,
        *,
        cancel: CancelToken,
        progress: ProgressCallback,
    ) -> NDArray[np.float64]:
        blocks: list[NDArray[np.float64]] = []
        got = 0
        reported = 0.0
        enough = CancelToken()

        def on_block(block: NDArray[np.float64]) -> None:
            nonlocal got, reported
            if cancel.is_cancelled:
                enough.cancel(cancel.reason or "cancelled")
                return
            if got >= wanted:
                return
            blocks.append(np.array(block, dtype=np.float64))
            got += block.shape[0]
            fraction = min(got / wanted, 1.0)
            if fraction >= 1.0 or fraction - reported >= _PROGRESS_STEP:
                reported = fraction
                progress(Progress(fraction, "recording background noise"))
            if got >= wanted:
                enough.cancel("noise recorded")

        self._rig.audio.monitor(channels, on_block, cancel=enough)
        cancel.raise_if_cancelled()
        if got < wanted:
            msg = f"the sound card stopped after {got} of {wanted} noise samples"
            raise DeviceConnectionError(msg)
        return np.concatenate(blocks)[:wanted]
