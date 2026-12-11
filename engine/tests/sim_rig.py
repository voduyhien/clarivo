"""A measurement rig on the simulated bench, shared by the task 2.6 use-case tests."""

import datetime
from dataclasses import dataclass

from clarivo.adapters.memory_store.measurements import InMemoryMeasurementStore
from clarivo.adapters.sim.sim_audio import NoiseFloor, SimWiring
from clarivo.adapters.sim.sim_operator import SimOperator
from clarivo.adapters.sim.virtual_room import VirtualRoomConfig
from clarivo.application.measurement_rig import MeasurementRig
from clarivo.application.ramp import RampExecutor
from clarivo.application.safety import SafetyGuard
from clarivo.bootstrap import SimulatedBench, build_simulated_bench
from clarivo.domain.room import Room
from clarivo.ports.audio import DvsLayout
from port_fakes import FakeClock

# Bench latency after the PC for the E-STOP budget: Dante receive + Tesira, a Phase 1 figure.
EXTRA_LATENCY_S = 0.005
MEASURED_AT = datetime.datetime(2026, 12, 11, tzinfo=datetime.UTC)


@dataclass(frozen=True)
class SimRig:
    """The rig and the simulated parts a test looks at."""

    rig: MeasurementRig
    bench: SimulatedBench
    store: InMemoryMeasurementStore
    operator: SimOperator
    guard: SafetyGuard


def sim_rig(
    room: Room,
    config: VirtualRoomConfig,
    *,
    noise: NoiseFloor | None = NoiseFloor(-70.0, seed=2),  # noqa: B008 - frozen value object
    wiring: SimWiring = SimWiring(),  # noqa: B008 - frozen value object
    guard: SafetyGuard | None = None,
) -> SimRig:
    """Build the simulated bench for ``room`` and a rig on it."""
    bench = build_simulated_bench(room, config, common_latency_ms=5.0, noise=noise, wiring=wiring)
    guard = guard or SafetyGuard()
    store = InMemoryMeasurementStore()
    operator = SimOperator(bench.audio)
    rig = MeasurementRig(
        guard=guard,
        dsp=bench.dsp,
        audio=bench.audio,
        mic_arrays=tuple(bench.mic_arrays.values()),
        ramp=RampExecutor(guard, FakeClock()),
        operator=operator,
        store=store,
        layout=DvsLayout.default_for(room),
        extra_latency_s=EXTRA_LATENCY_S,
        now=lambda: MEASURED_AT,
    )
    return SimRig(rig, bench, store, operator, guard)
