"""The ``.clarivo`` project folder: layout, atomic writes, migrations, snapshots (ADR-0008)."""

import dataclasses
import shutil
import sqlite3
import subprocess
import sys
import textwrap
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from clarivo.adapters.sqlite_repo import schema
from clarivo.adapters.sqlite_repo.folder import PROJECT_FILE, ProjectFolder
from clarivo.application.serialization import JsonObject
from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.domain.room import Project, ProjectId, RoomId
from clarivo.domain.templates import classroom
from clarivo.domain.units import UnitSystem
from clarivo.dsp.windowing import LinearIr
from clarivo.ports.errors import (
    InvalidPortValueError,
    ProjectFormatTooNewError,
    ProjectLockedError,
    ProjectStorageError,
)
from clarivo.ports.measurement_store import (
    LobeReceiver,
    MeasurementId,
    MeasurementKind,
    MeasurementRecord,
    ZoneSource,
)

# A crash test runs a child Python; generous for a cold start on a CI runner.
CHILD_TIMEOUT_S = 60


def _project() -> Project:
    return Project(
        ProjectId(uuid.uuid4()), "Trường A", "", "", "", UnitSystem.METRIC, (classroom(),)
    )


def _record(room: RoomId) -> MeasurementRecord:
    return MeasurementRecord(
        id=MeasurementId(uuid.uuid4()),
        room_id=room,
        kind=MeasurementKind.ZONE_TO_LOBE,
        source=ZoneSource(ZoneId(uuid.uuid4())),
        receivers=(LobeReceiver(LobeId(uuid.uuid4())),),
        ir=LinearIr(samples=np.ones((16, 1)), time_zero_sample=4, fs_hz=48_000.0),
        pnr_db=(70.0,),
        stimulus_level_dbfs=-20.0,
        measured_at=datetime(2026, 12, 13, tzinfo=UTC),
    )


def _fail_inserts(folder: ProjectFolder, table: str) -> None:
    """Make every INSERT into ``table`` fail, as a full disk would."""
    connection = sqlite3.connect(folder.path / PROJECT_FILE)
    with connection:
        connection.execute(
            f"CREATE TRIGGER fail BEFORE INSERT ON {table} "
            "BEGIN SELECT RAISE(ABORT, 'disk full'); END"
        )
    connection.close()


@pytest.fixture
def project() -> Project:
    return _project()


@pytest.fixture
def folder(tmp_path: Path, project: Project) -> Iterator[ProjectFolder]:
    made = ProjectFolder.create(tmp_path / "a.clarivo", project)
    yield made
    made.close()


class TestLayout:
    def test_a_new_folder_has_the_adr_0008_layout(self, folder: ProjectFolder) -> None:
        names = sorted(p.name for p in folder.path.iterdir())
        assert names == [".clarivo.lock", "ir", PROJECT_FILE, "reports", "snapshots"]

    def test_no_temporary_folder_is_left_beside_it(self, folder: ProjectFolder) -> None:
        assert [p.name for p in folder.path.parent.iterdir()] == ["a.clarivo"]

    def test_an_existing_path_is_not_overwritten(self, folder: ProjectFolder) -> None:
        with pytest.raises(ProjectStorageError, match="exists"):
            ProjectFolder.create(folder.path, _project())

    def test_reopening_gives_the_same_project(
        self, folder: ProjectFolder, project: Project
    ) -> None:
        folder.close()
        again = ProjectFolder.open(folder.path)
        try:
            assert again.project_id == project.id
            assert again.load_project() == project
        finally:
            again.close()

    def test_a_folder_without_a_database_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(ProjectStorageError, match="not a Clarivo project"):
            ProjectFolder.open(tmp_path)

    def test_a_file_that_is_not_sqlite_is_refused(self, tmp_path: Path) -> None:
        (tmp_path / PROJECT_FILE).write_bytes(b"hello, this is not a database" * 100)
        with pytest.raises(ProjectStorageError):
            ProjectFolder.open(tmp_path)

    def test_a_database_without_a_project_is_refused(self, tmp_path: Path) -> None:
        connection = sqlite3.connect(tmp_path / PROJECT_FILE, isolation_level=None)
        schema.create(connection)
        connection.close()
        with pytest.raises(ProjectStorageError, match="no project"):
            ProjectFolder.open(tmp_path)


class TestProject:
    def test_save_replaces_the_rooms(self, folder: ProjectFolder, project: Project) -> None:
        changed = dataclasses.replace(project, rooms=(classroom(), classroom()), name="B")
        folder.save_project(changed)
        assert folder.load_project() == changed
        folder.save_project(dataclasses.replace(changed, rooms=()))
        assert folder.load_project().rooms == ()

    def test_another_project_cannot_be_saved_here(self, folder: ProjectFolder) -> None:
        with pytest.raises(InvalidPortValueError, match="holds project"):
            folder.save_project(_project())

    def test_a_failed_save_leaves_the_old_project(
        self, folder: ProjectFolder, project: Project
    ) -> None:
        # The rooms are written after the project row; failing there must roll back both.
        _fail_inserts(folder, "rooms")
        with pytest.raises(ProjectStorageError, match="disk full"):
            folder.save_project(dataclasses.replace(project, name="Lost"))
        assert folder.load_project() == project

    def test_a_damaged_room_is_reported(self, folder: ProjectFolder) -> None:
        connection = sqlite3.connect(folder.path / PROJECT_FILE)
        with connection:
            connection.execute("UPDATE rooms SET data = '{\"name\": 1}'")
        connection.close()
        with pytest.raises(ProjectStorageError, match="damaged"):
            folder.load_project()

    def test_damaged_json_is_reported(self, folder: ProjectFolder) -> None:
        connection = sqlite3.connect(folder.path / PROJECT_FILE)
        with connection:
            connection.execute("UPDATE project SET data = '{not json'")
        connection.close()
        with pytest.raises(ProjectStorageError, match="damaged"):
            folder.load_project()


class TestMeasurements:
    def test_the_ir_is_a_wav_named_by_id(self, folder: ProjectFolder, project: Project) -> None:
        record = _record(project.rooms[0].id)
        folder.add(record)
        assert (folder.path / "ir" / f"{record.id}.wav").is_file()

    def test_a_missing_wav_is_reported(self, folder: ProjectFolder, project: Project) -> None:
        record = _record(project.rooms[0].id)
        folder.add(record)
        (folder.path / "ir" / f"{record.id}.wav").unlink()
        with pytest.raises(ProjectStorageError, match=str(record.id)):
            folder.get(record.id)

    def test_a_damaged_row_is_reported(self, folder: ProjectFolder, project: Project) -> None:
        record = _record(project.rooms[0].id)
        folder.add(record)
        connection = sqlite3.connect(folder.path / PROJECT_FILE)
        with connection:
            connection.execute("UPDATE measurements SET kind = 'NOPE'")
        connection.close()
        with pytest.raises(ProjectStorageError, match="damaged"):
            folder.get(record.id)

    def test_a_failed_insert_removes_the_wav(self, folder: ProjectFolder, project: Project) -> None:
        record = _record(project.rooms[0].id)
        _fail_inserts(folder, "measurements")
        with pytest.raises(ProjectStorageError, match="disk full"):
            folder.add(record)
        assert list((folder.path / "ir").iterdir()) == []

    def test_leftovers_of_a_crash_are_removed_on_open(
        self, folder: ProjectFolder, project: Project
    ) -> None:
        kept = _record(project.rooms[0].id)
        folder.add(kept)
        orphan = folder.path / "ir" / f"{uuid.uuid4()}.wav"
        shutil.copy(folder.path / "ir" / f"{kept.id}.wav", orphan)
        (folder.path / "ir" / ".x.wav.123.tmp").write_bytes(b"half")
        (folder.path / "ir" / "notes.wav").write_bytes(b"not ours")  # not a UUID: left alone
        folder.close()
        again = ProjectFolder.open(folder.path)
        try:
            names = sorted(p.name for p in (folder.path / "ir").iterdir())
            assert names == sorted([f"{kept.id}.wav", "notes.wav"])
            assert again.get(kept.id).id == kept.id
        finally:
            again.close()


class TestCrashes:
    """A real process killed mid-write (os._exit: no cleanup, no flush of Python state)."""

    def _run(self, script: str) -> None:
        result = subprocess.run(
            [sys.executable, "-c", textwrap.dedent(script)],
            capture_output=True,
            timeout=CHILD_TIMEOUT_S,
            check=False,
        )
        assert result.returncode == 3, result.stderr.decode()

    def test_a_crash_between_the_wav_and_its_row(
        self, folder: ProjectFolder, project: Project
    ) -> None:
        path = folder.path
        folder.close()
        self._run(
            f"""
            import os, uuid
            from datetime import UTC, datetime
            import numpy as np
            from pathlib import Path
            from clarivo.adapters.sqlite_repo import folder as module
            from clarivo.adapters.sqlite_repo.folder import ProjectFolder
            from clarivo.domain.channels import ZoneId
            from clarivo.domain.devices import LobeId
            from clarivo.domain.room import RoomId
            from clarivo.dsp.windowing import LinearIr
            from clarivo.ports.measurement_store import *
            f = ProjectFolder.open(Path({str(path)!r}))
            module.schema.transaction = lambda c: os._exit(3)
            f.add(MeasurementRecord(
                id=MeasurementId(uuid.uuid4()),
                room_id=RoomId(uuid.UUID({str(project.rooms[0].id)!r})),
                kind=MeasurementKind.ZONE_TO_LOBE, source=ZoneSource(ZoneId(uuid.uuid4())),
                receivers=(LobeReceiver(LobeId(uuid.uuid4())),),
                ir=LinearIr(np.ones((16, 1)), 4, 48000.0), pnr_db=(70.0,),
                stimulus_level_dbfs=-20.0, measured_at=datetime(2026, 12, 13, tzinfo=UTC)))
            """
        )
        assert len(list((path / "ir").glob("*.wav"))) == 1  # the WAV made it, the row did not
        again = ProjectFolder.open(path)
        try:
            assert list((path / "ir").iterdir()) == []
            assert again.list_records(project.rooms[0].id) == ()
        finally:
            again.close()

    def test_a_crash_in_the_middle_of_a_save(self, folder: ProjectFolder, project: Project) -> None:
        # The project row is replaced, then the process dies before the rooms are written:
        # SQLite's journal rolls the half-done transaction back on the next open.
        path = folder.path
        folder.close()
        self._run(
            f"""
            import dataclasses, os, sqlite3
            from pathlib import Path
            from clarivo.adapters.sqlite_repo.folder import ProjectFolder
            f = ProjectFolder.open(Path({str(path)!r}))
            project = f.load_project()

            class Dying(sqlite3.Connection):
                def executemany(self, *args):
                    os._exit(3)

            dying = sqlite3.connect(
                Path({str(path)!r}) / "project.sqlite", isolation_level=None, factory=Dying
            )
            f._connection.close()
            f._db = dying
            f.save_project(dataclasses.replace(project, name="Half written", rooms=()))
            """
        )
        again = ProjectFolder.open(path)
        try:
            assert again.load_project() == project
        finally:
            again.close()


class TestVersions:
    def test_a_newer_file_is_refused_and_left_untouched(self, folder: ProjectFolder) -> None:
        path = folder.path
        folder.close()
        connection = sqlite3.connect(path / PROJECT_FILE)
        with connection:
            connection.execute(
                "UPDATE meta SET value = ? WHERE key = ?",
                (str(schema.SCHEMA_VERSION + 1), schema.VERSION_KEY),
            )
        connection.close()
        before = (path / PROJECT_FILE).read_bytes()
        with pytest.raises(ProjectFormatTooNewError, match="newer Clarivo"):
            ProjectFolder.open(path)
        assert (path / PROJECT_FILE).read_bytes() == before

    def test_a_file_without_a_version_is_refused(self, folder: ProjectFolder) -> None:
        path = folder.path
        folder.close()
        connection = sqlite3.connect(path / PROJECT_FILE)
        with connection:
            connection.execute("DELETE FROM meta")
        connection.close()
        with pytest.raises(ProjectStorageError, match="no valid schema version"):
            ProjectFolder.open(path)


def _memory_db(version: int) -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:", isolation_level=None)
    connection.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    connection.execute("INSERT INTO meta VALUES (?, ?)", (schema.VERSION_KEY, str(version)))
    return connection


class TestMigrations:
    def test_migrations_run_in_order_up_to_the_target(self) -> None:
        connection = _memory_db(1)
        ran: list[int] = []
        steps = [
            lambda c: ran.append(2),
            lambda c: ran.append(3),
            lambda c: c.execute("CREATE TABLE added (x)"),
        ]
        assert schema.migrate(connection, migrations=steps, target=4) == 3
        assert ran == [2, 3]
        assert schema.read_version(connection) == 4

    def test_a_failing_migration_rolls_back_and_keeps_the_last_good_version(self) -> None:
        connection = _memory_db(1)

        def bad(c: sqlite3.Connection) -> None:
            c.execute("CREATE TABLE half (x)")
            c.execute("THIS IS NOT SQL")

        with pytest.raises(ProjectStorageError, match="from version 2"):
            schema.migrate(
                connection, migrations=[lambda c: c.execute("CREATE TABLE a (x)"), bad], target=3
            )
        assert schema.read_version(connection) == 2
        tables = {r[0] for r in connection.execute("SELECT name FROM sqlite_master")}
        assert "a" in tables
        assert "half" not in tables

    def test_a_missing_migration_is_an_error(self) -> None:
        with pytest.raises(ProjectStorageError, match="no migration path"):
            schema.migrate(_memory_db(1), migrations=[], target=2)

    def test_an_older_file_is_backed_up_before_it_is_migrated(
        self, folder: ProjectFolder, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = folder.path
        folder.close()
        current = schema.SCHEMA_VERSION
        monkeypatch.setattr(schema, "SCHEMA_VERSION", current + 1)
        monkeypatch.setattr(
            schema,
            "JSON_FORMAT_OF_VERSION",
            {**schema.JSON_FORMAT_OF_VERSION, current + 1: schema.JSON_FORMAT_OF_VERSION[current]},
        )
        monkeypatch.setattr(
            schema, "MIGRATIONS", (*schema.MIGRATIONS, lambda c: c.execute("CREATE TABLE nxt (x)"))
        )
        again = ProjectFolder.open(path)
        try:
            assert again.load_project() == project
        finally:
            again.close()
        backup = sqlite3.connect(path / f"project.v{current}.backup.sqlite")
        assert schema.read_version(backup) == current
        backup.close()
        migrated = sqlite3.connect(path / PROJECT_FILE)
        assert schema.read_version(migrated) == current + 1
        migrated.close()


class TestSnapshots:
    def test_a_snapshot_reads_back(self, folder: ProjectFolder) -> None:
        data: JsonObject = {"CL_Master": {"mute": True, "level_db": -6.5}, "tên": "trước khi áp"}
        folder.save_snapshot("before-apply_1", data)
        assert folder.load_snapshot("before-apply_1") == data
        assert folder.snapshot_names() == ("before-apply_1",)

    @pytest.mark.parametrize("name", ["", "../x", ".hidden", "a/b", "a\\b", "x" * 65, "a b"])
    def test_an_unsafe_name_is_refused(self, folder: ProjectFolder, name: str) -> None:
        with pytest.raises(InvalidPortValueError, match="snapshot name"):
            folder.save_snapshot(name, {})

    def test_a_missing_snapshot_is_reported(self, folder: ProjectFolder) -> None:
        with pytest.raises(ProjectStorageError, match="cannot read"):
            folder.load_snapshot("nope")

    def test_a_snapshot_must_be_plain_json(self, folder: ProjectFolder) -> None:
        with pytest.raises(InvalidPortValueError, match="plain JSON"):
            folder.save_snapshot("x", {"level": float("nan")})

    def test_a_snapshot_that_is_not_an_object_is_reported(self, folder: ProjectFolder) -> None:
        (folder.path / "snapshots" / "x.json").write_text("[1, 2]", encoding="utf-8")
        with pytest.raises(ProjectStorageError, match="not a JSON object"):
            folder.load_snapshot("x")


class TestLockedDatabase:
    """Review B1: a failed COMMIT must not leave the connection inside a transaction."""

    def test_a_save_blocked_by_a_reader_fails_then_the_next_one_works(
        self, folder: ProjectFolder, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A second connection holds a read lock (another program reading the file), so the
        # commit cannot get the exclusive lock; a short busy timeout keeps the test fast.
        folder._connection.execute("PRAGMA busy_timeout = 100")
        reader = sqlite3.connect(folder.path / PROJECT_FILE, isolation_level=None)
        reader.execute("BEGIN")
        reader.execute("SELECT * FROM project").fetchall()
        with pytest.raises(ProjectStorageError, match="locked"):
            folder.save_project(dataclasses.replace(project, name="first"))
        assert not folder._connection.in_transaction
        assert folder.load_project() == project  # nothing half-written is visible
        reader.execute("ROLLBACK")
        reader.close()
        folder.save_project(dataclasses.replace(project, name="second"))
        assert folder.load_project().name == "second"

    def test_a_blocked_measurement_leaves_no_trace_and_can_be_retried(
        self, folder: ProjectFolder, project: Project
    ) -> None:
        folder._connection.execute("PRAGMA busy_timeout = 100")
        reader = sqlite3.connect(folder.path / PROJECT_FILE, isolation_level=None)
        reader.execute("BEGIN")
        reader.execute("SELECT * FROM measurements").fetchall()
        record = _record(project.rooms[0].id)
        with pytest.raises(ProjectStorageError):
            folder.add(record)
        reader.execute("ROLLBACK")
        reader.close()
        assert folder.list_records(record.room_id) == ()
        folder.add(record)
        assert folder.get(record.id).id == record.id

    def test_a_version_below_one_is_refused(self, folder: ProjectFolder) -> None:
        path = folder.path
        folder.close()
        connection = sqlite3.connect(path / PROJECT_FILE)
        with connection:
            connection.execute("UPDATE meta SET value = '0' WHERE key = 'schema_version'")
        connection.close()
        with pytest.raises(ProjectStorageError, match="no valid schema version"):
            ProjectFolder.open(path)


_LOCK_RETRIES = 20
_LOCK_RETRY_S = 0.1


class TestFolderLock:
    """Review B2: one opener per folder, so no one deletes a WAV another one is writing."""

    def test_a_second_opener_is_refused_until_the_first_closes(self, folder: ProjectFolder) -> None:
        with pytest.raises(ProjectLockedError, match="another Clarivo"):
            ProjectFolder.open(folder.path)
        folder.close()
        ProjectFolder.open(folder.path).close()

    def test_a_refused_opener_deletes_nothing(
        self, folder: ProjectFolder, project: Project
    ) -> None:
        # A WAV whose row is not committed yet looks like an orphan to a second opener.
        in_flight = folder.path / "ir" / f"{uuid.uuid4()}.wav"
        in_flight.write_bytes(b"being written")
        with pytest.raises(ProjectLockedError):
            ProjectFolder.open(folder.path)
        assert in_flight.exists()

    def test_the_lock_dies_with_the_process(self, folder: ProjectFolder, tmp_path: Path) -> None:
        path = folder.path
        folder.close()
        script = (
            "import os, sys\n"
            "from pathlib import Path\n"
            "from clarivo.adapters.sqlite_repo.folder import ProjectFolder\n"
            "ProjectFolder.open(Path(sys.argv[1]))\n"
            "os._exit(3)\n"
        )
        done = subprocess.run(
            [sys.executable, "-c", script, str(path)], check=False, capture_output=True
        )
        assert done.returncode == 3, done.stderr.decode()
        # Windows releases a dead process's locks "after the process ends", not at once
        # (LockFile docs, review N4): retry for up to 2 s.
        for _ in range(_LOCK_RETRIES):
            try:
                ProjectFolder.open(path).close()
                break
            except ProjectLockedError:
                time.sleep(_LOCK_RETRY_S)
        else:
            pytest.fail("the lock of the dead process was never released")

    def test_a_closed_folder_reports_it_is_closed(self, folder: ProjectFolder) -> None:
        folder.close()
        with pytest.raises(ProjectStorageError, match="closed"):
            folder.load_project()
        folder.close()  # closing twice does nothing


class TestPeek:
    def test_peek_reads_without_locking(self, folder: ProjectFolder, project: Project) -> None:
        assert ProjectFolder.peek(folder.path) == project

    def test_peek_refuses_a_folder_without_project(self, tmp_path: Path) -> None:
        with pytest.raises(ProjectStorageError, match="not a Clarivo project folder"):
            ProjectFolder.peek(tmp_path)

    def test_peek_reports_an_unreadable_file(self, tmp_path: Path) -> None:
        (tmp_path / PROJECT_FILE).write_bytes(b"not sqlite at all, " * 20)
        with pytest.raises(ProjectStorageError, match="not a database"):
            ProjectFolder.peek(tmp_path)


class TestJsonFormatCheck:
    def test_a_mismatched_json_format_is_refused(self, folder: ProjectFolder) -> None:
        path = folder.path
        folder.close()
        connection = sqlite3.connect(path / PROJECT_FILE)
        with connection:
            connection.execute("UPDATE meta SET value = '99' WHERE key = 'json_format'")
        connection.close()
        with pytest.raises(ProjectStorageError, match="JSON format"):
            ProjectFolder.open(path)
        with pytest.raises(ProjectStorageError, match="JSON format"):
            ProjectFolder.peek(path)


class TestDamagedFile:
    def test_a_file_that_is_not_a_database_is_closed_again(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Windows cannot delete a file left open, so an import could not clean up (CI #44)."""
        path = tmp_path / "x.clarivo"
        path.mkdir()
        (path / PROJECT_FILE).write_bytes(b"not a database" * 100)
        opened: list[sqlite3.Connection] = []
        connect = sqlite3.connect

        def recording_connect(database: Path, **kwargs: float | bool | None) -> sqlite3.Connection:
            connection = connect(
                database,
                isolation_level=None,
                check_same_thread=False,
                timeout=float(kwargs.get("timeout") or 5.0),
            )
            opened.append(connection)
            return connection

        monkeypatch.setattr(sqlite3, "connect", recording_connect)

        with pytest.raises(ProjectStorageError, match="not a database"):
            ProjectFolder.open(path)

        assert opened
        for connection in opened:
            with pytest.raises(sqlite3.ProgrammingError, match="closed"):
                connection.execute("SELECT 1")
