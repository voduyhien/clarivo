"""Project repository port (ADR-0008). Declared here; the SQLite adapter comes later.

Measurements are stored from task 2.6 on; this first version holds projects only.
"""

from __future__ import annotations

from typing import Protocol

from clarivo.domain.room import Project, ProjectId


class ProjectRepository(Protocol):
    """Loads and saves projects."""

    def load(self, project_id: ProjectId) -> Project:
        """Load a project.

        Raises:
            ProjectNotFoundError: If there is no such project.
        """
        ...

    def save(self, project: Project) -> None:
        """Save a project, replacing an earlier version with the same id."""
        ...

    def list_projects(self) -> tuple[Project, ...]:
        """All stored projects."""
        ...
