"""Conversion of measured levels from dBFS to dB SPL with a microphone calibration (ADR-0002)."""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

from clarivo.domain.calibration import MicCalibration
from clarivo.dsp.signals import require_finite_non_empty


def dbfs_to_dbspl(
    levels_dbfs: NDArray[np.float64], calibration: MicCalibration, *, preamp_gain_db: float
) -> NDArray[np.float64]:
    """Convert levels in dBFS to dB SPL.

    Args:
        levels_dbfs: RMS levels at the measurement-mic input in dB re full-scale peak (the
            convention of ``MicCalibration.reading_dbfs``), any shape.
        calibration: Calibration of that microphone.
        preamp_gain_db: Tesira preamp gain during the measurement.

    Returns:
        Levels in dB SPL, same shape.

    Raises:
        InvalidSignalError: If the levels are empty or not finite.
        CalibrationMismatchError: If the gain is not the calibrated one.
    """
    require_finite_non_empty(levels_dbfs, "levels_dbfs")
    return np.asarray(
        levels_dbfs + calibration.offset_db(preamp_gain_db=preamp_gain_db), dtype=np.float64
    )
