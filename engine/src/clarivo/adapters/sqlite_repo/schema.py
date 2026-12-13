"""Tables of ``project.sqlite`` and the migrations between their versions (ADR-0008).

Version 1 holds the project and its rooms as JSON documents made by
``clarivo.application.serialization`` (format ``FORMAT_VERSION``), and one row per measurement
whose IR lives in ``ir/<id>.wav``.

A migration takes a file from version n to n + 1 inside one transaction, after a backup copy of
the file was made. Old files are never broken: a new version only ever adds a migration.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import Final

from clarivo.application.serialization import FORMAT_VERSION
from clarivo.ports.errors import ProjectFormatTooNewError, ProjectStorageError

Migration = Callable[[sqlite3.Connection], object]

# Version of the file layout this Clarivo writes.
SCHEMA_VERSION: Final = 2
VERSION_KEY: Final = "schema_version"
JSON_FORMAT_KEY: Final = "json_format"
# The JSON format (application.serialization.FORMAT_VERSION) each file version holds. A new
# JSON format therefore always comes with a new file version and a migration of the documents.
JSON_FORMAT_OF_VERSION: Final[dict[int, int]] = {1: 1, 2: 1}

_CREATE_V1: Final = (
    "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE project (id TEXT PRIMARY KEY, data TEXT NOT NULL)",
    "CREATE TABLE rooms (id TEXT PRIMARY KEY, position INTEGER NOT NULL, data TEXT NOT NULL)",
    # sort_key: measured_at in UTC microseconds, so that records list oldest first whatever
    # time zone they were taken in; the original time and its UTC offset are kept in ``data``.
    """CREATE TABLE measurements (
        id TEXT PRIMARY KEY,
        room_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        sort_key INTEGER NOT NULL,
        data TEXT NOT NULL
    )""",
    "CREATE INDEX measurements_by_room ON measurements (room_id, sort_key)",
)


def _v1_to_v2(connection: sqlite3.Connection) -> None:
    """Version 2 (task 3.2): measurement sessions and each room's place in the wizard.

    Measurement rows gain a session id and a fingerprint inside their JSON; both default to
    None, so version-1 rows need no change.
    """
    connection.execute(
        """CREATE TABLE sessions (
            id TEXT PRIMARY KEY,
            room_id TEXT NOT NULL,
            sort_key INTEGER NOT NULL,
            data TEXT NOT NULL
        )"""
    )
    connection.execute("CREATE INDEX sessions_by_room ON sessions (room_id, sort_key)")
    connection.execute("CREATE TABLE workflow (room_id TEXT PRIMARY KEY, data TEXT NOT NULL)")


# MIGRATIONS[i] takes a file from version i + 1 to i + 2. Append only; never edit one.
# A new file is created at version 1 and migrated, so every migration runs on every new file.
MIGRATIONS: Final[tuple[Migration, ...]] = (_v1_to_v2,)


@contextmanager
def transaction(connection: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """One explicit transaction, DDL included, on a connection opened in autocommit mode.

    Python's implicit transactions leave CREATE and ALTER outside any transaction; SQLite itself
    makes DDL transactional, so a failed migration or save is rolled back whole.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield connection
        connection.execute("COMMIT")
    except BaseException:
        # A failed COMMIT (a lock held too long, an I/O error) leaves the transaction open;
        # SQLite may also have rolled back by itself. Roll back only what is still open, so
        # the connection can save again and a rollback error never hides the first one.
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise


def create(connection: sqlite3.Connection) -> None:
    """Create a new file: the version-1 tables, then every migration up to ``SCHEMA_VERSION``."""
    with transaction(connection):
        for statement in _CREATE_V1:
            connection.execute(statement)
        connection.executemany(
            "INSERT INTO meta (key, value) VALUES (?, ?)",
            [(VERSION_KEY, "1"), (JSON_FORMAT_KEY, str(FORMAT_VERSION))],
        )
    migrate(connection, migrations=MIGRATIONS, target=SCHEMA_VERSION)


def read_version(connection: sqlite3.Connection) -> int:
    """The version of an open file.

    Raises:
        ProjectStorageError: If the file has no readable version.
    """
    try:
        row = connection.execute("SELECT value FROM meta WHERE key = ?", (VERSION_KEY,)).fetchone()
    except sqlite3.DatabaseError as error:
        msg = f"not a Clarivo project file: {error}"
        raise ProjectStorageError(msg) from error
    if row is None or not str(row[0]).isdigit() or int(row[0]) < 1:
        msg = f"the project file has no valid schema version ({None if row is None else row[0]!r})"
        raise ProjectStorageError(msg)
    return int(row[0])


def check_json_format(connection: sqlite3.Connection) -> None:
    """Refuse a file whose JSON format is not the one its version holds.

    That happens to a hand-edited file or one whose migration stopped half way.

    Raises:
        ProjectStorageError: On a mismatch.
    """
    version = read_version(connection)
    row = connection.execute("SELECT value FROM meta WHERE key = ?", (JSON_FORMAT_KEY,)).fetchone()
    expected = JSON_FORMAT_OF_VERSION.get(version)
    if row is None or str(row[0]) != str(expected):
        msg = (
            f"file version {version} holds JSON format {expected}, "
            f"but the file says {None if row is None else row[0]!r}"
        )
        raise ProjectStorageError(msg)


def check_openable(version: int, target: int = SCHEMA_VERSION) -> None:
    """Refuse a file written by a newer Clarivo.

    Raises:
        ProjectFormatTooNewError: If ``version`` is above ``target``.
    """
    if version > target:
        msg = (
            f"the project was saved by a newer Clarivo (file version {version}, "
            f"this one reads up to {target}); update Clarivo to open it"
        )
        raise ProjectFormatTooNewError(msg)


def migrate(
    connection: sqlite3.Connection,
    *,
    migrations: Sequence[Migration],
    target: int,
) -> int:
    """Run the migrations from the file's version up to ``target``, each in one transaction.

    Returns:
        The number of migrations run.

    Raises:
        ProjectFormatTooNewError: If the file is newer than ``target``.
        ProjectStorageError: If a migration is missing or fails; the file stays at the last
            version that completed.
    """
    version = read_version(connection)
    check_openable(version, target)
    if len(migrations) < target - 1:
        msg = f"no migration path to version {target}: only {len(migrations)} migrations"
        raise ProjectStorageError(msg)
    done = 0
    while version < target:
        step = migrations[version - 1]
        try:
            with transaction(connection):
                step(connection)
                connection.execute(
                    "UPDATE meta SET value = ? WHERE key = ?", (str(version + 1), VERSION_KEY)
                )
        except sqlite3.Error as error:
            msg = f"migrating the project from version {version} failed: {error}"
            raise ProjectStorageError(msg) from error
        version += 1
        done += 1
    return done
