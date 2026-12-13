"""The digest rules of fingerprints never change silently (task 3.2, review W4)."""

import importlib.util
import json
from pathlib import Path
from types import ModuleType

from clarivo.application.staleness import FINGERPRINT_VERSION, digest

DATA = Path(__file__).parents[1] / "data" / "staleness"
REMEDY = (
    "a digest change makes every stored measurement look changed: raise FINGERPRINT_VERSION, "
    "write the new golden file, and add a fingerprint migration (recompute each record with "
    "the old rules, then rewrite it with the new ones)"
)


def _maker() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "make_fingerprints", DATA / "make_fingerprints.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_kind_of_part_is_pinned() -> None:
    maker = _maker()
    kinds = {key.partition(":")[0] for key in maker.part_keys(maker.golden_room())}
    assert kinds == {"room", "zone", "output", "lobe", "talker", "seat", "point"}


def test_the_digests_are_unchanged() -> None:
    maker = _maker()
    golden = json.loads((DATA / f"fingerprints_v{FINGERPRINT_VERSION}.json").read_text("utf-8"))
    room = maker.golden_room()
    assert sorted(golden) == maker.part_keys(room)
    for key, expected in golden.items():
        assert digest(room, key) == expected, f"{key}: {REMEDY}"
