import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest

from app.catalog import VideoCatalog
from app.database import Database, VideoRecord, VideoRepository
from app.downloader import MediaMetadata, MetadataExtractionError


def repository(tmp_path: Path) -> VideoRepository:
    database = Database(tmp_path / ".downloader" / "library.db")
    database.initialize()
    return VideoRepository(database)


def metadata(url: str) -> MediaMetadata:
    return MediaMetadata(
        platform="youtube",
        video_id="dQw4w9WgXcQ",
        source_url=url,
        canonical_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        title="Fresh title",
        uploader="Fresh uploader",
        duration_seconds=212.0,
        width=1920,
        height=1080,
        thumbnail_url="https://cdn.example/thumbnail.jpg",
    )


def catalog(repo: VideoRepository) -> VideoCatalog:
    return VideoCatalog(repo, metadata_extractor=metadata)


def stored_record(status: str = "checking") -> VideoRecord:
    return VideoRecord(
        platform="youtube",
        platform_video_id="dQw4w9WgXcQ",
        source_url="https://youtu.be/dQw4w9WgXcQ",
        canonical_url="https://youtu.be/dQw4w9WgXcQ",
        title="Old title",
        status=status,
        uploader="Old uploader",
    )


def test_prepare_inserts_a_checking_record_from_metadata(tmp_path: Path) -> None:
    repo = repository(tmp_path)

    result = catalog(repo).prepare("https://youtu.be/dQw4w9WgXcQ?feature=share")

    assert result.duplicate is False
    assert result.location == "new"
    assert result.record.status == "checking"
    assert result.record.title == "Fresh title"
    assert result.record.duration_seconds == 212.0
    assert result.metadata.video_id == result.record.platform_video_id


def test_inspect_known_direct_blocking_id_skips_extraction_and_does_not_mutate_db(
    tmp_path: Path,
) -> None:
    repo = repository(tmp_path)
    existing = repo.insert(stored_record("bank"))

    def forbidden(_: str) -> MediaMetadata:
        raise AssertionError("metadata extraction must not run for a known direct video id")

    result = VideoCatalog(repo, metadata_extractor=forbidden).inspect(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&utm_source=duplicate"
    )

    assert result.duplicate == existing
    assert result.location == "bank"
    assert result.metadata.video_id == existing.platform_video_id
    assert repo.get_by_id(existing.id) == existing
    assert repo.list_videos()[1] == 1


def test_inspect_unknown_direct_id_extracts_metadata_without_creating_a_record(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    extracted: list[str] = []

    def extract(url: str) -> MediaMetadata:
        extracted.append(url)
        return metadata(url)

    result = VideoCatalog(repo, metadata_extractor=extract).inspect(
        "https://youtu.be/dQw4w9WgXcQ?utm_source=new"
    )

    assert result.duplicate is None
    assert result.location is None
    assert extracted == ["https://youtu.be/dQw4w9WgXcQ"]
    assert repo.list_videos()[1] == 0


def test_inspect_short_link_extracts_metadata_without_creating_a_record(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    extracted: list[str] = []

    def extract(url: str) -> MediaMetadata:
        extracted.append(url)
        return replace(
            metadata(url),
            platform="tiktok",
            video_id="1234567890",
            canonical_url="https://www.tiktok.com/@creator/video/1234567890",
        )

    result = VideoCatalog(repo, metadata_extractor=extract).inspect(
        "https://vm.tiktok.com/ZMabc123/?utm_source=share"
    )

    assert result.duplicate is None
    assert extracted == ["https://vm.tiktok.com/ZMabc123"]
    assert repo.list_videos()[1] == 0


def test_inspect_confirmed_duplicate_extracts_fresh_metadata_without_mutating_db(
    tmp_path: Path,
) -> None:
    repo = repository(tmp_path)
    existing = repo.insert(stored_record("bank"))
    fresh = replace(metadata("https://youtu.be/dQw4w9WgXcQ"), download_info={"id": "fresh"})
    extracted: list[str] = []

    def extract(url: str) -> MediaMetadata:
        extracted.append(url)
        return fresh

    result = VideoCatalog(repo, metadata_extractor=extract).inspect(
        "https://youtu.be/dQw4w9WgXcQ", allow_duplicate=True
    )

    assert result.duplicate == existing
    assert result.location == "bank"
    assert result.metadata == fresh
    assert result.metadata.download_info == {"id": "fresh"}
    assert extracted == ["https://youtu.be/dQw4w9WgXcQ"]
    assert repo.get_by_id(existing.id) == existing


def test_inspect_platform_mismatch_does_not_create_a_record(tmp_path: Path) -> None:
    repo = repository(tmp_path)

    def wrong_platform(url: str) -> MediaMetadata:
        return replace(metadata(url), platform="tiktok", video_id="1234567890")

    with pytest.raises(MetadataExtractionError, match="different platform"):
        VideoCatalog(repo, metadata_extractor=wrong_platform).inspect("https://youtu.be/dQw4w9WgXcQ")

    assert repo.list_videos()[1] == 0


def test_reserve_first_metadata_creates_checking_copy_one(tmp_path: Path) -> None:
    repo = repository(tmp_path)

    result = catalog(repo).reserve(metadata("https://youtu.be/dQw4w9WgXcQ"), allow_duplicate=False)

    assert result.duplicate is False
    assert result.location == "new"
    assert result.record.status == "checking"
    assert result.record.copy_number == 1


def test_reserve_confirmed_duplicate_creates_next_checking_copy(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    bank = repo.insert(replace(stored_record("bank"), copy_number=1))

    result = catalog(repo).reserve(metadata("https://youtu.be/dQw4w9WgXcQ"), allow_duplicate=True)

    assert result.duplicate is False
    assert result.location == "copy"
    assert result.record.status == "checking"
    assert result.record.copy_number == 2
    assert repo.get_by_id(bank.id) == bank


def test_reserve_failed_record_retries_in_place_with_fresh_metadata(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    failed = repo.insert(
        replace(
            stored_record("failed"),
            progress_percent=40.0,
            error_code="network_error",
            error_message="Old failure",
            file_path="Bank/old.mp4",
            thumbnail_path=".downloader/thumbnails/old.jpg",
            file_size=1234,
        )
    )

    result = catalog(repo).reserve(metadata("https://youtu.be/dQw4w9WgXcQ"), allow_duplicate=False)

    assert result.duplicate is False
    assert result.location == "retry"
    assert result.record.id == failed.id
    assert result.record.status == "checking"
    assert result.record.title == "Fresh title"
    assert result.record.file_path is None
    assert result.record.thumbnail_path is None
    assert result.record.file_size is None
    assert result.record.error_code is None
    assert result.record.error_message is None
    assert result.record.progress_percent is None


def test_reserve_explicit_retry_id_retries_the_exact_older_failed_record(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    older = repo.insert(replace(stored_record("failed"), copy_number=1, title="Older failure"))
    newer = repo.insert(replace(stored_record("failed"), copy_number=2, title="Newer failure"))

    result = catalog(repo).reserve(
        metadata("https://youtu.be/dQw4w9WgXcQ"), allow_duplicate=False, retry_record_id=older.id
    )

    assert result.record.id == older.id
    assert result.location == "retry"
    assert result.record.status == "checking"
    assert repo.get_by_id(newer.id) == newer


def test_reserve_without_confirmation_returns_blocking_duplicate(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    existing = repo.insert(stored_record("bank"))

    result = catalog(repo).reserve(metadata("https://youtu.be/dQw4w9WgXcQ"), allow_duplicate=False)

    assert result.duplicate is True
    assert result.record == existing
    assert result.location == "bank"


@pytest.mark.parametrize("status", ["checking", "downloading", "processing", "bank", "used", "missing"])
def test_prepare_returns_existing_blocking_status_without_mutating_it(
    tmp_path: Path, status: str
) -> None:
    repo = repository(tmp_path)
    existing = repo.insert(stored_record(status))

    def forbidden(_: str) -> MediaMetadata:
        raise AssertionError("metadata extraction must not run for a known direct video id")

    result = VideoCatalog(repo, metadata_extractor=forbidden).prepare(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&utm_source=duplicate"
    )

    assert result.duplicate is True
    assert result.location == status
    assert result.record == existing
    assert result.metadata.video_id == existing.platform_video_id
    assert result.metadata.download_info is None
    assert repo.get_by_id(existing.id) == existing


def test_prepare_prefers_older_blocking_copy_over_newer_failed_copy(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    bank = repo.insert(replace(stored_record("bank"), copy_number=1))
    failed = repo.insert(replace(stored_record("failed"), copy_number=2, title="Failed copy"))

    def forbidden(_: str) -> MediaMetadata:
        raise AssertionError("metadata extraction must not run while a copy blocks duplicates")

    result = VideoCatalog(repo, metadata_extractor=forbidden).prepare(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&utm_source=duplicate"
    )

    assert result.duplicate is True
    assert result.location == "bank"
    assert result.record == bank
    assert repo.get_by_id(failed.id) == failed


def test_prepare_retries_failed_record_with_fresh_metadata_and_cleared_retry_fields(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    extracted: list[str] = []
    failed = repo.insert(
        replace(
            stored_record("failed"),
            progress_percent=40.0,
            error_code="network_error",
            error_message="Old failure",
            file_path="Bank/old.mp4",
            thumbnail_path=".downloader/thumbnails/old.jpg",
            file_size=1234,
        )
    )

    def extract(url: str) -> MediaMetadata:
        extracted.append(url)
        return metadata(url)

    result = VideoCatalog(repo, metadata_extractor=extract).prepare(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&utm_source=retry"
    )

    assert result.duplicate is False
    assert result.location == "retry"
    assert result.record.id == failed.id
    assert result.record.status == "checking"
    assert result.record.title == "Fresh title"
    assert result.record.uploader == "Fresh uploader"
    assert result.record.file_path is None
    assert result.record.thumbnail_path is None
    assert result.record.file_size is None
    assert result.record.error_code is None
    assert result.record.error_message is None
    assert result.record.progress_percent is None
    assert extracted == ["https://www.youtube.com/watch?v=dQw4w9WgXcQ"]


def test_prepare_extracts_metadata_for_an_unknown_direct_id(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    extracted: list[str] = []

    def extract(url: str) -> MediaMetadata:
        extracted.append(url)
        return metadata(url)

    result = VideoCatalog(repo, metadata_extractor=extract).prepare(
        "https://youtu.be/dQw4w9WgXcQ?utm_source=new"
    )

    assert result.duplicate is False
    assert extracted == ["https://youtu.be/dQw4w9WgXcQ"]


def test_prepare_extracts_metadata_for_a_short_url_without_an_id(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    extracted: list[str] = []

    def extract(url: str) -> MediaMetadata:
        extracted.append(url)
        return replace(
            metadata(url),
            platform="tiktok",
            video_id="1234567890",
            canonical_url="https://www.tiktok.com/@creator/video/1234567890",
        )

    result = VideoCatalog(repo, metadata_extractor=extract).prepare(
        "https://vm.tiktok.com/ZMabc123/?utm_source=share"
    )

    assert result.duplicate is False
    assert extracted == ["https://vm.tiktok.com/ZMabc123"]


def test_url_variants_with_one_extracted_id_reuse_the_same_record(tmp_path: Path) -> None:
    repo = repository(tmp_path)
    service = catalog(repo)

    first = service.prepare("https://www.youtube.com/shorts/dQw4w9WgXcQ")
    second = service.prepare("https://youtu.be/dQw4w9WgXcQ")

    assert first.duplicate is False
    assert second.duplicate is True
    assert second.record.id == first.record.id


def test_inspect_does_not_create_a_record_when_metadata_extraction_fails(tmp_path: Path) -> None:
    repo = repository(tmp_path)

    def broken(_: str) -> MediaMetadata:
        raise MetadataExtractionError("Video is unavailable")

    with pytest.raises(MetadataExtractionError, match="unavailable"):
        VideoCatalog(repo, metadata_extractor=broken).inspect("https://youtu.be/dQw4w9WgXcQ")

    assert repo.list_videos()[1] == 0


def test_prepare_rejects_metadata_from_a_different_platform_before_creating_a_record(
    tmp_path: Path,
) -> None:
    repo = repository(tmp_path)

    def wrong_platform(url: str) -> MediaMetadata:
        return replace(metadata(url), platform="tiktok", video_id="1234567890")

    with pytest.raises(MetadataExtractionError, match="different platform"):
        VideoCatalog(repo, metadata_extractor=wrong_platform).prepare(
            "https://youtu.be/dQw4w9WgXcQ"
        )

    assert repo.list_videos()[1] == 0


def test_concurrent_catalog_inserts_use_the_real_unique_winner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = Database(tmp_path / ".downloader" / "library.db")
    database.initialize()
    repositories = [VideoRepository(database), VideoRepository(database)]
    barrier_releases = 0

    def record_barrier_release() -> None:
        nonlocal barrier_releases
        barrier_releases += 1

    barrier = threading.Barrier(2, action=record_barrier_release)
    empty_lookup_counts: list[int] = []

    def synchronize_real_empty_lookup(repo: VideoRepository) -> None:
        original_get = repo.get_latest_blocking
        repository_index = len(empty_lookup_counts)
        empty_lookup_counts.append(0)

        def wait_after_real_empty_lookup(platform: str, video_id: str) -> VideoRecord | None:
            record = original_get(platform, video_id)
            if record is None:
                empty_lookup_counts[repository_index] += 1
                if empty_lookup_counts[repository_index] == 2:
                    barrier.wait(timeout=5)
            return record

        monkeypatch.setattr(repo, "get_latest_blocking", wait_after_real_empty_lookup)

    for repo in repositories:
        synchronize_real_empty_lookup(repo)

    services = [catalog(repo) for repo in repositories]
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(
            executor.map(lambda service: service.prepare("https://youtu.be/dQw4w9WgXcQ"), services)
        )

    assert sorted(result.duplicate for result in results) == [False, True]
    assert empty_lookup_counts == [2, 2]
    assert barrier_releases == 1
    assert VideoRepository(database).list_videos()[1] == 1
    moved_path = database.path.with_name("library-moved.db")
    database.path.replace(moved_path)
    moved_path.replace(database.path)


def test_concurrent_failed_retries_return_the_checking_winner_as_a_duplicate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = repository(tmp_path)
    repo.insert(stored_record("failed"))
    original_transition = repo.transition
    barrier = threading.Barrier(2)

    def synchronized_transition(*args: object, **kwargs: object) -> VideoRecord:
        barrier.wait(timeout=5)
        return original_transition(*args, **kwargs)

    monkeypatch.setattr(repo, "transition", synchronized_transition)
    service = catalog(repo)

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: service.prepare("https://youtu.be/dQw4w9WgXcQ"), range(2)))

    assert sorted(result.duplicate for result in results) == [False, True]
    assert {result.record.status for result in results} == {"checking"}
