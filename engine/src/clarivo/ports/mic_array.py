"""Ceiling microphone array port: Shure MXA920 in Steerable Coverage (ADR-0009).

The parameter names behind these calls are TO VERIFY (``docs/spec/device-protocols.md`` §2); the
adapter converts the device's own units into room coordinates.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from clarivo.domain.geometry import Point3D
from clarivo.ports.checks import require_device_number


@dataclass(frozen=True, slots=True)
class LobeReading:
    """One lobe as the array reports it.

    Attributes:
        channel: Lobe channel of the array, 1-based (one Dante output per lobe).
        aim: Aim point of the lobe in the room frame.
    """

    channel: int
    aim: Point3D

    def __post_init__(self) -> None:
        require_device_number(self.channel, "lobe channel")


class MicArrayController(Protocol):
    """Reads lobes and switches one array into measurement mode."""

    def read_lobes(self) -> tuple[LobeReading, ...]:
        """Read the fixed lobes of the array."""
        ...

    def set_measurement_mode(self, *, enabled: bool) -> None:
        """Bypass automix, AEC, noise reduction and AGC while measuring (B19), or restore them."""
        ...
