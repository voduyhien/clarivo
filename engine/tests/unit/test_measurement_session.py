"""SafeMeasurementSession: an error during a measurement leaves the system safe (CLAUDE.md §6)."""

import pytest

from clarivo.application import SafetyGuard
from clarivo.application.errors import EmergencyStopActiveError
from clarivo.application.measurement_session import SafeMeasurementSession
from clarivo.ports.errors import DeviceConnectionError, OperationCancelledError
from port_fakes import FakeDsp


def test_a_clean_run_changes_nothing() -> None:
    guard, dsp = SafetyGuard(), FakeDsp()
    with SafeMeasurementSession(guard, dsp):
        pass
    assert not guard.is_tripped()
    assert dsp.calls == []


def test_an_error_trips_and_restores_the_safe_state() -> None:
    guard, dsp = SafetyGuard(), FakeDsp()
    with (
        pytest.raises(DeviceConnectionError, match="Tesira lost"),
        SafeMeasurementSession(guard, dsp),
    ):
        raise DeviceConnectionError("Tesira lost")
    assert guard.is_tripped()
    assert "DeviceConnectionError" in (guard.trip_reason or "")
    assert dsp.calls == [("restore_safe_state", None)]


def test_a_cancel_restores_without_a_trip() -> None:
    guard, dsp = SafetyGuard(), FakeDsp()
    with pytest.raises(OperationCancelledError), SafeMeasurementSession(guard, dsp):
        raise OperationCancelledError("operator")
    assert not guard.is_tripped()
    assert dsp.calls == [("restore_safe_state", None)]


def test_an_estop_inside_restores_the_safe_state() -> None:
    guard, dsp = SafetyGuard(), FakeDsp()
    guard.trip("operator")
    with pytest.raises(EmergencyStopActiveError), SafeMeasurementSession(guard, dsp):
        raise EmergencyStopActiveError("tripped")
    assert guard.trip_reason == "operator"
    assert dsp.calls == [("restore_safe_state", None)]


def test_a_failed_restore_is_attached_to_the_original_error() -> None:
    guard, dsp = SafetyGuard(), FakeDsp(fail_on="restore_safe_state")
    with pytest.raises(ValueError, match="bad value") as caught, SafeMeasurementSession(guard, dsp):
        raise ValueError("bad value")
    assert any("safe state" in note for note in caught.value.__notes__)
    assert guard.is_tripped()
