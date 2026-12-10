"""``OperatorPrompts`` on the simulated bench: a placement moves the virtual device at once."""

from __future__ import annotations

from typing import assert_never

from clarivo.adapters.sim.sim_audio import SimAudioIO
from clarivo.ports.cancellation import CancelToken
from clarivo.ports.placement import MicAtPoint, MicAtSeat, MicAtTalkerReference, Placement, TalkerAt


class SimOperator:
    """An engineer who does every placement instantly, on the simulated sound card."""

    def __init__(self, audio: SimAudioIO) -> None:
        """Act on ``audio``, the simulated sound card that knows where the devices are."""
        self._audio = audio
        self.placements: list[Placement] = []

    def request_placement(self, placement: Placement, *, cancel: CancelToken) -> None:
        """Move the virtual M23 or talker simulator; refuse an unknown place."""
        cancel.raise_if_cancelled()
        match placement:
            case MicAtSeat(seat_id):
                self._audio.place_measurement_mic_at_seat(seat_id)
            case MicAtPoint(point_id):
                self._audio.place_measurement_mic_at_point(point_id)
            case MicAtTalkerReference(talker_id):
                self._audio.place_measurement_mic_at_talker_reference(talker_id)
            case TalkerAt(talker_id):
                self._audio.place_talker_simulator(talker_id)
            case _:
                assert_never(placement)
        self.placements.append(placement)
