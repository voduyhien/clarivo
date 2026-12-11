"""Line check on the simulated classroom: the cable faults SimWiring plants are found (task 2.6).

Phase file, task 2.6: one inverted channel and one swapped pair must be reported, and nothing
else. A muted amplifier channel must read as no signal and a channel 10 dB down as a level
fault. The virtual room is the 12 x 9 x 3.2 m classroom with two MXA920 and eight loudspeakers.
"""

import dataclasses
import datetime
import functools
from collections.abc import Callable

import pytest

from clarivo.adapters.memory_store.measurements import InMemoryMeasurementStore
from clarivo.adapters.sim.sim_audio import NoiseFloor, SimWiring
from clarivo.adapters.sim.sim_operator import SimOperator
from clarivo.adapters.sim.virtual_room import (
    OctaveAbsorption,
    SurfaceAbsorption,
    VirtualRoomConfig,
)
from clarivo.application.line_check import OutputCheck, RunLineCheck
from clarivo.application.measurement_rig import MeasurementRig
from clarivo.application.ramp import RampExecutor
from clarivo.application.safety import SafetyGuard
from clarivo.bootstrap import SimulatedBench, build_simulated_bench
from clarivo.domain.channels import OutputChannel, SpeakerZone
from clarivo.domain.room import Room
from clarivo.model.wiring import PolarityVerdict, WiringVerdict
from clarivo.ports.audio import DvsLayout
from clarivo.ports.cancellation import CancelToken, no_progress
from clarivo.ports.dsp_controller import LevelPoint, LevelRole
from clarivo.ports.measurement_store import MeasurementKind
from clarivo.ports.placement import MicAtSeat
from classroom_fixture import classroom
from port_fakes import FakeClock

pytestmark = pytest.mark.slow

FS_HZ = 48_000.0
# Bench latency after the PC for the E-STOP budget: Dante receive + Tesira, a Phase 1 figure.
EXTRA_LATENCY_S = 0.005
# The M23 at seat R1C2 (4.5, 2.0): it hears every loudspeaker and sits 2.5 m off the arrays'
# line y = 4.5 m, so mirror-image loudspeakers arrive at different times (review B1).
MIC_SEAT_INDEX = 1
# Seat R2C2 (4.5, 4.5) lies on that line.
ON_MIRROR_LINE_SEAT_INDEX = 5


def _config() -> VirtualRoomConfig:
    return VirtualRoomConfig(
        fs_hz=FS_HZ,
        absorption=SurfaceAbsorption.uniform(OctaveAbsorption.uniform(0.3)),
        ir_length_s=0.5,
        seed=4,
    )


_CORRECT = SimWiring()


def _run(
    room: Room,
    wiring: SimWiring = _CORRECT,
    *,
    prepare: Callable[[SimulatedBench], None] | None = None,
    mic_seat: int = MIC_SEAT_INDEX,
) -> tuple[tuple[OutputCheck, ...], SimulatedBench, InMemoryMeasurementStore, SimOperator]:
    bench = build_simulated_bench(
        room, _config(), common_latency_ms=5.0, noise=NoiseFloor(-70.0, seed=2), wiring=wiring
    )
    if prepare is not None:
        prepare(bench)
    guard = SafetyGuard()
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
        now=lambda: datetime.datetime(2026, 12, 10, tzinfo=datetime.UTC),
    )
    mic = MicAtSeat(room.seats[mic_seat].id)
    checks = RunLineCheck(rig).run(room, mic, cancel=CancelToken(), progress=no_progress)
    return checks, bench, store, operator


@functools.cache
def _faulty() -> tuple[tuple[OutputCheck, ...], Room]:
    room = classroom()
    checks, *_ = _run(room, SimWiring(connections={2: 3, 3: 2}, inverted=frozenset({6})))
    return checks, room


@functools.cache
def _clean() -> tuple[
    tuple[OutputCheck, ...], SimulatedBench, InMemoryMeasurementStore, SimOperator, Room
]:
    room = classroom()
    return (*_run(room), room)


def _problems(checks: tuple[OutputCheck, ...]) -> dict[int, tuple[str, ...]]:
    return {c.tesira_output: c.problems for c in checks if c.problems}


def test_a_correct_installation_passes() -> None:
    checks, *_ = _clean()
    assert _problems(checks) == {}
    assert all(c.wiring is not None and c.wiring.n_receivers == 3 for c in checks)


def test_the_planted_faults_are_found_and_nothing_else() -> None:
    checks, _ = _faulty()
    assert _problems(checks) == {
        2: ("wrong_loudspeaker",),
        3: ("wrong_loudspeaker",),
        6: ("inverted",),
    }


def test_a_swapped_output_names_the_loudspeaker_it_reaches() -> None:
    checks, _ = _faulty()
    by_output = {c.tesira_output: c for c in checks}
    assert by_output[2].wiring is not None
    assert by_output[2].wiring.verdict is WiringVerdict.REACHES_OTHER
    assert by_output[2].wiring.reached == by_output[3].speaker_ids[0]
    assert by_output[3].wiring is not None
    assert by_output[3].wiring.reached == by_output[2].speaker_ids[0]
    assert by_output[6].polarity is PolarityVerdict.INVERTED


def test_a_muted_amplifier_channel_has_no_signal() -> None:
    def mute_output_5(bench: SimulatedBench) -> None:
        bench.dsp.set_mute(LevelPoint(LevelRole.SPEAKER_LEVEL, 5), 1, muted=True)

    checks, *_ = _run(classroom(), prepare=mute_output_5)
    assert _problems(checks) == {5: ("no_signal",)}


def test_a_channel_10_db_down_is_a_level_fault() -> None:
    def lower_output_7(bench: SimulatedBench) -> None:
        bench.dsp.set_level(LevelPoint(LevelRole.SPEAKER_LEVEL, 7), 1, -10.0)

    checks, *_ = _run(classroom(), prepare=lower_output_7)
    assert _problems(checks) == {7: ("level",)}
    level = {c.tesira_output: c.level for c in checks}[7]
    assert level is not None
    # 10 dB down against the median of eight: about -10 dB; the others scatter by +-2 dB.
    assert level.deviation_db == pytest.approx(-10.0, abs=2.0)


def test_a_shared_output_is_left_for_a_manual_check() -> None:
    room = classroom()
    last = room.zones[-1]
    shared = OutputChannel(7, tuple(sid for ch in last.output_channels for sid in ch.speaker_ids))
    room = dataclasses.replace(
        room, zones=(*room.zones[:-1], SpeakerZone(last.id, last.name, (shared,)))
    )
    checks, _, store, _ = _run(room)
    assert _problems(checks) == {7: ("manual_check",)}
    swept = {r.source.tesira_output for r in store.list_records(room.id)}  # type: ignore[union-attr]
    assert swept == set(range(1, 7))


def test_every_sweep_is_stored_and_the_bench_is_left_safe() -> None:
    checks, bench, store, operator, room = _clean()
    records = store.list_records(room.id, MeasurementKind.LINE_CHECK)
    assert {r.id for r in records} == {c.measurement_id for c in checks}
    assert all(r.meas_in_gain_db is not None for r in records)
    assert operator.placements == [MicAtSeat(room.seats[MIC_SEAT_INDEX].id)]
    # Every CL_MeasMute channel muted again, not only channel 1 (L12 review T1).
    meas_mute = LevelPoint(LevelRole.MEASUREMENT_MUTE)
    n_channels = bench.dsp.measurement_mute_layout.n_channels
    assert all(bench.dsp.is_muted(meas_mute, ch) for ch in range(1, n_channels + 1))
    assert all(not array.measurement_mode for array in bench.mic_arrays.values())


def test_a_mirror_swap_is_found_with_the_m23_off_the_mirror_line() -> None:
    checks, *_ = _run(classroom(), SimWiring(connections={1: 5, 5: 1}))
    assert _problems(checks) == {1: ("wrong_loudspeaker",), 5: ("wrong_loudspeaker",)}


def test_on_the_mirror_line_mirror_loudspeakers_are_not_called_correct() -> None:
    # Review B1: before the fix this read as "all as drawn".
    room = classroom()
    checks, *_ = _run(room, SimWiring(connections={1: 5, 5: 1}), mic_seat=ON_MIRROR_LINE_SEAT_INDEX)
    by_output = {c.tesira_output: c for c in checks}
    for j in (1, 5):
        wiring = by_output[j].wiring
        assert wiring is not None
        assert wiring.verdict is WiringVerdict.UNVERIFIED
        assert set(wiring.fitting) == {room.speakers[0].id, room.speakers[4].id}
