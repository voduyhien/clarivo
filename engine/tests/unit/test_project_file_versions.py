"""Every committed project file of an older version still opens (ADR-0008: never break old files).

``tests/data/project_files/v<n>/`` holds a folder written by version n, with its SHA-256 sums
(CLAUDE.md §5). When the layout changes, add a migration and a new ``v<n+1>`` folder; never
edit an old one.
"""

import hashlib
import importlib.util
import shutil
import sqlite3
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest

from clarivo.adapters.sqlite_repo import schema
from clarivo.adapters.sqlite_repo.folder import ProjectFolder
from clarivo.application.serialization import FORMAT_VERSION

DATA = Path(__file__).parents[1] / "data" / "project_files"


def _maker() -> ModuleType:
    spec = importlib.util.spec_from_file_location("make_v1", DATA / "make_v1.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_committed_files_are_unchanged() -> None:
    sums = (DATA / "v1" / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    assert sums
    for line in sums:
        digest, name = line.split(maxsplit=1)
        assert hashlib.sha256((DATA / "v1" / name).read_bytes()).hexdigest() == digest, name


@pytest.fixture
def v1_copy(tmp_path: Path) -> Path:
    # Opening may migrate the file, so work on a copy; the committed folder stays as written.
    return Path(shutil.copytree(DATA / "v1" / "classroom.clarivo", tmp_path / "c.clarivo"))


def test_a_version_1_folder_opens_with_everything_in_it(v1_copy: Path) -> None:
    maker = _maker()
    folder = ProjectFolder.open(v1_copy)
    try:
        assert folder.load_project() == maker.expected_project()
        expected = maker.expected_record()
        got = folder.get(expected.id)
        np.testing.assert_array_equal(got.ir.samples, expected.ir.samples)  # exact in float32
        assert got.pnr_db == expected.pnr_db
        assert got.receivers == expected.receivers
        assert got.measured_at == expected.measured_at
        assert folder.load_snapshot("before-apply") == maker.SNAPSHOT
    finally:
        folder.close()


def test_this_clarivo_writes_version_1_or_later() -> None:
    assert schema.SCHEMA_VERSION >= 1


def test_a_new_json_format_needs_a_new_file_version() -> None:
    # Raising FORMAT_VERSION alone would make old files unreadable: the file version (and a
    # migration of the stored documents) must move with it.
    assert schema.JSON_FORMAT_OF_VERSION[schema.SCHEMA_VERSION] == FORMAT_VERSION
    assert sorted(schema.JSON_FORMAT_OF_VERSION) == list(range(1, schema.SCHEMA_VERSION + 1))


def test_a_new_file_records_its_json_format(tmp_path: Path) -> None:
    maker = _maker()
    folder = ProjectFolder.create(tmp_path / "x.clarivo", maker.expected_project())
    folder.close()
    connection = sqlite3.connect(tmp_path / "x.clarivo" / "project.sqlite")
    try:
        row = connection.execute(
            "SELECT value FROM meta WHERE key = ?", (schema.JSON_FORMAT_KEY,)
        ).fetchone()
    finally:
        connection.close()
    assert row == (str(FORMAT_VERSION),)
