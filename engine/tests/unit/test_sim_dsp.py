"""Bench simulator devices: SimDsp, SimEmergencyMute, SimMicArray (task 2.4 PR 3)."""

import threading

import pytest

from clarivo.adapters.sim.errors import InvalidSimulationParameterError
from clarivo.adapters.sim.sim_dsp import SimDsp, SimEmergencyMute
from clarivo.adapters.sim.sim_mic_array import SimMicArray
from clarivo.model.dsp_matrix import Crosspoint
from clarivo.ports.dsp_controller import (
    CrosspointSetting,
    EqPoint,
    EqRole,
    LevelPoint,
    LevelRole,
    MeasurementRoute,
    PeqBand,
    RouteTarget,
)
from clarivo.ports.errors import DeviceCommandError, DeviceConnectionError
from room_fixtures import valid_room

MASTER = LevelPoint(LevelRole.MASTER)
MEAS_MASTER = LevelPoint(LevelRole.MEASUREMENT_MASTER)
MEAS_MUTE = LevelPoint(LevelRole.MEASUREMENT_MUTE)
INPUT_GAIN = LevelPoint(LevelRole.INPUT_GAIN)


# valid_room: 2 zones on Tesira outputs 1-4, so CL_MeasMute has 2 + 4 + 1 channels (L12).
MEAS_MUTE_CHANNELS = range(1, 8)


def _open(dsp: SimDsp) -> None:
    dsp.set_mute(MASTER, 1, muted=False)
    dsp.set_mute(MEAS_MASTER, 1, muted=False)
    for channel in MEAS_MUTE_CHANNELS:
        dsp.set_mute(MEAS_MUTE, channel, muted=False)


def _all_meas_muted(dsp: SimDsp) -> bool:
    return all(dsp.is_muted(MEAS_MUTE, channel) for channel in MEAS_MUTE_CHANNELS)


class TestSafeState:
    def test_starts_in_the_safe_preset(self) -> None:
        # ADR-0017: normal operation keeps the measurement router muted; the safe preset also
        # mutes CL_Master.
        dsp = SimDsp(valid_room())
        assert dsp.is_muted(MASTER, 1)
        assert dsp.is_muted(MEAS_MASTER, 1)
        assert _all_meas_muted(dsp)
        assert dsp.route == MeasurementRoute(RouteTarget.NONE)

    def test_restore_safe_state_mutes_both(self) -> None:
        dsp = SimDsp(valid_room())
        _open(dsp)
        dsp.restore_safe_state()
        assert dsp.is_muted(MASTER, 1)
        assert dsp.is_muted(MEAS_MASTER, 1)
        assert _all_meas_muted(dsp)

    def test_cl_meas_mute_has_one_channel_per_router_output(self) -> None:
        dsp = SimDsp(valid_room())
        assert dsp.measurement_mute_layout.n_channels == len(MEAS_MUTE_CHANNELS)
        with pytest.raises(DeviceCommandError):
            dsp.set_mute(MEAS_MUTE, len(MEAS_MUTE_CHANNELS) + 1, muted=True)

    def test_only_the_routed_channel_reaches_the_audio_path(self) -> None:
        dsp = SimDsp(valid_room())
        assert dsp.measurement_gain_db() is None  # nothing routed
        dsp.route_measurement(MeasurementRoute(RouteTarget.ZONE, 2))
        dsp.set_mute(MEAS_MASTER, 1, muted=False)
        dsp.set_mute(MEAS_MUTE, 1, muted=False)  # zone 1's channel: not the routed one
        assert dsp.measurement_gain_db() is None
        dsp.set_mute(MEAS_MUTE, 2, muted=False)
        assert dsp.measurement_gain_db() == 0.0
        dsp.set_mute(MEAS_MASTER, 1, muted=True)  # ADR-0019: the master closes every route
        assert dsp.measurement_gain_db() is None


class TestBlocks:
    def test_rejects_a_channel_the_block_does_not_have(self) -> None:
        # A Tesira answers -ERR for a channel outside the block; the simulator does the same.
        dsp = SimDsp(valid_room())
        with pytest.raises(DeviceCommandError):
            dsp.set_level(MASTER, 2, 0.0)
        with pytest.raises(DeviceCommandError):
            dsp.set_level(LevelPoint(LevelRole.ZONE_LEVEL, 3), 1, 0.0)
        with pytest.raises(DeviceCommandError):
            dsp.set_level(LevelPoint(LevelRole.SPEAKER_LEVEL, 5), 1, 0.0)
        with pytest.raises(DeviceCommandError):
            dsp.set_level(INPUT_GAIN, 3, 0.0)

    def test_rejects_a_level_that_is_not_a_number(self) -> None:
        with pytest.raises(DeviceCommandError):
            SimDsp(valid_room()).set_level(MASTER, 1, float("nan"))

    def test_rejects_a_crosspoint_outside_the_matrix(self) -> None:
        dsp = SimDsp(valid_room())
        with pytest.raises(DeviceCommandError):
            dsp.set_crosspoint(CrosspointSetting(3, 1, level_db=0.0, delay_ms=0.0, enabled=True))
        with pytest.raises(DeviceCommandError):
            dsp.set_crosspoint(CrosspointSetting(1, 3, level_db=0.0, delay_ms=0.0, enabled=True))

    def test_rejects_a_route_to_a_missing_zone_or_output(self) -> None:
        dsp = SimDsp(valid_room())
        with pytest.raises(DeviceCommandError):
            dsp.route_measurement(MeasurementRoute(RouteTarget.ZONE, 3))
        with pytest.raises(DeviceCommandError):
            dsp.route_measurement(MeasurementRoute(RouteTarget.OUTPUT, 5))

    def test_keeps_eq_settings(self) -> None:
        dsp = SimDsp(valid_room())
        point = EqPoint(EqRole.SPEAKER, 2)
        band = PeqBand(1, 1, frequency_hz=250.0, gain_db=-6.0, q=4.0, bypassed=False)
        dsp.set_peq_band(point, band)
        assert dsp.peq_bands[(point, 1, 1)] == band

    def test_a_snapshot_also_restores_mutes_and_route(self) -> None:
        dsp = SimDsp(valid_room())
        snapshot = dsp.take_snapshot()
        _open(dsp)
        dsp.route_measurement(MeasurementRoute(RouteTarget.ZONE, 1))
        dsp.restore_snapshot(snapshot)
        assert dsp.is_muted(MASTER, 1)
        assert dsp.route == MeasurementRoute(RouteTarget.NONE)


class TestMatrixSettings:
    def test_g_is_read_back_by_lobe_and_zone(self) -> None:
        room = valid_room()
        dsp = SimDsp(room, common_latency_ms=4.0)
        lobe_a, lobe_b = (lobe.id for _, lobe in room.lobes)
        left, right = (zone.id for zone in room.zones)
        dsp.set_crosspoint(CrosspointSetting(1, 2, level_db=-6.0, delay_ms=10.0, enabled=True))
        dsp.set_crosspoint(CrosspointSetting(2, 1, level_db=-9.0, delay_ms=12.0, enabled=True))
        dsp.set_crosspoint(CrosspointSetting(2, 2, level_db=0.0, delay_ms=0.0, enabled=False))
        dsp.set_level(INPUT_GAIN, 2, -1.5)
        dsp.set_level(MASTER, 1, -3.0)
        dsp.set_level(LevelPoint(LevelRole.ZONE_LEVEL, 1), 1, -2.0)
        g = dsp.matrix_settings()
        assert dict(g.crosspoints) == {
            (right, lobe_a): Crosspoint(-6.0, 10.0),
            (left, lobe_b): Crosspoint(-9.0, 12.0),
        }
        assert g.input_gain_db[lobe_b] == -1.5
        assert g.master_db == -3.0
        assert g.zone_level_db[left] == -2.0
        assert g.common_latency_ms == 4.0

    def test_a_muted_stage_leaves_its_crosspoints_out(self) -> None:
        # model/dsp_matrix: "A muted stage is expressed by leaving its crosspoints out."
        room = valid_room()
        dsp = SimDsp(room)
        for tesira_input in (1, 2):
            for zone_output in (1, 2):
                dsp.set_crosspoint(
                    CrosspointSetting(tesira_input, zone_output, 0.0, 0.0, enabled=True)
                )
        dsp.set_mute(INPUT_GAIN, 1, muted=True)
        dsp.set_mute(LevelPoint(LevelRole.ZONE_LEVEL, 2), 1, muted=True)
        lobe_b = room.lobes[1][1].id
        left = room.zones[0].id
        assert set(dsp.matrix_settings().crosspoints) == {(left, lobe_b)}

    def test_voice_lift_is_open_only_with_master_unmuted(self) -> None:
        dsp = SimDsp(valid_room())
        assert not dsp.voice_lift_open
        dsp.set_mute(MASTER, 1, muted=False)
        assert dsp.voice_lift_open


class TestEmergencyMute:
    def test_mutes_master_and_measurement_in_the_same_dsp(self) -> None:
        dsp = SimDsp(valid_room())
        _open(dsp)
        muter = SimEmergencyMute(dsp)
        muter.mute_voice_lift()
        assert dsp.is_muted(MASTER, 1)
        assert not dsp.is_muted(MEAS_MASTER, 1)
        muter.mute_measurement()
        # One command: CL_MeasMaster (ADR-0019); the CL_MeasMute channels are left as they were.
        assert dsp.is_muted(MEAS_MASTER, 1)
        assert dsp.measurement_gain_db() is None

    def test_a_lost_safety_connection_raises(self) -> None:
        muter = SimEmergencyMute(SimDsp(valid_room()), connected=False)
        with pytest.raises(DeviceConnectionError):
            muter.mute_voice_lift()

    def test_mutes_from_another_thread_while_levels_change(self) -> None:
        dsp = SimDsp(valid_room())
        _open(dsp)
        muter = SimEmergencyMute(dsp)
        stop = threading.Event()

        def churn() -> None:
            while not stop.is_set():
                dsp.set_level(MASTER, 1, -1.0)

        worker = threading.Thread(target=churn)
        worker.start()
        muter.mute_voice_lift()
        stop.set()
        worker.join()
        assert dsp.is_muted(MASTER, 1)


class TestMicArray:
    def test_reads_the_lobes_on_channels_1_to_n(self) -> None:
        room = valid_room()
        array = room.mic_arrays[0]
        sim = SimMicArray(room, array.id)
        readings = sim.read_lobes()
        assert [r.channel for r in readings] == [1, 2]
        floor = room.floor
        assert readings[0].aim == array.lobes[0].aim_point_3d(floor)

    def test_records_the_measurement_mode(self) -> None:
        room = valid_room()
        sim = SimMicArray(room, room.mic_arrays[0].id)
        sim.set_measurement_mode(enabled=True)
        assert sim.measurement_mode

    def test_an_unknown_array_is_refused(self) -> None:
        import uuid  # noqa: PLC0415

        from clarivo.domain.devices import MicArrayId  # noqa: PLC0415

        with pytest.raises(InvalidSimulationParameterError):
            SimMicArray(valid_room(), MicArrayId(uuid.UUID(int=1)))
