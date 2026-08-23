import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.database import Database, VideoRecord, VideoRepository


def video(**changes: object) -> VideoRecord:
    values: dict[str, object] = {
        "platform": "youtube",
        "platform_video_id": "video-1",
        "source_url": "https://youtube.example/watch?v=video-1",
        "canonical_url": "https://youtube.example/watch?v=video-1",
        "title": "First video",
        "status": "checking",
    }
    values.update(changes)
    return VideoRecord(**values)  # type: ignore[arg-type]


def repository(tmp_path: Path) -> VideoRepository:
    database = Database(tmp_path / ".downloader" / "library.db")
    database.initialize()
    return VideoRepository(database)


def test_initialize_creates_the_videos_schema_and_unique_platform_video_key(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    stored = repo.insert(video())

    connection = sqlite3.connect(tmp_path / ".downloader" / "library.db")
    columns = {row[1] for row in connection.execute("PRAGMA table_info(videos)")}
    connection.close()

    assert stored.id is not None
    assert {"id", "platform", "platform_video_id", "status", "updated_at"} <= columns
    with pytest.raises(sqlite3.IntegrityError):
        repo.insert(video(title="Duplicate"))


def test_records_persist_across_database_and_repository_recreation(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    stored = repo.insert(video(title="Persistent"))

    recreated_database = Database(tmp_path / ".downloader" / "library.db")
    recreated_database.initialize()
    found = VideoRepository(recreated_database).get_by_platform_video_id("youtube", "video-1")

    assert found is not None
    assert found.id == stored.id
    assert found.title == "Persistent"


def test_concurrent_operations_release_windows_database_handles(tmp_path: Path) -> None:
    database_path = tmp_path / ".downloader" / "library.db"
    database = Database(database_path)
    database.initialize()
    repositories = [VideoRepository(database), VideoRepository(database)]

    with ThreadPoolExecutor(max_workers=8) as executor:
        list(
            executor.map(
                lambda number: repositories[number % 2].insert(
                    video(platform_video_id=f"video-{number}")
                ),
                range(8),
            )
        )

    with database.connection() as connection:
        assert connection.execute("SELECT COUNT(*) FROM videos").fetchone()[0] == 8

    moved_path = database_path.with_name("library-moved.db")
    database_path.replace(moved_path)
    moved_path.replace(database_path)
    assert not database_path.with_name("library.db-wal").exists()
    assert VideoRepository(database).list_videos()[1] == 8


def test_update_changes_metadata_progress_error_and_file_paths(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    stored = repo.insert(video())

    updated = repo.update(
        stored.id,
        title="Updated title",
        uploader="Uploader",
        progress_percent=42.5,
        error_code="network_error",
        error_message="Connection dropped",
        file_path="Bank/video.mp4",
        thumbnail_path=".downloader/thumbnails/video.jpg",
    )

    assert updated.title == "Updated title"
    assert updated.uploader == "Uploader"
    assert updated.status == "checking"
    assert updated.progress_percent == 42.5
    assert updated.error_code == "network_error"
    assert updated.error_message == "Connection dropped"
    assert updated.file_path == "Bank/video.mp4"
    assert updated.thumbnail_path == ".downloader/thumbnails/video.jpg"


def test_list_filters_searches_and_paginates_with_a_total_count(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    repo.insert(video(platform_video_id="1", title="Ocean walk", uploader="Alice", status="bank"))
    repo.insert(video(platform_video_id="2", title="City lights", uploader="Bob", status="used"))
    repo.insert(video(platform="tiktok", platform_video_id="3", title="Ocean waves", uploader="Cara", status="bank"))

    records, total = repo.list_videos(status="bank", search="ocean", page=1, page_size=1)
    second_page, _ = repo.list_videos(status="bank", search="ocean", page=2, page_size=1)
    tiktok_records, tiktok_total = repo.list_videos(platform="tiktok", page=1, page_size=10)

    assert total == 2
    assert len(records) == 1
    assert len(second_page) == 1
    assert records[0].id != second_page[0].id
    assert tiktok_total == 1
    assert tiktok_records[0].platform_video_id == "3"


def test_recover_interrupted_records_marks_only_incomplete_work_as_failed(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    interrupted = [
        repo.insert(video(platform_video_id="checking", status="checking")),
        repo.insert(video(platform_video_id="downloading", status="downloading")),
        repo.insert(video(platform_video_id="processing", status="processing")),
    ]
    preserved = [
        repo.insert(video(platform_video_id="bank", status="bank")),
        repo.insert(video(platform_video_id="used", status="used")),
        repo.insert(video(platform_video_id="missing", status="missing")),
    ]

    assert repo.recover_interrupted() == 3
    for record in interrupted:
        recovered = repo.get_by_id(record.id)
        assert recovered is not None
        assert recovered.status == "failed"
        assert "interrupted" in (recovered.error_message or "").lower()
    for record in preserved:
        assert repo.get_by_id(record.id).status == record.status  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("source_status", "target_status"),
    [
        ("checking", "downloading"),
        ("checking", "failed"),
        ("downloading", "processing"),
        ("downloading", "failed"),
        ("processing", "bank"),
        ("processing", "failed"),
        ("bank", "used"),
        ("bank", "missing"),
        ("used", "bank"),
        ("used", "missing"),
        ("failed", "checking"),
    ],
)
def test_transition_allows_each_supported_status_change(
    tmp_path: Path, source_status: str, target_status: str
) -> None:
    repo = repository(tmp_path)
    record = repo.insert(video(status=source_status))

    transitioned = repo.transition(record.id, target_status)

    assert transitioned.status == target_status


@pytest.mark.parametrize(
    ("source_status", "target_status"),
    [("checking", "bank"), ("bank", "processing"), ("missing", "bank")],
)
def test_transition_rejects_illegal_status_changes(
    tmp_path: Path, source_status: str, target_status: str
) -> None:
    repo = repository(tmp_path)
    record = repo.insert(video(status=source_status))

    with pytest.raises(ValueError, match="not allowed"):
        repo.transition(record.id, target_status)


def test_transition_rejects_an_unknown_target_status(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    record = repo.insert(video())

    with pytest.raises(ValueError, match="Unknown target status"):
        repo.transition(record.id, "unknown")


def test_update_rejects_status_changes(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    record = repo.insert(video())

    with pytest.raises(ValueError, match="cannot be updated"):
        repo.update(record.id, status="failed")


def test_retry_transition_clears_failed_download_state(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    record = repo.insert(
        video(
            status="failed",
            progress_percent=73,
            error_code="network_error",
            error_message="Connection dropped",
            file_path="Bank/video.mp4",
            thumbnail_path=".downloader/thumbnails/video.jpg",
            file_size=1234,
            downloaded_at="2026-01-01T00:00:00+00:00",
            used_at="2026-01-02T00:00:00+00:00",
        )
    )

    retried = repo.transition(record.id, "checking")

    assert retried.status == "checking"
    assert retried.progress_percent is None
    assert retried.error_code is None
    assert retried.error_message is None
    assert retried.file_path is None
    assert retried.thumbnail_path is None
    assert retried.file_size is None
    assert retried.downloaded_at is None
    assert retried.used_at is None


@pytest.mark.parametrize(
    "status", ["checking", "downloading", "processing", "bank", "used", "missing", "failed"],
)
def test_only_failed_records_are_retryable_and_all_other_statuses_block_duplicates(
    tmp_path: Path, status: str
) -> None:
    repo = repository(tmp_path)
    record = repo.insert(video(status=status))

    assert repo.is_retryable(record) is (status == "failed")
    assert repo.blocks_duplicate(record) is (status != "failed")
