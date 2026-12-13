"""The projects of one library folder, as a ``ProjectRepository`` (ADR-0008, decision P2).

The library folder is ``Documents/Clarivo`` by default; each project is one ``<name>.clarivo``
folder in it. A project opened from elsewhere joins the library for the session. A folder is
named after the project when it is created and keeps that name: renaming a project never moves
files that may be open.
"""

from __future__ import annotations

import dataclasses
import logging
import re
import shutil
import threading
import uuid
from pathlib import Path
from typing import Final

from clarivo.adapters.sqlite_repo.archive import export_archive, unpack_archive
from clarivo.adapters.sqlite_repo.folder import FOLDER_SUFFIX, ProjectFolder
from clarivo.domain.room import Project, ProjectId
from clarivo.ports.errors import ProjectNotFoundError, ProjectStorageError

_LOGGER = logging.getLogger(__name__)

# Characters Windows or macOS refuse in a file name, and control characters.
_UNSAFE_CHARACTERS: Final = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
# Names Windows reserves whatever the extension (Microsoft, "Naming Files, Paths, and Namespaces").
_RESERVED_NAMES: Final = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)
_MAX_NAME_CHARACTERS: Final = 60
_FALLBACK_NAME: Final = "Project"
_IMPORT_PREFIX: Final = ".import-"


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
        self._root = root
        self._lock = threading.RLock()
        self._open: dict[ProjectId, ProjectFolder] = {}
        self._elsewhere: set[Path] = set()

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

        Raises:
            ProjectStorageError: If writing fails.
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

        A folder that cannot be read is left out and logged; opening it shows the reason.
        """
        projects: list[Project] = []
        for path in self._candidate_paths():
            try:
                projects.append(self._folder_at(path).load_project())
            except ProjectStorageError as error:
                _LOGGER.warning("skipping %s: %s", path.name, error)
        return tuple(projects)

    # ------------------------------------------------------------------------- folders

    def folder(self, project_id: ProjectId) -> ProjectFolder:
        """The open folder of a project (also its measurement store).

        Raises:
            ProjectNotFoundError: If no folder holds it.
        """
        with self._lock:
            if project_id in self._open:
                return self._open[project_id]
            for path in self._candidate_paths():
                try:
                    folder = self._folder_at(path)
                except ProjectStorageError:
                    continue
                if folder.project_id == project_id:
                    return folder
        msg = f"no project {project_id} in {self._root}"
        raise ProjectNotFoundError(msg)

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
                target = self._free_path(unpacked.name.removesuffix(FOLDER_SUFFIX))
                unpacked.rename(target)
                return self._folder_at(target)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    # -------------------------------------------------------------------------- helpers

    def _candidate_paths(self) -> list[Path]:
        with self._lock:
            known = {f.path for f in self._open.values()} | self._elsewhere
        found = {p.resolve() for p in self._root.glob(f"*{FOLDER_SUFFIX}") if p.is_dir()}
        return sorted(found | known)

    def _holds(self, project_id: ProjectId) -> bool:
        try:
            self.folder(project_id)
        except ProjectNotFoundError:
            return False
        return True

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


def folder_name(project_name: str) -> str:
    """A file-system-safe folder name for a project, without the ``.clarivo`` suffix."""
    name = _UNSAFE_CHARACTERS.sub("-", project_name).strip().rstrip(". ")
    name = name[:_MAX_NAME_CHARACTERS].rstrip(". ")
    if not name or name.startswith("."):
        name = f"{_FALLBACK_NAME}{('-' + name) if name else ''}".rstrip(".")
    if name.split(".")[0].upper() in _RESERVED_NAMES:
        name = f"_{name}"
    return name
