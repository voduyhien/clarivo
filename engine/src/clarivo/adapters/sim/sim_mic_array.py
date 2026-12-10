"""An MXA920 in Steerable Coverage, in memory: its lobes come from the project (ADR-0009)."""

from __future__ import annotations

from clarivo.adapters.sim.errors import InvalidSimulationParameterError
from clarivo.domain.devices import MicArrayId
from clarivo.domain.room import Room
from clarivo.ports.mic_array import LobeReading


class SimMicArray:
    """One simulated array: lobe ``i`` of the project is on lobe channel ``i`` (1-based)."""

    def __init__(self, room: Room, array_id: MicArrayId) -> None:
        """Pick array ``array_id`` of ``room``.

        Raises:
            InvalidSimulationParameterError: If the room has no such array.
        """
        array = next((a for a in room.mic_arrays if a.id == array_id), None)
        if array is None:
            msg = f"the room has no mic array {array_id}"
            raise InvalidSimulationParameterError(msg)
        self._readings = tuple(
            LobeReading(channel, lobe.aim_point_3d(room.floor))
            for channel, lobe in enumerate(array.lobes, start=1)
        )
        self.measurement_mode = False

    def read_lobes(self) -> tuple[LobeReading, ...]:
        """Read the fixed lobes."""
        return self._readings

    def set_measurement_mode(self, *, enabled: bool) -> None:
        """Record the measurement mode (B19)."""
        self.measurement_mode = enabled
