"""One project folder ``<name>.clarivo/`` (ADR-0008).

::

    <name>.clarivo/
        project.sqlite      project, rooms and measurement metadata
        ir/<id>.wav         one float32 WAV per measurement, one column per receiver
        snapshots/<name>.json
        reports/

Every write is atomic:

- the project and its rooms are replaced in one SQLite transaction (rollback journal and full
  sync, which also work on network shares, unlike WAL);
- a measurement's WAV is written and flushed before its row is committed; a WAV without a row
  (a crash in between) is removed the next time the folder is opened;
- a new folder is built under a temporary name and renamed into place when complete.

The folder is also the project's :class:`~clarivo.ports.measurement_store.MeasurementStore`.
It is thread-safe: a use case runs in a worker thread while the API reads (ADR-0016).
"""

from __future__ import annotations

import dataclasses
import json
import logging
import re
import shutil
import sqlite3
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, cast

from clarivo.adapters.sqlite_repo import schema
from clarivo.adapters.sqlite_repo.lock import FolderLock
from clarivo.adapters.sqlite_repo.wav import (
    full_sync_pragmas,
    read_float32_wav,
    replace_path,
    sync_directory,
    write_atomically,
    write_float32_wav,
)
from clarivo.application.errors import SerializationError
from clarivo.application.serialization import (
    FORMAT_VERSION,
    JsonObject,
    JsonValue,
    from_json,
    to_json,
)
from clarivo.domain.room import Project, ProjectId, Room, RoomId
from clarivo.dsp.errors import DspError
from clarivo.dsp.windowing import LinearIr
from clarivo.ports.errors import (
    InvalidPortValueError,
    MeasurementNotFoundError,
    PortError,
    ProjectStorageError,
)
from clarivo.ports.measurement_store import (
    CalibrationId,
    Fingerprint,
    MeasurementId,
    MeasurementKind,
    MeasurementRecord,
    PathSource,
    Receiver,
    SessionId,
)
from clarivo.ports.project_state import (
    MeasurementSession,
    RoomConditions,
    WorkflowState,
    WorkflowStep,
)

_LOGGER = logging.getLogger(__name__)

FOLDER_SUFFIX: Final = ".clarivo"
PROJECT_FILE: Final = "project.sqlite"
IR_DIR: Final = "ir"
SNAPSHOT_DIR: Final = "snapshots"
REPORT_DIR: Final = "reports"
_WAV_SUFFIX: Final = ".wav"
_SNAPSHOT_SUFFIX: Final = ".json"
_TEMPORARY_SUFFIX: Final = ".tmp"
# Snapshot names become file names: letters, digits, dot, dash, underscore; no leading dot.
_SNAPSHOT_NAME: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
_EPOCH: Final = datetime(1970, 1, 1, tzinfo=UTC)
_MICROSECOND: Final = timedelta(microseconds=1)
# Seconds SQLite waits for a lock held by another connection to the same file.
_BUSY_TIMEOUT_S: Final = 5.0
# Listing waits only briefly for a folder another opener is writing: a save holds the lock for
# milliseconds, and a list must not stall for seconds on each busy folder.
_PEEK_TIMEOUT_S: Final = 0.5


@dataclasses.dataclass(frozen=True, slots=True)
class _RecordData:
    """The part of a measurement record kept in its row; the IR samples are in the WAV.

    ``pnr_db`` is written with ``repr`` so that ``inf`` and ``-inf`` (a noiseless path, a noise
    recording) survive JSON; ``measured_at`` is ISO 8601 with its time zone.
    """

    source: PathSource | None
    receivers: tuple[Receiver, ...]
    pnr_db: tuple[str, ...]
    stimulus_level_dbfs: float | None
    measured_at: str
    repeat_index: int
    meas_in_gain_db: float | None
    talker_reference_id: MeasurementId | None
    calibration_id: CalibrationId | None
    time_zero_sample: int
    fs_hz: float
    session_id: SessionId | None = None  # since file version 2
    fingerprint: Fingerprint | None = None  # since file version 2


@dataclasses.dataclass(frozen=True, slots=True)
class _SessionData:
    """A session's row; ``started_at`` is ISO 8601 with its time zone."""

    started_at: str
    engineer: str
    conditions: RoomConditions


@dataclasses.dataclass(frozen=True, slots=True)
class _WorkflowData:
    current_step: WorkflowStep
    connection_checked_at: str | None


class ProjectFolder:
    """A ``.clarivo`` folder: the project, its measurements and its snapshots."""

    def __init__(
        self,
        path: Path,
        connection: sqlite3.Connection,
        project_id: ProjectId,
        folder_lock: FolderLock,
    ) -> None:
        """Wrap an open, locked folder; use :meth:`create` or :meth:`open`."""
        self._path = path
        self._db: sqlite3.Connection | None = connection
        self._project_id = project_id
        self._folder_lock = folder_lock
        self._lock = threading.RLock()

    @property
    def _connection(self) -> sqlite3.Connection:
        """The open database; a closed folder raises instead of failing deep in sqlite3."""
        if self._db is None:
            msg = f"the project folder {self._path} is closed"
            raise ProjectStorageError(msg)
        return self._db

    # ------------------------------------------------------------------------ open / create

    @classmethod
    def create(cls, path: Path, project: Project) -> ProjectFolder:
        """Create a new folder at ``path`` holding ``project``.

        Raises:
            ProjectStorageError: If ``path`` exists or the folder cannot be written.
        """
        if path.exists():
            msg = f"{path} already exists"
            raise ProjectStorageError(msg)
        building = path.with_name(f".{path.name}.{uuid.uuid4().hex}{_TEMPORARY_SUFFIX}")
        try:
            building.mkdir(parents=True)
            for sub in (IR_DIR, SNAPSHOT_DIR, REPORT_DIR):
                (building / sub).mkdir()
            connection = _connect(building / PROJECT_FILE)
            try:
                schema.create(connection)
                _write_project(connection, project)
            finally:
                connection.close()
            replace_path(building, path)
            sync_directory(path.parent)
        except (OSError, sqlite3.Error) as error:
            shutil.rmtree(building, ignore_errors=True)
            msg = f"cannot create the project folder {path}: {error}"
            raise ProjectStorageError(msg) from error
        return cls.open(path)

    @classmethod
    def peek(cls, path: Path) -> Project:
        """Read the project of a folder without opening it (review S1).

        Nothing is locked, migrated or cleaned, and the file is closed again at once, so
        listing a library never upgrades an old project (an older Clarivo could no longer open
        it) and never holds files the engineer may want to move. A folder another Clarivo has
        open can still be read. The only write SQLite may make is rolling back a transaction
        left by a crash, which any opener would do first.

        Raises:
            ProjectFormatTooNewError: If a newer Clarivo wrote it.
            ProjectStorageError: If it is not a readable project folder, or its JSON format
                needs the migration that opening it runs.
        """
        database = path / PROJECT_FILE
        if not database.is_file():
            msg = f"{path} is not a Clarivo project folder (no {PROJECT_FILE})"
            raise ProjectStorageError(msg)
        try:
            # A plain path, not a file: URI, which SQLite refuses for a Windows network share
            # (review N2); the is_file check above keeps it from creating a file.
            connection = sqlite3.connect(database, timeout=_PEEK_TIMEOUT_S)
        except sqlite3.Error as error:
            msg = f"cannot read {database}: {error}"
            raise ProjectStorageError(msg) from error
        try:
            connection.execute("PRAGMA query_only = ON")
            connection.execute("PRAGMA trusted_schema = OFF")
            version = schema.read_version(connection)
            schema.check_openable(version)
            if schema.JSON_FORMAT_OF_VERSION.get(version) != FORMAT_VERSION:
                msg = f"{path} is in an older format; open it to upgrade it"
                raise ProjectStorageError(msg)
            schema.check_json_format(connection)
            return _read_project(connection, path)
        except sqlite3.Error as error:
            msg = f"cannot read {database}: {error}"
            raise ProjectStorageError(msg) from error
        finally:
            connection.close()

    @classmethod
    def open(cls, path: Path) -> ProjectFolder:
        """Open a folder, migrating an older file after keeping a backup of it.

        Raises:
            ProjectFormatTooNewError: If a newer Clarivo wrote it.
            ProjectStorageError: If it is not a readable project folder.
        """
        database = path / PROJECT_FILE
        if not database.is_file():
            msg = f"{path} is not a Clarivo project folder (no {PROJECT_FILE})"
            raise ProjectStorageError(msg)
        lock = FolderLock.acquire(path)
        try:
            connection = _connect(database)
        except BaseException as error:
            lock.release()
            if isinstance(error, sqlite3.Error):
                msg = f"cannot open {database}: {error}"
                raise ProjectStorageError(msg) from error
            raise
        try:
            version = schema.read_version(connection)
            schema.check_openable(version)
            if version < schema.SCHEMA_VERSION:
                _backup(connection, path / f"project.v{version}.backup.sqlite")
                schema.migrate(
                    connection, migrations=schema.MIGRATIONS, target=schema.SCHEMA_VERSION
                )
            schema.check_json_format(connection)
            project_id = _read_project_id(connection)
            for sub in (IR_DIR, SNAPSHOT_DIR, REPORT_DIR):
                (path / sub).mkdir(exist_ok=True)
            folder = cls(path, connection, project_id, lock)
            folder._remove_leftovers()
        except BaseException as error:
            connection.close()
            lock.release()
            if isinstance(error, (sqlite3.Error, OSError)):
                msg = f"cannot open the project in {path}: {error}"
                raise ProjectStorageError(msg) from error
            raise
        return folder

    @property
    def path(self) -> Path:
        """The folder."""
        return self._path

    @property
    def project_id(self) -> ProjectId:
        """Id of the project in this folder."""
        return self._project_id

    def close(self) -> None:
        """Close the database; the folder object cannot be used afterwards."""
        with self._lock:
            try:
                if self._db is not None:
                    db, self._db = self._db, None
                    db.close()
            finally:
                self._folder_lock.release()

    # ------------------------------------------------------------------------------ project

    def load_project(self) -> Project:
        """The project with its rooms.

        Raises:
            ProjectStorageError: If the stored project cannot be read.
        """
        with self._lock:
            return _read_project(self._connection, self._path)

    def save_project(self, project: Project) -> None:
        """Replace the stored project and its rooms in one transaction.

        Raises:
            InvalidPortValueError: If ``project`` is another project than this folder's.
            ProjectStorageError: If writing fails; the stored project is then unchanged.
        """
        if project.id != self._project_id:
            msg = f"folder {self._path} holds project {self._project_id}, not {project.id}"
            raise InvalidPortValueError(msg)
        with self._lock:
            try:
                _write_project(self._connection, project)
            except sqlite3.Error as error:
                msg = f"cannot save the project in {self._path}: {error}"
                raise ProjectStorageError(msg) from error

    def replace_project(self, project: Project) -> None:
        """Store ``project`` under its own id, which becomes the folder's (a copy on import).

        Raises:
            ProjectStorageError: If writing fails; the stored project is then unchanged.
        """
        with self._lock:
            try:
                _write_project(self._connection, project)
            except sqlite3.Error as error:
                msg = f"cannot save the project in {self._path}: {error}"
                raise ProjectStorageError(msg) from error
            self._project_id = project.id

    # ------------------------------------------------------------------------- measurements

    def add(self, record: MeasurementRecord) -> None:
        """Store a record: its WAV first, then its row.

        Raises:
            InvalidPortValueError: If a record with the same id is already stored.
            ProjectStorageError: If writing fails; nothing is stored then.
        """
        data = _record_data(record)
        with self._lock:
            if self._row(record.id) is not None:
                msg = f"measurement {record.id} is already stored"
                raise InvalidPortValueError(msg)
            wav = self._wav_path(record.id)
            write_float32_wav(wav, record.ir.samples, round(record.ir.fs_hz))
            try:
                with schema.transaction(self._connection):
                    self._connection.execute(
                        "INSERT INTO measurements (id, room_id, kind, sort_key, data) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (
                            str(record.id),
                            str(record.room_id),
                            record.kind.name,
                            (record.measured_at - _EPOCH) // _MICROSECOND,
                            _dump(to_json(data)),
                        ),
                    )
            except sqlite3.Error as error:
                wav.unlink(missing_ok=True)
                msg = f"cannot store measurement {record.id}: {error}"
                raise ProjectStorageError(msg) from error

    def get(self, measurement_id: MeasurementId) -> MeasurementRecord:
        """The record with this id.

        Raises:
            MeasurementNotFoundError: If there is none.
            ProjectStorageError: If its row or WAV is damaged or missing.
        """
        with self._lock:
            row = self._row(measurement_id)
        if row is None:
            msg = f"no measurement {measurement_id}"
            raise MeasurementNotFoundError(msg)
        return self._record(row)

    def list_records(
        self, room_id: RoomId, kind: MeasurementKind | None = None
    ) -> tuple[MeasurementRecord, ...]:
        """Records of a room, optionally of one kind, oldest first (ties in insertion order)."""
        query = "SELECT id, room_id, kind, data FROM measurements WHERE room_id = ?"
        parameters: tuple[str, ...] = (str(room_id),)
        if kind is not None:
            query += " AND kind = ?"
            parameters = (*parameters, kind.name)
        with self._lock:
            rows = self._connection.execute(f"{query} ORDER BY sort_key, rowid", parameters)
            found = rows.fetchall()
        return tuple(self._record(row) for row in found)

    # ------------------------------------------------------------------ sessions, workflow

    def add_session(self, session: MeasurementSession) -> None:
        """Store a measurement session.

        Raises:
            InvalidPortValueError: If a session with the same id is already stored.
            ProjectStorageError: If writing fails.
        """
        data = _session_data(session)
        with self._lock:
            known = self._connection.execute(
                "SELECT 1 FROM sessions WHERE id = ?", (str(session.id),)
            ).fetchone()
            if known is not None:
                msg = f"session {session.id} is already stored"
                raise InvalidPortValueError(msg)
            self._write(
                "INSERT INTO sessions (id, room_id, sort_key, data) VALUES (?, ?, ?, ?)",
                (
                    str(session.id),
                    str(session.room_id),
                    (session.started_at - _EPOCH) // _MICROSECOND,
                    _dump(to_json(data)),
                ),
            )

    def list_sessions(self, room_id: RoomId) -> tuple[MeasurementSession, ...]:
        """Sessions of a room, oldest first (ties in insertion order).

        Raises:
            ProjectStorageError: If a stored session is damaged.
        """
        with self._lock:
            rows = self._connection.execute(
                "SELECT id, data FROM sessions WHERE room_id = ? ORDER BY sort_key, rowid",
                (str(room_id),),
            ).fetchall()
        sessions = []
        for session_id, text in rows:
            try:
                data = from_json(_SessionData, _parse(text))
                sessions.append(
                    MeasurementSession(
                        SessionId(uuid.UUID(session_id)),
                        room_id,
                        datetime.fromisoformat(data.started_at),
                        data.engineer,
                        data.conditions,
                    )
                )
            except (SerializationError, PortError, ValueError) as error:
                msg = f"session {session_id} in {self._path} is damaged: {error}"
                raise ProjectStorageError(msg) from error
        return tuple(sessions)

    def load_workflow(self, room_id: RoomId) -> WorkflowState:
        """The room's place in the wizard, or step ① if none was saved.

        Raises:
            ProjectStorageError: If the stored state is damaged.
        """
        with self._lock:
            row = self._connection.execute(
                "SELECT data FROM workflow WHERE room_id = ?", (str(room_id),)
            ).fetchone()
        if row is None:
            return WorkflowState(room_id)
        try:
            data = from_json(_WorkflowData, _parse(row[0]))
            checked = data.connection_checked_at
            return WorkflowState(
                room_id,
                data.current_step,
                None if checked is None else datetime.fromisoformat(checked),
            )
        except (SerializationError, PortError, ValueError) as error:
            msg = f"the workflow of room {room_id} in {self._path} is damaged: {error}"
            raise ProjectStorageError(msg) from error

    def save_workflow(self, state: WorkflowState) -> None:
        """Store the room's place in the wizard.

        Raises:
            ProjectStorageError: If writing fails.
        """
        data = _workflow_data(state)
        with self._lock:
            self._write(
                "INSERT OR REPLACE INTO workflow (room_id, data) VALUES (?, ?)",
                (str(state.room_id), _dump(to_json(data))),
            )

    def _write(self, statement: str, parameters: tuple[object, ...]) -> None:
        try:
            with schema.transaction(self._connection):
                self._connection.execute(statement, parameters)
        except sqlite3.Error as error:
            msg = f"cannot write to {self._path / PROJECT_FILE}: {error}"
            raise ProjectStorageError(msg) from error

    # ---------------------------------------------------------------------------- snapshots

    def save_snapshot(self, name: str, data: JsonObject) -> None:
        """Write ``snapshots/<name>.json`` atomically, replacing one of the same name.

        Raises:
            InvalidPortValueError: If the name is not a safe file name.
            ProjectStorageError: If writing fails.
        """
        path = self._snapshot_path(name)
        try:
            text = json.dumps(data, allow_nan=False, ensure_ascii=False, indent=1)
        except (TypeError, ValueError) as error:
            msg = f"snapshot {name!r} is not plain JSON: {error}"
            raise InvalidPortValueError(msg) from error
        # Under the folder lock: on Windows a file being read cannot be replaced (review S4).
        with self._lock:
            write_atomically(path, text.encode("utf-8"))

    def load_snapshot(self, name: str) -> JsonObject:
        """Read a snapshot.

        Raises:
            InvalidPortValueError: If the name is not a safe file name.
            ProjectStorageError: If there is no such snapshot or it is damaged.
        """
        path = self._snapshot_path(name)
        try:
            with self._lock:
                text = path.read_text(encoding="utf-8")
            data = _parse(text)
        except OSError as error:
            msg = f"cannot read snapshot {name!r}: {error}"
            raise ProjectStorageError(msg) from error
        if not isinstance(data, dict):
            msg = f"snapshot {name!r} is not a JSON object"
            raise ProjectStorageError(msg)
        return data

    def snapshot_names(self) -> tuple[str, ...]:
        """Names of the stored snapshots, sorted."""
        return tuple(
            sorted(
                p.stem
                for p in (self._path / SNAPSHOT_DIR).glob(f"*{_SNAPSHOT_SUFFIX}")
                if _SNAPSHOT_NAME.fullmatch(p.stem)
            )
        )

    # ------------------------------------------------------------------------------ copying

    def copy_database_to(self, target: Path) -> None:
        """Write a consistent copy of ``project.sqlite`` to ``target`` (for an archive).

        Raises:
            ProjectStorageError: If the copy fails.
        """
        with self._lock:
            try:
                _backup(self._connection, target)
            except sqlite3.Error as error:
                msg = f"cannot copy {self._path / PROJECT_FILE}: {error}"
                raise ProjectStorageError(msg) from error

    # ------------------------------------------------------------------------------ helpers

    def _row(self, measurement_id: MeasurementId) -> tuple[str, str, str, str] | None:
        row = self._connection.execute(
            "SELECT id, room_id, kind, data FROM measurements WHERE id = ?",
            (str(measurement_id),),
        ).fetchone()
        return cast("tuple[str, str, str, str] | None", row)

    def _record(self, row: tuple[str, str, str, str]) -> MeasurementRecord:
        record_id, room_id, kind, text = row
        try:
            data = from_json(_RecordData, _parse(text))
            samples, _ = read_float32_wav(self._wav_path(MeasurementId(uuid.UUID(record_id))))
            return MeasurementRecord(
                id=MeasurementId(uuid.UUID(record_id)),
                room_id=RoomId(uuid.UUID(room_id)),
                kind=MeasurementKind[kind],
                source=data.source,
                receivers=data.receivers,
                ir=LinearIr(samples, data.time_zero_sample, data.fs_hz),
                pnr_db=tuple(float(p) for p in data.pnr_db),
                stimulus_level_dbfs=data.stimulus_level_dbfs,
                measured_at=datetime.fromisoformat(data.measured_at),
                repeat_index=data.repeat_index,
                meas_in_gain_db=data.meas_in_gain_db,
                talker_reference_id=data.talker_reference_id,
                calibration_id=data.calibration_id,
                session_id=data.session_id,
                fingerprint=data.fingerprint,
            )
        except (SerializationError, PortError, DspError, ValueError, KeyError) as error:
            if isinstance(error, ProjectStorageError):
                raise
            msg = f"measurement {record_id} in {self._path} is damaged: {error}"
            raise ProjectStorageError(msg) from error

    def _wav_path(self, measurement_id: MeasurementId) -> Path:
        return self._path / IR_DIR / f"{measurement_id}{_WAV_SUFFIX}"

    def _snapshot_path(self, name: str) -> Path:
        if not _SNAPSHOT_NAME.fullmatch(name) or ".." in name:
            msg = f"snapshot name {name!r} must be letters, digits, '.', '-' or '_'"
            raise InvalidPortValueError(msg)
        return self._path / SNAPSHOT_DIR / f"{name}{_SNAPSHOT_SUFFIX}"

    def _remove_leftovers(self) -> None:
        """Delete temporary files and WAVs whose row was never committed (a crash)."""
        with self._lock:
            stored = {row[0] for row in self._connection.execute("SELECT id FROM measurements")}
        for directory in (self._path / IR_DIR, self._path / SNAPSHOT_DIR):
            for leftover in directory.glob(f".*{_TEMPORARY_SUFFIX}"):
                leftover.unlink(missing_ok=True)
        for wav in (self._path / IR_DIR).glob(f"*{_WAV_SUFFIX}"):
            if _is_uuid(wav.stem) and wav.stem not in stored:
                _LOGGER.warning("removing %s: its measurement was never stored", wav.name)
                wav.unlink(missing_ok=True)


def _connect(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(
        database, isolation_level=None, check_same_thread=False, timeout=_BUSY_TIMEOUT_S
    )
    try:
        connection.execute("PRAGMA journal_mode = DELETE")
        connection.execute("PRAGMA synchronous = FULL")
        for pragma in full_sync_pragmas():
            connection.execute(pragma)
        # A project file may come from an archive: never run SQL functions its schema asks for.
        connection.execute("PRAGMA trusted_schema = OFF")
    except BaseException:
        # Windows cannot delete or move a file left open (an import could not clean up).
        connection.close()
        raise
    return connection


def _backup(connection: sqlite3.Connection, target: Path) -> None:
    copy = sqlite3.connect(target)
    try:
        connection.backup(copy)
    finally:
        copy.close()


def _write_project(connection: sqlite3.Connection, project: Project) -> None:
    head = _dump(to_json(dataclasses.replace(project, rooms=())))
    with schema.transaction(connection):
        connection.execute("DELETE FROM project")
        connection.execute("INSERT INTO project (id, data) VALUES (?, ?)", (str(project.id), head))
        connection.execute("DELETE FROM rooms")
        connection.executemany(
            "INSERT INTO rooms (id, position, data) VALUES (?, ?, ?)",
            [(str(room.id), i, _dump(to_json(room))) for i, room in enumerate(project.rooms)],
        )


def _read_project(connection: sqlite3.Connection, path: Path) -> Project:
    try:
        project_row = connection.execute("SELECT data FROM project").fetchone()
        room_rows = connection.execute("SELECT data FROM rooms ORDER BY position").fetchall()
    except sqlite3.Error as error:
        msg = f"cannot read the project in {path}: {error}"
        raise ProjectStorageError(msg) from error
    if project_row is None:
        msg = f"{path} holds no project"
        raise ProjectStorageError(msg)
    try:
        project = from_json(Project, _parse(project_row[0]))
        rooms = tuple(from_json(Room, _parse(row[0])) for row in room_rows)
        return dataclasses.replace(project, rooms=rooms)
    except (SerializationError, PortError) as error:
        msg = f"the project in {path} is damaged: {error}"
        raise ProjectStorageError(msg) from error


def _read_project_id(connection: sqlite3.Connection) -> ProjectId:
    row = connection.execute("SELECT id FROM project").fetchone()
    if row is None or not _is_uuid(str(row[0])):
        msg = "the project file holds no project"
        raise ProjectStorageError(msg)
    return ProjectId(uuid.UUID(str(row[0])))


def _record_data(record: MeasurementRecord) -> _RecordData:
    return _RecordData(
        source=record.source,
        receivers=record.receivers,
        pnr_db=tuple(repr(p) for p in record.pnr_db),
        stimulus_level_dbfs=record.stimulus_level_dbfs,
        measured_at=record.measured_at.isoformat(),
        repeat_index=record.repeat_index,
        meas_in_gain_db=record.meas_in_gain_db,
        talker_reference_id=record.talker_reference_id,
        calibration_id=record.calibration_id,
        time_zero_sample=record.ir.time_zero_sample,
        fs_hz=record.ir.fs_hz,
        session_id=record.session_id,
        fingerprint=record.fingerprint,
    )


def _session_data(session: MeasurementSession) -> _SessionData:
    return _SessionData(session.started_at.isoformat(), session.engineer, session.conditions)


def _workflow_data(state: WorkflowState) -> _WorkflowData:
    checked = state.connection_checked_at
    return _WorkflowData(state.current_step, None if checked is None else checked.isoformat())


def _dump(data: JsonValue) -> str:
    return json.dumps(data, allow_nan=False, ensure_ascii=False, separators=(",", ":"))


def _parse(text: str) -> JsonValue:
    try:
        return cast("JsonValue", json.loads(text))
    except json.JSONDecodeError as error:
        msg = f"damaged JSON: {error}"
        raise ProjectStorageError(msg) from error


def _is_uuid(text: str) -> bool:
    try:
        uuid.UUID(text)
    except ValueError:
        return False
    return True
