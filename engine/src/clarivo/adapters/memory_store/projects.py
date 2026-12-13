"""``ProjectRepository`` in memory, for the simulated bench and tests (task 3.2).

Thread-safe like the folder library; nothing survives the process.
"""

from __future__ import annotations

import threading

from clarivo.domain.room import Project, ProjectId
from clarivo.ports.errors import ProjectNotFoundError


class InMemoryProjectRepository:
    """Projects in a dict, listed in the order they were first saved."""

    def __init__(self) -> None:
        """Create an empty repository."""
        self._lock = threading.Lock()
        self._projects: dict[ProjectId, Project] = {}

    def load(self, project_id: ProjectId) -> Project:
        """Load a project."""
        with self._lock:
            try:
                return self._projects[project_id]
            except KeyError as error:
                msg = f"no project {project_id}"
                raise ProjectNotFoundError(msg) from error

    def save(self, project: Project) -> None:
        """Save a project, replacing an earlier version with the same id."""
        with self._lock:
            self._projects[project.id] = project

    def list_projects(self) -> tuple[Project, ...]:
        """All stored projects."""
        with self._lock:
            return tuple(self._projects.values())
