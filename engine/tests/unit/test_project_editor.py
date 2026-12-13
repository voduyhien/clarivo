"""Undo, redo and autosave of project edits (task 3.2, decision P3)."""

import dataclasses
import uuid

import pytest

from clarivo.adapters.memory_store.projects import InMemoryProjectRepository
from clarivo.application.errors import EditorError
from clarivo.application.project_editor import HISTORY_LIMIT, ProjectEditor
from clarivo.domain.room import Project, ProjectId
from clarivo.domain.units import UnitSystem
from clarivo.ports.errors import ProjectStorageError


def _project() -> Project:
    return Project(ProjectId(uuid.uuid4()), "A", "", "", "", UnitSystem.METRIC)


def _rename(name: str):  # type: ignore[no-untyped-def]
    return lambda p: dataclasses.replace(p, name=name)


class _FailingRepository(InMemoryProjectRepository):
    def __init__(self) -> None:
        super().__init__()
        self.fail = False

    def save(self, project: Project) -> None:
        if self.fail:
            msg = "disk full"
            raise ProjectStorageError(msg)
        super().save(project)


@pytest.fixture
def repository() -> _FailingRepository:
    return _FailingRepository()


@pytest.fixture
def editor(repository: _FailingRepository) -> ProjectEditor:
    project = _project()
    repository.save(project)
    return ProjectEditor(repository, project)


class TestEdits:
    def test_an_edit_is_saved_at_once(
        self, editor: ProjectEditor, repository: _FailingRepository
    ) -> None:
        editor.apply("Đổi tên", _rename("B"))
        assert editor.project.name == "B"
        assert repository.load(editor.project.id).name == "B"

    def test_undo_and_redo_restore_and_save(
        self, editor: ProjectEditor, repository: _FailingRepository
    ) -> None:
        editor.apply("Đổi tên B", _rename("B"))
        editor.apply("Đổi tên C", _rename("C"))
        assert editor.undo_label == "Đổi tên C"
        assert editor.undo().name == "B"
        assert repository.load(editor.project.id).name == "B"
        assert editor.redo_label == "Đổi tên C"
        assert editor.redo().name == "C"
        assert repository.load(editor.project.id).name == "C"

    def test_a_new_edit_clears_redo(self, editor: ProjectEditor) -> None:
        editor.apply("B", _rename("B"))
        editor.undo()
        editor.apply("D", _rename("D"))
        assert not editor.can_redo
        with pytest.raises(EditorError):
            editor.redo()

    def test_an_edit_that_changes_nothing_is_not_recorded(self, editor: ProjectEditor) -> None:
        editor.apply("nothing", lambda p: p)
        assert not editor.can_undo
        with pytest.raises(EditorError):
            editor.undo()

    def test_the_history_keeps_the_last_200_steps(self, editor: ProjectEditor) -> None:
        for i in range(HISTORY_LIMIT + 5):
            editor.apply(f"n{i}", _rename(f"n{i}"))
        undone = 0
        while editor.can_undo:
            editor.undo()
            undone += 1
        assert undone == HISTORY_LIMIT
        assert editor.project.name == "n4"


class TestFailures:
    def test_a_failed_save_leaves_the_editor_unchanged(
        self, editor: ProjectEditor, repository: _FailingRepository
    ) -> None:
        repository.fail = True
        with pytest.raises(ProjectStorageError):
            editor.apply("B", _rename("B"))
        assert editor.project.name == "A"
        assert not editor.can_undo

    def test_a_failed_undo_keeps_the_step(
        self, editor: ProjectEditor, repository: _FailingRepository
    ) -> None:
        editor.apply("B", _rename("B"))
        repository.fail = True
        with pytest.raises(ProjectStorageError):
            editor.undo()
        assert editor.project.name == "B"
        assert editor.can_undo

    def test_an_edit_may_not_change_the_project_id(self, editor: ProjectEditor) -> None:
        with pytest.raises(EditorError, match="id"):
            editor.apply("x", lambda p: dataclasses.replace(p, id=ProjectId(uuid.uuid4())))

    def test_an_invalid_edit_propagates_and_changes_nothing(self, editor: ProjectEditor) -> None:
        def broken(_: Project) -> Project:
            msg = "bad"
            raise ValueError(msg)

        with pytest.raises(ValueError, match="bad"):
            editor.apply("x", broken)
        assert editor.project.name == "A"

    def test_limit_must_be_positive(self, repository: _FailingRepository) -> None:
        with pytest.raises(EditorError):
            ProjectEditor(repository, _project(), history_limit=0)


class TestOtherWriters:
    def test_a_change_saved_elsewhere_is_never_overwritten(
        self, editor: ProjectEditor, repository: _FailingRepository
    ) -> None:
        editor.apply("B", _rename("B"))
        repository.save(dataclasses.replace(editor.project, client="saved elsewhere"))
        with pytest.raises(EditorError, match="outside this editor"):
            editor.undo()
        with pytest.raises(EditorError, match="outside this editor"):
            editor.apply("C", _rename("C"))
        assert repository.load(editor.project.id).client == "saved elsewhere"

    def test_reload_starts_again_from_the_stored_project(
        self, editor: ProjectEditor, repository: _FailingRepository
    ) -> None:
        editor.apply("B", _rename("B"))
        repository.save(dataclasses.replace(editor.project, client="saved elsewhere"))
        assert editor.reload().client == "saved elsewhere"
        assert not editor.can_undo
        editor.apply("C", _rename("C"))
        assert repository.load(editor.project.id).name == "C"


class TestNewProject:
    """Review R1: a project never saved is stored by its first edit."""

    def test_the_first_edit_stores_a_new_project(self) -> None:
        repository = InMemoryProjectRepository()
        editor = ProjectEditor(repository, _project())
        editor.apply("B", _rename("B"))
        assert repository.load(editor.project.id).name == "B"

    def test_a_project_deleted_elsewhere_is_not_brought_back(self) -> None:
        repository = InMemoryProjectRepository()
        editor = ProjectEditor(repository, _project())
        editor.apply("B", _rename("B"))
        fresh = InMemoryProjectRepository()
        editor._repository = fresh  # stands in for a deletion
        with pytest.raises(EditorError, match="deleted"):
            editor.apply("C", _rename("C"))
