import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

import app.database as database_module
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


def create_legacy_database(database_path: Path) -> None:
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database_path)
    try:
        connection.executescript(
            """
            CREATE TABLE videos (
                id INTEGER PRIMARY KEY,
                platform TEXT NOT NULL,
                platform_video_id TEXT NOT NULL,
                source_url TEXT NOT NULL,
                canonical_url TEXT NOT NULL,
                title TEXT NOT NULL,
                uploader TEXT,
                duration_seconds REAL,
                width INTEGER,
                height INTEGER,
                file_size INTEGER,
                thumbnail_path TEXT,
                file_path TEXT,
                status TEXT NOT NULL CHECK (status IN (
                    'checking', 'downloading', 'processing', 'bank', 'used', 'missing', 'failed'
                )),
                progress_percent REAL,
                error_code TEXT,
                error_message TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                downloaded_at TEXT,
                used_at TEXT,
                UNIQUE(platform, platform_video_id)
            );
            CREATE INDEX idx_videos_status_updated_at
                ON videos(status, updated_at DESC);
            CREATE INDEX idx_videos_platform_updated_at
                ON videos(platform, updated_at DESC);
            """
        )
        connection.execute(
            """
            INSERT INTO videos (
                id, platform, platform_video_id, source_url, canonical_url, title, uploader,
                duration_seconds, width, height, file_size, thumbnail_path, file_path, status,
                progress_percent, error_code, error_message, created_at, updated_at,
                downloaded_at, used_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                42,
                "youtube",
                "legacy-video",
                "https://youtube.example/watch?v=legacy-video&feature=share",
                "https://youtube.example/watch?v=legacy-video",
                "Legacy title",
                "Legacy uploader",
                91.5,
                1920,
                1080,
                123456,
                ".downloader/thumbnails/legacy.jpg",
                "Bank/legacy.mp4",
                "used",
                100.0,
                "legacy_note",
                "Preserved message",
                "2026-01-01T00:00:00+00:00",
                "2026-01-03T00:00:00+00:00",
                "2026-01-02T00:00:00+00:00",
                "2026-01-03T00:00:00+00:00",
            ),
        )
        connection.commit()
    finally:
        connection.close()


def test_initialize_creates_copy_aware_schema_and_unique_source_copy_key(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    first = repo.insert(video(copy_number=1))
    second = repo.insert(video(copy_number=2, title="Second copy"))

    connection = sqlite3.connect(tmp_path / ".downloader" / "library.db")
    try:
        columns = {row[1]: row for row in connection.execute("PRAGMA table_info(videos)")}
    finally:
        connection.close()

    assert first.copy_number == 1
    assert second.copy_number == 2
    assert columns["copy_number"][3] == 1
    assert columns["copy_number"][4] == "1"
    with pytest.raises(sqlite3.IntegrityError):
        repo.insert(video(copy_number=2, title="Duplicate second copy"))


def test_initialize_migrates_legacy_rows_without_losing_data(tmp_path: Path) -> None:
    database_path = tmp_path / ".downloader" / "library.db"
    create_legacy_database(database_path)

    database = Database(database_path)
    database.initialize()

    migrated = VideoRepository(database).get_by_id(42)
    assert migrated == VideoRecord(
        id=42,
        platform="youtube",
        platform_video_id="legacy-video",
        source_url="https://youtube.example/watch?v=legacy-video&feature=share",
        canonical_url="https://youtube.example/watch?v=legacy-video",
        title="Legacy title",
        uploader="Legacy uploader",
        duration_seconds=91.5,
        width=1920,
        height=1080,
        file_size=123456,
        thumbnail_path=".downloader/thumbnails/legacy.jpg",
        file_path="Bank/legacy.mp4",
        status="used",
        progress_percent=100.0,
        error_code="legacy_note",
        error_message="Preserved message",
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-01-03T00:00:00+00:00",
        downloaded_at="2026-01-02T00:00:00+00:00",
        used_at="2026-01-03T00:00:00+00:00",
        copy_number=1,
    )


def test_initialize_is_idempotent_for_copy_aware_database(tmp_path: Path) -> None:
    database_path = tmp_path / ".downloader" / "library.db"
    database = Database(database_path)
    database.initialize()
    repo = VideoRepository(database)
    first = repo.insert(video(copy_number=1))
    second = repo.insert(video(copy_number=2, title="Second copy"))

    database.initialize()

    assert repo.get_by_id(first.id) == first
    assert repo.get_by_id(second.id) == second
    with database.connection() as connection:
        indexes = {
            row["name"] for row in connection.execute("PRAGMA index_list(videos)").fetchall()
        }
    assert {"idx_videos_status_updated_at", "idx_videos_platform_updated_at"} <= indexes


def test_initialize_rolls_back_a_failed_legacy_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database_path = tmp_path / ".downloader" / "library.db"
    create_legacy_database(database_path)

    def fail_after_schema_changes(connection: sqlite3.Connection) -> None:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {"videos", "videos_legacy"} <= tables
        raise RuntimeError("injected migration failure")

    monkeypatch.setattr(
        database_module, "_copy_legacy_videos", fail_after_schema_changes, raising=False
    )

    with pytest.raises(RuntimeError, match="injected migration failure"):
        Database(database_path).initialize()

    connection = sqlite3.connect(database_path)
    try:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(videos)")}
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        preserved = connection.execute(
            "SELECT id, title FROM videos WHERE platform_video_id = 'legacy-video'"
        ).fetchone()
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO videos (
                    platform, platform_video_id, source_url, canonical_url, title, status,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "youtube",
                    "legacy-video",
                    "https://youtube.example/duplicate",
                    "https://youtube.example/duplicate",
                    "Duplicate",
                    "checking",
                    "2026-02-01T00:00:00+00:00",
                    "2026-02-01T00:00:00+00:00",
                ),
            )
    finally:
        connection.close()

    assert "copy_number" not in columns
    assert "videos_legacy" not in tables
    assert preserved == (42, "Legacy title")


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


def test_concurrent_first_reservations_create_one_row_and_one_duplicate(tmp_path: Path) -> None:
    database_path = tmp_path / ".downloader" / "library.db"
    Database(database_path).initialize()
    repositories = [
        VideoRepository(Database(database_path)),
        VideoRepository(Database(database_path)),
    ]
    barrier = Barrier(2)

    def reserve(repo: VideoRepository) -> tuple[VideoRecord, bool, str]:
        barrier.wait()
        return repo.reserve_download(video(), allow_duplicate=False)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(reserve, repositories))

    assert sorted(duplicate for _, duplicate, _ in results) == [False, True]
    assert len({record.id for record, _, _ in results}) == 1
    assert {location for _, duplicate, location in results if duplicate} == {"checking"}
    assert VideoRepository(Database(database_path)).list_videos()[1] == 1

    moved_path = database_path.with_name("reserved-library-moved.db")
    database_path.replace(moved_path)
    moved_path.replace(database_path)
    assert not database_path.with_name("library.db-wal").exists()


def test_confirmed_duplicate_allocates_after_failed_copy_instead_of_reusing_it(
    tmp_path: Path,
) -> None:
    repo = repository(tmp_path)
    bank = repo.insert(video(copy_number=1))
    bank = repo.transition(bank.id, "downloading")
    bank = repo.transition(bank.id, "processing")
    bank = repo.transition(bank.id, "bank")
    failed = repo.insert(video(copy_number=2, status="failed", title="Failed second copy"))

    reserved, duplicate, location = repo.reserve_download(video(), allow_duplicate=True)

    assert bank.status == "bank"
    assert reserved.id not in {bank.id, failed.id}
    assert reserved.copy_number == 3
    assert reserved.status == "checking"
    assert duplicate is False
    assert location == "copy"
    assert repo.get_by_id(failed.id) == failed


def test_retry_record_id_selects_the_exact_older_failed_copy(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    older = repo.insert(video(copy_number=1, status="failed", title="Older failure"))
    newer = repo.insert(video(copy_number=2, status="failed", title="Newer failure"))

    reserved, duplicate, location = repo.reserve_download(
        video(), allow_duplicate=False, retry_record_id=older.id
    )

    assert reserved == older
    assert duplicate is False
    assert location == "retry"
    assert repo.get_by_id(newer.id) == newer


@pytest.mark.parametrize("case", ["missing", "wrong_source", "non_failed"])
def test_retry_record_id_rejects_invalid_targets(tmp_path: Path, case: str) -> None:
    repo = repository(tmp_path)
    if case == "missing":
        retry_record_id = 999
    elif case == "wrong_source":
        retry_record_id = repo.insert(
            video(platform_video_id="other-video", status="failed")
        ).id
    else:
        retry_record_id = repo.insert(video(status="checking")).id

    with pytest.raises(
        ValueError, match="^retry_record_id must reference a failed record for the same source$"
    ):
        repo.reserve_download(
            video(), allow_duplicate=False, retry_record_id=retry_record_id
        )


def test_reservation_reuses_latest_failed_copy_when_nothing_blocks(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    repo.insert(video(copy_number=1, status="failed", title="Older failure"))
    latest = repo.insert(video(copy_number=2, status="failed", title="Latest failure"))

    reserved, duplicate, location = repo.reserve_download(video(), allow_duplicate=False)

    assert reserved == latest
    assert duplicate is False
    assert location == "retry"
    assert repo.list_videos()[1] == 2


def test_source_lookups_select_newest_overall_and_newest_blocking_copies(
    tmp_path: Path,
) -> None:
    repo = repository(tmp_path)
    repo.insert(video(copy_number=1, status="checking", title="First"))
    blocking = repo.insert(video(copy_number=2, status="bank", title="Newest blocking"))
    latest = repo.insert(video(copy_number=3, status="failed", title="Newest overall"))

    assert repo.get_by_platform_video_id("youtube", "video-1") == latest
    assert repo.get_latest_blocking("youtube", "video-1") == blocking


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
