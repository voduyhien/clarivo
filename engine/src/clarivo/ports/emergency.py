"""Emergency mute port: the dedicated safety connection to the DSP (ADR-0016, ADR-0017).

Separate from ``DspController`` so that an E-STOP never waits behind the normal command queue.
The two mutes are separate calls so that the application, not the adapter, keeps the order of
ADR-0017: the voice-lift branch first, then every measurement path.
"""

from __future__ import annotations

from typing import Final, Protocol

# Each call must return or raise within this time (an adapter uses it as its socket timeout).
# Two mutes must fit the 100 ms E-STOP budget of ADR-0016/0017 with room for scheduling.
EMERGENCY_MUTE_TIMEOUT_S: Final = 0.040


class EmergencyMute(Protocol):
    """Mutes sent on the safety connection only.

    Contract: every call returns or raises within ``EMERGENCY_MUTE_TIMEOUT_S``; it never blocks
    on the normal command connection or retries by itself (the application retries).
    """

    def mute_voice_lift(self) -> None:
        """Mute ``CL_Master``: the voice-lift branch, including the G test path.

        Raises:
            DeviceConnectionError: If the safety connection is down.
            DeviceCommandError: If the DSP refused the command.
        """
        ...

    def mute_measurement(self) -> None:
        """Mute ``CL_MeasMaster``: every measurement stimulus, one command (ADR-0019).

        Raises:
            DeviceConnectionError: If the safety connection is down.
            DeviceCommandError: If the DSP refused the command.
        """
        ...
