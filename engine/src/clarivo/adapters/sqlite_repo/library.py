"""The projects of one library folder, as a ``ProjectRepository`` (ADR-0008, decision P2).

The library folder is ``Documents/Clarivo`` by default; each project is one ``<name>.clarivo``
folder in it. A project opened from elsewhere joins the library for the session. A folder is
named after the project when it is created and keeps that name: renaming a project never moves
files that may be open.

Listing reads each folder without opening it (:meth:`ProjectFolder.peek`): nothing is locked,
migrated or kept open. A project is opened, locked and migrated only when it is used.

A copied folder (Finder "Duplicate", Explorer "Copy") holds the same project id as the
original. Clarivo never picks one by itself: the project is listed once, :meth:`conflicts`
names its folders, and :meth:`folder` refuses it until the engineer opens one with
:meth:`open_path`.
"""

from __future__ import annotations

import dataclasses
import logging
import re
import shutil
import threading
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Final

from clarivo.adapters.sqlite_repo.archive import export_archive, unpack_archive
from clarivo.adapters.sqlite_repo.folder import FOLDER_SUFFIX, PROJECT_FILE, ProjectFolder
from clarivo.adapters.sqlite_repo.wav import replace_path
from clarivo.domain.room import Project, ProjectId
from clarivo.ports.errors import (
    ProjectConflictError,
    ProjectNotFoundError,
    ProjectStorageError,
)

_LOGGER = logging.getLogger(__name__)

# Characters Windows or macOS refuse in a file name, and control characters.
_UNSAFE_CHARACTERS: Final = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
# Names Windows reserves whatever the extension (Microsoft, "Naming Files, Paths, and Namespaces"),
# the superscript digits ¹²³ included.
_RESERVED_DIGITS: Final = "123456789\u00b9\u00b2\u00b3"
_RESERVED_NAMES: Final = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"COM{d}" for d in _RESERVED_DIGITS}
    | {f"LPT{d}" for d in _RESERVED_DIGITS}
)
# Unicode categories that show nothing: format characters (zero-width space ...), separators.
_INVISIBLE_CATEGORIES: Final = frozenset({"Cf", "Zs", "Zl", "Zp", "Cc"})
_MAX_NAME_CHARACTERS: Final = 60
_FALLBACK_NAME: Final = "Project"
_IMPORT_PREFIX: Final = ".import-"
_BUILDING_SUFFIX: Final = ".tmp"
# Staging folders left by a crash are removed once this old; a younger one may belong to an
# import or a creation running in another Clarivo right now.
_STALE_STAGING_S: Final = 24 * 3600.0


class ProjectLibrary:
    """Projects stored as ``.clarivo`` folders under one root folder."""

    def __init__(self, root: Path) -> None:
        """Use ``root`` as the library folder, creating it if needed.

        Raises:
            ProjectStorageError: If the folder cannot be created.
        """
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            msg = f"cannot create the project library {root}: {error}"
            raise ProjectStorageError(msg) from error
        # Resolved once, so folders found by listing and folders opened here compare equal.
        self._root = root.resolve()
        self._lock = threading.RLock()
        self._open: dict[ProjectId, ProjectFolder] = {}
        self._elsewhere: set[Path] = set()
        self._remove_stale_staging()

    @property
    def root(self) -> Path:
        """The library folder."""
        return self._root

    # ------------------------------------------------------------------ ProjectRepository

    def load(self, project_id: ProjectId) -> Project:
        """Load a project.

        Raises:
            ProjectNotFoundError: If no folder holds it.
            ProjectStorageError: If its folder is damaged.
        """
        return self.folder(project_id).load_project()

    def save(self, project: Project) -> None:
        """Save a project; a new one gets a new folder named after it.

        A project is new only when every folder could be read: a folder that is busy, damaged,
        in an older format or from a newer Clarivo might hold it, and a second folder with the
        same id must never be made (review N1).

        Raises:
            ProjectStorageError: If writing fails, or a folder that might hold the project
                cannot be read.
        """
        with self._lock:
            try:
                folder = self.folder(project.id)
            except ProjectNotFoundError:
                path = self._free_path(folder_name(project.name))
                self._open[project.id] = ProjectFolder.create(path, project)
                return
            folder.save_project(project)

    def list_projects(self) -> tuple[Project, ...]:
        """Every readable project of the library and of folders opened from elsewhere.

        Each project is listed once, even when copied folders hold it (see :meth:`conflicts`).
        A folder that cannot be read is left out here and named by :meth:`unreadable`.
        """
        projects, _ = self._index()
        return tuple(project for project, _ in projects.values())

    def unreadable(self) -> dict[Path, str]:
        """Folders that could not be read now, with the reason, for the list to show.

        They may be busy, damaged, in an older format (opening them upgrades them) or from a
        newer Clarivo. :meth:`open_path` opens one, or reports why it cannot.
        """
        _, unreadable = self._index()
        return unreadable

    def conflicts(self) -> dict[ProjectId, tuple[Path, ...]]:
        """Projects held by more than one folder, with those folders; the engineer picks one."""
        with self._lock:
            index, _ = self._index()
            return {
                pid: paths
                for pid, (_, paths) in index.items()
                if len(paths) > 1 and pid not in self._open
            }

    # ------------------------------------------------------------------------- folders

    def folder(self, project_id: ProjectId) -> ProjectFolder:
        """The open folder of a project (also its measurement store), opening it if needed.

        Raises:
            ProjectNotFoundError: If no folder holds it.
            ProjectConflictError: If several folders hold it and none was picked.
            ProjectLockedError: If another Clarivo has it open.
        """
        with self._lock:
            if project_id in self._open:
                return self._open[project_id]
            projects, unreadable = self._index()
            entry = projects.get(project_id)
            hiding = sorted(p.name for p in unreadable if _may_hold_a_project(p))
            if entry is None and hiding:
                names = ", ".join(hiding)
                msg = (
                    f"project {project_id} not found; these folders could not be read and "
                    f"might hold it: {names}. Open one to see why, then repair or move it out "
                    f"of {self._root}"
                )
                raise ProjectStorageError(msg)
            if entry is None:
                msg = f"no project {project_id} in {self._root}"
                raise ProjectNotFoundError(msg)
            _, paths = entry
            if len(paths) > 1:
                names = ", ".join(str(p) for p in paths)
                msg = f"project {project_id} is in several folders ({names}); open one of them"
                raise ProjectConflictError(msg)
            return self._folder_at(paths[0])

    def open_path(self, path: Path) -> ProjectFolder:
        """Open a project folder anywhere on disk; it joins the library for this session.

        Raises:
            ProjectFormatTooNewError: If a newer Clarivo wrote it.
            ProjectStorageError: If it is not a readable project folder, or holds a project
                that is already open from another folder.
        """
        with self._lock:
            folder = self._folder_at(path.resolve())
            self._elsewhere.add(folder.path)
            return folder

    def close(self) -> None:
        """Close every open folder."""
        with self._lock:
            for folder in self._open.values():
                folder.close()
            self._open.clear()

    # ------------------------------------------------------------------------- archives

    def export_archive(self, project_id: ProjectId, target: Path) -> None:
        """Write a project as a ``.clarivo.zip`` archive.

        Raises:
            ProjectNotFoundError: If there is no such project.
            ProjectStorageError: If writing fails.
        """
        export_archive(self.folder(project_id), target)

    def import_archive(self, archive: Path) -> ProjectFolder:
        """Unpack an archive into the library and open it.

        A project whose id is already in the library comes in as a copy with a new id, so the
        two never overwrite each other.

        Raises:
            UnsafeArchiveError: If the archive is unsafe to unpack.
            ProjectFormatTooNewError: If a newer Clarivo wrote it.
            ProjectStorageError: If it holds no readable project.
        """
        staging = self._root / f"{_IMPORT_PREFIX}{uuid.uuid4().hex}"
        try:
            unpacked = unpack_archive(archive, staging)
            folder = ProjectFolder.open(unpacked)
            try:
                project = folder.load_project()
                if self._holds(project.id):
                    project = dataclasses.replace(project, id=ProjectId(uuid.uuid4()))
                    folder.replace_project(project)
            finally:
                folder.close()
            with self._lock:
                target = self._free_path(folder_name(unpacked.name.removesuffix(FOLDER_SUFFIX)))
                try:
                    replace_path(unpacked, target)
                except OSError as error:
                    msg = f"cannot move the imported project to {target}: {error}"
                    raise ProjectStorageError(msg) from error
                return self._folder_at(target)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    # -------------------------------------------------------------------------- helpers

    def _candidate_paths(self) -> list[Path]:
        with self._lock:
            known = {f.path.resolve() for f in self._open.values()} | self._elsewhere
        found = {p.resolve() for p in self._root.glob(f"*{FOLDER_SUFFIX}") if p.is_dir()}
        return sorted(found | known)

    def _index(
        self,
    ) -> tuple[dict[ProjectId, tuple[Project, tuple[Path, ...]]], dict[Path, str]]:
        """Each project with every folder holding it, and the folders that could not be read.

        An open folder's project is the one shown for its id.
        """
        with self._lock:
            open_at = {f.path.resolve(): f for f in self._open.values()}
            found: dict[ProjectId, tuple[Project, list[Path]]] = {}
            unreadable: dict[Path, str] = {}
            for path in self._candidate_paths():
                opened = open_at.get(path)
                try:
                    project = (
                        opened.load_project() if opened is not None else ProjectFolder.peek(path)
                    )
                except ProjectStorageError as error:
                    _LOGGER.warning("cannot read %s: %s", path.name, error)
                    unreadable[path] = str(error)
                    continue
                if project.id in found:
                    _, paths = found[project.id]
                    paths.append(path)
                    if opened is not None:
                        found[project.id] = (project, paths)
                    _LOGGER.warning(
                        "project %s is in several folders: %s", project.id, [p.name for p in paths]
                    )
                else:
                    found[project.id] = (project, [path])
            projects = {pid: (project, tuple(paths)) for pid, (project, paths) in found.items()}
            return projects, unreadable

    def _holds(self, project_id: ProjectId) -> bool:
        """Whether the library may hold the id; an unreadable folder might, so it counts."""
        projects, unreadable = self._index()
        hiding = any(_may_hold_a_project(p) for p in unreadable)
        return project_id in self._open or project_id in projects or hiding

    def _remove_stale_staging(self) -> None:
        now = time.time()
        for path in self._root.iterdir():
            staging = path.name.startswith(_IMPORT_PREFIX) or (
                path.name.startswith(".") and path.name.endswith(_BUILDING_SUFFIX)
            )
            try:
                if staging and path.is_dir() and now - path.stat().st_mtime > _STALE_STAGING_S:
                    _LOGGER.info("removing %s, left by an import or creation that stopped", path)
                    shutil.rmtree(path)
            except OSError as error:
                _LOGGER.warning("cannot remove %s: %s", path, error)

    def _folder_at(self, path: Path) -> ProjectFolder:
        resolved = path.resolve()
        with self._lock:
            for folder in self._open.values():
                if folder.path.resolve() == resolved:
                    return folder
            folder = ProjectFolder.open(resolved)
            other = self._open.get(folder.project_id)
            if other is not None:
                folder.close()
                msg = (
                    f"{resolved} holds project {folder.project_id}, which is already open "
                    f"from {other.path}"
                )
                raise ProjectStorageError(msg)
            self._open[folder.project_id] = folder
            return folder

    def _free_path(self, name: str) -> Path:
        candidate = self._root / f"{name}{FOLDER_SUFFIX}"
        number = 2
        while candidate.exists():
            candidate = self._root / f"{name} ({number}){FOLDER_SUFFIX}"
            number += 1
        return candidate


def _may_hold_a_project(path: Path) -> bool:
    """Whether an unreadable folder might hold a project.

    It might if it has a project file, or the placeholder iCloud Drive leaves when it moved the
    file to the cloud. An empty folder holds none.
    """
    return (path / PROJECT_FILE).exists() or (path / f".{PROJECT_FILE}.icloud").exists()


def folder_name(project_name: str) -> str:
    """A file-system-safe folder name for a project, without the ``.clarivo`` suffix."""
    name = _UNSAFE_CHARACTERS.sub("-", project_name).strip().rstrip(". ")
    if all(unicodedata.category(c) in _INVISIBLE_CATEGORIES for c in name):
        name = ""
    name = name[:_MAX_NAME_CHARACTERS].rstrip(". ")
    if not name or name.startswith("."):
        name = f"{_FALLBACK_NAME}{('-' + name) if name else ''}".rstrip(".")
    if name.split(".")[0].upper() in _RESERVED_NAMES:
        name = f"_{name}"
    return name
