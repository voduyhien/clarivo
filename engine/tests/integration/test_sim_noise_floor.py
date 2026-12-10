"""Background noise through the simulated bench: the planted noise floor comes back (task 2.6)."""

import datetime
import math

import pytest

from clarivo.adapters.memory_store.measurements import InMemoryMeasurementStore
from clarivo.adapters.sim.sim_audio import PINK_LOW_HZ, NoiseFloor
from clarivo.adapters.sim.sim_operator import SimOperator
from clarivo.adapters.sim.virtual_room import (
    OctaveAbsorption,
    SurfaceAbsorption,
    VirtualRoomConfig,
)
from clarivo.application.measurement_rig import MeasurementRig
from clarivo.application.noise_floor import MeasureNoiseFloor
from clarivo.application.ramp import RampExecutor
from clarivo.application.safety import SafetyGuard
from clarivo.bootstrap import SimulatedBench, build_simulated_bench
from clarivo.domain.room import Room
from clarivo.ports.audio import DvsLayout
from clarivo.ports.cancellation import CancelToken, Progress, no_progress
from clarivo.ports.dsp_controller import LevelPoint, LevelRole
from clarivo.ports.errors import InvalidPortValueError, OperationCancelledError
from clarivo.ports.measurement_store import MeasurementKind
from clarivo.ports.placement import MicAtSeat
from port_fakes import FakeClock
from room_fixtures import valid_room

FS_HZ = 48_000.0
NOISE_DBFS = -70.0
DURATION_S = 5.0
# The simulator's noise is pink from PINK_LOW_HZ to fs/2: a band holds the share
# ln(upper / lower) / ln((fs / 2) / PINK_LOW_HZ) of the power.
# Welch scatter over 5 s is 0.37 dB (one sigma) at 100 Hz, less above (dsp.noise); 1.2 dB is
# about three sigma in the narrowest band.
TOLERANCE_DB = 1.2


def _bench_and_rig(room: Room) -> tuple[SimulatedBench, MeasurementRig, InMemoryMeasurementStore]:
    config = VirtualRoomConfig(
        fs_hz=FS_HZ,
        absorption=SurfaceAbsorption.uniform(OctaveAbsorption.uniform(0.3)),
        ir_length_s=0.3,
        seed=4,
    )
    bench = build_simulated_bench(room, config, noise=NoiseFloor(NOISE_DBFS, seed=7))
    guard, store = SafetyGuard(), InMemoryMeasurementStore()
    rig = MeasurementRig(
        guard=guard,
        dsp=bench.dsp,
        audio=bench.audio,
        mic_arrays=tuple(bench.mic_arrays.values()),
        ramp=RampExecutor(guard, FakeClock()),
        operator=SimOperator(bench.audio),
        store=store,
        layout=DvsLayout.default_for(room),
        extra_latency_s=0.005,
        now=lambda: datetime.datetime(2026, 12, 10, tzinfo=datetime.UTC),
    )
    return bench, rig, store


def test_the_planted_noise_floor_is_measured_in_every_band_and_receiver() -> None:
    room = valid_room()
    bench, rig, store = _bench_and_rig(room)
    steps: list[Progress] = []
    result = MeasureNoiseFloor(rig, duration_s=DURATION_S).run(
        room, MicAtSeat(room.seats[0].id), cancel=CancelToken(), progress=steps.append
    )
    assert len(result.levels_dbfs) == 1 + len(room.channel_map.lobe_inputs)
    for levels in result.levels_dbfs:
        for band, level in zip(result.bands, levels, strict=True):
            share = math.log(band.upper_hz / band.lower_hz) / math.log(FS_HZ / 2 / PINK_LOW_HZ)
            assert level == pytest.approx(NOISE_DBFS + 10 * math.log10(share), abs=TOLERANCE_DB)
    record = store.get(result.measurement_id)
    assert record.kind is MeasurementKind.NOISE
    assert record.ir.samples.shape == (int(DURATION_S * FS_HZ), len(result.receivers))
    assert steps[-1].fraction == 1.0
    # Nothing was played: the stimulus mute never opened.
    # Every CL_MeasMute channel muted again, not only channel 1 (L12 review T1).
    meas_mute = LevelPoint(LevelRole.MEASUREMENT_MUTE)
    n_channels = bench.dsp.measurement_mute_layout.n_channels
    assert all(bench.dsp.is_muted(meas_mute, ch) for ch in range(1, n_channels + 1))
    assert bench.dsp.is_muted(LevelPoint(LevelRole.MEASUREMENT_MASTER), 1)


def test_a_cancel_stores_nothing() -> None:
    room = valid_room()
    _, rig, store = _bench_and_rig(room)
    cancel = CancelToken()
    cancel.cancel("engineer stopped")
    with pytest.raises(OperationCancelledError):
        MeasureNoiseFloor(rig, duration_s=DURATION_S).run(
            room, MicAtSeat(room.seats[0].id), cancel=cancel, progress=no_progress
        )
    assert store.list_records(room.id) == ()


def test_the_duration_must_be_positive() -> None:
    _, rig, _ = _bench_and_rig(valid_room())
    with pytest.raises(InvalidPortValueError):
        MeasureNoiseFloor(rig, duration_s=0.0)
