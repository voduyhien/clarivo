"""Bench simulator sound card: SimAudioIO on the virtual room (task 2.4 PR 3b)."""

import dataclasses
import functools
import uuid

import numpy as np
import pytest
from numpy.typing import NDArray

from clarivo.adapters.sim.errors import InvalidSimulationParameterError
from clarivo.adapters.sim.sim_audio import (
    NoiseFloor,
    SimAudioIO,
    SimWiring,
    pink_noise,
)
from clarivo.adapters.sim.sim_dsp import SimDsp, SimEmergencyMute
from clarivo.adapters.sim.virtual_room import (
    OctaveAbsorption,
    RoomPaths,
    SurfaceAbsorption,
    VirtualRoom,
    VirtualRoomConfig,
)
from clarivo.domain.geometry import Angle
from clarivo.domain.people import (
    MeasurementPoint,
    MeasurementPointId,
    TalkerPosition,
    TalkerPositionId,
)
from clarivo.domain.room import Room
from clarivo.model.dsp_matrix import lobe_to_zone
from clarivo.ports.audio import DvsLayout, PlayRecordRequest
from clarivo.ports.cancellation import CancelToken, no_progress
from clarivo.ports.dsp_controller import (
    CrosspointSetting,
    LevelPoint,
    LevelRole,
    MeasurementRoute,
    RouteTarget,
)
from clarivo.ports.errors import InvalidPortValueError
from room_fixtures import p, valid_room

FS_HZ = 48_000.0
BLOCK = 256
IR_S = 0.15
MEAS_MASTER = LevelPoint(LevelRole.MEASUREMENT_MASTER)
MEAS_MUTE = LevelPoint(LevelRole.MEASUREMENT_MUTE)
MASTER = LevelPoint(LevelRole.MASTER)


@functools.cache
def _room() -> Room:
    room = valid_room()
    talker = TalkerPosition(
        TalkerPositionId(uuid.UUID(int=5)), p(2.0, 1.5), Angle.from_deg(90), name="T1"
    )
    point = MeasurementPoint(MeasurementPointId(uuid.UUID(int=6)), "P1", p(4.0, 4.5))
    return dataclasses.replace(room, talker_positions=(talker,), measurement_points=(point,))


@functools.cache
def _paths() -> RoomPaths:
    config = VirtualRoomConfig(
        fs_hz=FS_HZ,
        absorption=SurfaceAbsorption.uniform(OctaveAbsorption.uniform(0.3)),
        ir_length_s=IR_S,
        n_rays=4000,
    )
    return VirtualRoom(_room(), config).paths()


def _bench(**kwargs: object) -> tuple[SimAudioIO, SimDsp]:
    dsp = SimDsp(_room(), common_latency_ms=5.0)
    kwargs.setdefault("noise", None)
    kwargs.setdefault("block_frames", BLOCK)
    audio = SimAudioIO(_room(), _paths(), dsp, **kwargs)  # type: ignore[arg-type]
    return audio, dsp


class Impulse:
    """A unit impulse followed by silence, ``n_blocks`` blocks long."""

    def __init__(self, n_blocks: int, *, on_block: object = None) -> None:
        self._left = n_blocks
        self._first = True
        self.calls = 0
        self._on_block = on_block

    @property
    def finished(self) -> bool:
        return self._left <= 0

    def next_block(self, n_frames: int) -> NDArray[np.float64]:
        self.calls += 1
        if callable(self._on_block):
            self._on_block(self.calls)
        block = np.zeros(n_frames)
        if self._left > 0 and self._first:
            block[0] = 1.0
            self._first = False
        self._left -= 1
        return block


N_IR = round(IR_S * FS_HZ)
LAYOUT = DvsLayout.default_for(_room())
LOBE_INPUTS = tuple(LAYOUT.lobe_inputs[lobe.id] for _, lobe in _room().lobes)


def _record(
    audio: SimAudioIO, inputs: tuple[int, ...], *, n_blocks: int = 1, source: object = None
) -> NDArray[np.float64]:
    request = PlayRecordRequest(0, inputs, FS_HZ, tail_s=IR_S)
    played = source if source is not None else Impulse(n_blocks)
    recording = audio.play_and_record(
        request,
        played,  # type: ignore[arg-type]
        cancel=CancelToken(),
        progress=no_progress,
    )
    return np.asarray(recording.samples)


def _open_measurement(dsp: SimDsp, route: MeasurementRoute) -> None:
    dsp.route_measurement(route)
    channel = dsp.measurement_mute_layout.channel_for(route)
    dsp.set_mute(MEAS_MASTER, 1, muted=False)
    dsp.set_mute(MEAS_MUTE, channel, muted=False)


# An impulse through the simulator is the room's IR itself; only rounding differs (fftconvolve).
EXACT = 1e-9


class TestMeasurementRoutes:
    def test_zone_route_gives_s_at_the_seat_and_h_at_the_lobes(self) -> None:
        audio, dsp = _bench()
        audio.place_measurement_mic_at_seat(_room().seats[0].id)
        _open_measurement(dsp, MeasurementRoute(RouteTarget.ZONE, 2))
        got = _record(audio, (LAYOUT.mic_input, *LOBE_INPUTS))
        paths = _paths()
        assert np.allclose(got[:N_IR, 0], paths.s.samples[0, 1], atol=EXACT)
        for column, row in enumerate(range(len(LOBE_INPUTS)), start=1):
            assert np.allclose(got[:N_IR, column], paths.h.samples[row, 1], atol=EXACT)

    def test_talker_route_gives_d_and_m(self) -> None:
        audio, dsp = _bench()
        audio.place_measurement_mic_at_seat(_room().seats[1].id)
        audio.place_talker_simulator(_room().talker_positions[0].id)
        _open_measurement(dsp, MeasurementRoute(RouteTarget.TALKER_SIMULATOR))
        dsp.set_level(LevelPoint(LevelRole.TALKER_OUTPUT), 1, -6.0)
        got = _record(audio, (LAYOUT.mic_input, LOBE_INPUTS[0]))
        gain = 10 ** (-6.0 / 20)
        assert np.allclose(got[:N_IR, 0], gain * _paths().d.samples[1, 0], atol=EXACT)
        assert np.allclose(got[:N_IR, 1], gain * _paths().m.samples[0, 0], atol=EXACT)

    def test_a_measurement_point_hears_the_outputs(self) -> None:
        audio, dsp = _bench()
        audio.place_measurement_mic_at_point(_room().measurement_points[0].id)
        _open_measurement(dsp, MeasurementRoute(RouteTarget.OUTPUT, 3))
        got = _record(audio, (LAYOUT.mic_input,))
        expected = _paths().point_from_output.samples[0, 2]
        assert np.allclose(got[:N_IR, 0], expected, atol=EXACT)

    def test_the_talker_reference_hears_the_talker_simulator(self) -> None:
        audio, dsp = _bench()
        talker = _room().talker_positions[0].id
        audio.place_measurement_mic_at_talker_reference(talker)
        audio.place_talker_simulator(talker)
        _open_measurement(dsp, MeasurementRoute(RouteTarget.TALKER_SIMULATOR))
        got = _record(audio, (LAYOUT.mic_input,))
        assert np.allclose(got[:N_IR, 0], _paths().reference_from_talker.samples[0, 0], atol=EXACT)

    def test_the_talker_reference_hears_the_outputs(self) -> None:
        audio, dsp = _bench()
        audio.place_measurement_mic_at_talker_reference(_room().talker_positions[0].id)
        _open_measurement(dsp, MeasurementRoute(RouteTarget.OUTPUT, 2))
        got = _record(audio, (LAYOUT.mic_input,))
        expected = _paths().reference_from_output.samples[0, 1]
        assert np.allclose(got[:N_IR, 0], expected, atol=EXACT)

    def test_an_unknown_talker_reference_is_refused(self) -> None:
        audio, _ = _bench()
        with pytest.raises(InvalidSimulationParameterError):
            audio.place_measurement_mic_at_talker_reference(TalkerPositionId(uuid.uuid4()))

    def test_speaker_level_and_mic_input_gain_apply(self) -> None:
        audio, dsp = _bench()
        audio.place_measurement_mic_at_seat(_room().seats[0].id)
        _open_measurement(dsp, MeasurementRoute(RouteTarget.OUTPUT, 1))
        dsp.set_level(LevelPoint(LevelRole.SPEAKER_LEVEL, 1), 1, -6.0)
        dsp.set_level(LevelPoint(LevelRole.MEASUREMENT_INPUT), 1, 12.0)
        got = _record(audio, (LAYOUT.mic_input,))
        expected = 10 ** (6.0 / 20) * _paths().s_by_output.samples[0, 0]
        assert np.allclose(got[:N_IR, 0], expected, atol=EXACT)

    @pytest.mark.parametrize(
        "route",
        [
            MeasurementRoute(RouteTarget.ZONE, 1),
            MeasurementRoute(RouteTarget.OUTPUT, 2),
            MeasurementRoute(RouteTarget.TALKER_SIMULATOR),
        ],
    )
    def test_the_measurement_mute_silences_every_route(self, route: MeasurementRoute) -> None:
        # ADR-0017/0019: the E-STOP silences the talker simulator only through the measurement
        # mutes (CL_MeasMaster).
        audio, dsp = _bench()
        audio.place_measurement_mic_at_seat(_room().seats[0].id)
        audio.place_talker_simulator(_room().talker_positions[0].id)
        dsp.route_measurement(route)
        got = _record(audio, (LAYOUT.mic_input, *LOBE_INPUTS))
        assert not np.any(got)

    def test_the_zone_route_does_not_pass_the_zone_level(self) -> None:
        # CL_ZoneLevel belongs to G; the measurement enters at CL_ZoneSum, after it.
        audio, dsp = _bench()
        audio.place_measurement_mic_at_seat(_room().seats[0].id)
        _open_measurement(dsp, MeasurementRoute(RouteTarget.ZONE, 1))
        dsp.set_level(LevelPoint(LevelRole.ZONE_LEVEL, 1), 1, -20.0)
        got = _record(audio, (LAYOUT.mic_input,))
        assert np.allclose(got[:N_IR, 0], _paths().s.samples[0, 0], atol=EXACT)

    def test_the_loopback_level_applies(self) -> None:
        audio, dsp = _bench()
        dsp.set_level(LevelPoint(LevelRole.LOOPBACK_REFERENCE), 1, -6.0)
        got = _record(audio, (LAYOUT.loopback_input,))
        assert got[0, 0] == pytest.approx(10 ** (-6.0 / 20))

    def test_bad_requests_and_places_are_refused(self) -> None:
        audio, _ = _bench()
        with pytest.raises(InvalidPortValueError, match="Hz"):
            audio.play_and_record(
                PlayRecordRequest(0, (0,), 44_100.0, 0.0),
                Impulse(1),
                cancel=CancelToken(),
                progress=no_progress,
            )
        with pytest.raises(InvalidSimulationParameterError):
            audio.place_talker_simulator(TalkerPositionId(uuid.UUID(int=999)))
        with pytest.raises(InvalidSimulationParameterError):
            audio.place_measurement_mic_at_point(MeasurementPointId(uuid.UUID(int=999)))

    def test_a_layout_with_a_foreign_lobe_is_refused(self) -> None:
        from clarivo.domain.devices import LobeId  # noqa: PLC0415

        with pytest.raises(InvalidSimulationParameterError, match="lobes"):
            _bench(layout=DvsLayout(lobe_inputs={LobeId(uuid.UUID(int=3)): 2}))

    def test_the_loopback_is_the_stimulus(self) -> None:
        audio, _ = _bench()
        got = _record(audio, (LAYOUT.loopback_input,))
        assert got[0, 0] == 1.0
        assert not np.any(got[1:, 0])

    def test_another_dvs_output_reaches_nothing(self) -> None:
        audio, dsp = _bench()
        audio.place_measurement_mic_at_seat(_room().seats[0].id)
        _open_measurement(dsp, MeasurementRoute(RouteTarget.ZONE, 1))
        request = PlayRecordRequest(5, (LAYOUT.mic_input, LAYOUT.loopback_input), FS_HZ, 0.0)
        got = audio.play_and_record(
            request, Impulse(1), cancel=CancelToken(), progress=no_progress
        ).samples
        assert not np.any(got)

    def test_an_unknown_input_channel_is_refused(self) -> None:
        audio, _ = _bench()
        with pytest.raises(InvalidPortValueError):
            _record(audio, (40,))

    def test_no_mic_placed_records_silence(self) -> None:
        audio, dsp = _bench()
        _open_measurement(dsp, MeasurementRoute(RouteTarget.ZONE, 1))
        assert not np.any(_record(audio, (LAYOUT.mic_input,)))


class TestWiring:
    def test_an_inverted_output_flips_the_polarity(self) -> None:
        audio, dsp = _bench(wiring=SimWiring(inverted=frozenset({2})))
        audio.place_measurement_mic_at_seat(_room().seats[0].id)
        _open_measurement(dsp, MeasurementRoute(RouteTarget.OUTPUT, 2))
        got = _record(audio, (LAYOUT.mic_input,))
        assert np.allclose(got[:N_IR, 0], -_paths().s_by_output.samples[0, 1], atol=EXACT)

    def test_a_swapped_cable_drives_the_other_loudspeakers(self) -> None:
        audio, dsp = _bench(wiring=SimWiring(connections={1: 4, 4: 1}))
        audio.place_measurement_mic_at_seat(_room().seats[0].id)
        _open_measurement(dsp, MeasurementRoute(RouteTarget.OUTPUT, 1))
        got = _record(audio, (LAYOUT.mic_input,))
        assert np.allclose(got[:N_IR, 0], _paths().s_by_output.samples[0, 3], atol=EXACT)

    def test_rejects_a_wiring_to_a_missing_output(self) -> None:
        with pytest.raises(ValueError, match="output"):
            _bench(wiring=SimWiring(connections={1: 9}))


class TestSafety:
    def test_a_mute_mid_run_stops_the_drive_from_the_next_block(self) -> None:
        # The E-STOP mutes CL_MeasMaster from another thread; here from inside the source, at
        # block 3. What was already played keeps decaying; nothing new is driven.
        audio, dsp = _bench()
        audio.place_measurement_mic_at_seat(_room().seats[0].id)
        _open_measurement(dsp, MeasurementRoute(RouteTarget.OUTPUT, 1))
        muter = SimEmergencyMute(dsp)

        class Steady:
            calls = 0
            finished = False

            def next_block(self, n_frames: int) -> NDArray[np.float64]:
                self.calls += 1
                if self.calls == 3:
                    muter.mute_measurement()
                if self.calls >= 6:
                    self.finished = True
                return np.full(n_frames, 0.1)

        got = _record(audio, (LAYOUT.mic_input,), source=Steady())[:, 0]
        drive = np.zeros(got.size)
        drive[: 2 * BLOCK] = 0.1
        expected = np.convolve(drive, _paths().s_by_output.samples[0, 0])[: got.size]
        assert np.allclose(got, expected, atol=1e-9)

    def test_recordings_clip_at_full_scale(self) -> None:
        audio, dsp = _bench()
        audio.place_measurement_mic_at_seat(_room().seats[0].id)
        _open_measurement(dsp, MeasurementRoute(RouteTarget.OUTPUT, 1))
        dsp.set_level(LevelPoint(LevelRole.MEASUREMENT_INPUT), 1, 60.0)
        assert np.max(np.abs(_record(audio, (LAYOUT.mic_input,)))) == 1.0


def _ringing_bench(master_db: float) -> tuple[SimAudioIO, SimDsp]:
    audio, dsp = _bench(noise=NoiseFloor(level_dbfs=-60.0, seed=3))
    for tesira_input, zone_output in ((1, 2), (2, 1), (1, 1), (2, 2)):
        dsp.set_crosspoint(CrosspointSetting(tesira_input, zone_output, 0.0, 0.0, enabled=True))
    dsp.set_level(MASTER, 1, master_db)
    dsp.set_mute(MASTER, 1, muted=False)
    return audio, dsp


def _monitor_energy(
    audio: SimAudioIO, n_blocks: int, *, at_block: int | None = None, act: object = None
) -> list[float]:
    token = CancelToken()
    energies: list[float] = []

    def on_block(block: NDArray[np.float64]) -> None:
        energies.append(float(np.sum(block**2)))
        if at_block is not None and len(energies) == at_block and callable(act):
            act()
        if len(energies) >= n_blocks:
            token.cancel("enough")

    audio.monitor(LOBE_INPUTS, on_block, cancel=token)
    return energies


class TestVoiceLiftLoop:
    def test_a_master_far_above_the_ring_threshold_makes_the_loop_grow(self) -> None:
        audio, _ = _ringing_bench(master_db=30.0)
        energies = _monitor_energy(audio, 400)
        # The first block holds only the -60 dBFS noise; a ringing loop climbs to the zone
        # clip at full scale, more than 40 dB above it.
        assert np.mean(energies[-50:]) > 1e4 * energies[0]

    def test_a_master_far_below_stays_at_the_noise_floor(self) -> None:
        audio, _ = _ringing_bench(master_db=-30.0)
        energies = _monitor_energy(audio, 400)
        # Pink noise at -60 dBFS per lobe, 256 frames: 256e-6 per block per lobe; the
        # loop adds at most a few per cent at this master.
        assert np.mean(energies[-50:]) == pytest.approx(2 * BLOCK * 1e-6, rel=0.2)

    def test_the_estop_mute_of_master_stops_the_ringing(self) -> None:
        audio, dsp = _ringing_bench(master_db=30.0)
        muter = SimEmergencyMute(dsp)
        energies = _monitor_energy(audio, 800, at_block=400, act=muter.mute_voice_lift)
        peak = max(energies[300:400])
        assert np.mean(energies[-50:]) < 1e-3 * peak


class TestNoise:
    def test_level_and_seed(self) -> None:
        audio, _ = _bench(noise=NoiseFloor(level_dbfs=-70.0, seed=9))
        got = _record(audio, (LAYOUT.mic_input,), n_blocks=200)[:, 0]
        rms_dbfs = 10 * np.log10(np.mean(got**2))
        # 60 000 samples of pink noise: the level estimate spreads by well under 0.5 dB.
        assert rms_dbfs == pytest.approx(-70.0, abs=0.5)

    def test_pink_noise_has_equal_energy_per_octave(self) -> None:
        x = pink_noise(2**18, np.random.default_rng(0), FS_HZ)
        spectrum = np.abs(np.fft.rfft(x)) ** 2
        freqs = np.fft.rfftfreq(x.size, 1 / FS_HZ)
        bands = [spectrum[(freqs >= f) & (freqs < 2 * f)].sum() for f in (250, 500, 1000, 2000)]
        # 2^18 samples: hundreds of bins per octave, so each band sum spreads by a few per cent.
        assert np.ptp(10 * np.log10(bands)) < 0.5

    def test_inputs_are_independent(self) -> None:
        audio, _ = _bench(noise=NoiseFloor(level_dbfs=-70.0, seed=9))
        got = _record(audio, LOBE_INPUTS, n_blocks=100)
        correlation = float(np.asarray(np.corrcoef(got.T))[0, 1])
        assert abs(correlation) < 0.05


class TestLayout:
    def test_default_layout_puts_lobes_after_loopback_and_mic(self) -> None:
        assert (LAYOUT.loopback_input, LAYOUT.mic_input) == (0, 1)
        assert sorted(LAYOUT.lobe_inputs.values()) == [2, 3]

    def test_rejects_two_signals_on_one_input(self) -> None:
        with pytest.raises(ValueError, match="input"):
            DvsLayout(lobe_inputs={}, loopback_input=1, mic_input=1)


# --- the voice-lift loop against the four-matrix model (review B1) -----------------------

LATENCY_MS = 5.0
WIRING = SimWiring(connections={2: 4, 4: 2}, inverted=frozenset({3}))


def _loop_bench(**kwargs: object) -> tuple[SimAudioIO, SimDsp]:
    audio, dsp = _bench(wiring=WIRING, **kwargs)
    audio.place_measurement_mic_at_seat(_room().seats[0].id)
    # Crosspoint delays of 0, 1 and 3 ms are whole samples at 48 kHz.
    for tesira_input, zone_output, delay_ms in ((1, 2, 3.0), (2, 1, 0.0), (1, 1, 1.0), (2, 2, 0.0)):
        dsp.set_crosspoint(CrosspointSetting(tesira_input, zone_output, -6.0, delay_ms, True))
    dsp.set_level(MASTER, 1, -12.0)
    dsp.set_mute(MASTER, 1, muted=False)
    dsp.set_level(LevelPoint(LevelRole.SPEAKER_LEVEL, 1), 1, -4.0)
    dsp.set_level(LevelPoint(LevelRole.SPEAKER_LEVEL, 3), 1, 2.0)
    return audio, dsp


def _model(dsp: SimDsp, n: int) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """T at the M23 and the lobes for an impulse into CL_ZoneSum_1, in the frequency domain.

    mic = S·(I - G·H)^-1·e and lobes = H·(I - G·H)^-1·e (ADR-0010), with S and H through the
    loudspeaker levels and the faulty cables, and G (latency included) from lobe_to_zone.
    """
    paths, room = _paths(), _room()
    outputs = list(paths.s_by_output.column_ids)
    gains = np.ones(len(outputs))
    gains[outputs.index(1)] = 10 ** (-4.0 / 20)
    gains[outputs.index(3)] = 10 ** (2.0 / 20)

    def zones(by_output: NDArray[np.float64]) -> NDArray[np.float64]:
        cabled = np.zeros_like(by_output)
        for col, output in enumerate(outputs):
            reached = outputs.index(WIRING.reaches(output))
            cabled[:, col] = WIRING.sign(output) * gains[col] * by_output[:, reached]
        cols = [[outputs.index(ch.tesira_output) for ch in z.output_channels] for z in room.zones]
        return np.stack([cabled[:, c].sum(axis=1) for c in cols], axis=1)

    n_fft = 1 << int(np.ceil(np.log2(4 * n)))
    freqs = np.fft.rfftfreq(n_fft, 1 / FS_HZ)
    s = np.moveaxis(np.fft.rfft(zones(paths.s_by_output.samples), n_fft), -1, 0)
    h = np.moveaxis(np.fft.rfft(zones(paths.h_by_output.samples), n_fft), -1, 0)
    g = lobe_to_zone(
        dsp.matrix_settings(),
        zone_ids=[z.id for z in room.zones],
        lobe_ids=list(paths.h.row_ids),
        freqs_hz=freqs,
    ).values
    e = np.zeros((freqs.size, len(room.zones), 1), complex)
    e[:, 0, 0] = 1.0
    z = np.linalg.solve(np.eye(len(room.zones)) - g @ h, e)
    mic = np.fft.irfft((s[:, :1, :] @ z)[:, 0, 0], n_fft)[:n]
    lobes = np.fft.irfft((h @ z)[:, :, 0], n_fft, axis=0)[:n]
    return mic, lobes


def _play(audio: SimAudioIO, source: object, tail_s: float = 1.0) -> NDArray[np.float64]:
    request = PlayRecordRequest(0, (LAYOUT.mic_input, *LOBE_INPUTS), FS_HZ, tail_s=tail_s)
    recording = audio.play_and_record(
        request,
        source,  # type: ignore[arg-type]
        cancel=CancelToken(),
        progress=no_progress,
    )
    return np.asarray(recording.samples)


class TestVoiceLiftAgainstTheModel:
    def test_play_and_record_follows_t_with_latency_levels_and_cable_faults(self) -> None:
        audio, dsp = _loop_bench()
        dsp.set_level(LevelPoint(LevelRole.SPEAKER_LEVEL, 1), 1, -4.0)
        _open_measurement(dsp, MeasurementRoute(RouteTarget.ZONE, 1))
        got = _play(audio, Impulse(1))
        mic, lobes = _model(dsp, got.shape[0])
        # Same linear system computed two ways (time blocks vs frequency solve); the loop is
        # stable at this master, so the 4x FFT leaves no wrap-around above 1e-9.
        assert np.max(np.abs(mic)) > 1e-3
        assert np.allclose(got[:, 0], mic, atol=1e-9)
        assert np.allclose(got[:, 1:], lobes, atol=1e-9)

    def test_a_small_sound_card_block_still_follows_t(self) -> None:
        # With 64-frame callbacks the loop is rebuilt with the card's block, not its default.
        audio, dsp = _loop_bench(block_frames=64)
        _open_measurement(dsp, MeasurementRoute(RouteTarget.ZONE, 1))
        got = _play(audio, Impulse(1))
        mic, lobes = _model(dsp, got.shape[0])
        assert np.allclose(got[:, 0], mic, atol=1e-9)
        assert np.allclose(got[:, 1:], lobes, atol=1e-9)

    def test_monitor_streams_what_play_and_record_computes_at_once(self) -> None:
        # Same noise seed, nothing played: the streamed loop (mic tail, latency, per-block
        # mute) must give the very samples the whole-call computation gives.
        n_blocks = 60
        played, _ = _loop_bench(noise=NoiseFloor(-40.0, seed=8))
        whole = _play(played, _Silence(n_blocks), tail_s=0.0)
        streamed, _ = _loop_bench(noise=NoiseFloor(-40.0, seed=8))
        blocks: list[NDArray[np.float64]] = []
        token = CancelToken()

        def on_block(block: NDArray[np.float64]) -> None:
            blocks.append(block)
            if len(blocks) == n_blocks + 1:
                token.cancel("enough")

        streamed.monitor((LAYOUT.mic_input, *LOBE_INPUTS), on_block, cancel=token)
        got = np.concatenate(blocks)[: whole.shape[0]]
        assert np.allclose(got, whole, atol=1e-12)

    def test_a_master_mute_mid_call_stops_the_loop_at_the_m23(self) -> None:
        def run(*, mute_at_block: int | None, master_open: bool) -> NDArray[np.float64]:
            audio, dsp = _loop_bench()
            dsp.set_mute(MASTER, 1, muted=not master_open)
            _open_measurement(dsp, MeasurementRoute(RouteTarget.ZONE, 1))
            muter = SimEmergencyMute(dsp)

            def act(calls: int) -> None:
                if calls == mute_at_block:
                    muter.mute_voice_lift()

            return _play(audio, Impulse(1, on_block=act))

        reference = run(mute_at_block=None, master_open=True)
        got = run(mute_at_block=4, master_open=True)
        open_loop = run(mute_at_block=None, master_open=False)
        cut = 3 * BLOCK
        # Before the mute: the closed loop, sample for sample.
        assert np.allclose(got[:cut], reference[:cut], atol=1e-12)
        # The zones are silent from block 4; once the latency and the room's IR have passed,
        # only the open-loop part is left.
        settled = 4 * BLOCK + round(LATENCY_MS * FS_HZ / 1000) + N_IR
        assert np.allclose(got[settled:], open_loop[settled:], atol=1e-12)
        assert not np.allclose(got[:settled], open_loop[:settled], atol=1e-6)


class _Silence:
    def __init__(self, n_blocks: int) -> None:
        self._left = n_blocks

    @property
    def finished(self) -> bool:
        return self._left <= 0

    def next_block(self, n_frames: int) -> NDArray[np.float64]:
        self._left -= 1
        return np.zeros(n_frames)


class TestMonitorPaths:
    def test_the_m23_input_gain_applies_in_monitor(self) -> None:
        def mic_energy(gain_db: float) -> float:
            audio, dsp = _bench(noise=NoiseFloor(-60.0, seed=1))
            dsp.set_level(LevelPoint(LevelRole.MEASUREMENT_INPUT), 1, gain_db)
            token, energy = CancelToken(), []

            def on_block(block: NDArray[np.float64]) -> None:
                energy.append(float(np.sum(block**2)))
                if len(energy) == 20:
                    token.cancel("enough")

            audio.monitor((LAYOUT.mic_input,), on_block, cancel=token)
            return float(np.sum(energy))

        # Same noise, +6.02 dB of gain: four times the energy, exactly.
        assert mic_energy(20 * np.log10(2.0)) == pytest.approx(4 * mic_energy(0.0), rel=1e-9)

    def test_monitor_noise_is_pink_down_to_63_hz(self) -> None:
        audio, _ = _bench(noise=NoiseFloor(-60.0, seed=2))
        token, blocks = CancelToken(), []

        def on_block(block: NDArray[np.float64]) -> None:
            blocks.append(block[:, 0])
            if len(blocks) == 400:
                token.cancel("enough")

        audio.monitor((LAYOUT.mic_input,), on_block, cancel=token)
        x = np.concatenate(blocks)
        spectrum = np.abs(np.fft.rfft(x)) ** 2
        freqs = np.fft.rfftfreq(x.size, 1 / FS_HZ)
        octaves = [spectrum[(freqs >= f) & (freqs < 2 * f)].sum() for f in (63, 125, 250, 1000)]
        # 102 400 samples: even the 63 Hz octave holds over 100 bins, so each octave's level
        # spreads by under 1 dB; a per-block draw was 8 dB short at 63 Hz (review).
        assert np.ptp(10 * np.log10(octaves)) < 1.5


class TestRealtime:
    def test_feedback_watch_runs_on_a_paced_monitor(self) -> None:
        # Review B3: FeedbackWatch needs blocks at the device's rate; unpaced, it overruns.
        import threading  # noqa: PLC0415

        from clarivo.application.feedback_detector import FeedbackDetector  # noqa: PLC0415
        from clarivo.application.feedback_watch import (  # noqa: PLC0415
            FeedbackWatch,
            queue_capacity_blocks,
        )
        from clarivo.application.safety import SafetyGuard  # noqa: PLC0415

        audio, _ = _ringing_bench(master_db=-30.0)
        audio.realtime = True
        guard = SafetyGuard()
        detector = FeedbackDetector(guard, fs_hz=FS_HZ, n_channels=len(LOBE_INPUTS))
        watch = FeedbackWatch(
            guard, detector, capacity_blocks=queue_capacity_blocks(fs_hz=FS_HZ, block_frames=BLOCK)
        )
        token = CancelToken()
        threading.Timer(1.5, lambda: token.cancel("done")).start()
        assert watch.run(audio, LOBE_INPUTS, cancel=token) is None
        assert not guard.is_tripped()

    def test_play_and_record_takes_the_stimulus_time(self) -> None:
        import time  # noqa: PLC0415

        audio, _ = _bench()
        audio.realtime = True
        started = time.monotonic()
        _record(audio, (LAYOUT.loopback_input,), source=_Silence(40))
        # 40 blocks + 0.15 s tail = 0.36 s of audio; paced, it cannot finish sooner.
        assert time.monotonic() - started >= 0.3
