import json
import os
from pathlib import Path
import sqlite3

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


def test_startup_removes_an_unjournaled_reservation_after_crash_before_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path / "library")
    first_app = create_app(settings)
    with TestClient(first_app):
        repository = first_app.state.repository
        library = first_app.state.library
        tracked = library.bank_dir / f"tracked__lvdl_{'f' * 32}.mp4"
        tracked.write_bytes(b"")
        repository.insert(
            VideoRecord(
                platform="youtube", platform_video_id="tracked-zero",
                source_url="https://tracked.test", canonical_url="https://tracked.test",
                title="Tracked Zero", status="bank",
                file_path=str(tracked.relative_to(library.root)),
            )
        )
        record = repository.insert(
            VideoRecord(
                platform="youtube", platform_video_id="crash-before-journal",
                source_url="https://example.test", canonical_url="https://example.test",
                title="Crash Before Journal",
            )
        )
        record = repository.transition(record.id, "downloading")
        record = repository.transition(record.id, "processing")
        job_dir = library.temp_dir / "crash-before-journal"
        job_dir.mkdir()
        source = job_dir / "normalized.mp4"
        source.write_bytes(b"attempt")

        def hard_exit_before_journal(*_: object) -> None:
            raise SystemExit("simulated hard exit before journal")

        monkeypatch.setattr(library, "_write_placement_journal", hard_exit_before_journal)
        with pytest.raises(SystemExit, match="before journal"):
            library.place_completed(
                source,
                library.safe_filename(record.platform, record.platform_video_id, record.title),
                record.platform,
                record.platform_video_id,
                record_id=record.id,
            )
        orphan = next(path for path in library.bank_dir.iterdir() if path != tracked)
        assert orphan.stat().st_size == 0
        assert not (job_dir / "placement.json").exists()

    second_app = create_app(settings)
    with TestClient(second_app):
        recovered = second_app.state.repository.get_by_id(record.id)
        assert recovered is not None and recovered.status == "failed"
        assert list(second_app.state.library.bank_dir.iterdir()) == [tracked]
        assert list(second_app.state.library.temp_dir.iterdir()) == []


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


def test_startup_never_touches_an_unrelated_deterministic_collision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = settings_for(tmp_path / "library")
    first_app = create_app(settings)
    with TestClient(first_app):
        repository = first_app.state.repository
        library = first_app.state.library
        unrelated = library.bank_dir / "youtube_collision_Unrelated.mp4"
        unrelated.write_bytes(b"user file")
        record = repository.insert(
            VideoRecord(
                platform="youtube", platform_video_id="collision", source_url="https://example.test",
                canonical_url="https://example.test", title="Unrelated",
            )
        )
        record = repository.transition(record.id, "downloading")
        record = repository.transition(record.id, "processing")
        job_dir = library.temp_dir / "collision-job"
        job_dir.mkdir()
        source = job_dir / "normalized.mp4"
        source.write_bytes(b"attempt")

        def crash_before_move(*_: object) -> None:
            raise OSError("simulated crash before move")

        monkeypatch.setattr(library, "_replace_reserved_source", crash_before_move)
        with pytest.raises(OSError, match="before move"):
            library.place_completed(
                source,
                library.safe_filename(record.platform, record.platform_video_id, record.title),
                record.platform,
                record.platform_video_id,
                record_id=record.id,
            )

    second_app = create_app(settings)
    with TestClient(second_app):
        assert unrelated.read_bytes() == b"user file"
        assert list(second_app.state.library.bank_dir.iterdir()) == [unrelated]
        assert list(second_app.state.library.temp_dir.iterdir()) == []


@pytest.mark.parametrize(
    ("token", "final_relative"),
    [
        ("not-a-uuid", Path("Bank/video__lvdl_not-a-uuid.mp4")),
        ("a" * 32, Path("Bank/video__lvdl_" + "b" * 32 + ".mp4")),
        ("a" * 32, Path("Bank/normal-video.mp4")),
        ("a" * 32, Path("Used/video__lvdl_" + "a" * 32 + ".mp4")),
    ],
)
def test_startup_rejects_invalid_attempt_ownership_without_mutating_final(
    tmp_path: Path, token: str, final_relative: Path
) -> None:
    settings = settings_for(tmp_path / "library")
    library = Library(settings.library_root)
    library.ensure_structure()
    job_dir = library.temp_dir / "invalid-journal"
    job_dir.mkdir()
    source = job_dir / "normalized.mp4"
    source.write_bytes(b"source")
    final = library.resolve_relative_path(final_relative)
    final.write_bytes(b"unrelated")
    journal = job_dir / "placement.json"
    journal.write_text(
        json.dumps(
            {
                "record_id": 1,
                "source_path": str(source.relative_to(library.root)),
                "final_path": str(final_relative),
                "placement_token": token,
                "source_identity": list(library._path_identity(source)),
                "reservation_identity": list(library._path_identity(final)),
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(LibraryInitializationError):
        with TestClient(create_app(settings)):
            pass

    assert final.read_bytes() == b"unrelated"
    assert journal.is_file()


def test_startup_rejects_legacy_pending_journal_without_mutating_bank(tmp_path: Path) -> None:
    settings = settings_for(tmp_path / "library")
    library = Library(settings.library_root)
    library.ensure_structure()
    job_dir = library.temp_dir / "legacy-journal"
    job_dir.mkdir()
    source = job_dir / "normalized.mp4"
    source.write_bytes(b"source")
    final = library.bank_dir / "unrelated.mp4"
    final.write_bytes(b"unrelated")
    journal = job_dir / "placement.json"
    journal.write_text(
        json.dumps(
            {
                "record_id": 1,
                "source_path": str(source.relative_to(library.root)),
                "pending_path": "Bank/.pending-1-old.mp4",
                "final_path": str(final.relative_to(library.root)),
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(LibraryInitializationError):
        with TestClient(create_app(settings)):
            pass

    assert final.read_bytes() == b"unrelated"
    assert journal.is_file()


def test_startup_rejects_an_attempt_final_symlink_without_touching_target(tmp_path: Path) -> None:
    settings = settings_for(tmp_path / "library")
    library = Library(settings.library_root)
    library.ensure_structure()
    token = "a" * 32
    job_dir = library.temp_dir / "linked-journal"
    job_dir.mkdir()
    source = job_dir / "normalized.mp4"
    source.write_bytes(b"source")
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"outside")
    final_relative = Path(f"Bank/video__lvdl_{token}.mp4")
    final_entry = library.root / final_relative
    try:
        final_entry.symlink_to(outside)
    except OSError as error:
        pytest.skip(f"symlinks are unavailable: {error}")
    journal = job_dir / "placement.json"
    journal.write_text(
        json.dumps(
            {
                "record_id": 1,
                "source_path": str(source.relative_to(library.root)),
                "final_path": str(final_relative),
                "placement_token": token,
                "source_identity": list(library._path_identity(source)),
                "reservation_identity": list(library._path_identity(final_entry)),
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(LibraryInitializationError):
        with TestClient(create_app(settings)):
            pass

    assert outside.read_bytes() == b"outside"
    assert final_entry.is_symlink()
    assert journal.is_file()


@pytest.mark.parametrize(
    ("attempt_status", "normalize_owner_path"),
    [("processing", False), ("bank", True)],
)
def test_startup_never_mutates_a_final_tracked_by_another_record(
    tmp_path: Path, attempt_status: str, normalize_owner_path: bool
) -> None:
    settings = settings_for(tmp_path / "library")
    first_app = create_app(settings)
    with TestClient(first_app):
        repository = first_app.state.repository
        library = first_app.state.library
        token = "b" * 32
        final_relative = Path(f"Bank/shared__lvdl_{token}.mp4")
        final = library.resolve_relative_path(final_relative)
        final.write_bytes(b"record b")
        owner_path = (
            Path("Bank") / ".." / "Bank" / final.name
            if normalize_owner_path
            else final_relative
        )
        owner = repository.insert(
            VideoRecord(
                platform="youtube", platform_video_id="owner", source_url="https://owner.test",
                canonical_url="https://owner.test", title="Owner", status="bank",
                file_path=str(owner_path),
            )
        )
        attempt = repository.insert(
            VideoRecord(
                platform="youtube", platform_video_id="attempt", source_url="https://attempt.test",
                canonical_url="https://attempt.test", title="Attempt", status=attempt_status,
                file_path=(
                    f"Bank/other__lvdl_{'a' * 32}.mp4"
                    if attempt_status == "bank"
                    else None
                ),
            )
        )
        job_dir = library.temp_dir / "cross-record-journal"
        job_dir.mkdir()
        source = job_dir / "normalized.mp4"
        source.write_bytes(b"attempt a")
        journal = job_dir / "placement.json"
        journal.write_text(
            json.dumps(
                {
                    "record_id": attempt.id,
                    "source_path": str(source.relative_to(library.root)),
                    "final_path": str(final_relative),
                    "placement_token": token,
                    "source_identity": list(library._path_identity(source)),
                    "reservation_identity": list(library._path_identity(final)),
                }
            ),
            encoding="utf-8",
        )

    second_app = create_app(settings)
    with pytest.raises(LibraryInitializationError, match="tracked by another video"):
        with TestClient(second_app):
            pass

    persisted_owner = second_app.state.repository.get_by_id(owner.id)
    assert persisted_owner is not None and persisted_owner.status == "bank"
    assert final.read_bytes() == b"record b"
    assert journal.is_file()


def test_startup_never_mutates_a_final_tracked_through_a_samefile_alias(
    tmp_path: Path,
) -> None:
    settings = settings_for(tmp_path / "library")
    first_app = create_app(settings)
    with TestClient(first_app):
        repository = first_app.state.repository
        library = first_app.state.library
        token = "c" * 32
        final_relative = Path(f"Bank/shared__lvdl_{token}.mp4")
        final = library.resolve_relative_path(final_relative)
        final.write_bytes(b"record b")
        owner_alias = library.bank_dir / "owner-alias.mp4"
        try:
            os.link(final, owner_alias)
        except OSError as error:
            pytest.skip(f"hard links are unavailable: {error}")
        owner = repository.insert(
            VideoRecord(
                platform="youtube", platform_video_id="owner-alias",
                source_url="https://owner.test", canonical_url="https://owner.test",
                title="Owner Alias", status="bank",
                file_path=str(owner_alias.relative_to(library.root)),
            )
        )
        attempt = repository.insert(
            VideoRecord(
                platform="youtube", platform_video_id="attempt-alias",
                source_url="https://attempt.test", canonical_url="https://attempt.test",
                title="Attempt Alias", status="processing",
            )
        )
        job_dir = library.temp_dir / "samefile-owner-journal"
        job_dir.mkdir()
        source = job_dir / "normalized.mp4"
        source.write_bytes(b"attempt a")
        journal = job_dir / "placement.json"
        journal.write_text(
            json.dumps(
                {
                    "record_id": attempt.id,
                    "source_path": str(source.relative_to(library.root)),
                    "final_path": str(final_relative),
                    "placement_token": token,
                    "source_identity": list(library._path_identity(source)),
                    "reservation_identity": list(library._path_identity(final)),
                }
            ),
            encoding="utf-8",
        )

    second_app = create_app(settings)
    with pytest.raises(LibraryInitializationError, match="tracked by another video"):
        with TestClient(second_app):
            pass

    persisted_owner = second_app.state.repository.get_by_id(owner.id)
    assert persisted_owner is not None and persisted_owner.status == "bank"
    assert final.read_bytes() == b"record b"
    assert owner_alias.samefile(final)
    assert journal.is_file()


def test_attempt_recovery_is_idempotent_after_journal_cleanup_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    job_dir = library.temp_dir / "interrupted-recovery"
    job_dir.mkdir()
    source = job_dir / "normalized.mp4"
    source.write_bytes(b"video")
    relative = library.place_completed(
        source, "youtube_id_Title.mp4", "youtube", "id", record_id=1
    )
    final = library.resolve_relative_path(relative)
    journal = job_dir / "placement.json"
    original_unlink = Path.unlink

    def fail_journal_cleanup(path: Path, *args: object, **kwargs: object) -> None:
        if path == journal:
            raise OSError("simulated journal cleanup failure")
        original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_journal_cleanup)
    with pytest.raises(OSError, match="journal cleanup"):
        library.recover_attempt_placements(
            lambda _: ("processing", None), lambda _: set()
        )

    assert source.read_bytes() == b"video"
    assert not final.exists()
    assert journal.is_file()

    monkeypatch.setattr(Path, "unlink", original_unlink)
    library.recover_attempt_placements(
        lambda _: ("processing", None), lambda _: set()
    )
    library.recover_attempt_placements(
        lambda _: ("processing", None), lambda _: set()
    )
    assert source.read_bytes() == b"video"
    assert not journal.exists()


def test_startup_cleans_attempt_final_when_source_and_final_are_samefile(tmp_path: Path) -> None:
    settings = settings_for(tmp_path / "library")
    first_app = create_app(settings)
    with TestClient(first_app):
        repository = first_app.state.repository
        library = first_app.state.library
        record = repository.insert(
            VideoRecord(
                platform="youtube", platform_video_id="hardlinks", source_url="https://example.test",
                canonical_url="https://example.test", title="Hardlinks",
            )
        )
        record = repository.transition(record.id, "downloading")
        record = repository.transition(record.id, "processing")
        job_dir = library.temp_dir / "hardlink-job"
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
        final = library.resolve_relative_path(relative)
        os.link(final, source)
        assert source.samefile(final)
        assert (job_dir / "placement.json").is_file()

    second_app = create_app(settings)
    with TestClient(second_app):
        recovered = second_app.state.repository.get_by_id(record.id)
        assert recovered is not None and recovered.status == "failed"
        assert list(second_app.state.library.bank_dir.iterdir()) == []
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
