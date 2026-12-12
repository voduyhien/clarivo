"""E-STOP ports: the safety process signal and its safety connection (ADR-0016 to ADR-0019).

``EstopSignal`` tells the safety process that the E-STOP tripped (ADR-0018). ``EmergencyMute`` is
the dedicated safety connection that process uses: separate from ``DspController`` so that an
E-STOP never waits behind the normal command queue. The two mutes are separate calls so that the
application, not the adapter, keeps the order of ADR-0017: the voice-lift branch first, then
every measurement path.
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


class EstopSignal(Protocol):
    """Tells the safety process that the E-STOP tripped (ADR-0018 §2).

    Contract: ``signal()`` writes a few bytes to a local pipe and returns; it never waits for the
    network, a lock held by another thread or the safety process's answer. It may raise if the
    pipe is broken (the process is gone); ``SafetyGuard.trip()`` logs that and goes on.
    """

    def signal(self) -> None:
        """Tell the safety process to send both E-STOP mutes now."""
        ...

    def is_ready(self) -> bool:
        """True while the safety process runs and its safety session to the DSP is open.

        ``SafetyGuard.reset()`` refuses to re-arm otherwise: without it the DSP cannot be muted
        (ADR-0018 "Hệ quả").
        """
        ...
