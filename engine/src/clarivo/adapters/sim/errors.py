"""Errors of the simulated devices and virtual room."""


class SimulationError(Exception):
    """Base class of the simulator errors."""


class InvalidSimulationParameterError(SimulationError, ValueError):
    """A simulation parameter is out of range."""


class UnsupportedRoomError(SimulationError, ValueError):
    """The room cannot be simulated (only axis-aligned box rooms are, ADR-0007)."""
