from pathlib import Path
from dataclasses import replace
import json
import sqlite3
import subprocess
import threading
import time

import pytest

from app.catalog import VideoCatalog
from app.database import Database, VideoRecord, VideoRepository
from app.downloader import MediaDownloadError, MediaMetadata, MetadataExtractionError
from app.jobs import DownloadBusyError, DownloadManager, map_job_error
from app.library import Library
from app.media import MediaProcessingError, MediaProbe, MediaResult, normalize_media


def metadata(url: str = "https://youtu.be/abc123DEF45") -> MediaMetadata:
    return MediaMetadata(
        platform="youtube",
        video_id="abc123DEF45",
        source_url=url,
        canonical_url="https://www.youtube.com/watch?v=abc123DEF45",
        title="A title",
        uploader="Creator",
        duration_seconds=12.5,
        width=1920,
        height=1080,
        thumbnail_url="https://cdn.example/thumb.jpg",
    )


def services(tmp_path: Path, **manager_kwargs: object) -> tuple[Library, VideoRepository, DownloadManager]:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    database = Database(library.metadata_dir / "library.db")
    database.initialize()
    repository = VideoRepository(database)
    catalog = VideoCatalog(repository, metadata_extractor=metadata)
    manager = DownloadManager(repository, library, catalog=catalog, **manager_kwargs)
    return library, repository, manager


def wait_for(manager: DownloadManager, stage: str, timeout: float = 5) -> object:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = manager.get_snapshot()
        if snapshot is not None and snapshot.stage == stage:
            return snapshot
        time.sleep(0.01)
    raise AssertionError(f"job did not reach {stage}: {manager.get_snapshot()}")


def successful_downloader(calls: list[str]):
    def download(url: str, job_dir: Path, *, progress_hook: object, postprocessor_hook: object) -> Path:
        calls.append(url)
        source = job_dir / "source.mkv"
        source.write_bytes(b"source")
        progress_hook({"status": "downloading", "downloaded_bytes": 50, "total_bytes": 100, "speed": 25})
        progress_hook({"status": "finished", "downloaded_bytes": 100, "total_bytes": 100})
        postprocessor_hook({"status": "finished"})
        return source

    return download


def successful_normalizer(source: Path, output: Path) -> MediaResult:
    assert source.read_bytes() == b"source"
    output.write_bytes(b"normalized")
    return MediaResult(
        path=output,
        probe=MediaProbe("mov,mp4,m4a,3gp,3g2,mj2", "h264", 1280, 720, True, "aac"),
    )


def test_successful_new_download_reaches_bank_and_persists_relative_paths(tmp_path: Path) -> None:
    calls: list[str] = []

    def thumbnail(_: str, library: Library, platform: str, video_id: str) -> Path:
        path = Path(f".downloader/thumbnails/{platform}_{video_id}.jpg")
        library.resolve_relative_path(path).write_bytes(b"thumbnail")
        return path

    library, repository, manager = services(
        tmp_path,
        media_downloader=successful_downloader(calls),
        normalizer=successful_normalizer,
        thumbnail_fetcher=thumbnail,
    )
    try:
        initial = manager.start("https://youtu.be/abc123DEF45")
        completed = wait_for(manager, "completed")
    finally:
        manager.close()

    record = repository.get_by_id(completed.record_id)
    assert initial.stage == "checking"
    assert calls == ["https://www.youtube.com/watch?v=abc123DEF45"]
    assert record is not None
    assert record.status == "bank"
    assert record.progress_percent == 100
    assert record.file_path and not Path(record.file_path).is_absolute()
    assert record.thumbnail_path and not Path(record.thumbnail_path).is_absolute()
    assert library.resolve_relative_path(Path(record.file_path)).read_bytes() == b"normalized"
    assert record.file_size == len(b"normalized")
    assert (record.width, record.height) == (1280, 720)
    assert record.downloaded_at and record.downloaded_at.endswith("+00:00")
    assert record.error_code is None and record.error_message is None
    assert list(library.temp_dir.iterdir()) == []


def test_manager_passes_extracted_info_to_the_media_downloader(tmp_path: Path) -> None:
    raw_info = {"extractor": "youtube", "id": "abc123DEF45", "title": "A title"}

    def metadata_with_info(url: str) -> MediaMetadata:
        return replace(metadata(url), download_info=raw_info)

    def download(
        _: str,
        job_dir: Path,
        *,
        progress_hook: object,
        postprocessor_hook: object,
        info: dict[str, object],
    ) -> Path:
        assert info is raw_info
        source = job_dir / "source.mkv"
        source.write_bytes(b"source")
        return source

    library, repository, manager = services(
        tmp_path,
        media_downloader=download,
        normalizer=successful_normalizer,
    )
    manager.catalog = VideoCatalog(repository, metadata_extractor=metadata_with_info)
    try:
        manager.start("https://youtu.be/abc123DEF45")
        completed = wait_for(manager, "completed")
    finally:
        manager.close()

    assert repository.get_by_id(completed.record_id).status == "bank"  # type: ignore[union-attr]


def test_manager_consumes_cookie_state_for_the_default_downloader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cookie_state = (object(),)

    def download(
        _: str,
        job_dir: Path,
        *,
        cookies: tuple[object, ...],
        progress_hook: object,
        postprocessor_hook: object,
    ) -> Path:
        assert cookies is cookie_state
        source = job_dir / "source.mkv"
        source.write_bytes(b"source")
        return source

    monkeypatch.setattr("app.jobs._take_download_cookies", lambda _: cookie_state)
    monkeypatch.setattr("app.jobs._download_media", download)
    _, repository, manager = services(tmp_path, normalizer=successful_normalizer)
    try:
        manager.start("https://youtu.be/abc123DEF45")
        completed = wait_for(manager, "completed")
    finally:
        manager.close()

    assert repository.get_by_id(completed.record_id).status == "bank"  # type: ignore[union-attr]


def test_duplicate_skips_media_download(tmp_path: Path) -> None:
    calls: list[str] = []
    library, repository, manager = services(tmp_path, media_downloader=successful_downloader(calls))
    existing = repository.insert(
        VideoRecord(
            platform="youtube", platform_video_id="abc123DEF45", source_url="https://youtu.be/abc123DEF45",
            canonical_url="https://www.youtube.com/watch?v=abc123DEF45", title="Existing", status="bank",
            file_path="Bank/existing.mp4",
        )
    )
    try:
        manager.start("https://youtu.be/abc123DEF45")
        duplicate = wait_for(manager, "duplicate")
    finally:
        manager.close()

    assert calls == []
    assert duplicate.record_id == existing.id
    assert duplicate.location == "bank"
    assert repository.get_by_id(existing.id) == existing
    assert list(library.temp_dir.iterdir()) == []


def test_failed_record_is_retryable(tmp_path: Path) -> None:
    calls: list[str] = []
    _, repository, manager = services(
        tmp_path,
        media_downloader=successful_downloader(calls),
        normalizer=successful_normalizer,
    )
    failed = repository.insert(
        VideoRecord(
            platform="youtube", platform_video_id="abc123DEF45", source_url="https://youtu.be/abc123DEF45",
            canonical_url="https://www.youtube.com/watch?v=abc123DEF45", title="Failed", status="failed",
            error_code="network", error_message="Retry",
        )
    )
    try:
        manager.start("https://youtu.be/abc123DEF45")
        completed = wait_for(manager, "completed")
    finally:
        manager.close()

    assert completed.record_id == failed.id
    assert repository.get_by_id(failed.id).status == "bank"  # type: ignore[union-attr]


def test_manager_rejects_a_second_active_download_and_exposes_progress(tmp_path: Path) -> None:
    release = threading.Event()
    progressed = threading.Event()

    def blocking_download(_: str, job_dir: Path, *, progress_hook: object, postprocessor_hook: object) -> Path:
        source = job_dir / "source.mkv"
        source.write_bytes(b"source")
        progress_hook({"status": "downloading", "downloaded_bytes": 25, "total_bytes_estimate": 100, "speed": 12.5})
        progressed.set()
        assert release.wait(5)
        return source

    _, repository, manager = services(
        tmp_path,
        media_downloader=blocking_download,
        normalizer=successful_normalizer,
    )
    try:
        manager.start("https://youtu.be/abc123DEF45")
        assert progressed.wait(5)
        progress = manager.get_snapshot()
        with pytest.raises(DownloadBusyError):
            manager.start("https://youtu.be/other")
        record = repository.get_by_id(progress.record_id)
        release.set()
        wait_for(manager, "completed")
    finally:
        release.set()
        manager.close()

    assert progress.stage == "downloading"
    assert progress.progress_percent == 25
    assert progress.speed_bytes_per_second == 12.5
    assert progress.total_bytes == 100
    assert record is not None and record.progress_percent == 25


def test_progress_database_writes_are_throttled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    update_count = 0

    def noisy_download(_: str, job_dir: Path, *, progress_hook: object, postprocessor_hook: object) -> Path:
        source = job_dir / "source.mkv"
        source.write_bytes(b"source")
        for downloaded in (10, 20, 30, 100):
            progress_hook({"status": "finished" if downloaded == 100 else "downloading", "downloaded_bytes": downloaded, "total_bytes": 100})
        return source

    _, repository, manager = services(
        tmp_path,
        media_downloader=noisy_download,
        normalizer=successful_normalizer,
    )
    original_update = repository.update

    def counted_update(*args: object, **kwargs: object) -> VideoRecord:
        nonlocal update_count
        update_count += 1
        return original_update(*args, **kwargs)

    monkeypatch.setattr(repository, "update", counted_update)
    try:
        manager.start("https://youtu.be/abc123DEF45")
        wait_for(manager, "completed")
    finally:
        manager.close()

    assert update_count == 1


def test_download_failure_marks_record_failed_and_cleans_temp(tmp_path: Path) -> None:
    def broken_download(_: str, job_dir: Path, **__: object) -> Path:
        (job_dir / "video.part").write_bytes(b"partial")
        raise MediaDownloadError("Unable to download", cause=TimeoutError("network timeout"))

    library, repository, manager = services(tmp_path, media_downloader=broken_download)
    try:
        manager.start("https://youtu.be/abc123DEF45")
        failed = wait_for(manager, "failed")
    finally:
        manager.close()

    record = repository.get_by_id(failed.record_id)
    assert failed.error_code == "network"
    assert record is not None and record.status == "failed"
    assert record.error_code == "network"
    assert list(library.temp_dir.iterdir()) == []


def test_ffmpeg_failure_marks_record_failed(tmp_path: Path) -> None:
    def broken_normalizer(_: Path, __: Path) -> MediaResult:
        raise MediaProcessingError("FFmpeg could not normalize", cause=RuntimeError("codec"))

    _, repository, manager = services(
        tmp_path,
        media_downloader=successful_downloader([]),
        normalizer=broken_normalizer,
    )
    try:
        manager.start("https://youtu.be/abc123DEF45")
        failed = wait_for(manager, "failed")
    finally:
        manager.close()

    assert failed.error_code == "ffmpeg"
    assert repository.get_by_id(failed.record_id).status == "failed"  # type: ignore[union-attr]


def test_silent_media_fails_without_reaching_bank_and_can_be_retried(tmp_path: Path) -> None:
    silent_probe = json.dumps(
        {
            "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2"},
            "streams": [
                {
                    "codec_type": "video",
                    "codec_name": "h264",
                    "width": 1280,
                    "height": 720,
                    "pix_fmt": "yuv420p",
                    "bits_per_raw_sample": "8",
                }
            ],
        }
    )

    def silent_normalizer(source: Path, output: Path) -> MediaResult:
        def runner(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
            if args[0] == "ffprobe":
                return subprocess.CompletedProcess(args, 0, silent_probe, "")
            output.write_bytes(b"silent")
            return subprocess.CompletedProcess(args, 0, "", "")

        return normalize_media(source, output, runner=runner)

    library, repository, manager = services(
        tmp_path,
        media_downloader=successful_downloader([]),
        normalizer=silent_normalizer,
        thumbnail_fetcher=lambda *_: None,
    )
    try:
        manager.start("https://youtu.be/abc123DEF45")
        failed = wait_for(manager, "failed", timeout=0.5)

        record = repository.get_by_id(failed.record_id)
        assert failed.error_code == "ffmpeg"
        assert record is not None and record.status == "failed"
        assert list(library.bank_dir.iterdir()) == []
        assert list(library.temp_dir.iterdir()) == []

        manager.normalizer = successful_normalizer
        manager.start("https://youtu.be/abc123DEF45")
        completed = wait_for(manager, "completed")
    finally:
        manager.close()

    assert completed.record_id == failed.record_id
    assert repository.get_by_id(completed.record_id).status == "bank"  # type: ignore[union-attr]


def test_bank_file_is_rolled_back_when_final_database_transition_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, repository, manager = services(
        tmp_path,
        media_downloader=successful_downloader([]),
        normalizer=successful_normalizer,
        thumbnail_fetcher=lambda *_: None,
    )
    original_transition = repository.transition

    def fail_final_transition(video_id: int | None, target_status: str, **changes: object) -> VideoRecord:
        if target_status == "bank":
            raise sqlite3.OperationalError("simulated database failure")
        return original_transition(video_id, target_status, **changes)

    monkeypatch.setattr(repository, "transition", fail_final_transition)
    try:
        manager.start("https://youtu.be/abc123DEF45")
        failed = wait_for(manager, "failed")
    finally:
        manager.close()

    assert repository.get_by_id(failed.record_id).status == "failed"  # type: ignore[union-attr]
    assert list(library.bank_dir.iterdir()) == []
    assert list(library.temp_dir.iterdir()) == []


def test_committed_bank_transition_does_not_depend_on_a_second_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, repository, manager = services(
        tmp_path,
        media_downloader=successful_downloader([]),
        normalizer=successful_normalizer,
        thumbnail_fetcher=lambda *_: None,
    )
    original_get = repository.get_by_id

    def fail_bank_read(video_id: int | None) -> VideoRecord | None:
        record = original_get(video_id)
        if record is not None and record.status == "bank":
            raise sqlite3.OperationalError("simulated read-back failure")
        return record

    monkeypatch.setattr(repository, "get_by_id", fail_bank_read)
    try:
        manager.start("https://youtu.be/abc123DEF45")
        completed = wait_for(manager, "completed")
    finally:
        manager.close()

    record = original_get(completed.record_id)
    assert record is not None and record.status == "bank"
    assert record.file_path is not None
    assert library.resolve_relative_path(Path(record.file_path)).read_bytes() == b"normalized"


def test_journal_write_failure_leaves_no_bank_file_or_job_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, repository, manager = services(
        tmp_path,
        media_downloader=successful_downloader([]),
        normalizer=successful_normalizer,
        thumbnail_fetcher=lambda *_: None,
    )
    def fail_journal_write(*_: object, **__: object) -> None:
        raise OSError("simulated journal write failure")

    monkeypatch.setattr(library, "_write_placement_journal", fail_journal_write)
    try:
        manager.start("https://youtu.be/abc123DEF45")
        failed = wait_for(manager, "failed")
    finally:
        manager.close()

    assert repository.get_by_id(failed.record_id).status == "failed"  # type: ignore[union-attr]
    assert list(library.bank_dir.iterdir()) == []
    assert list(library.temp_dir.iterdir()) == []


def test_database_and_rollback_failure_keeps_attempt_owned_file_and_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, repository, manager = services(
        tmp_path,
        media_downloader=successful_downloader([]),
        normalizer=successful_normalizer,
        thumbnail_fetcher=lambda *_: None,
    )
    original_transition = repository.transition

    def fail_bank_transition(
        video_id: int | None, target_status: str, **changes: object
    ) -> VideoRecord:
        if target_status == "bank":
            raise sqlite3.OperationalError("simulated database failure")
        return original_transition(video_id, target_status, **changes)

    def fail_rollback(_: Path, __: Path) -> None:
        raise OSError("simulated rollback failure")

    monkeypatch.setattr(repository, "transition", fail_bank_transition)
    monkeypatch.setattr(library, "return_completed_to_temp", fail_rollback)
    try:
        manager.start("https://youtu.be/abc123DEF45")
        failed = wait_for(manager, "failed")
    finally:
        manager.close()

    assert repository.get_by_id(failed.record_id).status == "failed"  # type: ignore[union-attr]
    job_dirs = list(library.temp_dir.iterdir())
    assert len(job_dirs) == 1
    assert (job_dirs[0] / "placement.json").is_file()
    bank_files = list(library.bank_dir.iterdir())
    assert len(bank_files) == 1
    assert "__lvdl_" in bank_files[0].name


def test_committed_cleanup_failure_keeps_journal_for_startup_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, repository, manager = services(
        tmp_path,
        media_downloader=successful_downloader([]),
        normalizer=successful_normalizer,
        thumbnail_fetcher=lambda *_: None,
    )
    original_finish = library.finish_placement

    def fail_cleanup(_: Path) -> None:
        raise OSError("simulated journal cleanup failure")

    monkeypatch.setattr(library, "finish_placement", fail_cleanup)
    try:
        manager.start("https://youtu.be/abc123DEF45")
        completed = wait_for(manager, "completed")
    finally:
        manager.close()

    record = repository.get_by_id(completed.record_id)
    assert record is not None and record.status == "bank" and record.file_path is not None
    assert record.id is not None
    job_dirs = list(library.temp_dir.iterdir())
    assert len(job_dirs) == 1
    assert (job_dirs[0] / "placement.json").is_file()

    monkeypatch.setattr(library, "finish_placement", original_finish)
    library.recover_attempt_placements(
        lambda _: (record.status, record.file_path), lambda _: {record.id}
    )
    library.clear_temp()
    final = library.resolve_relative_path(Path(record.file_path))
    assert final.read_bytes() == b"normalized"
    assert list(library.bank_dir.iterdir()) == [final]
    assert list(library.temp_dir.iterdir()) == []


def test_thumbnail_failure_is_nonfatal(tmp_path: Path) -> None:
    def broken_thumbnail(*_: object) -> Path:
        raise TimeoutError("thumbnail offline")

    _, repository, manager = services(
        tmp_path,
        media_downloader=successful_downloader([]),
        normalizer=successful_normalizer,
        thumbnail_fetcher=broken_thumbnail,
    )
    try:
        manager.start("https://youtu.be/abc123DEF45")
        completed = wait_for(manager, "completed")
    finally:
        manager.close()

    record = repository.get_by_id(completed.record_id)
    assert record is not None and record.thumbnail_path is None


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (MetadataExtractionError("Unsupported URL"), "unsupported"),
        (MediaDownloadError("Private video; log in required"), "login_required"),
        (MediaDownloadError("Not available in your country"), "geo_restricted"),
        (MediaDownloadError("Age-restricted video"), "age_restricted"),
        (MediaDownloadError("Video unavailable"), "unavailable"),
        (MediaDownloadError("download", cause=TimeoutError("timed out")), "network"),
        (MediaDownloadError("Unable to download webpage", cause=TimeoutError("timed out")), "network"),
        (OSError(28, "No space left on device"), "disk_full"),
        (MediaProcessingError("ffmpeg"), "ffmpeg"),
        (RuntimeError("unexpected"), "general"),
    ],
)
def test_error_mapping_is_stable_and_preserves_cause(error: Exception, code: str) -> None:
    mapped = map_job_error(error)

    assert mapped.error_code == code
    assert mapped.cause is error
    assert "Traceback" not in mapped.error_message


def test_close_waits_for_worker_and_prevents_new_jobs(tmp_path: Path) -> None:
    _, _, manager = services(
        tmp_path,
        media_downloader=successful_downloader([]),
        normalizer=successful_normalizer,
    )
    manager.start("https://youtu.be/abc123DEF45")
    manager.close()

    assert manager.get_snapshot().stage == "completed"  # type: ignore[union-attr]
    with pytest.raises(RuntimeError, match="closed"):
        manager.start("https://youtu.be/abc123DEF45")
