"""Contract of the ``ProjectRepository`` port: in memory and the ``.clarivo`` library."""

import dataclasses
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from clarivo.adapters.memory_store.projects import InMemoryProjectRepository
from clarivo.adapters.sqlite_repo.library import ProjectLibrary
from clarivo.domain.room import Project, ProjectId
from clarivo.domain.templates import auditorium, classroom
from clarivo.domain.units import UnitSystem
from clarivo.ports.errors import ProjectNotFoundError
from clarivo.ports.repository import ProjectRepository

IMPLEMENTATIONS: dict[str, Callable[[Path], ProjectRepository]] = {
    "memory": lambda _: InMemoryProjectRepository(),
    "library": lambda root: ProjectLibrary(root / "Clarivo"),
}


@pytest.fixture(params=sorted(IMPLEMENTATIONS))
def repository(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[ProjectRepository]:
    made = IMPLEMENTATIONS[request.param](tmp_path)
    yield made
    if isinstance(made, ProjectLibrary):
        made.close()


def _project(name: str = "Trường A") -> Project:
    return Project(ProjectId(uuid.uuid4()), name, "Khách", "Hà Nội", "Hiển", UnitSystem.IMPERIAL)


def test_a_saved_project_loads_back_equal(repository: ProjectRepository) -> None:
    project = dataclasses.replace(_project(), rooms=(classroom(), auditorium(tiered=True)))
    repository.save(project)
    assert repository.load(project.id) == project


def test_saving_again_replaces_the_project(repository: ProjectRepository) -> None:
    project = _project()
    repository.save(project)
    changed = dataclasses.replace(project, name="Đổi tên", rooms=(classroom(),))
    repository.save(changed)
    assert repository.load(project.id) == changed
    assert repository.list_projects() == (changed,)


def test_every_project_is_listed(repository: ProjectRepository) -> None:
    a, b = _project("A"), _project("B")
    repository.save(a)
    repository.save(b)
    assert {p.id for p in repository.list_projects()} == {a.id, b.id}


def test_an_unknown_project_is_not_found(repository: ProjectRepository) -> None:
    with pytest.raises(ProjectNotFoundError):
        repository.load(ProjectId(uuid.uuid4()))


def test_two_projects_with_the_same_name_stay_apart(repository: ProjectRepository) -> None:
    a, b = _project("Same"), _project("Same")
    repository.save(a)
    repository.save(b)
    assert repository.load(a.id) == a
    assert repository.load(b.id) == b
