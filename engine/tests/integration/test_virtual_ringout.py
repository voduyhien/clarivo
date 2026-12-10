"""Ring-out of five virtual rooms against the prediction (task 2.4, ADR-0007, ADR-0010).

The loop is closed in the time domain through the virtual room's H and a G built from the DSP
settings; the prediction uses the same H and G in the frequency domain. Both describe the same
system, so the simulated threshold must match the phase-aware prediction (decision V2) within
1 dB, and never lie below the rho prediction, which is a lower bound.

What this proves: the loop simulation, G and the prediction agree with each other. It does not
validate the room model itself (both sides use the same H); the room is checked against Eyring,
Barron's theory and the free field in tests/unit/test_virtual_room.py.
"""

import math
import uuid
from dataclasses import dataclass

import pytest

from clarivo.adapters.sim.closed_loop import simulated_ring_threshold_db
from clarivo.adapters.sim.virtual_room import (
    OctaveAbsorption,
    SurfaceAbsorption,
    VirtualRoom,
    VirtualRoomConfig,
)
from clarivo.domain.channels import OutputChannel, SpeakerZone, ZoneId
from clarivo.domain.devices import Lobe, LobeId, MicArray, MicArrayId, Speaker, SpeakerId
from clarivo.domain.geometry import Angle, Direction3D, Point3D
from clarivo.domain.plan import Point2D, Polygon2D
from clarivo.domain.room import Room, RoomId
from clarivo.domain.units import Length
from clarivo.model.dsp_matrix import Crosspoint, DspMatrixSettings, lobe_to_zone
from clarivo.model.ringout import nyquist_ring_threshold, predict_ring_threshold

FS_HZ = 48_000.0
# H on a 0.25 Hz grid, as model.ringout requires for the crossing search.
PREDICTION_GRID_HZ = 0.25
# Wide enough to hold every frequency the loudspeaker band (70 Hz - 16 kHz, gentle) lets ring.
BAND_HZ = (20.0, 20_000.0)
DOWN = Direction3D.from_components(0.0, 0.0, -1.0)
# 1.5 ms = 72 samples: a typical Dante receive + Tesira processing latency.
LATENCY_MS = 1.5


@dataclass(frozen=True)
class Case:
    name: str
    size_m: tuple[float, float, float]
    alpha: float
    speakers_by_zone: tuple[tuple[tuple[float, float], ...], ...]
    lobes: tuple[tuple[float, float, float], ...]  # aim x, y and beam width
    delays_ms: tuple[float, ...]  # crosspoint delay per lobe


CASES = (
    Case(
        "small meeting room",
        (6.0, 5.0, 2.8),
        0.25,
        (((1.5, 2.5), (4.5, 2.5)),),
        ((3.0, 2.0, 50.0),),
        (5.0,),
    ),
    Case(
        "classroom",
        (9.0, 7.0, 3.0),
        0.2,
        (((2.0, 2.0), (2.0, 5.0)), ((7.0, 2.0), (7.0, 5.0))),
        ((3.0, 3.5, 40.0), (6.0, 3.5, 40.0)),
        (8.0, 10.0),
    ),
    Case(
        "lecture hall",
        (14.0, 10.0, 4.0),
        0.3,
        (((3.0, 3.0), (3.0, 7.0)), ((7.0, 3.0), (7.0, 7.0)), ((11.0, 3.0), (11.0, 7.0))),
        ((4.0, 5.0, 35.0), (7.0, 5.0, 35.0), (10.0, 5.0, 35.0)),
        (12.0, 15.0, 18.0),
    ),
    Case(
        "live room",
        (8.0, 6.0, 3.0),
        0.1,
        (((2.0, 3.0),), ((6.0, 3.0),)),
        ((4.0, 2.0, 60.0),),
        (6.0,),
    ),
    Case(
        "board room",
        (10.0, 6.0, 2.7),
        0.35,
        (((2.5, 1.5), (2.5, 4.5)), ((7.5, 1.5), (7.5, 4.5))),
        ((3.5, 3.0, 45.0), (6.5, 3.0, 45.0)),
        (0.0, 3.0),
    ),
)


def _m(value: float) -> Length:
    return Length.from_m(value)


def _room(case: Case) -> Room:
    width, depth, height = case.size_m
    zones, speakers, channel = [], [], 1
    for z, positions in enumerate(case.speakers_by_zone):
        outputs = []
        for x, y in positions:
            speaker = Speaker(
                SpeakerId(uuid.uuid4()), f"S{channel}", Point3D(_m(x), _m(y), _m(height)), DOWN
            )
            speakers.append(speaker)
            outputs.append(OutputChannel(channel, (speaker.id,)))
            channel += 1
        zones.append(SpeakerZone(ZoneId(uuid.uuid4()), f"Z{z + 1}", tuple(outputs)))
    lobes = tuple(
        Lobe(LobeId(uuid.uuid4()), f"L{i + 1}", Point2D.from_m(x, y), width_deg)
        for i, (x, y, width_deg) in enumerate(case.lobes)
    )
    array = MicArray(
        MicArrayId(uuid.uuid4()),
        "MXA920",
        Point3D(_m(width / 2), _m(depth / 2), _m(height)),
        Angle.from_deg(0),
        lobes,
    )
    outline = Polygon2D(
        (
            Point2D.from_m(0, 0),
            Point2D.from_m(width, 0),
            Point2D.from_m(width, depth),
            Point2D.from_m(0, depth),
        )
    )
    return Room(
        RoomId(uuid.uuid4()),
        case.name,
        outline,
        _m(height),
        speakers=tuple(speakers),
        zones=tuple(zones),
        mic_arrays=(array,),
    )


def _settings(room: Room, case: Case) -> DspMatrixSettings:
    # Every lobe feeds every zone at 0 dB with its own delay: the loop the solver would start from.
    crosspoints = {
        (zone.id, lobe.id): Crosspoint(level_db=0.0, delay_ms=delay)
        for zone in room.zones
        for (_, lobe), delay in zip(room.lobes, case.delays_ms, strict=True)
    }
    return DspMatrixSettings(crosspoints, common_latency_ms=LATENCY_MS)


@pytest.mark.slow
@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_simulated_ring_out_matches_the_prediction(case: Case) -> None:
    room = _room(case)
    config = VirtualRoomConfig(
        fs_hz=FS_HZ,
        absorption=SurfaceAbsorption.uniform(OctaveAbsorption.uniform(case.alpha)),
        ir_length_s=0.3,
        seed=7,
    )
    h_irs = VirtualRoom(room, config).paths().h
    settings = _settings(room, case)
    h = h_irs.transfer_matrix(n_fft=round(FS_HZ / PREDICTION_GRID_HZ))
    g = lobe_to_zone(
        settings, zone_ids=h_irs.column_ids, lobe_ids=h_irs.row_ids, freqs_hz=h.freqs_hz
    )
    rho = predict_ring_threshold(g, h, band_hz=BAND_HZ)
    nyquist = nyquist_ring_threshold(g, h, band_hz=BAND_HZ)
    assert math.isfinite(nyquist.master_db)

    simulated = simulated_ring_threshold_db(
        h_irs, settings, low_db=rho.master_db - 1.0, high_db=nyquist.master_db + 3.0
    )
    numbers = f"rho {rho.master_db:+.2f}, nyquist {nyquist.master_db:+.2f}, sim {simulated:+.2f}"
    # +-1 dB: the gate of the phase file; the arithmetic of both sides is the same system.
    assert simulated == pytest.approx(nyquist.master_db, abs=1.0), numbers
    # Tighter, to catch regressions: the bisection step (0.05 dB) plus the crossing
    # interpolation on the 0.25 Hz grid; 0.07 dB was the largest difference seen.
    assert simulated == pytest.approx(nyquist.master_db, abs=0.2), numbers
    # rho is a lower bound of the threshold (model/ringout.py); 0.05 dB = the bisection step.
    assert rho.master_db <= simulated + 0.05, numbers
