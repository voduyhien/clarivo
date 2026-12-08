"""``ringout``: raise CL_Master step by step until the loop rings, and compare with the prediction.

Task 1.5, the Phase 1 gate: does the stability margin of ``L_z = G·H`` predict the real ring-out
threshold (within 2 dB, at the right frequency within 1/12 octave), for each G configuration?

For each configuration and lobe subset (every lobe open, each lobe alone, and the
``n_worst_subsets`` lowest predicted; decision 1.2-N1, PENDING-DECISION(task-1.5, Q6)):

1. Predict the threshold from H and G at CL_Master = 0 dB: ``master*`` from the spectral radius
   (ADR-0010) and the phase-aware (Nyquist) threshold and frequency.
2. Ask the operator; nothing changes on the loop without an explicit yes.
3. With CL_Master muted, set the crosspoints of the subset, then open CL_Master at
   ``master* - start_offset_db``. The detector takes its baseline there (it refuses a baseline
   that already rings, rule 4 of ``FeedbackDetector``).
4. Raise CL_Master by ``step_db`` (one SafetyGuard ramp step) every ``dwell_s``, while the
   detector listens to every lobe and the M23, block by block.
5. On a detection: mute CL_Master at once and record the level and frequency. CL_Master never
   goes above ``master* + max_overshoot_db``; reaching it without ringing is recorded as "no
   ring" (a gate failure).
6. After a ring, the operator confirms before the guard is reset and the next ring-out starts
   (PENDING-DECISION(task-1.5, Q7)).

The keyboard E-STOP and any error mute CL_Master before anything else. The loop is a
``RingoutRig``: the simulated loop now; Tesira over the safety TTP connection once groups A and
G of the device commands are VERIFIED (the loop does not pass through the PC, so only muting
CL_Master stops a howl).
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Protocol
from uuid import UUID

import numpy as np
from numpy.typing import NDArray

from bench.config import GConfiguration, RingoutSettings
from bench.console import Operator
from bench.devices import EmergencyStoppedError
from clarivo.application import SafetyGuard
from clarivo.application.feedback_detector import (
    DEFAULT_DETECTOR_SETTINGS,
    Detection,
    FeedbackDetector,
)
from clarivo.application.safety import plan_ramp
from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.model.dsp_matrix import Crosspoint, DspMatrixSettings, lobe_to_zone
from clarivo.model.ringout import (
    RingPrediction,
    nyquist_ring_threshold,
    predict_ring_threshold,
    rank_lobe_subsets,
)
from clarivo.model.transfer_matrix import TransferMatrix

# Samples handed to the detector at a time: 10.7 ms at 48 kHz, so the E-STOP key and the
# detector are checked at least that often (ADR-0016 budget: stimulus silent within 50 ms).
LISTEN_BLOCK_FRAMES: Final = 512
# Frequency step of H and G for the predictions: 0.25 Hz, four times finer than the 1 s
# window of a 0.25 s room IR. A reverberant H turns its phase quickly around its peaks; on the
# window's own 1 Hz grid an eigenvalue can turn by nearly pi between bins, which the crossing
# search refuses. A measured H must likewise be zero-padded before the prediction.
PREDICTION_FREQ_STEP_HZ: Final = 0.25
# After CL_Master is muted the room still rings out the previous howl; the next ring-out waits
# this long (2 x RT60 of a 0.5 s classroom) before it opens the loop, or the old howl would
# trip the detector's ceiling or sit in its baseline.
SETTLE_S: Final = 1.0
# Levels are compared to the cap with this tolerance (sums of 0.5 dB steps in floating point).
_LEVEL_TOLERANCE_DB: Final = 1e-9
# Zone ids start here so they never equal a lobe id (lobes are numbered from 1).
_ZONE_ID_BASE: Final = 1_000


class RingoutRig(Protocol):
    """The closed loop the ring-out drives: DSP matrix, CL_Master and the microphones."""

    @property
    def microphones(self) -> tuple[str, ...]:
        """Recorded channel names: the lobes, then the M23."""
        ...

    @property
    def fs_hz(self) -> float:
        """Sample rate of the recordings."""
        ...

    def apply_crosspoints(self, crosspoints: Mapping[tuple[str, str], tuple[float, float]]) -> None:
        """Set G at CL_Master = 0 dB: ``(zone, lobe) -> (level_db, delay_ms)``; others off."""
        ...

    def set_master_db(self, master_db: float) -> None:
        """Set CL_Master and unmute it; the level must be set before the unmute."""
        ...

    def mute_master(self) -> None:
        """Mute CL_Master."""
        ...

    def record(self, n_frames: int) -> NDArray[np.float64]:
        """Record the next ``n_frames`` of every microphone, shape ``(n_frames, channels)``."""
        ...


@dataclass(frozen=True, slots=True)
class RingoutResult:
    """One ring-out: the prediction and what happened.

    Attributes:
        config: Name of the G configuration.
        open_lobes: Lobes whose crosspoints were on.
        rho: Prediction from the spectral radius (ADR-0010).
        nyquist: Phase-aware prediction (generalised Nyquist).
        rang: True if the detector tripped; False if the cap was reached without ringing.
        master_db: CL_Master at the trip, or the cap reached.
        detection: What the detector saw, or None.
    """

    config: str
    open_lobes: tuple[str, ...]
    rho: RingPrediction
    nyquist: RingPrediction
    rang: bool
    master_db: float
    detection: Detection | None


def lobe_ids(lobes: Sequence[str]) -> tuple[LobeId, ...]:
    """Stable ids for lobe names (their order)."""
    return tuple(LobeId(UUID(int=k + 1)) for k in range(len(lobes)))


def zone_ids(zones: Sequence[str]) -> tuple[ZoneId, ...]:
    """Stable ids for zone names (their order)."""
    return tuple(ZoneId(UUID(int=_ZONE_ID_BASE + k)) for k in range(len(zones)))


def g_matrix(
    crosspoints: Mapping[tuple[str, str], tuple[float, float]],
    *,
    lobes: Sequence[str],
    zones: Sequence[str],
    common_latency_ms: float,
    freqs_hz: NDArray[np.float64],
) -> TransferMatrix[ZoneId, LobeId]:
    """G (zone x lobe) at CL_Master = 0 dB from crosspoint levels and delays (``lobe_to_zone``)."""
    lobe_by_name = dict(zip(lobes, lobe_ids(lobes), strict=True))
    zone_by_name = dict(zip(zones, zone_ids(zones), strict=True))
    settings = DspMatrixSettings(
        crosspoints={
            (zone_by_name[zone], lobe_by_name[lobe]): Crosspoint(level_db=level, delay_ms=delay)
            for (zone, lobe), (level, delay) in crosspoints.items()
        },
        common_latency_ms=common_latency_ms,
    )
    return lobe_to_zone(
        settings, zone_ids=zone_ids(zones), lobe_ids=lobe_ids(lobes), freqs_hz=freqs_hz
    )


def h_matrix(
    values: NDArray[np.complex128],
    *,
    freqs_hz: NDArray[np.float64],
    lobes: Sequence[str],
    zones: Sequence[str],
) -> TransferMatrix[LobeId, ZoneId]:
    """H (lobe x zone) from values of shape ``(freqs, lobes, zones)``."""
    return TransferMatrix(
        freqs_hz=freqs_hz, values=values, row_ids=lobe_ids(lobes), column_ids=zone_ids(zones)
    )


def subset_crosspoints(
    config: GConfiguration, open_lobes: Sequence[str]
) -> dict[tuple[str, str], tuple[float, float]]:
    """The configuration's crosspoints of the open lobes only."""
    return {key: value for key, value in config.crosspoints.items() if key[1] in open_lobes}


def lobe_subsets(
    config: GConfiguration,
    h: TransferMatrix[LobeId, ZoneId],
    *,
    lobes: Sequence[str],
    zones: Sequence[str],
    settings: RingoutSettings,
) -> list[tuple[str, ...]]:
    """Subsets to ring out: every active lobe, each one alone, then the worst predicted ones."""
    active = tuple(lobe for lobe in lobes if any(key[1] == lobe for key in config.crosspoints))
    chosen: list[tuple[str, ...]] = [active, *((lobe,) for lobe in active if len(active) > 1)]
    g = g_matrix(
        config.crosspoints,
        lobes=lobes,
        zones=zones,
        common_latency_ms=settings.common_latency_ms,
        freqs_hz=h.freqs_hz,
    )
    name_of = dict(zip(lobe_ids(lobes), lobes, strict=True))
    extra = 0
    for prediction in rank_lobe_subsets(g, h, band_hz=settings.band_hz):
        if extra >= settings.n_worst_subsets or math.isinf(prediction.master_db):
            break
        subset = tuple(name_of[lobe] for lobe in prediction.open_lobes)
        if subset not in chosen and set(subset) <= set(active):
            chosen.append(subset)
            extra += 1
    return chosen


def master_levels(rho_db: float, settings: RingoutSettings) -> tuple[float, ...]:
    """CL_Master levels to try: from ``master* - start_offset`` in steps up to the cap.

    The cap is ``master* + max_overshoot_db`` and never above the absolute ``max_master_db``
    (a wrong H could put master* anywhere). Empty if even the first level is above that limit.
    """
    start = rho_db - settings.start_offset_db
    cap = min(rho_db + settings.max_overshoot_db, settings.max_master_db)
    if start > cap:
        return ()
    n_steps = math.floor((cap - start) / settings.step_db + _LEVEL_TOLERANCE_DB)
    return tuple(start + k * settings.step_db for k in range(n_steps + 1))


def run_ringouts(
    settings: RingoutSettings,
    *,
    h: TransferMatrix[LobeId, ZoneId],
    lobes: Sequence[str],
    zones: Sequence[str],
    rig: RingoutRig,
    operator: Operator,
    guard: SafetyGuard,
    on_result: Callable[[RingoutResult], None] | None = None,
) -> tuple[RingoutResult, ...]:
    """Ring out every configuration and subset; see the module docstring.

    Args:
        settings: The ``[ringout]`` section.
        h: Measured H (lobe x zone), unsmoothed, on a fine frequency axis.
        lobes: Lobe names, in the order of H's rows and the rig's channels.
        zones: Zone names, in the order of H's columns.
        rig: The loop.
        operator: The person at the bench.
        guard: Session safety guard; the detector trips it.
        on_result: Called with each finished ring-out, so a caller keeps the results done
            before an E-STOP or an error stops the session.

    Returns:
        The ring-outs done, in order; fewer if the operator stopped.

    Raises:
        EmergencyStoppedError: If the E-STOP stopped a ring-out (CL_Master is muted first).
    """
    results: list[RingoutResult] = []
    for config in settings.configs:
        for subset in lobe_subsets(config, h, lobes=lobes, zones=zones, settings=settings):
            crosspoints = subset_crosspoints(config, subset)
            g = g_matrix(
                crosspoints,
                lobes=lobes,
                zones=zones,
                common_latency_ms=settings.common_latency_ms,
                freqs_hz=h.freqs_hz,
            )
            rho = predict_ring_threshold(g, h, band_hz=settings.band_hz)
            if math.isinf(rho.master_db):
                operator.say(
                    f"Bỏ qua {config.name}, lobe {', '.join(subset)}: không có độ lợi vòng trong "
                    "băng, vòng không thể hú."
                )
                continue
            nyquist = nyquist_ring_threshold(g, h, band_hz=settings.band_hz)
            levels = master_levels(rho.master_db, settings)
            if not levels:
                operator.say(
                    f"Bỏ qua {config.name}, lobe {', '.join(subset)}: master* "
                    f"{rho.master_db:+.1f} dB cần CL_Master trên giới hạn tuyệt đối "
                    f"{settings.max_master_db:+.1f} dB. Kiểm tra lại H."
                )
                continue
            question = (
                f"Ring-out {config.name}, lobe {', '.join(subset)}: dự đoán master* = "
                f"{rho.master_db:+.1f} dB @ {rho.frequency_hz:.0f} Hz (Nyquist "
                f"{nyquist.master_db:+.1f} dB @ {nyquist.frequency_hz:.0f} Hz). CL_Master từ "
                f"{levels[0]:+.1f} dB, +{settings.step_db:g} dB mỗi {settings.dwell_s:g} s, "
                f"không quá {levels[-1]:+.1f} dB (giới hạn tuyệt đối "
                f"{settings.max_master_db:+.1f} dB). Chạy?"
            )
            if not operator.confirm(question):
                operator.say("Đã huỷ ring-out, CL_Master vẫn mute.")
                return tuple(results)
            result = _ring_out_one(
                config.name,
                subset,
                crosspoints,
                levels=levels,
                rho=rho,
                nyquist=nyquist,
                settings=settings,
                rig=rig,
                operator=operator,
                guard=guard,
            )
            results.append(result)
            if on_result is not None:
                on_result(result)
            if result.rang:
                operator.say(
                    f"  HÚ ở CL_Master {result.master_db:+.1f} dB: đã mute CL_Master. "
                    f"{guard.trip_reason}"
                )
                if not operator.confirm("Reset guard và sang ring-out kế tiếp?"):
                    return tuple(results)
                guard.reset()
            else:
                operator.say(
                    f"  KHÔNG hú tới CL_Master {result.master_db:+.1f} dB (trần): đã mute."
                )
    return tuple(results)


def _ring_out_one(
    config_name: str,
    subset: tuple[str, ...],
    crosspoints: Mapping[tuple[str, str], tuple[float, float]],
    *,
    levels: tuple[float, ...],
    rho: RingPrediction,
    nyquist: RingPrediction,
    settings: RingoutSettings,
    rig: RingoutRig,
    operator: Operator,
    guard: SafetyGuard,
) -> RingoutResult:
    detector_settings = dataclasses.replace(DEFAULT_DETECTOR_SETTINGS, band_hz=settings.band_hz)
    detector = FeedbackDetector(
        guard, fs_hz=rig.fs_hz, n_channels=len(rig.microphones), settings=detector_settings
    )
    try:
        rig.mute_master()
        rig.apply_crosspoints(crosspoints)
        _settle(rig=rig, operator=operator, guard=guard)
        current: float | None = None
        for level in levels:
            for step_db in (level,) if current is None else plan_ramp(current, level):
                # SafetyGuard contract: check the trip before every ramp step.
                if guard.is_tripped():
                    raise EmergencyStoppedError(guard.trip_reason or "E-STOP")
                rig.set_master_db(step_db)
            current = level
            # The first level also holds the detector's baseline.
            dwell_s = settings.dwell_s + (
                detector_settings.baseline_s if level == levels[0] else 0.0
            )
            detection = _listen(dwell_s, rig=rig, detector=detector, operator=operator, guard=guard)
            if detection is not None:
                rig.mute_master()
                return RingoutResult(config_name, subset, rho, nyquist, True, level, detection)
        rig.mute_master()
        return RingoutResult(config_name, subset, rho, nyquist, False, levels[-1], None)
    except BaseException:
        # CLAUDE.md §6: whatever happens, the loop is opened first.
        rig.mute_master()
        raise


def _settle(*, rig: RingoutRig, operator: Operator, guard: SafetyGuard) -> None:
    """Let the room decay with CL_Master muted, still watching the E-STOP key."""
    remaining = round(SETTLE_S * rig.fs_hz)
    while remaining > 0:
        if operator.poll_estop():
            guard.trip("keyboard E-STOP")
        if guard.is_tripped():
            raise EmergencyStoppedError(guard.trip_reason or "E-STOP")
        n = min(LISTEN_BLOCK_FRAMES, remaining)
        rig.record(n)
        remaining -= n


def _listen(
    dwell_s: float,
    *,
    rig: RingoutRig,
    detector: FeedbackDetector,
    operator: Operator,
    guard: SafetyGuard,
) -> Detection | None:
    """Feed the detector for ``dwell_s``; return its detection, or raise on an E-STOP."""
    remaining = round(dwell_s * rig.fs_hz)
    while remaining > 0:
        if operator.poll_estop():
            guard.trip("keyboard E-STOP")
        if guard.is_tripped():
            raise EmergencyStoppedError(guard.trip_reason or "E-STOP")
        n = min(LISTEN_BLOCK_FRAMES, remaining)
        detection = detector.feed(rig.record(n))
        if detection is not None:
            return detection
        remaining -= n
    return None
