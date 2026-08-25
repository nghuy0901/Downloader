from dataclasses import replace
import sqlite3
from pathlib import Path
import shutil
import threading
import time

import pytest

from app.catalog import VideoCatalog
from app.database import Database, VideoRecord, VideoRepository
from app.downloader import (
    MediaDownloadError,
    MediaMetadata,
    MetadataExtractionError,
    PlaylistNotSupportedError,
    SingleVideoNotSupportedError,
)
from app.jobs import (
    DownloadBusyError,
    DownloadManager,
    PreviewExpiredError,
    PreviewInvalidStateError,
    PreviewNotFoundError,
    map_job_error,
)
from app.library import Library
from app.media import Framing, MediaProcessingError, MediaProbe, MediaResult


URL = "https://youtu.be/abc123DEF45"
CANONICAL_URL = "https://www.youtube.com/watch?v=abc123DEF45"
PROBE = MediaProbe("mov,mp4,m4a,3gp,3g2,mj2", "h264", 1280, 720, True, "aac")


def metadata(url: str = URL) -> MediaMetadata:
    return MediaMetadata(
        platform="youtube",
        video_id="abc123DEF45",
        source_url=url,
        canonical_url=CANONICAL_URL,
        title="A title",
        uploader="Creator",
        duration_seconds=12.5,
        width=1920,
        height=1080,
        thumbnail_url="https://cdn.example/thumb.jpg",
    )


def services(tmp_path: Path, **kwargs: object) -> tuple[Library, VideoRepository, DownloadManager]:
    library = Library(tmp_path / "library")
    library.ensure_structure()
    database = Database(library.metadata_dir / "library.db")
    database.initialize()
    repository = VideoRepository(database)
    manager = DownloadManager(
        repository,
        library,
        catalog=VideoCatalog(repository, metadata_extractor=metadata),
        **kwargs,
    )
    return library, repository, manager


def wait_for(manager: DownloadManager, preview_id: str, stage: str, timeout: float = 5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        snapshot = manager.status(preview_id)
        if snapshot.stage == stage:
            return snapshot
        time.sleep(0.01)
    raise AssertionError(f"preview did not reach {stage}: {manager.status(preview_id)}")


def downloader(calls: list[str]):
    def download(url: str, job_dir: Path, *, progress_hook: object, postprocessor_hook: object, **_: object) -> Path:
        calls.append(url)
        source = job_dir / "source.mkv"
        source.write_bytes(b"source")
        progress_hook({"downloaded_bytes": 25, "total_bytes_estimate": 100, "speed": 12.5})
        progress_hook({"downloaded_bytes": 100, "total_bytes": 100})
        postprocessor_hook({"status": "finished"})
        return source

    return download


def normalize(source: Path, output: Path) -> MediaResult:
    assert source.read_bytes() == b"source"
    assert output.name == "preview.mp4"
    output.write_bytes(b"preview")
    return MediaResult(output, PROBE)


def renderer(calls: list[Framing]):
    def render(source: Path, output: Path, framing: Framing) -> MediaResult:
        assert source.name == "preview.mp4" and source.read_bytes() == b"preview"
        calls.append(framing)
        output.write_bytes(b"final")
        return MediaResult(output, PROBE)

    return render


def ready(manager: DownloadManager, *, allow_duplicate: bool = False):
    initial = manager.prepare(URL, allow_duplicate=allow_duplicate)
    assert initial.stage == "checking" and initial.preview_id
    return wait_for(manager, initial.preview_id, "preview_ready")


def completed(manager: DownloadManager, preview_id: str, framing: Framing = Framing()):
    assert manager.finalize(preview_id, framing).stage == "processing"
    return wait_for(manager, preview_id, "completed")


def test_prepare_creates_preview_without_database_record(tmp_path: Path) -> None:
    calls: list[str] = []
    library, repository, manager = services(
        tmp_path, media_downloader=downloader(calls), normalizer=normalize
    )
    try:
        snapshot = ready(manager)
        preview = manager.preview_path(snapshot.preview_id)
        assert preview.read_bytes() == b"preview"
        assert preview == library.temp_dir / snapshot.preview_id / "preview.mp4"
        assert repository.list_videos()[1] == 0
    finally:
        manager.close()

    assert calls == [CANONICAL_URL]
    assert snapshot.record_id is None
    assert snapshot.title == "A title"
    assert (snapshot.width, snapshot.height) == (1280, 720)
    assert snapshot.progress_percent == 100


def test_legacy_start_auto_finalizes_and_allows_next_download(tmp_path: Path) -> None:
    second_url = "https://youtu.be/xyz987ABCDE"
    calls: list[str] = []
    reserve_started = threading.Event()
    reserve_release = threading.Event()
    library, repository, manager = services(
        tmp_path,
        media_downloader=downloader(calls),
        normalizer=normalize,
        renderer=renderer([]),
        thumbnail_fetcher=lambda *_: None,
    )

    def extract(url: str) -> MediaMetadata:
        if "xyz987ABCDE" in url:
            return replace(
                metadata(url),
                video_id="xyz987ABCDE",
                canonical_url="https://www.youtube.com/watch?v=xyz987ABCDE",
                title="Second title",
            )
        return metadata(url)

    manager.catalog = VideoCatalog(repository, metadata_extractor=extract)
    original_reserve = manager.catalog.reserve
    reserve_count = 0

    def block_first_reserve(*args: object, **kwargs: object):
        nonlocal reserve_count
        reserve_count += 1
        if reserve_count == 1:
            reserve_started.set()
            assert reserve_release.wait(5)
        return original_reserve(*args, **kwargs)

    manager.catalog.reserve = block_first_reserve  # type: ignore[method-assign]
    try:
        first = manager.start(URL)
        assert reserve_started.wait(5)
        assert manager.status(first.preview_id).stage in {
            "checking",
            "downloading",
            "processing",
        }
        reserve_release.set()
        first_done = wait_for(manager, first.preview_id, "completed")
        second = manager.start(second_url)
        second_done = wait_for(manager, second.preview_id, "completed")
    finally:
        reserve_release.set()
        manager.close()

    assert first_done.record_id != second_done.record_id
    assert calls == [
        CANONICAL_URL,
        "https://www.youtube.com/watch?v=xyz987ABCDE",
    ]
    assert repository.list_videos()[1] == 2
    assert len(list(library.bank_dir.iterdir())) == 2


def test_normalizer_must_return_the_exact_managed_preview_path(tmp_path: Path) -> None:
    def wrong_path(source: Path, output: Path) -> MediaResult:
        assert source.is_file()
        escaped = output.with_name("wrong-preview.mp4")
        escaped.write_bytes(b"wrong")
        return MediaResult(escaped, PROBE)

    library, repository, manager = services(
        tmp_path, media_downloader=downloader([]), normalizer=wrong_path
    )
    try:
        initial = manager.prepare(URL)
        failed = wait_for(manager, initial.preview_id, "failed")
    finally:
        manager.close()

    assert failed.error_code == "ffmpeg" and failed.record_id is None
    assert repository.list_videos()[1] == 0
    assert list(library.temp_dir.iterdir()) == []


def test_prepare_progress_is_snapshot_only_and_one_session_is_busy(tmp_path: Path) -> None:
    release = threading.Event()
    progressed = threading.Event()

    def block(_: str, job_dir: Path, *, progress_hook: object, **__: object) -> Path:
        source = job_dir / "source.mkv"
        source.write_bytes(b"source")
        progress_hook({"downloaded_bytes": 25, "total_bytes": 100, "speed": 12.5})
        progressed.set()
        assert release.wait(5)
        return source

    _, repository, manager = services(tmp_path, media_downloader=block, normalizer=normalize)
    try:
        initial = manager.prepare(URL)
        assert progressed.wait(5)
        progress = manager.status(initial.preview_id)
        with pytest.raises(DownloadBusyError):
            manager.prepare("https://youtu.be/otherVideo1")
        assert repository.list_videos()[1] == 0
        release.set()
        wait_for(manager, initial.preview_id, "preview_ready")
        with pytest.raises(DownloadBusyError):
            manager.prepare("https://youtu.be/otherVideo1")
    finally:
        release.set()
        manager.close()

    assert (progress.stage, progress.progress_percent) == ("downloading", 25)
    assert (progress.speed_bytes_per_second, progress.total_bytes) == (12.5, 100)


def test_direct_duplicate_skips_extraction_download_and_temp(tmp_path: Path) -> None:
    calls: list[str] = []
    library, repository, manager = services(tmp_path, media_downloader=downloader(calls))
    existing = repository.insert(
        VideoRecord(
            platform="youtube",
            platform_video_id="abc123DEF45",
            source_url=URL,
            canonical_url=CANONICAL_URL,
            title="Existing",
            status="bank",
            file_path="Bank/existing.mp4",
        )
    )
    manager.catalog = VideoCatalog(
        repository,
        metadata_extractor=lambda _: (_ for _ in ()).throw(AssertionError("must not extract")),
    )
    try:
        initial = manager.prepare(URL)
        duplicate = wait_for(manager, initial.preview_id, "duplicate")
    finally:
        manager.close()

    assert calls == []
    assert (duplicate.record_id, duplicate.location) == (existing.id, "bank")
    assert repository.list_videos()[1] == 1
    assert list(library.temp_dir.iterdir()) == []


@pytest.mark.parametrize(
    "framing",
    [Framing(), Framing("4:5", "fit"), Framing("9:16", "crop", 0.2, 0.8)],
)
def test_finalize_uses_exact_framing_without_redownload_and_places_bank(
    tmp_path: Path, framing: Framing
) -> None:
    downloads: list[str] = []
    renders: list[Framing] = []

    def thumbnail(_: str | None, library: Library, platform: str, video_id: str) -> Path:
        relative = Path(f".downloader/thumbnails/{platform}_{video_id}.jpg")
        library.resolve_relative_path(relative).write_bytes(b"thumbnail")
        return relative

    library, repository, manager = services(
        tmp_path,
        media_downloader=downloader(downloads),
        normalizer=normalize,
        renderer=renderer(renders),
        thumbnail_fetcher=thumbnail,
    )
    try:
        preview = ready(manager)
        final = completed(manager, preview.preview_id, framing)
    finally:
        manager.close()

    record = repository.get_by_id(final.record_id)
    assert downloads == [CANONICAL_URL] and renders == [framing]
    assert record is not None and record.status == "bank" and record.progress_percent == 100
    assert record.file_path and library.resolve_relative_path(Path(record.file_path)).read_bytes() == b"final"
    assert record.thumbnail_path and not Path(record.thumbnail_path).is_absolute()
    assert record.file_size == 5 and (record.width, record.height) == (1280, 720)
    assert record.downloaded_at and record.downloaded_at.endswith("+00:00")
    assert list(library.temp_dir.iterdir()) == []


def test_allow_duplicate_creates_next_copy_and_distinct_file(tmp_path: Path) -> None:
    library, repository, manager = services(
        tmp_path,
        media_downloader=downloader([]),
        normalizer=normalize,
        renderer=renderer([]),
        thumbnail_fetcher=lambda *_: None,
    )
    old_path = library.bank_dir / "old.mp4"
    old_path.write_bytes(b"old")
    old = repository.insert(
        VideoRecord(
            platform="youtube",
            platform_video_id="abc123DEF45",
            source_url=URL,
            canonical_url=CANONICAL_URL,
            title="Old",
            status="bank",
            file_path=str(old_path.relative_to(library.root)),
        )
    )
    try:
        preview = ready(manager, allow_duplicate=True)
        final = completed(manager, preview.preview_id)
    finally:
        manager.close()

    copy = repository.get_by_id(final.record_id)
    assert copy is not None and copy.id != old.id and copy.copy_number == 2
    assert copy.file_path != old.file_path and old_path.read_bytes() == b"old"
    assert library.resolve_relative_path(Path(copy.file_path)).read_bytes() == b"final"  # type: ignore[arg-type]


def test_cancel_cleans_ready_preview_but_rejects_active_worker(tmp_path: Path) -> None:
    release = threading.Event()
    started = threading.Event()

    def block(_: str, job_dir: Path, **__: object) -> Path:
        source = job_dir / "source.mkv"
        source.write_bytes(b"source")
        started.set()
        assert release.wait(5)
        return source

    library, _, manager = services(
        tmp_path,
        media_downloader=block,
        normalizer=normalize,
        renderer=renderer([]),
        thumbnail_fetcher=lambda *_: None,
    )
    try:
        initial = manager.prepare(URL)
        assert started.wait(5)
        with pytest.raises(PreviewInvalidStateError):
            manager.cancel(initial.preview_id)
        release.set()
        wait_for(manager, initial.preview_id, "preview_ready")
        cancelled = manager.cancel(initial.preview_id)
    finally:
        release.set()
        manager.close()

    assert cancelled.stage == "cancelled"
    assert list(library.temp_dir.iterdir()) == []


def test_cancel_rejects_active_finalize(tmp_path: Path) -> None:
    release = threading.Event()
    started = threading.Event()

    def block(_: Path, output: Path, __: Framing) -> MediaResult:
        started.set()
        assert release.wait(5)
        output.write_bytes(b"final")
        return MediaResult(output, PROBE)

    _, _, manager = services(
        tmp_path,
        media_downloader=downloader([]),
        normalizer=normalize,
        renderer=block,
        thumbnail_fetcher=lambda *_: None,
    )
    try:
        preview = ready(manager)
        manager.finalize(preview.preview_id, Framing())
        assert started.wait(5)
        with pytest.raises(PreviewInvalidStateError):
            manager.cancel(preview.preview_id)
        release.set()
        wait_for(manager, preview.preview_id, "completed")
    finally:
        release.set()
        manager.close()


def test_finalize_failure_keeps_preview_and_retries_exact_record(tmp_path: Path) -> None:
    render_count = 0
    retry_ids: list[int | None] = []

    def flaky(_: Path, output: Path, __: Framing) -> MediaResult:
        nonlocal render_count
        render_count += 1
        if render_count == 1:
            raise MediaProcessingError("render failed")
        output.write_bytes(b"final")
        return MediaResult(output, PROBE)

    library, repository, manager = services(
        tmp_path,
        media_downloader=downloader([]),
        normalizer=normalize,
        renderer=flaky,
        thumbnail_fetcher=lambda *_: None,
    )
    original_reserve = manager.catalog.reserve

    def capture(*args: object, **kwargs: object):
        retry_ids.append(kwargs.get("retry_record_id"))
        return original_reserve(*args, **kwargs)

    manager.catalog.reserve = capture  # type: ignore[method-assign]
    try:
        preview = ready(manager)
        manager.finalize(preview.preview_id, Framing("4:5", "fit"))
        failed = wait_for(manager, preview.preview_id, "failed")
        failed_record = repository.get_by_id(failed.record_id)
        assert failed_record is not None and failed_record.status == "failed"
        assert manager.preview_path(preview.preview_id).read_bytes() == b"preview"
        unrelated = repository.insert(replace(failed_record, id=None, copy_number=2, title="Other"))
        final = completed(manager, preview.preview_id, Framing("9:16", "crop", 0.1, 0.9))
    finally:
        manager.close()

    assert retry_ids == [None, failed.record_id]
    assert final.record_id == failed.record_id and render_count == 2
    assert repository.get_by_id(failed.record_id).status == "bank"  # type: ignore[union-attr]
    assert repository.get_by_id(unrelated.id).status == "failed"  # type: ignore[union-attr]
    assert list(library.temp_dir.iterdir()) == []


def test_reserve_result_ambiguity_keeps_preview_and_blocks_cleanup(
    tmp_path: Path
) -> None:
    library, repository, manager = services(
        tmp_path,
        media_downloader=downloader([]),
        normalizer=normalize,
        renderer=renderer([]),
        thumbnail_fetcher=lambda *_: None,
    )
    original_reserve = manager.catalog.reserve

    def raise_after_reserve(*args: object, **kwargs: object):
        original_reserve(*args, **kwargs)
        raise sqlite3.OperationalError("reserve result lost after commit")

    manager.catalog.reserve = raise_after_reserve  # type: ignore[method-assign]
    preview = ready(manager)
    manager.finalize(preview.preview_id, Framing())
    failed = wait_for(manager, preview.preview_id, "failed")
    record = repository.get_by_platform_video_id("youtube", "abc123DEF45")

    assert record is not None and record.status == "checking"
    assert failed.record_id == record.id
    assert manager.preview_path(preview.preview_id).is_file()
    with pytest.raises(PreviewInvalidStateError):
        manager.cancel(preview.preview_id)
    with pytest.raises(DownloadBusyError):
        manager.prepare(URL)
    manager.close()
    assert (library.temp_dir / preview.preview_id / "preview.mp4").is_file()


def test_reserve_error_does_not_claim_unchanged_blocking_duplicate(
    tmp_path: Path
) -> None:
    library, repository, manager = services(
        tmp_path,
        media_downloader=downloader([]),
        normalizer=normalize,
        renderer=renderer([]),
        thumbnail_fetcher=lambda *_: None,
    )
    original_reserve = manager.catalog.reserve
    preview = ready(manager)
    existing = repository.insert(
        VideoRecord(
            platform="youtube",
            platform_video_id="abc123DEF45",
            source_url=URL,
            canonical_url=CANONICAL_URL,
            title="Concurrent duplicate",
            status="bank",
            file_path="Bank/existing.mp4",
        )
    )

    def raise_after_duplicate(*args: object, **kwargs: object):
        result = original_reserve(*args, **kwargs)
        assert result.duplicate and result.record.id == existing.id
        raise sqlite3.OperationalError("duplicate result lost")

    manager.catalog.reserve = raise_after_duplicate  # type: ignore[method-assign]
    manager.finalize(preview.preview_id, Framing())
    failed = wait_for(manager, preview.preview_id, "failed")

    assert failed.record_id is None
    assert manager.cancel(preview.preview_id).stage == "cancelled"
    manager.close()
    assert repository.get_by_id(existing.id) == existing
    assert list(library.temp_dir.iterdir()) == []


def test_retry_reserve_ambiguity_tracks_exact_session_record(tmp_path: Path) -> None:
    render_count = 0

    def fail_first_render(_: Path, output: Path, __: Framing) -> MediaResult:
        nonlocal render_count
        render_count += 1
        if render_count == 1:
            raise MediaProcessingError("first render failed")
        output.write_bytes(b"final")
        return MediaResult(output, PROBE)

    _, repository, manager = services(
        tmp_path,
        media_downloader=downloader([]),
        normalizer=normalize,
        renderer=fail_first_render,
        thumbnail_fetcher=lambda *_: None,
    )
    preview = ready(manager)
    manager.finalize(preview.preview_id, Framing())
    first_failure = wait_for(manager, preview.preview_id, "failed")
    original_reserve = manager.catalog.reserve

    def raise_after_retry(*args: object, **kwargs: object):
        original_reserve(*args, **kwargs)
        raise sqlite3.OperationalError("retry result lost")

    manager.catalog.reserve = raise_after_retry  # type: ignore[method-assign]
    manager.finalize(preview.preview_id, Framing())
    second_failure = wait_for(manager, preview.preview_id, "failed")
    record = repository.get_by_id(first_failure.record_id)

    assert record is not None and record.status == "checking"
    assert second_failure.record_id == first_failure.record_id
    with pytest.raises(PreviewInvalidStateError):
        manager.cancel(preview.preview_id)
    manager.close()


def test_invalid_framing_raises_synchronously(tmp_path: Path) -> None:
    _, repository, manager = services(tmp_path, media_downloader=downloader([]), normalizer=normalize)
    try:
        preview = ready(manager)
        with pytest.raises(ValueError):
            manager.finalize(preview.preview_id, Framing("bad", "fit"))
        assert manager.status(preview.preview_id).stage == "preview_ready"
        assert repository.list_videos()[1] == 0
    finally:
        manager.close()


def test_renderer_must_return_the_exact_managed_final_path(tmp_path: Path) -> None:
    def wrong_path(_: Path, output: Path, __: Framing) -> MediaResult:
        escaped = output.with_name("wrong-final.mp4")
        escaped.write_bytes(b"wrong")
        return MediaResult(escaped, PROBE)

    library, repository, manager = services(
        tmp_path,
        media_downloader=downloader([]),
        normalizer=normalize,
        renderer=wrong_path,
        thumbnail_fetcher=lambda *_: None,
    )
    try:
        preview = ready(manager)
        manager.finalize(preview.preview_id, Framing())
        failed = wait_for(manager, preview.preview_id, "failed")
    finally:
        manager.close()

    assert failed.error_code == "ffmpeg"
    assert repository.get_by_id(failed.record_id).status == "failed"  # type: ignore[union-attr]
    assert list(library.bank_dir.iterdir()) == []


@pytest.mark.parametrize("invalid_preview", ["outside", "missing", "link"])
def test_finalize_rejects_invalid_preview_before_reserving_record(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    invalid_preview: str,
) -> None:
    library, repository, manager = services(
        tmp_path,
        media_downloader=downloader([]),
        normalizer=normalize,
        renderer=renderer([]),
    )
    try:
        preview = ready(manager)
        session = manager._session
        assert session is not None
        if invalid_preview == "outside":
            outside = tmp_path / "outside.mp4"
            outside.write_bytes(b"outside")
            session.preview_path = outside
        elif invalid_preview == "missing":
            session.preview_path.unlink()
        else:
            monkeypatch.setattr(
                "app.jobs._is_link", lambda path: path == session.preview_path
            )

        with pytest.raises(PreviewInvalidStateError):
            manager.finalize(preview.preview_id, Framing())

        assert repository.list_videos()[1] == 0
        assert manager.status(preview.preview_id).stage == "preview_ready"
    finally:
        manager.close()


def test_finalize_revalidates_preview_immediately_before_render(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    render_sources: list[Path] = []

    def capture_render(source: Path, output: Path, _: Framing) -> MediaResult:
        render_sources.append(source)
        output.write_bytes(b"final")
        return MediaResult(output, PROBE)

    _, repository, manager = services(
        tmp_path,
        media_downloader=downloader([]),
        normalizer=normalize,
        renderer=capture_render,
        thumbnail_fetcher=lambda *_: None,
    )
    original_transition = repository.transition
    try:
        preview = ready(manager)
        session = manager._session
        assert session is not None
        outside = tmp_path / "outside-after-reserve.mp4"
        outside.write_bytes(b"outside")

        def tamper_after_processing(
            video_id: int | None, target: str, **changes: object
        ) -> VideoRecord:
            record = original_transition(video_id, target, **changes)
            if target == "processing":
                session.preview_path = outside
            return record

        monkeypatch.setattr(repository, "transition", tamper_after_processing)
        manager.finalize(preview.preview_id, Framing())
        failed = wait_for(manager, preview.preview_id, "failed")
    finally:
        manager.close()

    assert render_sources == []
    assert repository.get_by_id(failed.record_id).status == "failed"  # type: ignore[union-attr]


def test_expiry_unknown_missing_and_symlink_paths_are_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [100.0]
    library, _, manager = services(tmp_path, media_downloader=downloader([]), normalizer=normalize)
    try:
        preview = ready(manager)
        monkeypatch.setattr("app.jobs.time.monotonic", lambda: clock[0])
        manager.status(preview.preview_id)
        path = manager.preview_path(preview.preview_id)
        path.unlink()
        with pytest.raises(PreviewInvalidStateError):
            manager.preview_path(preview.preview_id)
        path.write_bytes(b"preview")
        outside = tmp_path / "outside.mp4"
        outside.write_bytes(b"outside")
        session = manager._session
        assert session is not None
        session.preview_path = outside
        with pytest.raises(PreviewInvalidStateError):
            manager.preview_path(preview.preview_id)
        session.preview_path = path
        monkeypatch.setattr("app.jobs._is_link", lambda candidate: candidate == path)
        with pytest.raises(PreviewInvalidStateError):
            manager.preview_path(preview.preview_id)
        monkeypatch.setattr("app.jobs._is_link", lambda _: False)
        clock[0] += 3601
        with pytest.raises(PreviewExpiredError):
            manager.status(preview.preview_id)
        with pytest.raises(PreviewNotFoundError):
            manager.status("unknown")
    finally:
        manager.close()

    assert list(library.temp_dir.iterdir()) == []


def test_current_snapshot_returns_only_a_live_unexpired_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [100.0]
    _, _, manager = services(tmp_path, media_downloader=downloader([]), normalizer=normalize)
    try:
        preview = ready(manager)
        monkeypatch.setattr("app.jobs.time.monotonic", lambda: clock[0])
        manager.status(preview.preview_id)

        assert manager.current_snapshot() == manager.status(preview.preview_id)

        clock[0] += 3601
        assert manager.current_snapshot() is None
        assert manager.get_snapshot() is not None
    finally:
        manager.close()


def test_current_snapshot_excludes_cancelled_preview_but_keeps_history(tmp_path: Path) -> None:
    _, _, manager = services(tmp_path, media_downloader=downloader([]), normalizer=normalize)
    try:
        preview = ready(manager)
        cancelled = manager.cancel(preview.preview_id)

        assert cancelled.stage == "cancelled"
        assert manager.current_snapshot() is None
        assert manager.get_snapshot() == cancelled
    finally:
        manager.close()


def test_expired_session_with_placement_journal_keeps_evidence_and_stays_expired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = [100.0]
    library, _, manager = services(tmp_path, media_downloader=downloader([]), normalizer=normalize)
    preview = ready(manager)
    monkeypatch.setattr("app.jobs.time.monotonic", lambda: clock[0])
    manager.status(preview.preview_id)
    journal = library.temp_dir / preview.preview_id / "placement.json"
    journal.write_text("evidence", encoding="ascii")
    clock[0] += 3601

    with pytest.raises(PreviewExpiredError):
        manager.status(preview.preview_id)
    with pytest.raises(PreviewExpiredError):
        manager.status(preview.preview_id)
    manager.close()

    assert journal.read_text(encoding="ascii") == "evidence"


def test_close_waits_cleans_safe_preview_and_prevents_start(tmp_path: Path) -> None:
    release = threading.Event()
    started = threading.Event()

    def block(_: str, job_dir: Path, **__: object) -> Path:
        source = job_dir / "source.mkv"
        source.write_bytes(b"source")
        started.set()
        assert release.wait(5)
        return source

    library, _, manager = services(
        tmp_path,
        media_downloader=block,
        normalizer=normalize,
        renderer=renderer([]),
        thumbnail_fetcher=lambda *_: None,
    )
    initial = manager.start(URL)
    assert started.wait(5)
    closer = threading.Thread(target=manager.close)
    closer.start()
    assert closer.is_alive()
    release.set()
    closer.join(5)

    assert not closer.is_alive() and initial.preview_id
    assert manager.get_snapshot().stage == "completed"  # type: ignore[union-attr]
    assert list(library.temp_dir.iterdir()) == []
    with pytest.raises(RuntimeError, match="closed"):
        manager.start(URL)


def test_database_failure_rolls_back_bank_and_keeps_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, repository, manager = services(
        tmp_path,
        media_downloader=downloader([]),
        normalizer=normalize,
        renderer=renderer([]),
        thumbnail_fetcher=lambda *_: None,
    )
    original = repository.transition

    def fail_bank(video_id: int | None, target: str, **changes: object) -> VideoRecord:
        if target == "bank":
            raise sqlite3.OperationalError("database failure")
        return original(video_id, target, **changes)

    monkeypatch.setattr(repository, "transition", fail_bank)
    try:
        preview = ready(manager)
        manager.finalize(preview.preview_id, Framing())
        failed = wait_for(manager, preview.preview_id, "failed")
        assert manager.preview_path(preview.preview_id).read_bytes() == b"preview"
    finally:
        manager.close()

    assert repository.get_by_id(failed.record_id).status == "failed"  # type: ignore[union-attr]
    assert list(library.bank_dir.iterdir()) == []


def test_post_commit_bank_error_preserves_completed_database_ownership(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, repository, manager = services(
        tmp_path,
        media_downloader=downloader([]),
        normalizer=normalize,
        renderer=renderer([]),
        thumbnail_fetcher=lambda *_: None,
    )
    original_transition = repository.transition

    def raise_after_bank_commit(
        video_id: int | None, target: str, **changes: object
    ) -> VideoRecord:
        record = original_transition(video_id, target, **changes)
        if target == "bank":
            raise sqlite3.OperationalError("result lost after commit")
        return record

    monkeypatch.setattr(repository, "transition", raise_after_bank_commit)
    try:
        preview = ready(manager)
        manager.finalize(preview.preview_id, Framing())
        final = wait_for(manager, preview.preview_id, "completed")
    finally:
        manager.close()

    record = repository.get_by_id(final.record_id)
    assert record is not None and record.status == "bank" and record.file_path
    assert library.resolve_relative_path(Path(record.file_path)).read_bytes() == b"final"


def test_ambiguous_bank_commit_keeps_file_journal_and_preview_for_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, repository, manager = services(
        tmp_path,
        media_downloader=downloader([]),
        normalizer=normalize,
        renderer=renderer([]),
        thumbnail_fetcher=lambda *_: None,
    )
    original_transition = repository.transition
    original_get = repository.get_by_id

    def raise_after_bank_commit(
        video_id: int | None, target: str, **changes: object
    ) -> VideoRecord:
        record = original_transition(video_id, target, **changes)
        if target == "bank":
            monkeypatch.setattr(
                repository,
                "get_by_id",
                lambda _: (_ for _ in ()).throw(sqlite3.OperationalError("read failed")),
            )
            raise sqlite3.OperationalError("result lost after commit")
        return record

    monkeypatch.setattr(repository, "transition", raise_after_bank_commit)
    preview = ready(manager)
    manager.finalize(preview.preview_id, Framing())
    failed = wait_for(manager, preview.preview_id, "failed")
    job_dir = library.temp_dir / preview.preview_id
    bank_files = list(library.bank_dir.iterdir())

    monkeypatch.setattr(repository, "get_by_id", original_get)
    record = repository.get_by_id(failed.record_id)
    assert record is not None and record.status == "bank"
    assert len(bank_files) == 1 and bank_files[0].is_file()
    assert (job_dir / "placement.json").is_file()
    assert (job_dir / "preview.mp4").is_file()
    with pytest.raises(PreviewInvalidStateError):
        manager.cancel(preview.preview_id)
    manager.close()
    assert job_dir.is_dir()


@pytest.mark.parametrize("failure", ["download", "normalize"])
def test_prepare_failure_has_no_database_row_and_cleans_temp(
    tmp_path: Path, failure: str
) -> None:
    def broken_download(_: str, job_dir: Path, **__: object) -> Path:
        (job_dir / "partial").write_bytes(b"partial")
        raise MediaDownloadError("download", cause=TimeoutError("network timeout"))

    def broken_normalizer(_: Path, __: Path) -> MediaResult:
        raise MediaProcessingError("ffmpeg failed")

    library, repository, manager = services(
        tmp_path,
        media_downloader=broken_download if failure == "download" else downloader([]),
        normalizer=broken_normalizer if failure == "normalize" else normalize,
    )
    try:
        initial = manager.prepare(URL)
        failed = wait_for(manager, initial.preview_id, "failed")
    finally:
        manager.close()

    assert failed.record_id is None
    assert failed.error_code == ("network" if failure == "download" else "ffmpeg")
    assert repository.list_videos()[1] == 0
    assert list(library.temp_dir.iterdir()) == []


def test_thumbnail_failure_is_nonfatal(tmp_path: Path) -> None:
    def broken_thumbnail(*_: object) -> Path:
        raise TimeoutError("thumbnail offline")

    _, repository, manager = services(
        tmp_path,
        media_downloader=downloader([]),
        normalizer=normalize,
        renderer=renderer([]),
        thumbnail_fetcher=broken_thumbnail,
    )
    try:
        preview = ready(manager)
        final = completed(manager, preview.preview_id)
    finally:
        manager.close()

    record = repository.get_by_id(final.record_id)
    assert record is not None and record.status == "bank" and record.thumbnail_path is None


def test_committed_cleanup_failure_keeps_journal_for_startup_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, repository, manager = services(
        tmp_path,
        media_downloader=downloader([]),
        normalizer=normalize,
        renderer=renderer([]),
        thumbnail_fetcher=lambda *_: None,
    )
    monkeypatch.setattr(
        library,
        "finish_placement",
        lambda _: (_ for _ in ()).throw(OSError("cleanup failed")),
    )
    preview = ready(manager)
    final = completed(manager, preview.preview_id)
    manager.close()

    record = repository.get_by_id(final.record_id)
    job_dir = library.temp_dir / preview.preview_id
    assert record is not None and record.status == "bank"
    assert (job_dir / "placement.json").is_file()


def test_journal_write_failure_marks_record_failed_and_keeps_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, repository, manager = services(
        tmp_path,
        media_downloader=downloader([]),
        normalizer=normalize,
        renderer=renderer([]),
        thumbnail_fetcher=lambda *_: None,
    )
    monkeypatch.setattr(
        library,
        "_write_placement_journal",
        lambda *_: (_ for _ in ()).throw(OSError("journal failed")),
    )
    try:
        preview = ready(manager)
        manager.finalize(preview.preview_id, Framing())
        failed = wait_for(manager, preview.preview_id, "failed")
        assert manager.preview_path(preview.preview_id).is_file()
    finally:
        manager.close()

    assert repository.get_by_id(failed.record_id).status == "failed"  # type: ignore[union-attr]
    assert list(library.bank_dir.iterdir()) == []


def test_unresolved_rollback_keeps_bank_journal_and_preview(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, repository, manager = services(
        tmp_path,
        media_downloader=downloader([]),
        normalizer=normalize,
        renderer=renderer([]),
        thumbnail_fetcher=lambda *_: None,
    )
    original = repository.transition

    def fail_bank(video_id: int | None, target: str, **changes: object) -> VideoRecord:
        if target == "bank":
            raise sqlite3.OperationalError("database failure")
        return original(video_id, target, **changes)

    monkeypatch.setattr(repository, "transition", fail_bank)
    monkeypatch.setattr(
        library,
        "return_completed_to_temp",
        lambda *_: (_ for _ in ()).throw(OSError("rollback failed")),
    )
    try:
        preview = ready(manager)
        manager.finalize(preview.preview_id, Framing())
        failed = wait_for(manager, preview.preview_id, "failed")
        job_dir = library.temp_dir / preview.preview_id
        journal = job_dir / "placement.json"
        journal_before = journal.read_bytes()
        bank_before = {path: path.read_bytes() for path in library.bank_dir.iterdir()}

        with pytest.raises(PreviewInvalidStateError):
            manager.finalize(preview.preview_id, Framing())

        assert journal.read_bytes() == journal_before
        assert {path: path.read_bytes() for path in library.bank_dir.iterdir()} == bank_before
    finally:
        manager.close()

    assert repository.get_by_id(failed.record_id).status == "failed"  # type: ignore[union-attr]
    assert (job_dir / "preview.mp4").is_file() and (job_dir / "placement.json").is_file()
    assert len(list(library.bank_dir.iterdir())) == 1


def test_finalize_recovery_failure_still_clears_worker_and_sets_failed_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recovery_attempted = threading.Event()
    library, repository, manager = services(
        tmp_path,
        media_downloader=downloader([]),
        normalizer=normalize,
        thumbnail_fetcher=lambda *_: None,
    )
    original_get = repository.get_by_id

    def broken_renderer(_: Path, __: Path, ___: Framing) -> MediaResult:
        def fail_recovery_read(_: int | None) -> VideoRecord | None:
            recovery_attempted.set()
            raise sqlite3.OperationalError("recovery read failed")

        monkeypatch.setattr(repository, "get_by_id", fail_recovery_read)
        raise MediaProcessingError("render failed")

    manager.renderer = broken_renderer
    try:
        preview = ready(manager)
        manager.finalize(preview.preview_id, Framing())
        assert recovery_attempted.wait(5)
        time.sleep(0.05)
        failed = manager.status(preview.preview_id)
        assert failed.stage == "failed" and failed.error_code == "ffmpeg"

        monkeypatch.setattr(repository, "get_by_id", original_get)
        record = repository.get_by_id(failed.record_id)
        assert record is not None and record.status == "processing"
        assert manager.preview_path(preview.preview_id).is_file()
        with pytest.raises(PreviewInvalidStateError):
            manager.cancel(preview.preview_id)
        with pytest.raises(PreviewInvalidStateError):
            manager.finalize(preview.preview_id, Framing())
        with pytest.raises(DownloadBusyError):
            manager.prepare(URL)
    finally:
        monkeypatch.setattr(repository, "get_by_id", original_get)
        manager.close()

    assert (library.temp_dir / preview.preview_id / "preview.mp4").is_file()


def test_failed_cleanup_keeps_session_ownership_and_can_be_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, _, manager = services(
        tmp_path, media_downloader=downloader([]), normalizer=normalize
    )
    preview = ready(manager)
    session = manager._session
    assert session is not None
    original_rmtree = shutil.rmtree
    monkeypatch.setattr("app.jobs.shutil.rmtree", lambda *_args, **_kwargs: None)

    with pytest.raises(PreviewInvalidStateError):
        manager.cancel(preview.preview_id)
    with pytest.raises(DownloadBusyError):
        manager.prepare(URL)
    assert manager._session is session
    assert manager.status(preview.preview_id).stage == "preview_ready"
    assert session.job_dir.is_dir()

    monkeypatch.setattr("app.jobs.shutil.rmtree", original_rmtree)
    assert manager.cancel(preview.preview_id).stage == "cancelled"
    manager.close()


def test_failed_cleanup_blocks_terminal_session_replacement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_normalizer(_: Path, __: Path) -> MediaResult:
        raise MediaProcessingError("normalize failed")

    library, _, manager = services(
        tmp_path,
        media_downloader=downloader([]),
        normalizer=broken_normalizer,
    )
    original_rmtree = shutil.rmtree
    monkeypatch.setattr("app.jobs.shutil.rmtree", lambda *_args, **_kwargs: None)
    failed = manager.prepare(URL)
    wait_for(manager, failed.preview_id, "failed")
    session = manager._session
    assert session is not None and session.job_dir.is_dir()

    with pytest.raises(DownloadBusyError):
        manager.prepare(URL)
    assert manager._session is session

    monkeypatch.setattr("app.jobs.shutil.rmtree", original_rmtree)
    replacement = manager.prepare(URL)
    assert replacement.stage == "checking" and replacement.preview_id != failed.preview_id
    manager.close()


def test_download_info_and_default_downloader_cookies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    raw_info = {"id": "abc123DEF45"}
    cookies = (object(),)
    captured: dict[str, object] = {}

    def default_download(_: str, job_dir: Path, **kwargs: object) -> Path:
        captured.update(kwargs)
        source = job_dir / "source.mkv"
        source.write_bytes(b"source")
        return source

    monkeypatch.setattr("app.jobs._take_download_cookies", lambda _: cookies)
    monkeypatch.setattr("app.jobs._download_media", default_download)
    _, repository, manager = services(tmp_path, normalizer=normalize)
    manager.catalog = VideoCatalog(
        repository, metadata_extractor=lambda url: replace(metadata(url), download_info=raw_info)
    )
    try:
        assert ready(manager).stage == "preview_ready"
    finally:
        manager.close()

    assert captured["info"] is raw_info and captured["cookies"] is cookies


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (SingleVideoNotSupportedError("single"), "single_video_required"),
        (PlaylistNotSupportedError("playlist"), "single_video_required"),
        (MetadataExtractionError("Unsupported URL"), "unsupported"),
        (MediaDownloadError("Private video; log in required"), "login_required"),
        (MediaDownloadError("Not available in your country"), "geo_restricted"),
        (MediaDownloadError("Age-restricted video"), "age_restricted"),
        (MediaDownloadError("Video unavailable"), "unavailable"),
        (MediaDownloadError("download", cause=TimeoutError("timed out")), "network"),
        (OSError(28, "No space left on device"), "disk_full"),
        (MediaProcessingError("ffmpeg"), "ffmpeg"),
        (RuntimeError("unexpected"), "general"),
    ],
)
def test_error_mapping_is_stable(error: Exception, code: str) -> None:
    mapped = map_job_error(error)
    assert mapped.error_code == code and mapped.cause is error
    assert "Traceback" not in mapped.error_message
