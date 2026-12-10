"""Unit tests for the measurement-mic level calibration (ADR-0002), task 2.1."""

import datetime
import math

import numpy as np
import pytest

from clarivo.domain.calibration import MicCalibration
from clarivo.domain.errors import CalibrationMismatchError, InvalidCalibrationError
from clarivo.dsp.calibration import dbfs_to_dbspl

CALIBRATED_ON = datetime.date(2026, 12, 8)


def _calibration(gain_db: float = 36.0) -> MicCalibration:
    # A 94 dB SPL calibrator on the M23 reads -26 dBFS at the Tesira input with 36 dB of gain.
    return MicCalibration(
        mic_id="M23 #1234",
        calibrator_level_dbspl=94.0,
        reading_dbfs=-26.0,
        preamp_gain_db=gain_db,
        calibrated_on=CALIBRATED_ON,
    )


class TestMicCalibration:
    def test_full_scale_maps_to_the_calibrator_level_plus_the_reading_margin(self) -> None:
        assert _calibration().dbspl_at_full_scale == pytest.approx(120.0)

    def test_offset_at_the_calibrated_gain(self) -> None:
        assert _calibration().offset_db(preamp_gain_db=36.0) == pytest.approx(120.0)

    def test_other_gain_is_refused(self) -> None:
        # Open question A6 (proposal): never correct by the nominal gain difference.
        with pytest.raises(CalibrationMismatchError, match="42"):
            _calibration().offset_db(preamp_gain_db=42.0)

    @pytest.mark.parametrize(
        "changes",
        [
            {"calibrator_level_dbspl": math.nan},
            {"reading_dbfs": 0.5},
            {"reading_dbfs": math.inf},
            {"preamp_gain_db": math.nan},
            {"mic_id": " "},
        ],
    )
    def test_invalid_values_are_refused(self, changes: dict[str, object]) -> None:
        fields: dict[str, object] = {
            "mic_id": "M23",
            "calibrator_level_dbspl": 94.0,
            "reading_dbfs": -26.0,
            "preamp_gain_db": 36.0,
            "calibrated_on": CALIBRATED_ON,
        } | changes
        with pytest.raises(InvalidCalibrationError):
            MicCalibration(**fields)  # type: ignore[arg-type]


class TestDbfsToDbspl:
    def test_levels_are_shifted_by_the_offset(self) -> None:
        # -20 dBFS is 6 dB above the -26 dBFS calibrator reading: 100 dB SPL.
        levels = dbfs_to_dbspl(np.array([-20.0, -26.0]), _calibration(), preamp_gain_db=36.0)
        np.testing.assert_allclose(levels, [100.0, 94.0])

    def test_other_gain_is_refused(self) -> None:
        with pytest.raises(CalibrationMismatchError):
            dbfs_to_dbspl(np.array([-20.0]), _calibration(), preamp_gain_db=30.0)
