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


def test_startup_initializes_library_database_and_exposes_services(tmp_path: Path) -> None:
    app = create_app(settings_for(tmp_path / "library"))

    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        assert app.state.library.bank_dir.is_dir()
        assert app.state.library.used_dir.is_dir()
        assert app.state.db.path.is_file()


def test_startup_recovers_interrupted_videos(tmp_path: Path) -> None:
    settings = settings_for(tmp_path / "library")
    first_app = create_app(settings)
    with TestClient(first_app):
        repository = first_app.state.repository
        record = repository.insert(
            VideoRecord(
                platform="youtube",
                platform_video_id="interrupted",
                source_url="https://example.test/source",
                canonical_url="https://example.test/canonical",
                title="Interrupted",
                status="downloading",
            )
        )

    second_app = create_app(settings)
    with TestClient(second_app):
        recovered = second_app.state.repository.get_by_id(record.id)

    assert recovered is not None
    assert recovered.status == "failed"
    assert recovered.error_code == "startup_interrupted"


def test_startup_fails_clearly_when_library_root_is_not_a_directory(tmp_path: Path) -> None:
    root_file = tmp_path / "not-a-directory"
    root_file.write_text("not a directory")
    app = create_app(settings_for(root_file))

    with pytest.raises(LibraryInitializationError, match="cannot be prepared for writing"):
        with TestClient(app):
            pass


def test_startup_places_database_under_the_validated_library_metadata_directory(tmp_path: Path) -> None:
    root = tmp_path / "library"
    settings = settings_for(root)
    inconsistent_settings = Settings(
        library_root=settings.library_root,
        app_port=settings.app_port,
        bank_dir=settings.bank_dir,
        used_dir=settings.used_dir,
        metadata_dir=tmp_path / "outside",
        thumbnails_dir=settings.thumbnails_dir,
        temp_dir=settings.temp_dir,
    )
    app = create_app(inconsistent_settings)

    with TestClient(app):
        assert app.state.db.path == app.state.library.metadata_dir / "library.db"
        assert app.state.db.path.is_file()

    assert not (tmp_path / "outside" / "library.db").exists()
