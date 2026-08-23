from pathlib import Path
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.database import VideoRecord
from app.library import Library, LibraryInitializationError, LibraryMoveRollbackError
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


def test_startup_creates_and_shutdown_closes_injected_download_manager(tmp_path: Path) -> None:
    created: list[object] = []

    class Manager:
        def __init__(self, repository: object, library: object) -> None:
            self.repository = repository
            self.library = library
            self.closed = False
            created.append(self)

        def close(self) -> None:
            self.closed = True

    app = create_app(settings_for(tmp_path / "library"), manager_factory=Manager)

    with TestClient(app):
        assert app.state.manager is created[0]
        assert app.state.manager.repository is app.state.repository
        assert app.state.manager.library is app.state.library

    assert app.state.manager.closed is True


def test_startup_removes_abandoned_managed_temp_jobs(tmp_path: Path) -> None:
    settings = settings_for(tmp_path / "library")
    library = Library(settings.library_root)
    library.ensure_structure()
    abandoned = library.temp_dir / "old-job"
    abandoned.mkdir()
    (abandoned / "video.part").write_bytes(b"partial")
    (library.temp_dir / "orphan.tmp").write_bytes(b"temporary")

    with TestClient(create_app(settings)):
        assert list(library.temp_dir.iterdir()) == []


def test_startup_rolls_back_a_journaled_bank_move_for_an_interrupted_record(tmp_path: Path) -> None:
    settings = settings_for(tmp_path / "library")
    first_app = create_app(settings)
    with TestClient(first_app):
        repository = first_app.state.repository
        library = first_app.state.library
        record = repository.insert(
            VideoRecord(
                platform="youtube", platform_video_id="crash", source_url="https://example.test",
                canonical_url="https://example.test", title="Crash",
            )
        )
        record = repository.transition(record.id, "downloading")
        record = repository.transition(record.id, "processing")
        job_dir = library.temp_dir / "crashed-job"
        job_dir.mkdir()
        source = job_dir / "normalized.mp4"
        source.write_bytes(b"video")
        library.place_completed(
            source,
            library.safe_filename(record.platform, record.platform_video_id, record.title),
            record.platform,
            record.platform_video_id,
            record_id=record.id,
        )

    second_app = create_app(settings)
    with TestClient(second_app):
        recovered = second_app.state.repository.get_by_id(record.id)
        assert list(second_app.state.library.bank_dir.iterdir()) == []
        assert list(second_app.state.library.temp_dir.iterdir()) == []

    assert recovered is not None and recovered.status == "failed"


def test_startup_keeps_a_journaled_bank_move_after_database_commit(tmp_path: Path) -> None:
    settings = settings_for(tmp_path / "library")
    first_app = create_app(settings)
    with TestClient(first_app):
        repository = first_app.state.repository
        library = first_app.state.library
        record = repository.insert(
            VideoRecord(
                platform="youtube", platform_video_id="committed", source_url="https://example.test",
                canonical_url="https://example.test", title="Committed",
            )
        )
        record = repository.transition(record.id, "downloading")
        record = repository.transition(record.id, "processing")
        job_dir = library.temp_dir / "committed-job"
        job_dir.mkdir()
        source = job_dir / "normalized.mp4"
        source.write_bytes(b"video")
        relative = library.place_completed(
            source,
            library.safe_filename(record.platform, record.platform_video_id, record.title),
            record.platform,
            record.platform_video_id,
            record_id=record.id,
        )
        repository.transition(record.id, "bank", file_path=str(relative))

    second_app = create_app(settings)
    with TestClient(second_app):
        committed = second_app.state.repository.get_by_id(record.id)
        assert second_app.state.library.resolve_relative_path(relative).read_bytes() == b"video"
        assert list(second_app.state.library.temp_dir.iterdir()) == []

    assert committed is not None and committed.status == "bank"


def test_startup_removes_stale_pending_file_after_successful_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path / "library")
    first_app = create_app(settings)
    with TestClient(first_app):
        repository = first_app.state.repository
        library = first_app.state.library
        record = repository.insert(
            VideoRecord(
                platform="youtube", platform_video_id="retried", source_url="https://example.test",
                canonical_url="https://example.test", title="Retried",
            )
        )
        record = repository.transition(record.id, "downloading")
        record = repository.transition(record.id, "processing")
        failed_job = library.temp_dir / "failed-job"
        failed_job.mkdir()
        failed_source = failed_job / "normalized.mp4"
        failed_source.write_bytes(b"failed placement")
        original_move = library._move_without_overwrite
        moves = 0

        def fail_final_move(source: Path, destination: Path) -> None:
            nonlocal moves
            moves += 1
            if moves == 2:
                raise OSError("simulated pending-to-final failure")
            original_move(source, destination)

        monkeypatch.setattr(library, "_move_without_overwrite", fail_final_move)
        with pytest.raises(OSError, match="pending-to-final"):
            library.place_completed(
                failed_source,
                library.safe_filename(record.platform, record.platform_video_id, record.title),
                record.platform,
                record.platform_video_id,
                record_id=record.id,
            )
        monkeypatch.setattr(library, "_move_without_overwrite", original_move)
        record = repository.transition(record.id, "failed")

        record = repository.transition(record.id, "checking")
        record = repository.transition(record.id, "downloading")
        record = repository.transition(record.id, "processing")
        successful_job = library.temp_dir / "successful-job"
        successful_job.mkdir()
        successful_source = successful_job / "normalized.mp4"
        successful_source.write_bytes(b"successful retry")
        relative = library.place_completed(
            successful_source,
            library.safe_filename(record.platform, record.platform_video_id, record.title),
            record.platform,
            record.platform_video_id,
            record_id=record.id,
        )
        repository.transition(record.id, "bank", file_path=str(relative))
        library.finish_placement(successful_job)

    assert len(list(library.bank_dir.iterdir())) == 2

    second_app = create_app(settings)
    with TestClient(second_app):
        final = second_app.state.library.resolve_relative_path(relative)
        assert final.read_bytes() == b"successful retry"
        assert list(second_app.state.library.bank_dir.iterdir()) == [final]
        assert list(second_app.state.library.temp_dir.iterdir()) == []


def test_startup_removes_stale_final_file_after_successful_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path / "library")
    first_app = create_app(settings)
    with TestClient(first_app):
        repository = first_app.state.repository
        library = first_app.state.library
        record = repository.insert(
            VideoRecord(
                platform="youtube", platform_video_id="retry-final", source_url="https://example.test",
                canonical_url="https://example.test", title="Retry Final",
            )
        )
        record = repository.transition(record.id, "downloading")
        record = repository.transition(record.id, "processing")
        failed_job = library.temp_dir / "failed-final-job"
        failed_job.mkdir()
        failed_source = failed_job / "normalized.mp4"
        failed_source.write_bytes(b"failed final")
        stale_relative = library.place_completed(
            failed_source,
            library.safe_filename(record.platform, record.platform_video_id, record.title),
            record.platform,
            record.platform_video_id,
            record_id=record.id,
        )

        original_transition = repository.transition

        def fail_bank_transition(
            video_id: int | None, target_status: str, **changes: object
        ) -> VideoRecord:
            if target_status == "bank":
                raise sqlite3.OperationalError("simulated database failure")
            return original_transition(video_id, target_status, **changes)

        monkeypatch.setattr(repository, "transition", fail_bank_transition)
        with pytest.raises(sqlite3.OperationalError, match="database failure"):
            repository.transition(record.id, "bank", file_path=str(stale_relative))
        monkeypatch.setattr(repository, "transition", original_transition)

        original_move = library._move_without_overwrite

        def fail_rollback(_: Path, __: Path) -> None:
            raise OSError("simulated rollback failure")

        monkeypatch.setattr(library, "_move_without_overwrite", fail_rollback)
        with pytest.raises(OSError, match="rollback failure"):
            library.return_completed_to_temp(stale_relative, failed_job / "rolled-back.mp4")
        monkeypatch.setattr(library, "_move_without_overwrite", original_move)
        record = repository.transition(record.id, "failed")

        record = repository.transition(record.id, "checking")
        record = repository.transition(record.id, "downloading")
        record = repository.transition(record.id, "processing")
        successful_job = library.temp_dir / "successful-final-job"
        successful_job.mkdir()
        successful_source = successful_job / "normalized.mp4"
        successful_source.write_bytes(b"successful final")
        tracked_relative = library.place_completed(
            successful_source,
            library.safe_filename(record.platform, record.platform_video_id, record.title),
            record.platform,
            record.platform_video_id,
            record_id=record.id,
        )
        repository.transition(record.id, "bank", file_path=str(tracked_relative))
        library.finish_placement(successful_job)

    assert stale_relative != tracked_relative
    assert len(list(library.bank_dir.iterdir())) == 2

    second_app = create_app(settings)
    with TestClient(second_app):
        recovered = second_app.state.repository.get_by_id(record.id)
        tracked = second_app.state.library.resolve_relative_path(tracked_relative)
        assert recovered is not None and recovered.file_path == str(tracked_relative)
        assert tracked.read_bytes() == b"successful final"
        assert list(second_app.state.library.bank_dir.iterdir()) == [tracked]
        assert list(second_app.state.library.temp_dir.iterdir()) == []


def test_startup_removes_stale_pending_and_final_hardlinks_after_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path / "library")
    first_app = create_app(settings)
    with TestClient(first_app):
        repository = first_app.state.repository
        library = first_app.state.library
        record = repository.insert(
            VideoRecord(
                platform="youtube", platform_video_id="retry-links", source_url="https://example.test",
                canonical_url="https://example.test", title="Retry Links",
            )
        )
        record = repository.transition(record.id, "downloading")
        record = repository.transition(record.id, "processing")
        failed_job = library.temp_dir / "failed-links-job"
        failed_job.mkdir()
        failed_source = failed_job / "normalized.mp4"
        failed_source.write_bytes(b"failed links")
        filename = library.safe_filename(record.platform, record.platform_video_id, record.title)
        stale_final = library.bank_dir / filename
        original_unlink = Path.unlink

        def fail_hardlink_cleanup(path: Path, *args: object, **kwargs: object) -> None:
            if path.name.startswith(".pending-") or path == stale_final:
                raise OSError("simulated hardlink cleanup failure")
            original_unlink(path, *args, **kwargs)

        monkeypatch.setattr(Path, "unlink", fail_hardlink_cleanup)
        with pytest.raises(LibraryMoveRollbackError, match="rollback failed"):
            library.place_completed(
                failed_source,
                filename,
                record.platform,
                record.platform_video_id,
                record_id=record.id,
            )
        monkeypatch.setattr(Path, "unlink", original_unlink)
        pending = next(library.bank_dir.glob(".pending-*"))
        assert pending.samefile(stale_final)
        record = repository.transition(record.id, "failed")

        record = repository.transition(record.id, "checking")
        record = repository.transition(record.id, "downloading")
        record = repository.transition(record.id, "processing")
        successful_job = library.temp_dir / "successful-links-job"
        successful_job.mkdir()
        successful_source = successful_job / "normalized.mp4"
        successful_source.write_bytes(b"successful links")
        tracked_relative = library.place_completed(
            successful_source,
            filename,
            record.platform,
            record.platform_video_id,
            record_id=record.id,
        )
        repository.transition(record.id, "bank", file_path=str(tracked_relative))
        library.finish_placement(successful_job)

    assert len(list(library.bank_dir.iterdir())) == 3

    second_app = create_app(settings)
    with TestClient(second_app):
        recovered = second_app.state.repository.get_by_id(record.id)
        tracked = second_app.state.library.resolve_relative_path(tracked_relative)
        assert recovered is not None and recovered.file_path == str(tracked_relative)
        assert tracked.read_bytes() == b"successful links"
        assert list(second_app.state.library.bank_dir.iterdir()) == [tracked]
        assert list(second_app.state.library.temp_dir.iterdir()) == []
