"""The project library folder and ``.clarivo.zip`` archives (ADR-0008, decision P2)."""

import dataclasses
import os
import shutil
import sqlite3
import stat
import time
import uuid
import zipfile
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from clarivo.adapters.sqlite_repo import archive as archive_module
from clarivo.adapters.sqlite_repo import schema
from clarivo.adapters.sqlite_repo.folder import ProjectFolder
from clarivo.adapters.sqlite_repo.library import ProjectLibrary, folder_name
from clarivo.domain.channels import ZoneId
from clarivo.domain.devices import LobeId
from clarivo.domain.room import Project, ProjectId
from clarivo.domain.templates import classroom
from clarivo.domain.units import UnitSystem
from clarivo.dsp.windowing import LinearIr
from clarivo.ports.errors import (
    ProjectConflictError,
    ProjectLockedError,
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


class TestCopiedFolders:
    """Review B3: a duplicated folder holds the same project id; never pick one by name order."""

    @pytest.fixture
    def duplicated(self, library: ProjectLibrary) -> Project:
        project = _project("A")
        library.save(project)
        library.close()
        shutil.copytree(library.root / "A.clarivo", library.root / "A copy.clarivo")
        return project

    def test_the_project_is_listed_once_with_both_folders(
        self, library: ProjectLibrary, duplicated: Project
    ) -> None:
        assert library.list_projects() == (duplicated,)
        assert library.conflicts() == {
            duplicated.id: (
                (library.root / "A copy.clarivo").resolve(),
                (library.root / "A.clarivo").resolve(),
            )
        }

    def test_neither_folder_is_used_until_one_is_picked(
        self, library: ProjectLibrary, duplicated: Project
    ) -> None:
        with pytest.raises(ProjectConflictError, match="several folders"):
            library.load(duplicated.id)
        with pytest.raises(ProjectConflictError):
            library.save(dataclasses.replace(duplicated, name="edited"))

    def test_the_picked_folder_receives_the_edits(
        self, library: ProjectLibrary, duplicated: Project
    ) -> None:
        library.open_path(library.root / "A.clarivo")
        assert library.conflicts() == {}
        library.save(dataclasses.replace(duplicated, name="edited"))
        library.close()
        assert ProjectFolder.peek(library.root / "A.clarivo").name == "edited"
        assert ProjectFolder.peek(library.root / "A copy.clarivo").name == "A"


class TestReadOnlyListing:
    """Review S1: listing neither opens, locks, migrates nor keeps files open."""

    def test_listing_does_not_open_folders(self, library: ProjectLibrary) -> None:
        project = _project()
        library.save(project)
        library.close()
        other = ProjectLibrary(library.root)
        try:
            assert other.list_projects() == (project,)
            # Not locked: another opener can take the folder.
            ProjectFolder.open(library.root / "Trường A.clarivo").close()
        finally:
            other.close()

    def test_listing_does_not_migrate_an_old_project(
        self, library: ProjectLibrary, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        project = _project()
        library.save(project)
        library.close()
        newer = schema.SCHEMA_VERSION + 1
        monkeypatch.setattr(schema, "SCHEMA_VERSION", newer)
        monkeypatch.setattr(
            schema,
            "JSON_FORMAT_OF_VERSION",
            {**schema.JSON_FORMAT_OF_VERSION, newer: 1},
        )
        monkeypatch.setattr(schema, "MIGRATIONS", (*schema.MIGRATIONS, lambda c: None))
        assert library.list_projects() == (project,)
        assert not list(library.root.glob("*/*.backup.sqlite"))

    def test_a_project_open_in_another_clarivo_is_listed_but_not_opened(
        self, library: ProjectLibrary
    ) -> None:
        project = _project()
        library.save(project)
        library.close()
        elsewhere = ProjectFolder.open(library.root / "Trường A.clarivo")
        try:
            assert library.list_projects() == (project,)
            with pytest.raises(ProjectLockedError, match="another Clarivo"):
                library.load(project.id)
        finally:
            elsewhere.close()
        assert library.load(project.id) == project


class TestStagingLeftovers:
    def test_old_staging_folders_are_removed_young_ones_kept(self, tmp_path: Path) -> None:
        root = tmp_path / "Clarivo"
        root.mkdir()
        old_import = root / ".import-0123"
        old_build = root / ".x.clarivo.abcd.tmp"
        young = root / ".import-4567"
        for path in (old_import, old_build, young):
            path.mkdir()
        two_days_ago = time.time() - 2 * 24 * 3600
        for path in (old_import, old_build):
            os.utime(path, (two_days_ago, two_days_ago))
        ProjectLibrary(root).close()
        assert sorted(p.name for p in root.iterdir()) == [".import-4567"]


class TestImportNames:
    """Review S8: the archive's folder name is cleaned like a project name."""

    @pytest.mark.parametrize(("top", "expected"), [(".hidden", "Project-.hidden"), ("CON", "_CON")])
    def test_the_folder_name_is_cleaned(
        self, library: ProjectLibrary, tmp_path: Path, top: str, expected: str
    ) -> None:
        source = ProjectLibrary(tmp_path / "other")
        try:
            project = _project()
            source.save(project)
            source.export_archive(project.id, tmp_path / "a.clarivo.zip")
        finally:
            source.close()
        renamed = tmp_path / "renamed.zip"
        with (
            zipfile.ZipFile(tmp_path / "a.clarivo.zip") as old,
            zipfile.ZipFile(renamed, "w") as new,
        ):
            for item in old.infolist():
                rest = item.filename.split("/", 1)[1]
                new.writestr(f"{top}.clarivo/{rest}", old.read(item))
        folder = library.import_archive(renamed)
        assert folder.path.name == f"{expected}.clarivo"

    @pytest.mark.parametrize("top", ["a:b.clarivo", "trail. ", 'q"uote.clarivo'])
    def test_a_name_windows_would_change_is_refused(
        self, library: ProjectLibrary, tmp_path: Path, top: str
    ) -> None:
        archive = tmp_path / "bad.zip"
        with zipfile.ZipFile(archive, "w") as made:
            made.writestr(f"{top}/project.sqlite", b"")
        with pytest.raises(UnsafeArchiveError):
            library.import_archive(archive)

    def test_an_export_into_reports_leaves_earlier_archives_out(
        self, library: ProjectLibrary, tmp_path: Path
    ) -> None:
        project = _project()
        library.save(project)
        reports = library.folder(project.id).path / "reports"
        library.export_archive(project.id, reports / "first.clarivo.zip")
        library.export_archive(project.id, tmp_path / "second.clarivo.zip")
        with zipfile.ZipFile(tmp_path / "second.clarivo.zip") as made:
            assert not [n for n in made.namelist() if n.endswith(".zip")]

    def test_an_encrypted_entry_is_reported_as_storage_error(
        self, library: ProjectLibrary, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        archive = tmp_path / "enc.zip"
        with zipfile.ZipFile(archive, "w") as made:
            made.writestr("p.clarivo/project.sqlite", b"x")

        def encrypted(*_: object, **__: object) -> None:
            msg = "File is encrypted, password required for extraction"
            raise RuntimeError(msg)

        monkeypatch.setattr(zipfile.ZipFile, "extract", encrypted)
        with pytest.raises(ProjectStorageError, match="encrypted"):
            library.import_archive(archive)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("COM¹", "_COM¹"),
        ("lpt²", "_lpt²"),
        ("CONIN$", "_CONIN$"),
        ("conout$.x", "_conout$.x"),
        ("\u200b", "Project"),
        ("\u200b ⁠", "Project"),
    ],
)
def test_more_unsafe_folder_names(name: str, expected: str) -> None:
    assert folder_name(name) == expected


class TestNeverATwin:
    """Review N1: a folder that cannot be read might hold the project; never make a second one."""

    @pytest.fixture
    def saved(self, library: ProjectLibrary) -> Project:
        project = _project("A")
        library.save(project)
        library.close()
        return project

    def _folders(self, library: ProjectLibrary) -> list[str]:
        return sorted(p.name for p in library.root.iterdir() if not p.name.startswith("."))

    def test_a_busy_folder_blocks_the_save(self, library: ProjectLibrary, saved: Project) -> None:
        holder = sqlite3.connect(
            library.root / "A.clarivo" / "project.sqlite", isolation_level=None
        )
        holder.execute("BEGIN EXCLUSIVE")
        try:
            with pytest.raises(ProjectStorageError, match="could not be read"):
                library.save(dataclasses.replace(saved, name="edited"))
            assert list(library.unreadable()) == [(library.root / "A.clarivo").resolve()]
        finally:
            holder.execute("ROLLBACK")
            holder.close()
        assert self._folders(library) == ["A.clarivo"]
        library.save(dataclasses.replace(saved, name="edited"))
        assert self._folders(library) == ["A.clarivo"]

    def test_a_damaged_folder_blocks_the_save(
        self, library: ProjectLibrary, saved: Project
    ) -> None:
        connection = sqlite3.connect(library.root / "A.clarivo" / "project.sqlite")
        with connection:
            connection.execute("UPDATE project SET data = '{broken'")
        connection.close()
        with pytest.raises(ProjectStorageError):
            library.save(dataclasses.replace(saved, name="edited"))
        assert self._folders(library) == ["A.clarivo"]

    def test_a_newer_folder_blocks_the_save(self, library: ProjectLibrary, saved: Project) -> None:
        connection = sqlite3.connect(library.root / "A.clarivo" / "project.sqlite")
        with connection:
            connection.execute("UPDATE meta SET value = '999' WHERE key = 'schema_version'")
        connection.close()
        assert library.list_projects() == ()
        assert "newer" in next(iter(library.unreadable().values()))
        with pytest.raises(ProjectStorageError):
            library.save(dataclasses.replace(saved, name="edited"))

    def test_an_import_beside_an_unreadable_folder_gets_a_new_id(
        self, library: ProjectLibrary, saved: Project, tmp_path: Path
    ) -> None:
        library.export_archive(saved.id, tmp_path / "a.clarivo.zip")
        library.close()
        connection = sqlite3.connect(library.root / "A.clarivo" / "project.sqlite")
        with connection:
            connection.execute("UPDATE project SET data = '{broken'")
        connection.close()
        folder = library.import_archive(tmp_path / "a.clarivo.zip")
        assert folder.project_id != saved.id

    def test_an_empty_folder_does_not_block(self, library: ProjectLibrary) -> None:
        (library.root / "empty.clarivo").mkdir()
        library.save(_project("B"))
        assert "B.clarivo" in self._folders(library)


def test_a_symlinked_root_lists_each_folder_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Review N3: the folders opened here and the folders found by listing compare equal."""
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real", target_is_directory=True)
    library = ProjectLibrary(tmp_path / "link")
    try:
        project = _project("Q")
        library.save(project)
        assert library.list_projects() == (project,)
        assert "several folders" not in caplog.text
    finally:
        library.close()
