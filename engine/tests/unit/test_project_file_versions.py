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


VERSIONS = sorted(int(p.name[1:]) for p in DATA.glob("v*") if p.is_dir())


def _maker(version: int = 1) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"make_v{version}", DATA / f"make_v{version}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_file_version_has_a_committed_folder() -> None:
    assert list(range(1, schema.SCHEMA_VERSION + 1)) == VERSIONS


@pytest.mark.parametrize("version", VERSIONS)
def test_the_committed_files_are_unchanged(version: int) -> None:
    sums = (DATA / f"v{version}" / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    assert sums
    for line in sums:
        digest, name = line.split(maxsplit=1)
        path = DATA / f"v{version}" / name
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest, name


def _copy(version: int, tmp_path: Path) -> Path:
    # Opening may migrate the file, so work on a copy; the committed folder stays as written.
    source = DATA / f"v{version}" / "classroom.clarivo"
    return Path(shutil.copytree(source, tmp_path / "c.clarivo"))


@pytest.mark.parametrize("version", VERSIONS)
def test_an_old_folder_opens_and_is_migrated(version: int, tmp_path: Path) -> None:
    folder = ProjectFolder.open(_copy(version, tmp_path))
    try:
        assert folder.load_project() == _maker(version).expected_project()
    finally:
        folder.close()
    connection = sqlite3.connect(tmp_path / "c.clarivo" / "project.sqlite")
    try:
        assert schema.read_version(connection) == schema.SCHEMA_VERSION
    finally:
        connection.close()
    backups = sorted(p.name for p in (tmp_path / "c.clarivo").glob("*.backup.sqlite"))
    expected = [] if version == schema.SCHEMA_VERSION else [f"project.v{version}.backup.sqlite"]
    assert backups == expected


def test_a_version_1_folder_opens_with_everything_in_it(tmp_path: Path) -> None:
    maker = _maker()
    folder = ProjectFolder.open(_copy(1, tmp_path))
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


def test_a_version_2_folder_opens_with_everything_in_it(tmp_path: Path) -> None:
    maker = _maker(2)
    folder = ProjectFolder.open(_copy(2, tmp_path))
    try:
        room = maker.expected_project().rooms[0]
        assert folder.list_sessions(room.id) == (maker.expected_session(),)
        assert folder.load_workflow(room.id) == maker.expected_workflow()
        expected = maker.expected_record()
        got = folder.get(expected.id)
        assert got.session_id == expected.session_id
        assert got.fingerprint == expected.fingerprint
    finally:
        folder.close()


def test_a_version_1_record_has_no_session_or_fingerprint(tmp_path: Path) -> None:
    folder = ProjectFolder.open(_copy(1, tmp_path))
    try:
        got = folder.get(_maker().expected_record().id)
        assert got.session_id is None
        assert got.fingerprint is None
        assert folder.list_sessions(got.room_id) == ()
    finally:
        folder.close()
