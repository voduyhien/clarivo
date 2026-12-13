"""Edits of a project with undo, redo and autosave (task 3.2, decision P3 proposed).

Every edit is a pure function ``Project -> Project`` with a label for the menu ("Dời loa 3").
The domain is immutable, so undoing is going back to the project before the edit. Each edit,
undo and redo is saved at once; if saving fails, nothing changes and the error is raised.
The history lives for the session only (P3) and holds the last ``HISTORY_LIMIT`` steps.
Measurements are not project edits and are never undone here.

The editor expects to be the only writer of its project. Before each save it checks that the
stored project is still the one it last saw; if something else saved meanwhile, it refuses
rather than overwrite that change, and :meth:`ProjectEditor.reload` starts again from the
stored project (review S4).
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from clarivo.application.errors import EditorError
from clarivo.domain.room import Project
from clarivo.ports.errors import ProjectNotFoundError
from clarivo.ports.repository import ProjectRepository

# Decision P3 (proposed 2026-12-13): 200 steps; a project is a few hundred kB, so at most a few
# tens of MB, and in practice far less since unchanged rooms are shared between versions.
HISTORY_LIMIT: Final = 200

Edit = Callable[[Project], Project]


@dataclass(frozen=True, slots=True)
class _Step:
    label: str
    before: Project
    after: Project


class ProjectEditor:
    """The project being edited, its undo and redo history, saved after every change."""

    def __init__(
        self, repository: ProjectRepository, project: Project, history_limit: int = HISTORY_LIMIT
    ) -> None:
        """Edit ``project``, saving to ``repository``.

        Raises:
            EditorError: If ``history_limit`` is not positive.
        """
        if history_limit < 1:
            msg = f"history_limit must be >= 1, got {history_limit}"
            raise EditorError(msg)
        self._repository = repository
        self._project = project
        self._undo: deque[_Step] = deque(maxlen=history_limit)
        self._redo: list[_Step] = []
        self._lock = threading.Lock()
        self._saved = False

    @property
    def project(self) -> Project:
        """The current project."""
        return self._project

    @property
    def can_undo(self) -> bool:
        """Whether there is a step to undo."""
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        """Whether there is a step to redo."""
        return bool(self._redo)

    @property
    def undo_label(self) -> str | None:
        """Label of the step :meth:`undo` would undo."""
        return self._undo[-1].label if self._undo else None

    @property
    def redo_label(self) -> str | None:
        """Label of the step :meth:`redo` would redo."""
        return self._redo[-1].label if self._redo else None

    def apply(self, label: str, edit: Edit) -> Project:
        """Apply ``edit``, save the result and record it; an edit changing nothing is ignored.

        Raises:
            EditorError: If the edit changes the project id.
            ProjectStorageError: If saving fails; nothing changes.
            Exception: Whatever ``edit`` raises (an invalid value); nothing changes.
        """
        with self._lock:
            before = self._project
            after = edit(before)
            if after.id != before.id:
                msg = "an edit may not change the project id"
                raise EditorError(msg)
            if after == before:
                return before
            self._save(after)
            self._project = after
            self._undo.append(_Step(label, before, after))
            self._redo.clear()
            return after

    def undo(self) -> Project:
        """Go back one step and save.

        Raises:
            EditorError: If there is nothing to undo.
            ProjectStorageError: If saving fails; nothing changes.
        """
        with self._lock:
            if not self._undo:
                msg = "nothing to undo"
                raise EditorError(msg)
            step = self._undo[-1]
            self._save(step.before)
            self._undo.pop()
            self._redo.append(step)
            self._project = step.before
            return step.before

    def redo(self) -> Project:
        """Redo the last undone step and save.

        Raises:
            EditorError: If there is nothing to redo.
            ProjectStorageError: If saving fails; nothing changes.
        """
        with self._lock:
            if not self._redo:
                msg = "nothing to redo"
                raise EditorError(msg)
            step = self._redo[-1]
            self._save(step.after)
            self._redo.pop()
            self._undo.append(step)
            self._project = step.after
            return step.after

    def reload(self) -> Project:
        """Start again from the stored project, forgetting the history.

        Raises:
            ProjectNotFoundError: If the project is no longer stored.
            ProjectStorageError: If it cannot be read.
        """
        with self._lock:
            self._project = self._repository.load(self._project.id)
            self._undo.clear()
            self._redo.clear()
            return self._project

    def _save(self, project: Project) -> None:
        try:
            stored: Project | None = self._repository.load(self._project.id)
        except ProjectNotFoundError:
            # A new project is stored by its first edit; one stored by this editor and now
            # gone was deleted elsewhere, and is not silently brought back.
            if self._saved:
                msg = "the project was deleted outside this editor"
                raise EditorError(msg) from None
            stored = self._project
        if stored != self._project:
            msg = "the project was changed outside this editor; reload it before editing"
            raise EditorError(msg)
        self._repository.save(project)
        self._saved = True
