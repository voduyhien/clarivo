"""``.clarivo.zip`` archives of a project folder, to send or file a project (ADR-0008).

Export writes a consistent copy of the database (SQLite backup API), the IR WAVs, snapshots and
reports under one top folder, into a temporary file renamed over the target when complete.

Import never trusts the archive: every entry must stay inside the folder it unpacks to, links
are refused, and the declared sizes are capped before anything is written.
"""

from __future__ import annotations

import re
import shutil
import stat
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final

from clarivo.adapters.sqlite_repo.folder import (
    IR_DIR,
    PROJECT_FILE,
    REPORT_DIR,
    SNAPSHOT_DIR,
)
from clarivo.adapters.sqlite_repo.wav import flush_to_disk, replace_path, sync_directory
from clarivo.ports.errors import ProjectStorageError, UnsafeArchiveError

if TYPE_CHECKING:
    from clarivo.adapters.sqlite_repo.folder import ProjectFolder

ARCHIVE_SUFFIX: Final = ".clarivo.zip"
# Caps on what an archive may unpack to. A large project: 10 rooms x 2 000 measurements of up to
# 64 channels x 2 s at 48 kHz in float32 (24.6 MB each) would be about 490 GB, far beyond any
# real one; 64 GiB and 200 000 entries leave room for big halls and stop a zip bomb.
MAX_UNPACKED_BYTES: Final = 64 * 2**30
MAX_ENTRIES: Final = 200_000
_TEMPORARY_SUFFIX: Final = ".tmp"
_LINK_MODE_SHIFT: Final = 16  # Unix mode bits sit in the high half of external_attr
# Characters zipfile replaces in names when unpacking on Windows (zipfile._sanitize_windows_name).
_WINDOWS_CHANGES: Final = re.compile(r'[:<>|"?*\x00-\x1f]')


def export_archive(folder: ProjectFolder, target: Path) -> None:
    """Write ``folder`` as a zip archive at ``target``, replacing it atomically.

    Raises:
        ProjectStorageError: If reading the folder or writing the archive fails.
    """
    top = folder.path.name
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}{_TEMPORARY_SUFFIX}")
    database_copy = target.with_name(f".{target.name}.{uuid.uuid4().hex}.sqlite{_TEMPORARY_SUFFIX}")
    try:
        folder.copy_database_to(database_copy)
        with temporary.open("xb") as stream:
            with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.write(database_copy, f"{top}/{PROJECT_FILE}")
                for sub in (IR_DIR, SNAPSHOT_DIR, REPORT_DIR):
                    for path in sorted((folder.path / sub).rglob("*")):
                        # An archive written into reports/ earlier is not put in this one.
                        skipped = path.name.startswith(".") or path.name.endswith(ARCHIVE_SUFFIX)
                        if path.is_file() and not skipped:
                            entry = f"{top}/{path.relative_to(folder.path).as_posix()}"
                            archive.write(path, entry)
            flush_to_disk(stream)
        replace_path(temporary, target)
        sync_directory(target.parent)
    except (OSError, zipfile.BadZipFile) as error:
        temporary.unlink(missing_ok=True)
        msg = f"cannot write the archive {target}: {error}"
        raise ProjectStorageError(msg) from error
    finally:
        database_copy.unlink(missing_ok=True)


def unpack_archive(archive_path: Path, into: Path) -> Path:
    """Unpack an archive into the new directory ``into``; return the project folder inside.

    Raises:
        UnsafeArchiveError: If an entry would land outside ``into``, is a link, or the archive
            is too large; nothing is left behind.
        ProjectStorageError: If the file is not a readable zip or holds no project folder.
    """
    try:
        with zipfile.ZipFile(archive_path) as archive:
            members = archive.infolist()
            top = _check(members)
            into.mkdir(parents=True)
            try:
                for member in members:
                    archive.extract(member, into)
            except BaseException:
                shutil.rmtree(into, ignore_errors=True)
                raise
    except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError) as error:
        # zipfile raises RuntimeError for an encrypted entry and NotImplementedError for an
        # unknown compression method.
        msg = f"cannot read the archive {archive_path}: {error}"
        raise ProjectStorageError(msg) from error
    return into / top


def _check(members: list[zipfile.ZipInfo]) -> str:
    """The single top folder of a safe archive."""
    if len(members) > MAX_ENTRIES:
        msg = f"the archive has {len(members)} entries, more than {MAX_ENTRIES}"
        raise UnsafeArchiveError(msg)
    if sum(m.file_size for m in members) > MAX_UNPACKED_BYTES:
        msg = f"the archive would unpack to more than {MAX_UNPACKED_BYTES} bytes"
        raise UnsafeArchiveError(msg)
    tops: set[str] = set()
    for member in members:
        name = member.filename
        parts = PurePosixPath(name).parts
        if (
            not parts
            or name.startswith(("/", "\\"))
            or "\\" in name
            or ":" in parts[0]
            or any(part in ("..", ".") for part in parts)
        ):
            msg = f"the archive entry {name!r} would land outside the project folder"
            raise UnsafeArchiveError(msg)
        if stat.S_ISLNK(member.external_attr >> _LINK_MODE_SHIFT):
            msg = f"the archive entry {name!r} is a link"
            raise UnsafeArchiveError(msg)
        tops.add(parts[0])
    if len(tops) != 1:
        msg = f"a project archive holds exactly one project folder, found {sorted(tops)}"
        raise ProjectStorageError(msg)
    top = tops.pop()
    if _WINDOWS_CHANGES.search(top) or top != top.rstrip(". "):
        # zipfile on Windows would rename such a folder while unpacking it.
        msg = f"the archive's folder name {top!r} cannot be unpacked on Windows"
        raise UnsafeArchiveError(msg)
    if not any(m.filename == f"{top}/{PROJECT_FILE}" for m in members):
        msg = f"the archive holds no {top}/{PROJECT_FILE}"
        raise ProjectStorageError(msg)
    return top
