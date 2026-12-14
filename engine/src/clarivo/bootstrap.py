"""Composition root: the only place where concrete adapters are wired to use cases (ADR-0001).

Uses constructor injection only; no global state, singletons or service locators (CLAUDE.md §2).
Assembly functions are added here as use cases appear; ``cli`` and ``api`` start the engine
through them.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field

from clarivo.adapters.safety_process.process import (
    START_TIMEOUT_S,
    SafetyProcess,
    SafetyProcessConfig,
)
from clarivo.adapters.sim.sim_audio import (
    DEFAULT_BLOCK_FRAMES,
    NoiseFloor,
    SimAudioIO,
    SimWiring,
)
from clarivo.adapters.sim.sim_dsp import SimDsp, SimEmergencyMute
from clarivo.adapters.sim.sim_mic_array import SimMicArray
from clarivo.adapters.sim.virtual_room import RoomPaths, VirtualRoom, VirtualRoomConfig
from clarivo.api.pairing import MIN_LOCAL_TOKEN_CHARACTERS, Pairing
from clarivo.api.server import ApiServer
from clarivo.application.estop import EstopReports, ReportListener
from clarivo.application.safety import DEFAULT_OUTPUT_CEILINGS, OutputCeilings, SafetyGuard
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


@dataclass(frozen=True, slots=True, eq=False)
class SafetySystem:
    """The guard, wired to a running safety process (ADR-0018).

    Attributes:
        guard: The session's ``SafetyGuard``; every trip signals the process.
        process: The safety process; it alone sends the Tesira E-STOP mutes.
        reports: The E-STOP reports, for the UI.
    """

    guard: SafetyGuard
    process: SafetyProcess
    reports: EstopReports

    def close(self) -> None:
        """Stop the safety process; mutes nothing (the voice lift keeps running)."""
        self.process.close()


def start_safety_system(
    config: SafetyProcessConfig,
    *,
    ceilings: OutputCeilings = DEFAULT_OUTPUT_CEILINGS,
    on_report: ReportListener | None = None,
    start_timeout_s: float = START_TIMEOUT_S,
) -> SafetySystem:
    """Start the safety process and return the guard wired to it.

    Returns only once the process has its safety session to the Tesira open, so nothing can
    play before the E-STOP can mute (ADR-0018 "Hệ quả").

    Args:
        config: Where the safety process connects (a Tesira, or the fake TTP server).
        ceilings: Level ceiling of each output path.
        on_report: Called on every E-STOP report; must return quickly.
        start_timeout_s: How long to wait for the process to be ready.

    Raises:
        SafetyProcessError: If the process did not get ready in time.
    """
    process = SafetyProcess(config)
    guard = SafetyGuard(ceilings, signal=process)
    reports = EstopReports(on_report)
    process.start(guard, reports, start_timeout_s=start_timeout_s)
    return SafetySystem(guard=guard, process=process, reports=reports)


@dataclass(frozen=True, slots=True)
class ApiSettings:
    """How the engine's API starts (task 3.2).

    Attributes:
        local_token: The token the desktop shell shares with its UI; never shown in ``repr``.
        port: Loopback port; 0 picks a free one.
    """

    local_token: str = field(repr=False)
    port: int = 0

    def __post_init__(self) -> None:
        if len(self.local_token) < MIN_LOCAL_TOKEN_CHARACTERS:
            msg = f"the token must have at least {MIN_LOCAL_TOKEN_CHARACTERS} characters"
            raise ValueError(msg)


def _ignore_port(_: int) -> None:
    """Default ``on_ready``: nobody to tell."""


async def run_api(settings: ApiSettings, *, on_ready: Callable[[int], None] = _ignore_port) -> None:
    """Serve the API on loopback until cancelled.

    No device is connected yet, so the guard has no safety process: nothing can play until
    step ② connects the Tesira and starts it (task 3.5), and ``server.info`` gives no direct
    E-STOP port until then.

    Args:
        settings: Token and port.
        on_ready: Called with the port once the API listens.
    """
    server = ApiServer(
        guard=SafetyGuard(), pairing=Pairing(settings.local_token), local_port=settings.port
    )
    await server.start()
    try:
        on_ready(server.local_port)
        await asyncio.Future()
    finally:
        await server.close()
