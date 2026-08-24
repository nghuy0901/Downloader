"""Single-worker background download orchestration."""

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime
import errno
import logging
from pathlib import Path
import re
import shutil
import threading
import time
from typing import Any
from uuid import uuid4

from app.catalog import VideoCatalog
from app.database import VideoRecord, VideoRepository
from app.downloader import _download_media, _take_download_cookies, download_media
from app.library import Library
from app.media import MediaProcessingError, MediaResult, normalize_media
from app.platforms import UnsupportedUrlError
from app.thumbnails import fetch_thumbnail


logger = logging.getLogger(__name__)


class DownloadBusyError(RuntimeError):
    """A second job cannot be queued while the only worker is active."""


@dataclass(frozen=True, slots=True)
class JobSnapshot:
    stage: str
    url: str
    record_id: int | None = None
    location: str | None = None
    progress_percent: float | None = None
    speed_bytes_per_second: float | None = None
    total_bytes: int | None = None
    error_code: str | None = None
    error_message: str | None = None


@dataclass(frozen=True, slots=True)
class JobFailure:
    error_code: str
    error_message: str
    cause: Exception


MediaDownloader = Callable[..., Path]
Normalizer = Callable[[Path, Path], MediaResult]
ThumbnailFetcher = Callable[[str | None, Library, str, str], Path | None]


class DownloadManager:
    """Run one download at a time and retain its latest immutable snapshot."""

    def __init__(
        self,
        repository: VideoRepository,
        library: Library,
        *,
        catalog: VideoCatalog | None = None,
        media_downloader: MediaDownloader = download_media,
        normalizer: Normalizer = normalize_media,
        thumbnail_fetcher: ThumbnailFetcher = fetch_thumbnail,
    ) -> None:
        self.repository = repository
        self.library = library
        self.catalog = catalog or VideoCatalog(repository)
        self.media_downloader = media_downloader
        self.normalizer = normalizer
        self.thumbnail_fetcher = thumbnail_fetcher
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="video-download")
        self._lock = threading.Lock()
        self._snapshot: JobSnapshot | None = None
        self._future: Future[None] | None = None
        self._closed = False
        self._last_progress_write = float("-inf")

    def start(self, url: str) -> JobSnapshot:
        with self._lock:
            if self._closed:
                raise RuntimeError("Download manager is closed")
            if self._future is not None and not self._future.done():
                raise DownloadBusyError("A download is already active")
            snapshot = JobSnapshot(stage="checking", url=url)
            self._snapshot = snapshot
            self._last_progress_write = float("-inf")
            self._future = self._executor.submit(self._run, url)
            return snapshot

    def get_snapshot(self) -> JobSnapshot | None:
        with self._lock:
            return self._snapshot

    def close(self) -> None:
        with self._lock:
            self._closed = True
        self._executor.shutdown(wait=True)

    def _run(self, url: str) -> None:
        record: VideoRecord | None = None
        job_dir: Path | None = None
        placed_path: Path | None = None
        try:
            prepared = self.catalog.prepare(url)
            record = prepared.record
            if prepared.duplicate:
                self._set_snapshot(
                    JobSnapshot(
                        stage="duplicate",
                        url=url,
                        record_id=record.id,
                        location=prepared.location,
                        progress_percent=record.progress_percent,
                    )
                )
                return
            record = self.repository.transition(record.id, "downloading", progress_percent=0.0)
            self._set_snapshot(
                JobSnapshot(stage="downloading", url=url, record_id=record.id, progress_percent=0.0)
            )
            job_dir = self.library.temp_dir / f"{record.id}-{uuid4().hex}"
            job_dir.mkdir()
            download_options: dict[str, Any] = {
                "progress_hook": self._progress_hook,
                "postprocessor_hook": self._postprocessor_hook,
            }
            if prepared.metadata.download_info is not None:
                download_options["info"] = prepared.metadata.download_info
            cookies = _take_download_cookies(prepared.metadata)
            if self.media_downloader is download_media:
                source = _download_media(
                    prepared.metadata.canonical_url,
                    job_dir,
                    cookies=cookies,
                    **download_options,
                )
            else:
                source = self.media_downloader(
                    prepared.metadata.canonical_url, job_dir, **download_options
                )
            record = self.repository.transition(record.id, "processing", progress_percent=100.0)
            self._set_snapshot(
                JobSnapshot(stage="processing", url=url, record_id=record.id, progress_percent=100.0)
            )
            result = self.normalizer(source, job_dir / "normalized.mp4")
            filename = self.library.safe_filename(
                record.platform, record.platform_video_id, record.title
            )
            thumbnail_path = self._thumbnail(prepared.metadata.thumbnail_url, record)
            with self.library.operation_lock:
                relative_path = self.library.place_completed(
                    result.path,
                    filename,
                    record.platform,
                    record.platform_video_id,
                    record_id=record.id,
                )
                placed_path = relative_path
                final_path = self.library.resolve_relative_path(relative_path)
                downloaded_at = datetime.now(UTC).isoformat()
                record = self.repository.transition(
                    record.id,
                    "bank",
                    file_path=str(relative_path),
                    thumbnail_path=str(thumbnail_path) if thumbnail_path else None,
                    file_size=final_path.stat().st_size,
                    width=result.probe.width,
                    height=result.probe.height,
                    downloaded_at=downloaded_at,
                    progress_percent=100.0,
                    error_code=None,
                    error_message=None,
                )
                placed_path = None
            try:
                self.library.finish_placement(job_dir)
            except OSError:
                logger.warning("Committed placement journal will be reconciled at startup", exc_info=True)
            self._cleanup(job_dir)
            job_dir = None
            self._set_snapshot(
                JobSnapshot(
                    stage="completed",
                    url=url,
                    record_id=record.id,
                    location=str(relative_path),
                    progress_percent=100.0,
                )
            )
        except Exception as error:
            failure = map_job_error(error)
            logger.exception("Download job failed with %s", failure.error_code)
            if placed_path is not None and job_dir is not None:
                try:
                    self.library.return_completed_to_temp(
                        placed_path, job_dir / "rolled-back.mp4"
                    )
                    self.library.finish_placement(job_dir)
                except Exception:
                    logger.exception("Could not roll back uncommitted Bank file")
            self._cleanup(job_dir)
            job_dir = None
            if record is not None:
                current = self.repository.get_by_id(record.id)
                if current is not None and current.status in {"checking", "downloading", "processing"}:
                    try:
                        record = self.repository.transition(
                            current.id,
                            "failed",
                            error_code=failure.error_code,
                            error_message=failure.error_message,
                        )
                    except Exception:
                        logger.exception("Could not persist failed download state")
            self._set_snapshot(
                JobSnapshot(
                    stage="failed",
                    url=url,
                    record_id=record.id if record else None,
                    progress_percent=self._progress_percent(),
                    error_code=failure.error_code,
                    error_message=failure.error_message,
                )
            )
        finally:
            self._cleanup(job_dir)

    def _progress_hook(self, event: dict[str, Any]) -> None:
        downloaded = _positive_number(event.get("downloaded_bytes"))
        total = _positive_number(event.get("total_bytes")) or _positive_number(
            event.get("total_bytes_estimate")
        )
        speed = _positive_number(event.get("speed"))
        with self._lock:
            current = self._snapshot
            if current is None:
                return
            percent = current.progress_percent
            if downloaded is not None and total is not None:
                percent = max(0.0, min(100.0, downloaded * 100.0 / total))
            self._snapshot = replace(
                current,
                stage="downloading",
                progress_percent=percent,
                speed_bytes_per_second=speed,
                total_bytes=int(total) if total is not None else current.total_bytes,
            )
            record_id = current.record_id
            now = time.monotonic()
            persist = now - self._last_progress_write >= 1.0
            if persist:
                self._last_progress_write = now
        if persist and record_id is not None:
            self.repository.update(record_id, progress_percent=percent)

    def _postprocessor_hook(self, _: dict[str, Any]) -> None:
        return

    def _thumbnail(self, url: str | None, record: VideoRecord) -> Path | None:
        try:
            return self.thumbnail_fetcher(
                url, self.library, record.platform, record.platform_video_id
            )
        except Exception:
            logger.warning("Thumbnail download failed", exc_info=True)
            return None

    def _set_snapshot(self, snapshot: JobSnapshot) -> None:
        with self._lock:
            self._snapshot = snapshot

    def _progress_percent(self) -> float | None:
        with self._lock:
            return self._snapshot.progress_percent if self._snapshot else None

    def _cleanup(self, job_dir: Path | None) -> None:
        if job_dir is not None and not (job_dir / "placement.json").exists():
            shutil.rmtree(job_dir, ignore_errors=True)


def map_job_error(error: Exception) -> JobFailure:
    """Map internal/external failures to stable UI-safe categories."""
    text = _error_text(error)
    if isinstance(error, OSError) and error.errno == errno.ENOSPC or "no space left" in text:
        return JobFailure("disk_full", "The library disk is full. Free space and retry.", error)
    if isinstance(error, MediaProcessingError):
        return JobFailure("ffmpeg", "The video could not be converted to a compatible MP4. Retry or update FFmpeg.", error)
    if isinstance(error, UnsupportedUrlError) or "unsupported url" in text:
        return JobFailure("unsupported", "Use one supported public TikTok, Instagram Reel, or YouTube video link.", error)
    if any(term in text for term in ("private", "log in", "login", "sign in", "cookies")):
        return JobFailure("login_required", "This video is private or requires login, which is not supported.", error)
    if any(term in text for term in ("country", "geo", "region")):
        return JobFailure("geo_restricted", "This video is not available in the current region.", error)
    if re.search(r"\bage[- ]restricted\b|confirm your age|age verification|\bover 18\b", text):
        return JobFailure("age_restricted", "This age-restricted video cannot be downloaded without login.", error)
    if any(term in text for term in ("unavailable", "removed", "deleted", "not available")):
        return JobFailure("unavailable", "The video is unavailable or has been removed.", error)
    if any(term in text for term in ("timeout", "timed out", "network", "connection", "http error")):
        return JobFailure("network", "The network request failed. Check the connection and retry.", error)
    return JobFailure("general", "The download failed. Retry the video or update yt-dlp.", error)


def _error_text(error: Exception) -> str:
    parts: list[str] = []
    current: BaseException | None = error
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        parts.append(str(current).lower())
        cause = getattr(current, "cause", None)
        current = cause if isinstance(cause, BaseException) else current.__cause__
    return " ".join(parts)


def _positive_number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
        return float(value)
    return None
