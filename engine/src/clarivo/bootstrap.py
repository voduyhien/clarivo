"""Composition root: the only place where concrete adapters are wired to use cases (ADR-0001).

Uses constructor injection only; no global state, singletons or service locators (CLAUDE.md §2).
Assembly functions are added here as use cases appear; ``cli`` and ``api`` start the engine
through them.
"""

from __future__ import annotations

from dataclasses import dataclass

from clarivo.adapters.sim.sim_audio import (
    DEFAULT_BLOCK_FRAMES,
    NoiseFloor,
    SimAudioIO,
    SimWiring,
)
from clarivo.adapters.sim.sim_dsp import SimDsp, SimEmergencyMute
from clarivo.adapters.sim.sim_mic_array import SimMicArray
from clarivo.adapters.sim.virtual_room import RoomPaths, VirtualRoom, VirtualRoomConfig
from clarivo.domain.devices import MicArrayId
from clarivo.domain.room import Room


@dataclass(frozen=True, slots=True, eq=False)
class SimulatedBench:
    """Every port of the bench, simulated on a virtual room (task 2.4).

    Attributes:
        audio: The sound card (``AudioIO``); also places the M23 and the talker simulator.
        dsp: The Tesira (``DspController``).
        emergency: The safety connection (``EmergencyMute``).
        mic_arrays: One ``MicArrayController`` per MXA920.
        paths: The true paths of the virtual room, to compare measurements against.
    """

    audio: SimAudioIO
    dsp: SimDsp
    emergency: SimEmergencyMute
    mic_arrays: dict[MicArrayId, SimMicArray]
    paths: RoomPaths


def build_simulated_bench(
    room: Room,
    config: VirtualRoomConfig,
    *,
    common_latency_ms: float = 0.0,
    noise: NoiseFloor | None = NoiseFloor(),  # noqa: B008 - frozen value object
    wiring: SimWiring = SimWiring(),  # noqa: B008 - frozen value object
    block_frames: int = DEFAULT_BLOCK_FRAMES,
    realtime: bool = False,
) -> SimulatedBench:
    """Assemble the bench simulator for ``room``: no hardware, no sound.

    Args:
        room: The project's room.
        config: Virtual room settings.
        common_latency_ms: Dante + Tesira latency inside G.
        noise: Noise floor of every input; None for none.
        wiring: Cable faults for line-check tests.
        block_frames: Sound card block size, a power of two.
        realtime: Pace the sound card at the true block rate (FeedbackWatch, E-STOP timing).
    """
    paths = VirtualRoom(room, config).paths()
    dsp = SimDsp(room, common_latency_ms=common_latency_ms)
    audio = SimAudioIO(
        room,
        paths,
        dsp,
        block_frames=block_frames,
        noise=noise,
        wiring=wiring,
        realtime=realtime,
    )
    return SimulatedBench(
        audio=audio,
        dsp=dsp,
        emergency=SimEmergencyMute(dsp),
        mic_arrays={array.id: SimMicArray(room, array.id) for array in room.mic_arrays},
        paths=paths,
    )
