"""Room-acoustic parameters per frequency band from one impulse response (ISO 3382-1).

``analyse_ir`` finds the onset on the broadband response, then for every band:

- **decay parameters** (EDT, T20, T30, curvature, INR) from the band signal filtered
  *time-reversed* (Rasmussen et al. 1991), Lundeby truncation and compensation, Schroeder curve;
- **energy ratios** (C50, C80, D50) from the band signal filtered *forward*, up to the Lundeby
  truncation point.

A parameter whose conditions are not met is returned as an ``Estimate`` with a reason instead of
a number, so the report never shows a value the measurement cannot support.

Sources: ISO 3382-1:2009 clause 5.3 and Annex A; ISO 3382-2:2008 Annex B; Lundeby et al. 1995
(clause numbers to verify against the standard texts).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray

from clarivo.dsp.bands import Band
from clarivo.dsp.decay import (
    LundebyResult,
    curvature_percent,
    decay_time_s,
    find_onset,
    lundeby,
    schroeder_decay_db,
)
from clarivo.dsp.energy_ratios import clarity_db, definition
from clarivo.dsp.errors import DspError, InvalidParameterError
from clarivo.dsp.filterbank import apply_band_filter, design_band_filter
from clarivo.dsp.signals import require_finite_1d, require_valid_sample_rate

# ISO 3382-1:2009 clause 5.3.1 and A.2.2 (to verify): evaluation ranges in dB below the start.
EDT_RANGE_DB: Final = (0.0, -10.0)
T20_RANGE_DB: Final = (-5.0, -25.0)
T30_RANGE_DB: Final = (-5.0, -35.0)
# ISO 3382-1:2009 clause 5.3 (to verify): the bottom of the evaluation range must lie at least
# 10 dB above the background noise, so each parameter needs this impulse-to-noise ratio.
NOISE_MARGIN_DB: Final = 10.0
MIN_INR_EDT_DB: Final = -EDT_RANGE_DB[1] + NOISE_MARGIN_DB  # 20 dB
MIN_INR_T20_DB: Final = -T20_RANGE_DB[1] + NOISE_MARGIN_DB  # 35 dB
MIN_INR_T30_DB: Final = -T30_RANGE_DB[1] + NOISE_MARGIN_DB  # 45 dB
# ISO 3382-1:2009 Annex A: early time limits for speech (C50, D50) and music (C80).
SPEECH_EARLY_MS: Final = 50.0
MUSIC_EARLY_MS: Final = 80.0


@dataclass(frozen=True, slots=True)
class Estimate:
    """A parameter value, or the reason it could not be determined (exactly one is set).

    Attributes:
        value: The value, finite; ``None`` if invalid.
        reason: Why there is no value; ``None`` if valid.
    """

    value: float | None
    reason: str | None

    def __post_init__(self) -> None:
        if (self.value is None) == (self.reason is None):
            msg = (
                f"exactly one of value and reason must be set, got {self.value!r}, {self.reason!r}"
            )
            raise InvalidParameterError(msg)
        if self.value is not None and not math.isfinite(self.value):
            msg = f"value must be finite, got {self.value!r}"
            raise InvalidParameterError(msg)

    @classmethod
    def of(cls, value: float) -> Estimate:
        """A valid estimate."""
        return cls(value=value, reason=None)

    @classmethod
    def invalid(cls, reason: str) -> Estimate:
        """An estimate that could not be determined, with the reason."""
        return cls(value=None, reason=reason)


@dataclass(frozen=True, slots=True)
class DecayParameters:
    """Decay parameters of one band signal.

    Attributes:
        edt_s: Early decay time (0 to -10 dB).
        t20_s: Reverberation time from -5 to -25 dB.
        t30_s: Reverberation time from -5 to -35 dB.
        curvature_percent: ``100·(T30/T20 - 1)`` (ISO 3382-2 Annex B).
        inr_db: Impulse-to-noise ratio (Lundeby); ``None`` if no decay was found.
        truncation_samples: Lundeby truncation point in samples; ``None`` if no decay was found.
    """

    edt_s: Estimate
    t20_s: Estimate
    t30_s: Estimate
    curvature_percent: Estimate
    inr_db: float | None
    truncation_samples: int | None


@dataclass(frozen=True, slots=True)
class BandParameters:
    """All ISO 3382-1 parameters of one band.

    Attributes:
        band: The band.
        edt_s: Early decay time.
        t20_s: Reverberation time T20.
        t30_s: Reverberation time T30.
        curvature_percent: Curvature of the decay.
        c50_db: Clarity for speech.
        c80_db: Clarity for music.
        d50: Definition, a fraction.
        inr_db: Impulse-to-noise ratio (``None`` if no decay was found).
    """

    band: Band
    edt_s: Estimate
    t20_s: Estimate
    t30_s: Estimate
    curvature_percent: Estimate
    c50_db: Estimate
    c80_db: Estimate
    d50: Estimate
    inr_db: float | None


@dataclass(frozen=True, slots=True)
class RoomAcousticsResult:
    """Parameters of one impulse response in every requested band.

    Attributes:
        fs_hz: Sample rate of the analysed response.
        onset_s: Onset of the broadband response from its first sample.
        bands: One entry per band, in the order requested.
    """

    fs_hz: float
    onset_s: float
    bands: tuple[BandParameters, ...]


def decay_parameters(band_ir: NDArray[np.float64], *, fs_hz: float) -> DecayParameters:
    """EDT, T20, T30, curvature and INR of one band signal that starts at the onset.

    Args:
        band_ir: Band-filtered impulse response (time-reversed filtering), from the onset.
        fs_hz: Sample rate.

    Returns:
        The parameters; any that cannot be determined carry a reason.

    Raises:
        InvalidSignalError: If the signal is empty, not 1-D or not finite.
        InvalidParameterError: If the sample rate is invalid.
    """
    require_finite_1d(band_ir, "band_ir")
    require_valid_sample_rate(fs_hz)
    try:
        lundeby_result = lundeby(band_ir, fs_hz=fs_hz)
    except DspError as error:
        reason = f"decay analysis (Lundeby) failed: {error}"
        none = Estimate.invalid(reason)
        return DecayParameters(none, none, none, none, inr_db=None, truncation_samples=None)
    edc_db = schroeder_decay_db(
        band_ir,
        truncation_samples=lundeby_result.truncation_samples,
        tail_energy=lundeby_result.tail_energy,
    )
    edt = _decay_time(edc_db, fs_hz, EDT_RANGE_DB, MIN_INR_EDT_DB, lundeby_result)
    t20 = _decay_time(edc_db, fs_hz, T20_RANGE_DB, MIN_INR_T20_DB, lundeby_result)
    t30 = _decay_time(edc_db, fs_hz, T30_RANGE_DB, MIN_INR_T30_DB, lundeby_result)
    if t20.value is not None and t30.value is not None:
        curvature = Estimate.of(curvature_percent(t20_s=t20.value, t30_s=t30.value))
    else:
        curvature = Estimate.invalid("needs both T20 and T30")
    return DecayParameters(
        edt_s=edt,
        t20_s=t20,
        t30_s=t30,
        curvature_percent=curvature,
        inr_db=lundeby_result.inr_db,
        truncation_samples=lundeby_result.truncation_samples,
    )


def analyse_ir(
    ir: NDArray[np.float64], *, fs_hz: float, bands: tuple[Band, ...]
) -> RoomAcousticsResult:
    """ISO 3382-1 parameters of an impulse response in each band.

    Args:
        ir: Broadband impulse response (e.g. from ``deconvolve_sweep``), any leading silence.
        fs_hz: Sample rate.
        bands: Bands to analyse (``octave_bands`` or ``third_octave_bands``).

    Returns:
        Onset and per-band parameters.

    Raises:
        InvalidSignalError: If the response is invalid or all zero.
        InvalidParameterError: If the sample rate is invalid or a band reaches Nyquist.
    """
    require_finite_1d(ir, "ir")
    require_valid_sample_rate(fs_hz)
    onset = find_onset(ir)
    filters = [design_band_filter(band, fs_hz=fs_hz) for band in bands]
    entries = []
    for filt in filters:
        decay = decay_parameters(
            apply_band_filter(ir, filt, time_reversed=True)[onset:], fs_hz=fs_hz
        )
        forward = apply_band_filter(ir, filt)[onset:]
        c50, c80, d50 = _energy_ratios(forward, fs_hz, decay.truncation_samples)
        entries.append(
            BandParameters(
                band=filt.band,
                edt_s=decay.edt_s,
                t20_s=decay.t20_s,
                t30_s=decay.t30_s,
                curvature_percent=decay.curvature_percent,
                c50_db=c50,
                c80_db=c80,
                d50=d50,
                inr_db=decay.inr_db,
            )
        )
    return RoomAcousticsResult(fs_hz=fs_hz, onset_s=onset / fs_hz, bands=tuple(entries))


def _decay_time(
    edc_db: NDArray[np.float64],
    fs_hz: float,
    range_db: tuple[float, float],
    min_inr_db: float,
    lundeby_result: LundebyResult,
) -> Estimate:
    if lundeby_result.inr_db < min_inr_db:
        return Estimate.invalid(
            f"INR {lundeby_result.inr_db:.1f} dB < {min_inr_db:g} dB needed for "
            f"{range_db[0]:g}..{range_db[1]:g} dB"
        )
    try:
        return Estimate.of(
            decay_time_s(edc_db, fs_hz=fs_hz, start_db=range_db[0], end_db=range_db[1])
        )
    except DspError as error:
        return Estimate.invalid(str(error))


def _energy_ratios(
    forward: NDArray[np.float64], fs_hz: float, truncation_samples: int | None
) -> tuple[Estimate, Estimate, Estimate]:
    if truncation_samples is None:
        none = Estimate.invalid("no decay above the noise")
        return none, none, none
    results = []
    for function, early_ms in (
        (clarity_db, SPEECH_EARLY_MS),
        (clarity_db, MUSIC_EARLY_MS),
        (definition, SPEECH_EARLY_MS),
    ):
        try:
            results.append(
                Estimate.of(
                    function(
                        forward,
                        fs_hz=fs_hz,
                        early_ms=early_ms,
                        truncation_samples=truncation_samples,
                    )
                )
            )
        except DspError as error:
            results.append(Estimate.invalid(str(error)))
    return results[0], results[1], results[2]
