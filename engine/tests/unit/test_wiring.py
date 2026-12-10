"""Unit tests for the line-check model: wiring, polarity and level (task 2.6, L1-L2)."""

import math
import uuid

import pytest

from clarivo.domain.devices import SpeakerId
from clarivo.domain.geometry import Point3D
from clarivo.model.constants import SPEED_OF_SOUND_M_S
from clarivo.model.errors import ModelError
from clarivo.model.wiring import (
    LEVEL_TOLERANCE_DB,
    LevelFinding,
    PolarityVerdict,
    WiringFinding,
    WiringVerdict,
    angle_deg,
    check_levels,
    check_polarity,
    check_wiring,
    nearest_lobes,
    reached_distances_m,
)
from clarivo.model.wiring import (
    WiringFinding as Finding,
)
from room_fixtures import m

# A 12 x 9 m classroom: eight ceiling loudspeakers on a 4 x 2 grid, one output each.
SPEAKERS = {
    SpeakerId(uuid.UUID(int=i + 1)): Point3D(
        m(1.5 + 3.0 * (i % 4)), m(2.25 + 4.5 * (i // 4)), m(3.0)
    )
    for i in range(8)
}
EXPECTED = {j + 1: s for j, s in enumerate(SPEAKERS)}
RECEIVERS = {
    # The M23 well off the arrays' line y = 4.5 m, or mirror loudspeakers look alike (B1).
    "m23": Point3D(m(6.0), m(2.0), m(1.2)),
    "array_a": Point3D(m(3.0), m(4.5), m(3.1)),
    "array_b": Point3D(m(9.0), m(4.5), m(3.1)),
}
# Unknown chain latencies of each receiver (Tesira for the M23, MXA920 + Dante for the arrays).
LATENCY_S = {"m23": 0.0031, "array_a": 0.0072, "array_b": 0.0069}


def _arrivals(reaches: dict[int, int] | None = None) -> dict[int, dict[str, float]]:
    reaches = reaches or {}
    out = {}
    for j in EXPECTED:
        speaker = SPEAKERS[EXPECTED[reaches.get(j, j)]]
        out[j] = {
            r: speaker.distance_to(pos).value_m / SPEED_OF_SOUND_M_S + LATENCY_S[r]
            for r, pos in RECEIVERS.items()
        }
    return out


def _check(arrivals: dict[int, dict[str, float]]) -> dict[int, WiringFinding]:
    return check_wiring(
        expected=EXPECTED, speakers=SPEAKERS, receivers=RECEIVERS, arrivals_s=arrivals
    )


class TestWiring:
    def test_every_output_as_drawn(self) -> None:
        findings = _check(_arrivals())
        assert {f.verdict for f in findings.values()} == {WiringVerdict.AS_DRAWN}

    def test_a_swapped_pair_is_found_and_nothing_else(self) -> None:
        findings = check_wiring(
            expected=EXPECTED,
            speakers=SPEAKERS,
            receivers=RECEIVERS,
            arrivals_s=_arrivals({2: 4, 4: 2}),
        )
        wrong = {j: f for j, f in findings.items() if f.verdict is not WiringVerdict.AS_DRAWN}
        assert set(wrong) == {2, 4}
        assert wrong[2].verdict is WiringVerdict.REACHES_OTHER
        assert wrong[2].reached == EXPECTED[4]
        assert wrong[4].reached == EXPECTED[2]

    def test_a_cable_to_a_far_loudspeaker_is_found(self) -> None:
        findings = check_wiring(
            expected=EXPECTED, speakers=SPEAKERS, receivers=RECEIVERS, arrivals_s=_arrivals({1: 8})
        )
        assert findings[1].reached == EXPECTED[8]
        assert all(f.verdict is WiringVerdict.AS_DRAWN for j, f in findings.items() if j != 1)

    def test_drawing_errors_within_the_tolerance_pass(self) -> None:
        # 0.5 ms of scatter (0.17 m of position error) on every arrival.
        arrivals = _arrivals()
        for j, per_output in arrivals.items():
            for k, r in enumerate(per_output):
                per_output[r] += 0.0005 * (-1) ** (j + k)
        findings = check_wiring(
            expected=EXPECTED, speakers=SPEAKERS, receivers=RECEIVERS, arrivals_s=arrivals
        )
        assert {f.verdict for f in findings.values()} == {WiringVerdict.AS_DRAWN}

    def test_arrivals_no_loudspeaker_explains_are_unverified(self) -> None:
        arrivals = _arrivals()
        arrivals[3]["m23"] += 0.02  # 7 m too far for any loudspeaker
        finding = check_wiring(
            expected=EXPECTED, speakers=SPEAKERS, receivers=RECEIVERS, arrivals_s=arrivals
        )[3]
        assert finding.verdict is WiringVerdict.UNVERIFIED
        assert finding.reached is None

    def test_one_receiver_is_not_enough(self) -> None:
        arrivals = {j: {"m23": a["m23"]} for j, a in _arrivals().items()}
        findings = check_wiring(
            expected=EXPECTED, speakers=SPEAKERS, receivers=RECEIVERS, arrivals_s=arrivals
        )
        assert {f.verdict for f in findings.values()} == {WiringVerdict.UNVERIFIED}
        assert {f.n_receivers for f in findings.values()} == {1}

    def test_a_receiver_heard_by_too_few_outputs_is_left_out(self) -> None:
        # array_b measurable on two outputs only: its latency cannot be estimated.
        arrivals = _arrivals()
        for j in range(3, 9):
            del arrivals[j]["array_b"]
        findings = check_wiring(
            expected=EXPECTED, speakers=SPEAKERS, receivers=RECEIVERS, arrivals_s=arrivals
        )
        assert findings[1].n_receivers == 2
        # Two receivers may leave another loudspeaker fitting too; its own always fits.
        assert EXPECTED[1] in findings[1].fitting

    def test_an_output_without_arrivals_is_unverified(self) -> None:
        arrivals = _arrivals()
        del arrivals[5]
        finding = check_wiring(
            expected=EXPECTED, speakers=SPEAKERS, receivers=RECEIVERS, arrivals_s=arrivals
        )[5]
        assert finding.verdict is WiringVerdict.UNVERIFIED

    def test_unknown_names_are_refused(self) -> None:
        with pytest.raises(ModelError):
            check_wiring(
                expected={1: SpeakerId(uuid.uuid4())},
                speakers=SPEAKERS,
                receivers=RECEIVERS,
                arrivals_s={},
            )
        with pytest.raises(ModelError):
            check_wiring(
                expected=EXPECTED, speakers=SPEAKERS, receivers=RECEIVERS, arrivals_s={99: {}}
            )
        with pytest.raises(ModelError):
            check_wiring(
                expected=EXPECTED,
                speakers=SPEAKERS,
                receivers=RECEIVERS,
                arrivals_s={1: {"x": 0.0}},
            )
        with pytest.raises(ModelError):
            check_wiring(
                expected=EXPECTED,
                speakers=SPEAKERS,
                receivers=RECEIVERS,
                arrivals_s={1: {"m23": math.nan}},
            )

    def test_receivers_on_a_symmetry_plane_cannot_tell_mirror_loudspeakers_apart(self) -> None:
        # Every receiver on y = 4.5 m, the layout's mirror line (review B1): S1 and S5 are heard
        # at the same times, so a swap 1 <-> 5 must not read as "as drawn".
        on_line = {
            "m23": Point3D(m(4.5), m(4.5), m(1.2)),
            "array_a": Point3D(m(3.0), m(4.5), m(3.1)),
            "array_b": Point3D(m(9.0), m(4.5), m(3.1)),
        }
        arrivals = {
            j: {
                r: SPEAKERS[EXPECTED[{1: 5, 5: 1}.get(j, j)]].distance_to(pos).value_m
                / SPEED_OF_SOUND_M_S
                for r, pos in on_line.items()
            }
            for j in EXPECTED
        }
        findings = check_wiring(
            expected=EXPECTED, speakers=SPEAKERS, receivers=on_line, arrivals_s=arrivals
        )
        assert {f.verdict for f in findings.values()} == {WiringVerdict.UNVERIFIED}
        assert set(findings[1].fitting) == {EXPECTED[1], EXPECTED[5]}

    def test_a_receiver_with_exactly_three_outputs_counts(self) -> None:
        arrivals = _arrivals()
        for j in range(4, 9):
            del arrivals[j]["array_b"]
        findings = check_wiring(
            expected=EXPECTED, speakers=SPEAKERS, receivers=RECEIVERS, arrivals_s=arrivals
        )
        assert findings[1].n_receivers == 3

    def test_an_error_beyond_the_tolerance_is_not_as_drawn(self) -> None:
        # 1.5 ms (0.5 m) at every receiver: more than the drawing allows (pins the 1 ms).
        arrivals = _arrivals()
        arrivals[1] = {r: a + 0.0015 for r, a in arrivals[1].items()}
        finding = check_wiring(
            expected=EXPECTED, speakers=SPEAKERS, receivers=RECEIVERS, arrivals_s=arrivals
        )[1]
        assert finding.verdict is not WiringVerdict.AS_DRAWN


class TestPolarity:
    @staticmethod
    def _signs(inverted: set[int]) -> dict[int, dict[str, int]]:
        # The same loudspeaker model gives the same direct-sound sign at a receiver; the M23
        # and the arrays may differ from each other.
        base = {"m23": 1, "array_a": -1, "array_b": -1}
        return {j: {r: -s if j in inverted else s for r, s in base.items()} for j in EXPECTED}

    def test_an_inverted_output_is_found(self) -> None:
        verdicts = check_polarity(self._signs({3}))
        assert verdicts[3] is PolarityVerdict.INVERTED
        assert all(v is PolarityVerdict.SAME for j, v in verdicts.items() if j != 3)

    def test_two_inverted_outputs_of_eight_are_found(self) -> None:
        verdicts = check_polarity(self._signs({3, 6}))
        assert {j for j, v in verdicts.items() if v is PolarityVerdict.INVERTED} == {3, 6}

    def test_without_a_majority_nothing_is_judged(self) -> None:
        verdicts = check_polarity({1: {"m23": 1}, 2: {"m23": -1}})
        assert set(verdicts.values()) == {PolarityVerdict.UNVERIFIED}

    def test_a_tie_at_an_output_is_unverified(self) -> None:
        signs = self._signs(set())
        signs[2] = {"m23": 1, "array_a": 1}  # agrees at one receiver, disagrees at another
        assert check_polarity(signs)[2] is PolarityVerdict.UNVERIFIED

    def test_a_receiver_without_majority_is_ignored_next_to_a_decisive_one(self) -> None:
        # "m23" splits 2 : 2 and decides nothing; "array_a" has a clear majority.
        signs = {
            1: {"m23": 1, "array_a": 1},
            2: {"m23": 1, "array_a": 1},
            3: {"m23": -1, "array_a": 1},
            4: {"m23": -1, "array_a": -1},
        }
        verdicts = check_polarity(signs)
        assert verdicts[3] is PolarityVerdict.SAME
        assert verdicts[4] is PolarityVerdict.INVERTED

    def test_signs_must_be_unit(self) -> None:
        with pytest.raises(ModelError):
            check_polarity({1: {"m23": 0}})


class TestLevels:
    def test_distance_is_corrected_before_comparing(self) -> None:
        # Each output 0 dB at 1 m, heard at its own distance: all equal after correction.
        distances = {1: 2.0, 2: 4.0, 3: 8.0}
        levels = {j: -20 * math.log10(d) for j, d in distances.items()}
        findings = check_levels(levels_db=levels, distances_m=distances)
        assert all(abs(f.deviation_db) < 1e-9 and not f.out_of_tolerance for f in findings.values())

    def test_a_quiet_output_is_reported(self) -> None:
        levels = {1: 0.0, 2: 0.0, 3: -(LEVEL_TOLERANCE_DB + 1.0), 4: 0.0}
        findings = check_levels(levels_db=levels, distances_m=dict.fromkeys(levels, 1.0))
        assert findings[3].out_of_tolerance
        assert findings[3].deviation_db == pytest.approx(-(LEVEL_TOLERANCE_DB + 1.0))
        assert not findings[1].out_of_tolerance

    def test_nothing_to_compare(self) -> None:
        assert check_levels(levels_db={}, distances_m={}) == {}

    def test_inputs_must_match_and_be_usable(self) -> None:
        with pytest.raises(ModelError):
            check_levels(levels_db={1: 0.0}, distances_m={2: 1.0})
        with pytest.raises(ModelError):
            check_levels(levels_db={1: 0.0}, distances_m={1: 0.0})


class TestLobeChoice:
    ARRAY = Point3D(m(0.0), m(0.0), m(3.0))

    def test_angle(self) -> None:
        down = Point3D(m(0.0), m(0.0), m(0.0))
        side = Point3D(m(3.0), m(0.0), m(3.0))
        assert angle_deg(self.ARRAY, down, side) == pytest.approx(90.0)
        assert angle_deg(self.ARRAY, self.ARRAY, side) == math.inf

    def test_the_lobe_aimed_closest_wins_within_the_limit(self) -> None:
        speaker = Point3D(m(4.0), m(0.0), m(3.0))
        lobes = [
            ("a", self.ARRAY, Point3D(m(-2.0), m(0.0), m(1.2))),  # away: 135 deg
            ("a", self.ARRAY, Point3D(m(3.0), m(0.0), m(1.2))),  # towards: 31 deg
            ("a", self.ARRAY, Point3D(m(2.0), m(0.0), m(1.2))),  # towards, steeper: 42 deg
            ("b", self.ARRAY, Point3D(m(0.0), m(2.0), m(1.2))),  # sideways: 90 deg
        ]
        assert nearest_lobes(lobes, speaker, max_angle_deg=60.0) == {"a": 1}
        assert nearest_lobes(lobes, speaker, max_angle_deg=95.0) == {"a": 1, "b": 3}
        assert nearest_lobes(lobes, speaker, max_angle_deg=20.0) == {}

    def test_a_tie_keeps_the_first_and_a_degenerate_lobe_is_skipped(self) -> None:
        speaker = Point3D(m(4.0), m(0.0), m(3.0))
        aim = Point3D(m(3.0), m(0.0), m(1.2))
        lobes = [("a", self.ARRAY, self.ARRAY), ("a", self.ARRAY, aim), ("a", self.ARRAY, aim)]
        assert nearest_lobes(lobes, speaker, max_angle_deg=60.0) == {"a": 1}


def test_a_swapped_output_is_corrected_by_the_loudspeaker_it_reaches() -> None:
    mic = RECEIVERS["m23"]
    s1, s8 = EXPECTED[1], EXPECTED[8]
    wiring = {
        1: Finding(WiringVerdict.REACHES_OTHER, s8, 0.005, 3),
        2: Finding(WiringVerdict.UNVERIFIED, None, None, 1),
    }
    distances = reached_distances_m(
        expected=EXPECTED, wiring=wiring, speakers=SPEAKERS, mic=mic, outputs=(1, 2, 3)
    )
    assert distances[1] == pytest.approx(SPEAKERS[s8].distance_to(mic).value_m)
    assert distances[1] != pytest.approx(SPEAKERS[s1].distance_to(mic).value_m)
    assert distances[2] == pytest.approx(SPEAKERS[EXPECTED[2]].distance_to(mic).value_m)
    assert distances[3] == pytest.approx(SPEAKERS[EXPECTED[3]].distance_to(mic).value_m)
    assert LevelFinding(0.0, out_of_tolerance=False).deviation_db == 0.0
