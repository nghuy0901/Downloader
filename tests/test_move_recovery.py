import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import VideoRecord
from app.library import LibraryInitializationError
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
    values: dict[str, object] = {
        "record_id": 1,
        "source_status": "bank",
        "destination_status": "used",
        "source_path": "Bank/source.mp4",
        "destination_path": "Used/source.mp4",
        "source_identity": [1, 1],
        "destination_identity": [1, 2],
    }
    values.update(changes)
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
            destination_identity=None,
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
