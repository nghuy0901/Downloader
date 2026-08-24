import errno
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import VideoRecord
from app.library import Library, LibraryInitializationError
from app.main import create_app


def settings_for(root: Path) -> Settings:
    metadata_dir = root / ".downloader"
    return Settings(
        library_root=root,
        app_port=8000,
        bank_dir=root / "Bank",
        used_dir=root / "Used",
        metadata_dir=metadata_dir,
        thumbnails_dir=metadata_dir / "thumbnails",
        temp_dir=metadata_dir / "tmp",
    )


def record(name: str, status: str, file_path: str) -> VideoRecord:
    return VideoRecord(
        platform="youtube",
        platform_video_id=name,
        source_url=f"https://youtu.be/{name}",
        canonical_url=f"https://www.youtube.com/watch?v={name}",
        title=name,
        status=status,
        file_path=file_path,
    )


def write_journal(path: Path, **changes: object) -> None:
    token = "a" * 32
    values: dict[str, object] = {
        "record_id": 1,
        "source_status": "bank",
        "destination_status": "used",
        "source_path": "Bank/source.mp4",
        "destination_path": "Used/source.mp4",
        "move_token": token,
        "reservation_path": f".downloader/tmp/move-1-{token}.reserve",
        "prepared_path": f".downloader/tmp/move-1-{token}.prepared",
        "source_identity": [1, 1],
        "reservation_identity": [1, 2],
        "prepared_identity": None,
        "destination_state": "pending",
    }
    destination_identity = changes.pop("destination_identity", None)
    if destination_identity is not None:
        changes["reservation_identity"] = destination_identity
    values.update(changes)
    record_id = values["record_id"]
    values["reservation_path"] = f".downloader/tmp/move-{record_id}-{token}.reserve"
    values["prepared_path"] = f".downloader/tmp/move-{record_id}-{token}.prepared"
    path.write_text(json.dumps(values), encoding="utf-8")


def test_startup_fails_closed_on_move_journal_identity_mismatch(tmp_path: Path) -> None:
    settings = settings_for(tmp_path / "library")
    first_app = create_app(settings)
    with TestClient(first_app):
        library = first_app.state.library
        stored = first_app.state.repository.insert(record("identity", "bank", "Bank/source.mp4"))
        source = library.bank_dir / "source.mp4"
        destination = library.used_dir / "source.mp4"
        source.write_bytes(b"source")
        destination.write_bytes(b"destination")
        write_journal(
            library.temp_dir / "move-identity.json",
            record_id=stored.id,
            source_identity=list(library._path_identity(source)),
            destination_identity=[-1, -1],
        )

    with pytest.raises(LibraryInitializationError, match="identity"):
        with TestClient(create_app(settings)):
            pass

    assert source.read_bytes() == b"source"
    assert destination.read_bytes() == b"destination"


def test_startup_discards_unstarted_move_intent(tmp_path: Path) -> None:
    settings = settings_for(tmp_path / "library")
    first_app = create_app(settings)
    with TestClient(first_app):
        library = first_app.state.library
        stored = first_app.state.repository.insert(record("intent", "bank", "Bank/source.mp4"))
        source = library.bank_dir / "source.mp4"
        source.write_bytes(b"source")
        write_journal(
            library.temp_dir / "move-intent.json",
            record_id=stored.id,
            source_identity=list(library._path_identity(source)),
            reservation_identity=None,
        )

    second_app = create_app(settings)
    with TestClient(second_app):
        assert source.read_bytes() == b"source"
        assert list(second_app.state.library.temp_dir.glob("move-*.json")) == []


def test_startup_fails_closed_when_move_destination_is_tracked_by_another_record(
    tmp_path: Path,
) -> None:
    settings = settings_for(tmp_path / "library")
    first_app = create_app(settings)
    with TestClient(first_app):
        library = first_app.state.library
        attempt = first_app.state.repository.insert(record("attempt", "bank", "Bank/attempt.mp4"))
        owner = first_app.state.repository.insert(record("owner", "used", "Used/shared.mp4"))
        source = library.bank_dir / "attempt.mp4"
        destination = library.used_dir / "shared.mp4"
        destination.write_bytes(b"owner")
        write_journal(
            library.temp_dir / "move-cross-owner.json",
            record_id=attempt.id,
            source_path="Bank/attempt.mp4",
            destination_path="Used/shared.mp4",
            source_identity=[1, 1],
            destination_identity=list(library._path_identity(destination)),
        )

    with pytest.raises(LibraryInitializationError, match=f"another video: {owner.id}"):
        with TestClient(create_app(settings)):
            pass

    assert destination.read_bytes() == b"owner"


class SimulatedCrash(BaseException):
    pass


def _recover_as(
    library: Library,
    record_id: int,
    status: str,
    tracked_path: str,
) -> None:
    library.recover_move_journals(
        lambda candidate_id: (status, tracked_path) if candidate_id == record_id else (None, None),
        lambda _: set(),
    )


@pytest.mark.parametrize("force_copy", [False, True], ids=["hardlink", "copy"])
def test_recovery_owns_destination_before_video_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, force_copy: bool
) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    source = library.bank_dir / "source.mp4"
    destination = library.used_dir / "source.mp4"
    source.write_bytes(b"source")
    journal = library.new_move_journal(1)
    original_replace = os.replace

    if force_copy:
        monkeypatch.setattr(
            "app.library.os.link",
            lambda *_: (_ for _ in ()).throw(OSError(errno.EPERM, "unsupported")),
        )

    def crash_before_video_replace(first: Path, second: Path) -> None:
        if Path(first) == source and Path(second) == destination:
            raise SimulatedCrash
        original_replace(first, second)

    monkeypatch.setattr("app.library.os.replace", crash_before_video_replace)

    with pytest.raises(SimulatedCrash):
        library.move_between(
            Path("Bank/source.mp4"),
            "used",
            "youtube",
            "source",
            journal=journal,
            record_id=1,
        )

    data = json.loads(journal.read_text(encoding="utf-8"))
    reservation_identity = tuple(data["reservation_identity"])
    prepared_value = data["prepared_identity"]
    destination_identity = library._path_identity(destination)
    assert source.read_bytes() == b"source"
    if force_copy:
        assert prepared_value is not None
        assert destination_identity == tuple(prepared_value)
        assert destination_identity != reservation_identity
    else:
        assert prepared_value is None
        assert destination_identity == reservation_identity

    monkeypatch.setattr("app.library.os.replace", original_replace)
    _recover_as(library, 1, "bank", "Bank/source.mp4")
    _recover_as(library, 1, "bank", "Bank/source.mp4")

    assert source.read_bytes() == b"source"
    assert not destination.exists()
    assert not journal.exists()


def test_recovery_discards_journal_after_crash_before_reservation_creation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    source = library.bank_dir / "source.mp4"
    source.write_bytes(b"source")
    journal = library.new_move_journal(1)

    monkeypatch.setattr(
        library,
        "_create_move_reservation",
        lambda *_: (_ for _ in ()).throw(SimulatedCrash()),
        raising=False,
    )
    with pytest.raises(SimulatedCrash):
        library.move_between(
            Path("Bank/source.mp4"),
            "used",
            "youtube",
            "source",
            journal=journal,
            record_id=1,
        )

    _recover_as(library, 1, "bank", "Bank/source.mp4")

    assert source.read_bytes() == b"source"
    assert list(library.used_dir.iterdir()) == []
    assert not journal.exists()


def test_recovery_discards_owned_marker_after_crash_before_identity_journal_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    source = library.bank_dir / "source.mp4"
    source.write_bytes(b"source")
    journal = library.new_move_journal(1)
    original_write = library._write_move_journal
    writes = 0

    def crash_on_identity_write(*args: object, **kwargs: object) -> None:
        nonlocal writes
        writes += 1
        if writes == 2:
            raise SimulatedCrash
        original_write(*args, **kwargs)

    monkeypatch.setattr(library, "_write_move_journal", crash_on_identity_write)
    with pytest.raises(SimulatedCrash):
        library.move_between(
            Path("Bank/source.mp4"),
            "used",
            "youtube",
            "source",
            journal=journal,
            record_id=1,
        )

    markers = list(library.temp_dir.glob("move-1-*.reserve"))
    assert len(markers) == 1

    monkeypatch.setattr(library, "_write_move_journal", original_write)
    _recover_as(library, 1, "bank", "Bank/source.mp4")

    assert source.read_bytes() == b"source"
    assert not markers[0].exists()
    assert not journal.exists()


@pytest.mark.parametrize("marker_kind", ["reservation", "prepared"])
@pytest.mark.parametrize("marker_content", [b"", b"partial"], ids=["empty", "partial"])
def test_startup_recovers_incomplete_uncommitted_move_markers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    marker_kind: str,
    marker_content: bytes,
) -> None:
    settings = settings_for(tmp_path / "library")
    first_app = create_app(settings)
    with TestClient(first_app):
        library = first_app.state.library
        stored = first_app.state.repository.insert(
            record("incomplete-marker", "bank", "Bank/source.mp4")
        )
        source = library.bank_dir / "source.mp4"
        source.write_bytes(b"source")
        journal = library.new_move_journal(stored.id)  # type: ignore[arg-type]

        def leave_incomplete_marker(path: Path, *_: object) -> tuple[int, int]:
            path.write_bytes(marker_content)
            raise SimulatedCrash

        def leave_incomplete_copy(
            _: Path, path: Path, *__: object
        ) -> tuple[int, int]:
            path.write_bytes(marker_content)
            raise SimulatedCrash

        if marker_kind == "reservation":
            monkeypatch.setattr(library, "_create_move_reservation", leave_incomplete_marker)
        else:
            monkeypatch.setattr(
                "app.library.os.link",
                lambda *_: (_ for _ in ()).throw(OSError(errno.EPERM, "unsupported")),
            )
            monkeypatch.setattr(library, "_copy_move_reservation", leave_incomplete_copy)

        with pytest.raises(SimulatedCrash):
            library.move_between(
                Path("Bank/source.mp4"),
                "used",
                "youtube",
                "source",
                journal=journal,
                record_id=stored.id,
            )

        data = json.loads(journal.read_text(encoding="utf-8"))
        marker = library.resolve_relative_path(Path(data[f"{marker_kind}_path"]))
        assert data[f"{marker_kind}_identity"] is None
        assert marker.read_bytes() == marker_content
        assert source.read_bytes() == b"source"
        assert not (library.used_dir / "source.mp4").exists()

    monkeypatch.undo()
    second_app = create_app(settings)
    with TestClient(second_app):
        recovered = second_app.state.repository.get_by_id(stored.id)
        assert recovered is not None and recovered.status == "bank"
        assert recovered.file_path == "Bank/source.mp4"
        assert (second_app.state.library.bank_dir / "source.mp4").read_bytes() == b"source"
        assert list(second_app.state.library.temp_dir.glob("move-*.json")) == []
        assert list(second_app.state.library.temp_dir.glob("move-*-*.reserve")) == []
        assert list(second_app.state.library.temp_dir.glob("move-*-*.prepared")) == []

    with TestClient(create_app(settings)):
        pass


def test_recovery_preserves_move_marker_with_committed_identity_mismatch(
    tmp_path: Path,
) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    source = library.bank_dir / "source.mp4"
    source.write_bytes(b"source")
    journal = library.temp_dir / "move-1.json"
    write_journal(
        journal,
        source_identity=list(library._path_identity(source)),
        reservation_identity=[-1, -1],
    )
    data = json.loads(journal.read_text(encoding="utf-8"))
    marker = library.resolve_relative_path(Path(data["reservation_path"]))
    marker.write_bytes(b"unrelated")

    with pytest.raises(LibraryInitializationError, match="identity"):
        _recover_as(library, 1, "bank", "Bank/source.mp4")

    assert marker.read_bytes() == b"unrelated"
    assert journal.exists()


def test_normal_cleanup_does_not_remove_incomplete_move_marker(tmp_path: Path) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    journal = library.temp_dir / "move-1.json"
    write_journal(
        journal,
        reservation_identity=None,
        prepared_identity=None,
    )
    data = json.loads(journal.read_text(encoding="utf-8"))
    marker = library.resolve_relative_path(Path(data["reservation_path"]))
    marker.write_bytes(b"partial")

    with pytest.raises(OSError, match="token"):
        library.finish_move(journal)

    assert marker.read_bytes() == b"partial"
    assert journal.exists()


def test_recovery_preserves_non_regular_incomplete_move_marker(tmp_path: Path) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    source = library.bank_dir / "source.mp4"
    source.write_bytes(b"source")
    journal = library.temp_dir / "move-1.json"
    write_journal(
        journal,
        source_identity=list(library._path_identity(source)),
        reservation_identity=None,
        prepared_identity=None,
    )
    data = json.loads(journal.read_text(encoding="utf-8"))
    marker = library.resolve_relative_path(Path(data["reservation_path"]))
    marker.mkdir()

    with pytest.raises(LibraryInitializationError, match="regular file"):
        _recover_as(library, 1, "bank", "Bank/source.mp4")

    assert marker.is_dir()
    assert journal.exists()


def test_recovery_preserves_incomplete_marker_when_destination_is_ambiguous(
    tmp_path: Path,
) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    source = library.bank_dir / "source.mp4"
    destination = library.used_dir / "source.mp4"
    source.write_bytes(b"source")
    destination.write_bytes(b"unrelated")
    journal = library.temp_dir / "move-1.json"
    write_journal(
        journal,
        source_identity=list(library._path_identity(source)),
        reservation_identity=None,
        prepared_identity=None,
    )
    data = json.loads(journal.read_text(encoding="utf-8"))
    marker = library.resolve_relative_path(Path(data["reservation_path"]))
    marker.write_bytes(b"partial")

    with pytest.raises(LibraryInitializationError, match="token"):
        _recover_as(library, 1, "bank", "Bank/source.mp4")

    assert source.read_bytes() == b"source"
    assert destination.read_bytes() == b"unrelated"
    assert marker.read_bytes() == b"partial"
    assert journal.exists()


@pytest.mark.parametrize("collision", [b"", b"unrelated"], ids=["empty", "nonempty"])
@pytest.mark.parametrize("force_copy", [False, True], ids=["hardlink", "copy"])
def test_collision_survives_journal_cleanup_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    collision: bytes,
    force_copy: bool,
) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    source = library.bank_dir / "source.mp4"
    destination = library.used_dir / "source.mp4"
    source.write_bytes(b"source")
    destination.write_bytes(collision)
    journal = library.new_move_journal(1)
    original_unlink = Path.unlink

    if force_copy:
        monkeypatch.setattr(
            "app.library.os.link",
            lambda *_: (_ for _ in ()).throw(OSError(errno.EPERM, "unsupported")),
        )

    def fail_journal_cleanup(path: Path, *args: object, **kwargs: object) -> None:
        if path == journal:
            raise OSError("cleanup unavailable")
        original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_journal_cleanup)
    with pytest.raises(OSError, match="cleanup unavailable"):
        library.move_between(
            Path("Bank/source.mp4"),
            "used",
            "youtube",
            "source",
            journal=journal,
            record_id=1,
        )

    monkeypatch.undo()
    assert list(library.temp_dir.glob("move-1-*.reserve")) == []
    assert list(library.temp_dir.glob("move-1-*.prepared")) == []
    _recover_as(library, 1, "bank", "Bank/source.mp4")

    assert source.read_bytes() == b"source"
    assert destination.read_bytes() == collision
    assert not journal.exists()


def test_hardlinked_collision_survives_journal_cleanup_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    source = library.bank_dir / "source.mp4"
    destination = library.used_dir / "source.mp4"
    source.write_bytes(b"shared")
    try:
        os.link(source, destination)
    except OSError as error:
        pytest.skip(f"hard links are unavailable: {error}")
    journal = library.new_move_journal(1)
    original_unlink = Path.unlink

    def fail_journal_cleanup(path: Path, *args: object, **kwargs: object) -> None:
        if path == journal:
            raise OSError("cleanup unavailable")
        original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_journal_cleanup)
    with pytest.raises(OSError, match="cleanup unavailable"):
        library.move_between(
            Path("Bank/source.mp4"),
            "used",
            "youtube",
            "source",
            journal=journal,
            record_id=1,
        )

    monkeypatch.undo()
    _recover_as(library, 1, "bank", "Bank/source.mp4")

    assert source.read_bytes() == b"shared"
    assert destination.read_bytes() == b"shared"
    assert source.samefile(destination)
    assert not journal.exists()


@pytest.mark.parametrize("committed", [False, True], ids=["uncommitted", "committed"])
def test_recovery_uses_source_identity_after_atomic_video_replace(
    tmp_path: Path, committed: bool
) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    source = library.bank_dir / "source.mp4"
    source.write_bytes(b"source")
    source_identity = library._path_identity(source)
    journal = library.new_move_journal(1)

    moved = library.move_between(
        Path("Bank/source.mp4"),
        "used",
        "youtube",
        "source",
        journal=journal,
        record_id=1,
    )
    destination = library.resolve_relative_path(moved)
    assert not source.exists()
    assert library._path_identity(destination) == source_identity

    if committed:
        _recover_as(library, 1, "used", str(moved))
        assert destination.read_bytes() == b"source"
        assert not source.exists()
    else:
        _recover_as(library, 1, "bank", "Bank/source.mp4")
        assert source.read_bytes() == b"source"
        assert not destination.exists()
    assert not journal.exists()
