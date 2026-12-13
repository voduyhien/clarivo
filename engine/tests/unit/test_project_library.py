"""The project library folder and ``.clarivo.zip`` archives (ADR-0008, decision P2)."""

import dataclasses
import stat
import uuid
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from clarivo.adapters.sqlite_repo import archive as archive_module
from clarivo.adapters.sqlite_repo.folder import ProjectFolder
from clarivo.adapters.sqlite_repo.library import ProjectLibrary, folder_name
from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.domain.room import Project, ProjectId
from clarivo.domain.templates import classroom
from clarivo.domain.units import UnitSystem
from clarivo.dsp.windowing import LinearIr
from clarivo.ports.errors import (
    ProjectNotFoundError,
    ProjectStorageError,
    UnsafeArchiveError,
)
from clarivo.ports.measurement_store import (
    LobeReceiver,
    MeasurementId,
    MeasurementKind,
    MeasurementRecord,
    ZoneSource,
)


def _project(name: str = "Trường A") -> Project:
    return Project(ProjectId(uuid.uuid4()), name, "", "", "", UnitSystem.METRIC, (classroom(),))


@pytest.fixture
def library(tmp_path: Path) -> Iterator[ProjectLibrary]:
    made = ProjectLibrary(tmp_path / "Clarivo")
    yield made
    made.close()


class TestFolderNames:
    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("Trường Tiểu học A", "Trường Tiểu học A"),
            ('Hall 1/2: "East"', "Hall 1-2- -East-"),
            ("  spaces and dots...  ", "spaces and dots"),
            ("", "Project"),
            ("...", "Project"),
            (".hidden", "Project-.hidden"),
            ("CON", "_CON"),
            ("lpt1.backup", "_lpt1.backup"),
            ("x" * 80, "x" * 60),
            ("tab\there", "tab-here"),
        ],
    )
    def test_a_project_name_becomes_a_safe_folder_name(self, name: str, expected: str) -> None:
        assert folder_name(name) == expected


class TestLibrary:
    def test_a_new_project_gets_a_folder_named_after_it(self, library: ProjectLibrary) -> None:
        library.save(_project("Phòng họp"))
        assert [p.name for p in library.root.iterdir()] == ["Phòng họp.clarivo"]

    def test_the_same_name_gets_a_numbered_folder(self, library: ProjectLibrary) -> None:
        library.save(_project("A"))
        library.save(_project("A"))
        assert sorted(p.name for p in library.root.iterdir()) == ["A (2).clarivo", "A.clarivo"]

    def test_renaming_a_project_keeps_its_folder(self, library: ProjectLibrary) -> None:
        project = _project("Old")
        library.save(project)
        library.save(dataclasses.replace(project, name="New"))
        assert [p.name for p in library.root.iterdir()] == ["Old.clarivo"]
        assert library.load(project.id).name == "New"

    def test_a_second_library_object_finds_saved_projects(self, library: ProjectLibrary) -> None:
        project = _project()
        library.save(project)
        library.close()
        other = ProjectLibrary(library.root)
        try:
            assert other.load(project.id) == project
            assert other.list_projects() == (project,)
        finally:
            other.close()

    def test_an_unreadable_folder_is_left_out_of_the_list(
        self, library: ProjectLibrary, caplog: pytest.LogCaptureFixture
    ) -> None:
        project = _project()
        library.save(project)
        (library.root / "broken.clarivo").mkdir()
        assert library.list_projects() == (project,)
        assert "broken.clarivo" in caplog.text
        with pytest.raises(ProjectNotFoundError):
            library.load(ProjectId(uuid.uuid4()))

    def test_a_folder_elsewhere_joins_the_library(
        self, library: ProjectLibrary, tmp_path: Path
    ) -> None:
        project = _project()
        ProjectFolder.create(tmp_path / "usb" / "x.clarivo", project).close()
        opened = library.open_path(tmp_path / "usb" / "x.clarivo")
        assert opened.project_id == project.id
        assert library.load(project.id) == project
        assert library.list_projects() == (project,)

    def test_the_same_project_in_two_folders_is_refused(
        self, library: ProjectLibrary, tmp_path: Path
    ) -> None:
        project = _project()
        library.save(project)
        copy = tmp_path / "copy.clarivo"
        ProjectFolder.create(copy, project).close()
        with pytest.raises(ProjectStorageError, match="already open"):
            library.open_path(copy)

    def test_the_folder_is_the_measurement_store(self, library: ProjectLibrary) -> None:
        project = _project()
        library.save(project)
        record = _record(project)
        library.folder(project.id).add(record)
        assert library.folder(project.id).get(record.id).id == record.id

    def test_a_root_that_cannot_be_made_is_reported(self, tmp_path: Path) -> None:
        blocker = tmp_path / "file"
        blocker.write_text("x")
        with pytest.raises(ProjectStorageError, match="cannot create"):
            ProjectLibrary(blocker / "Clarivo")


def _record(project: Project) -> MeasurementRecord:
    return MeasurementRecord(
        id=MeasurementId(uuid.uuid4()),
        room_id=project.rooms[0].id,
        kind=MeasurementKind.ZONE_TO_LOBE,
        source=ZoneSource(ZoneId(uuid.uuid4())),
        receivers=(LobeReceiver(LobeId(uuid.uuid4())),),
        ir=LinearIr(samples=np.ones((16, 1)), time_zero_sample=4, fs_hz=48_000.0),
        pnr_db=(70.0,),
        stimulus_level_dbfs=-20.0,
        measured_at=datetime(2026, 12, 13, tzinfo=UTC),
    )


class TestArchives:
    def test_export_then_import_into_another_library(
        self, library: ProjectLibrary, tmp_path: Path
    ) -> None:
        project = _project()
        library.save(project)
        record = _record(project)
        library.folder(project.id).add(record)
        library.folder(project.id).save_snapshot("before", {"CL_Master": {"mute": False}})
        target = tmp_path / "out.clarivo.zip"
        library.export_archive(project.id, target)

        other = ProjectLibrary(tmp_path / "Other")
        try:
            folder = other.import_archive(target)
            assert folder.path.name == "Trường A.clarivo"
            assert other.load(project.id) == project
            assert folder.get(record.id).id == record.id
            assert folder.load_snapshot("before") == {"CL_Master": {"mute": False}}
            assert [p.name for p in other.root.iterdir()] == ["Trường A.clarivo"]
        finally:
            other.close()

    def test_importing_a_project_already_there_makes_a_copy(
        self, library: ProjectLibrary, tmp_path: Path
    ) -> None:
        project = _project()
        library.save(project)
        target = tmp_path / "out.clarivo.zip"
        library.export_archive(project.id, target)
        copy = library.import_archive(target)
        assert copy.project_id != project.id
        assert dataclasses.replace(copy.load_project(), id=project.id) == project
        assert library.load(project.id) == project
        assert len(library.list_projects()) == 2

    def test_the_archive_holds_one_top_folder(
        self, library: ProjectLibrary, tmp_path: Path
    ) -> None:
        project = _project("Hall")
        library.save(project)
        library.folder(project.id).add(_record(project))
        target = tmp_path / "out.clarivo.zip"
        library.export_archive(project.id, target)
        with zipfile.ZipFile(target) as archive:
            names = archive.namelist()
        assert "Hall.clarivo/project.sqlite" in names
        assert all(n.startswith("Hall.clarivo/") for n in names)
        assert sum(n.endswith(".wav") for n in names) == 1
        assert [p.name for p in tmp_path.iterdir() if p.name != "Clarivo"] == ["out.clarivo.zip"]

    def test_an_unknown_project_cannot_be_exported(
        self, library: ProjectLibrary, tmp_path: Path
    ) -> None:
        with pytest.raises(ProjectNotFoundError):
            library.export_archive(ProjectId(uuid.uuid4()), tmp_path / "x.zip")

    def test_export_to_a_missing_folder_fails_cleanly(
        self, library: ProjectLibrary, tmp_path: Path
    ) -> None:
        project = _project()
        library.save(project)
        with pytest.raises(ProjectStorageError):
            library.export_archive(project.id, tmp_path / "missing" / "x.zip")


def _zip(path: Path, entries: dict[str, bytes], *, link: str | None = None) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
        if link is not None:
            info = zipfile.ZipInfo(link)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, "/etc/passwd")
    return path


class TestUnsafeArchives:
    @pytest.mark.parametrize(
        "name",
        [
            "../evil.txt",
            "p.clarivo/../../evil.txt",
            "/etc/evil",
            "C:/evil",
            "p.clarivo\\..\\evil",
        ],
    )
    def test_an_entry_outside_the_folder_is_refused(
        self, library: ProjectLibrary, tmp_path: Path, name: str
    ) -> None:
        archive = _zip(tmp_path / "a.zip", {"p.clarivo/project.sqlite": b"", name: b"x"})
        with pytest.raises(UnsafeArchiveError):
            library.import_archive(archive)
        assert list(library.root.iterdir()) == []
        assert not (tmp_path / "evil.txt").exists()

    def test_a_link_is_refused(self, library: ProjectLibrary, tmp_path: Path) -> None:
        archive = _zip(
            tmp_path / "a.zip", {"p.clarivo/project.sqlite": b""}, link="p.clarivo/ir/x.wav"
        )
        with pytest.raises(UnsafeArchiveError, match="link"):
            library.import_archive(archive)

    def test_too_much_data_is_refused_before_unpacking(
        self, library: ProjectLibrary, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(archive_module, "MAX_UNPACKED_BYTES", 10)
        archive = _zip(tmp_path / "a.zip", {"p.clarivo/project.sqlite": b"x" * 11})
        with pytest.raises(UnsafeArchiveError, match="more than"):
            library.import_archive(archive)
        assert list(library.root.iterdir()) == []

    def test_too_many_entries_are_refused(
        self, library: ProjectLibrary, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(archive_module, "MAX_ENTRIES", 1)
        archive = _zip(tmp_path / "a.zip", {"p.clarivo/project.sqlite": b"", "p.clarivo/a": b""})
        with pytest.raises(UnsafeArchiveError, match="entries"):
            library.import_archive(archive)

    @pytest.mark.parametrize(
        ("entries", "match"),
        [
            ({"a.clarivo/project.sqlite": b"", "b.clarivo/project.sqlite": b""}, "exactly one"),
            ({"a.clarivo/ir/x.wav": b""}, "no a.clarivo/project.sqlite"),
            ({"a.clarivo/project.sqlite": b"not a database" * 100}, "not a database"),
        ],
    )
    def test_an_archive_without_one_good_project_is_refused(
        self, library: ProjectLibrary, tmp_path: Path, entries: dict[str, bytes], match: str
    ) -> None:
        with pytest.raises(ProjectStorageError, match=match):
            library.import_archive(_zip(tmp_path / "a.zip", entries))
        assert list(library.root.iterdir()) == []

    def test_a_file_that_is_not_a_zip_is_refused(
        self, library: ProjectLibrary, tmp_path: Path
    ) -> None:
        bad = tmp_path / "a.zip"
        bad.write_bytes(b"PK but not really")
        with pytest.raises(ProjectStorageError, match="cannot read the archive"):
            library.import_archive(bad)
