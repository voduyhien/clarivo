"""Level calibration of the measurement microphone (ADR-0002).

The Earthworks M23 enters a Tesira analog input; its level calibration depends on the Tesira
preamp gain, so every calibration records the gain it was made at (ADR-0002) and is valid only
at that gain. Proposal for open question A6 (task 2.1 plan): never correct by the nominal gain
difference, because the real gain steps are not exact. Calibrations are stored separately from
measurements and never multiplied into stored data (glossary, ``talker_reference_1m``).
"""

from __future__ import annotations

import datetime
import math
from dataclasses import dataclass
from typing import Final

from clarivo.domain.errors import CalibrationMismatchError, InvalidCalibrationError

# Two preamp gains closer than this are the same setting: Tesira reports gains as decimals over
# TTP, and any real gain change is a whole number of dB, far above 0.01 dB.
PREAMP_GAIN_MATCH_TOLERANCE_DB: Final = 0.01


@dataclass(frozen=True, slots=True)
class MicCalibration:
    """One calibration of the measurement microphone at one preamp gain.

    Attributes:
        mic_id: Microphone identity (model and serial), shown in the report.
        calibrator_level_dbspl: Level of the acoustic calibrator (e.g. 94 or 114 dB SPL).
        reading_dbfs: RMS level read at the input with the calibrator on, in dB re digital full
            scale *peak* (a full-scale sine reads -3.01 dBFS, not 0 as in AES17), the project's
            convention (decision 2026-12-03, phase 1); <= 0 dBFS.
        preamp_gain_db: Tesira preamp gain during the calibration.
        calibrated_on: Date of the calibration.
    """

    mic_id: str
    calibrator_level_dbspl: float
    reading_dbfs: float
    preamp_gain_db: float
    calibrated_on: datetime.date

    def __post_init__(self) -> None:
        if not self.mic_id.strip():
            msg = "mic_id must not be blank"
            raise InvalidCalibrationError(msg)
        values = (self.calibrator_level_dbspl, self.reading_dbfs, self.preamp_gain_db)
        if not all(math.isfinite(v) for v in values):
            msg = f"calibration values must be finite, got {values!r}"
            raise InvalidCalibrationError(msg)
        if self.reading_dbfs > 0.0:
            msg = f"a reading cannot exceed full scale, got {self.reading_dbfs} dBFS"
            raise InvalidCalibrationError(msg)

    @property
    def dbspl_at_full_scale(self) -> float:
        """Sound pressure level that reads 0 dBFS: calibrator level minus the reading."""
        return self.calibrator_level_dbspl - self.reading_dbfs

    def offset_db(self, *, preamp_gain_db: float) -> float:
        """Offset in dB to add to a dBFS level to get dB SPL, at the given preamp gain.

        Args:
            preamp_gain_db: Tesira preamp gain of the measurement.

        Returns:
            ``dbspl_at_full_scale``.

        Raises:
            CalibrationMismatchError: If the gain is not the calibrated one.
        """
        if abs(preamp_gain_db - self.preamp_gain_db) > PREAMP_GAIN_MATCH_TOLERANCE_DB:
            msg = (
                f"calibration of {self.mic_id} was made at {self.preamp_gain_db:g} dB preamp gain, "
                f"measurement at {preamp_gain_db:g} dB: calibrate again at the new gain"
            )
            raise CalibrationMismatchError(msg)
        return self.dbspl_at_full_scale
