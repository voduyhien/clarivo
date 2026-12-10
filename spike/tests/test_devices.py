"""Tests for device selection and the console operator (no audio hardware)."""

import io
import os
import sys

import pytest

from bench.console import SAFE_STATE_STEPS, ConsoleOperator, safe_state_banner
from bench.dvs_io import DeviceNotFoundError, select_device

DEVICES = [
    {"name": "MacBook Pro Microphone", "max_input_channels": 1, "max_output_channels": 0},
    {"name": "Dante Virtual Soundcard", "max_input_channels": 64, "max_output_channels": 64},
]


class TestSelectDevice:
    def test_name_is_a_case_insensitive_substring(self) -> None:
        assert select_device(DEVICES, "dante virtual", n_inputs=20, n_outputs=2) == 1

    def test_too_few_channels_is_refused(self) -> None:
        with pytest.raises(DeviceNotFoundError, match="fewer"):
            select_device(DEVICES, "Dante", n_inputs=65, n_outputs=2)

    def test_unknown_name_lists_the_devices(self) -> None:
        with pytest.raises(DeviceNotFoundError, match="MacBook Pro Microphone"):
            select_device(DEVICES, "RME", n_inputs=1, n_outputs=1)


class TestConsoleOperator:
    @pytest.mark.parametrize(
        ("answer", "expected"),
        [("y\n", True), ("YES\n", True), ("\n", False), ("n\n", False), ("", False)],
    )
    def test_only_an_explicit_yes_confirms(self, answer: str, expected: bool) -> None:
        operator = ConsoleOperator(stdin=io.StringIO(answer), stdout=io.StringIO())
        assert operator.confirm("Play?") is expected

    def test_wait_shows_the_instruction_and_reads_a_line(self) -> None:
        stdin = io.StringIO("\nnext\n")
        stdout = io.StringIO()
        ConsoleOperator(stdin=stdin, stdout=stdout).wait("Select zone Z1 on CL_MeasRouter")
        assert "Select zone Z1" in stdout.getvalue()
        assert stdin.readline() == "next\n"

    @pytest.mark.skipif(sys.platform == "win32", reason="POSIX select on a pipe")
    def test_poll_estop_sees_a_pending_line(self) -> None:
        read_fd, write_fd = os.pipe()
        with os.fdopen(read_fd) as stdin, os.fdopen(write_fd, "w") as writer:
            operator = ConsoleOperator(stdin=stdin, stdout=io.StringIO())
            assert operator.poll_estop() is False
            writer.write("\n")
            writer.flush()
            assert operator.poll_estop() is True
            assert operator.poll_estop() is False


class TestSafeStateBanner:
    def test_measure_h_mutes_the_measurement_path(self) -> None:
        # The H/S stimulus enters after CL_Master (docs/spec/tesira-template.md §1), so muting
        # CL_Master alone is not enough: ADR-0019 mutes CL_MeasMaster, or the router by hand.
        banner = safe_state_banner("measure-h", reason="E-STOP")
        assert "Mute CL_MeasMaster" in banner
        assert "CL_MeasRouter" in banner

    def test_measure_g_mutes_cl_master(self) -> None:
        assert "Mute CL_Master" in safe_state_banner("measure-g", reason="E-STOP")

    def test_survey_mutes_the_measurement_path_and_restores_the_mxa920(self) -> None:
        # A survey may stop with IntelliMix still on (scenario intellimix_on).
        steps = SAFE_STATE_STEPS["survey"]
        assert steps.startswith(SAFE_STATE_STEPS["measure-h"])
        assert "IntelliMix" in steps
