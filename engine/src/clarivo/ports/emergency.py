"""Emergency mute port: the dedicated safety connection to the DSP (ADR-0016, ADR-0017).

Separate from ``DspController`` so that an E-STOP never waits behind the normal command queue.
The two mutes are separate calls so that the application, not the adapter, keeps the order of
ADR-0017: the voice-lift branch first, then every measurement path.
"""

from __future__ import annotations

from typing import Protocol


class EmergencyMute(Protocol):
    """Mutes sent on the safety connection only."""

    def mute_voice_lift(self) -> None:
        """Mute ``CL_Master``: the voice-lift branch, including the G test path.

        Raises:
            DeviceConnectionError: If the safety connection is down.
            DeviceCommandError: If the DSP refused the command.
        """
        ...

    def mute_measurement(self) -> None:
        """Mute ``CL_MeasMute``: every output of the measurement router.

        Raises:
            DeviceConnectionError: If the safety connection is down.
            DeviceCommandError: If the DSP refused the command.
        """
        ...
