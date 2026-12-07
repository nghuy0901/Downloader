"""Single-worker two-stage preview and download orchestration."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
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
from app.downloader import (
    MediaMetadata,
    SingleVideoNotSupportedError,
    _download_media,
    _take_download_cookies,
    download_media,
)
from app.library import Library
from app.media import Framing, MediaProcessingError, MediaResult, normalize_media, render_media
from app.platforms import UnsupportedUrlError
from app.thumbnails import fetch_thumbnail


logger = logging.getLogger(__name__)
PREVIEW_TTL_SECONDS = 3600


class DownloadBusyError(RuntimeError):
    """The single preview worker or session slot is already occupied."""


class PreviewNotFoundError(LookupError):
    """The requested preview session does not exist."""


class PreviewExpiredError(PreviewNotFoundError):
    """The requested preview session expired from inactivity."""


class PreviewInvalidStateError(RuntimeError):
    """The requested operation is not valid for the preview's current state."""


@dataclass(frozen=True, slots=True)
class JobSnapshot:
    stage: str
    url: str
    preview_id: str = ""
    record_id: int | None = None
    location: str | None = None
    progress_percent: float | None = None
    speed_bytes_per_second: float | None = None
    total_bytes: int | None = None
    title: str | None = None
    width: int | None = None
    height: int | None = None
    error_code: str | None = None
    error_message: str | None = None


@dataclass(frozen=True, slots=True)
class JobFailure:
    error_code: str
    error_message: str
    cause: Exception


@dataclass(slots=True)
class PreviewSession:
    preview_id: str
    url: str
    allow_duplicate: bool
    auto_finalize: bool
    metadata: MediaMetadata | None
    job_dir: Path
    preview_path: Path
    record_id: int | None
    touched_at: float
    snapshot: JobSnapshot
    recovery_required: bool = False


MediaDownloader = Callable[..., Path]
Normalizer = Callable[[Path, Path], MediaResult]
Renderer = Callable[[Path, Path, Framing], MediaResult]
ThumbnailFetcher = Callable[[str | None, Library, str, str], Path | None]


class DownloadManager:
    """Run one preview session at a time and retain its immutable snapshots."""

    def __init__(
        self,
        repository: VideoRepository,
        library: Library,
        *,
        catalog: VideoCatalog | None = None,
        media_downloader: MediaDownloader = download_media,
        normalizer: Normalizer = normalize_media,
        renderer: Renderer = render_media,
        thumbnail_fetcher: ThumbnailFetcher = fetch_thumbnail,
    ) -> None:
        self.repository = repository
        self.library = library
        self.catalog = catalog or VideoCatalog(repository)
        self.media_downloader = media_downloader
        self.normalizer = normalizer
        self.renderer = renderer
        self.thumbnail_fetcher = thumbnail_fetcher
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="video-download")
        self._lock = threading.Lock()
        self._session: PreviewSession | None = None
        self._snapshot: JobSnapshot | None = None
        self._worker_active = False
        self._closed = False
        self._expired_ids: set[str] = set()

    def start(self, url: str) -> JobSnapshot:
        """Legacy adapter: prepare and finalize with original framing."""
        return self._submit_prepare(url, allow_duplicate=False, auto_finalize=True)

    def prepare(self, url: str, allow_duplicate: bool = False) -> JobSnapshot:
        return self._submit_prepare(
            url, allow_duplicate=allow_duplicate, auto_finalize=False
        )

    def _submit_prepare(
        self, url: str, *, allow_duplicate: bool, auto_finalize: bool
    ) -> JobSnapshot:
        with self._lock:
            if self._closed:
                raise RuntimeError("Download manager is closed")
            self._expire_locked()
            if self._worker_active:
                raise DownloadBusyError("A preview operation is already active")
            if self._session is not None:
                if self._session.snapshot.stage == "preview_ready":
                    raise DownloadBusyError("A preview is waiting to be finalized or cancelled")
                if not self._cleanup_session_locked(self._session):
                    raise DownloadBusyError("A previous placement requires startup recovery")
            preview_id = str(uuid4())
            job_dir = self.library.temp_dir / preview_id
            snapshot = JobSnapshot(stage="checking", url=url, preview_id=preview_id)
            session = PreviewSession(
                preview_id=preview_id,
                url=url,
                allow_duplicate=allow_duplicate,
                auto_finalize=auto_finalize,
                metadata=None,
                job_dir=job_dir,
                preview_path=job_dir / "preview.mp4",
                record_id=None,
                touched_at=time.monotonic(),
                snapshot=snapshot,
            )
            self._session = session
            self._snapshot = snapshot
            self._worker_active = True
            self._executor.submit(self._run_prepare, preview_id)
            return snapshot

    def status(self, preview_id: str) -> JobSnapshot:
        with self._lock:
            session = self._session_for_locked(preview_id)
            return session.snapshot

    def get_snapshot(self, preview_id: str | None = None) -> JobSnapshot | None:
        """Return a named session snapshot, or the latest snapshot for legacy callers."""
        if preview_id is not None:
            return self.status(preview_id)
        with self._lock:
            return self._snapshot

    def current_snapshot(self) -> JobSnapshot | None:
        """Return only the live singleton preview session."""
        with self._lock:
            self._expire_locked()
            session = self._session
            if (
                session is None
                or session.preview_id in self._expired_ids
                or session.snapshot.stage in {"completed", "cancelled", "expired"}
            ):
                return None
            session.touched_at = time.monotonic()
            return session.snapshot

    def preview_path(self, preview_id: str) -> Path:
        with self._lock:
            session = self._session_for_locked(preview_id)
            return self._validated_preview_path(session)

    def finalize(self, preview_id: str, framing: Framing) -> JobSnapshot:
        with self._lock:
            if self._closed:
                raise RuntimeError("Download manager is closed")
            session = self._session_for_locked(preview_id)
            framing.validate()
            if self._worker_active:
                raise PreviewInvalidStateError("A preview operation is still active")
            if session.recovery_required:
                raise PreviewInvalidStateError("Preview requires startup recovery")
            retryable_failure = (
                session.snapshot.stage == "failed"
                and session.metadata is not None
            )
            if session.snapshot.stage != "preview_ready" and not retryable_failure:
                raise PreviewInvalidStateError("Preview is not ready to finalize")
            self._validated_finalize_preview(session)
            snapshot = replace(
                session.snapshot,
                stage="processing",
                progress_percent=100.0,
                speed_bytes_per_second=None,
                total_bytes=None,
                error_code=None,
                error_message=None,
            )
            self._set_session_snapshot_locked(session, snapshot)
            self._worker_active = True
            self._executor.submit(self._run_finalize, preview_id, framing)
            return snapshot

    def cancel(self, preview_id: str) -> JobSnapshot:
        with self._lock:
            if self._closed:
                raise RuntimeError("Download manager is closed")
            session = self._session_for_locked(preview_id)
            if session.recovery_required:
                raise PreviewInvalidStateError("Preview requires startup recovery")
            if self._worker_active or session.snapshot.stage not in {
                "duplicate",
                "preview_ready",
                "failed",
            }:
                raise PreviewInvalidStateError("Preview cannot be cancelled in its current state")
            if not self._cleanup_session_locked(session):
                raise PreviewInvalidStateError("Placement evidence requires startup recovery")
            snapshot = replace(
                session.snapshot,
                stage="cancelled",
                location=None,
                error_code=None,
                error_message=None,
            )
            self._set_session_snapshot_locked(session, snapshot)
            return snapshot

    def close(self) -> None:
        with self._lock:
            self._closed = True
        self._executor.shutdown(wait=True)
        with self._lock:
            if self._session is not None:
                self._cleanup_session_locked(self._session)

    def _run_prepare(self, preview_id: str) -> None:
        session = self._session_for_worker(preview_id)
        if session is None:
            return
        failure: JobFailure | None = None
        try:
            inspection = self.catalog.inspect(
                session.url, allow_duplicate=session.allow_duplicate
            )
            session.metadata = inspection.metadata
            if inspection.duplicate is not None and not session.allow_duplicate:
                record = inspection.duplicate
                self._finish_worker(
                    session,
                    JobSnapshot(
                        stage="duplicate",
                        url=session.url,
                        preview_id=preview_id,
                        record_id=record.id,
                        location=inspection.location or record.status,
                        progress_percent=record.progress_percent,
                        title=record.title,
                        width=record.width,
                        height=record.height,
                    ),
                )
                return
            session.job_dir.mkdir()
            self._set_worker_snapshot(
                session,
                JobSnapshot(
                    stage="downloading",
                    url=session.url,
                    preview_id=preview_id,
                    progress_percent=0.0,
                    title=inspection.metadata.title,
                    width=inspection.metadata.width,
                    height=inspection.metadata.height,
                ),
            )
            options: dict[str, Any] = {
                "progress_hook": lambda event: self._progress_hook(preview_id, event),
                "postprocessor_hook": self._postprocessor_hook,
            }
            if inspection.metadata.download_info is not None:
                options["info"] = inspection.metadata.download_info
            cookies = _take_download_cookies(inspection.metadata)
            if self.media_downloader is download_media:
                source = _download_media(
                    inspection.metadata.canonical_url,
                    session.job_dir,
                    cookies=cookies,
                    **options,
                )
            else:
                source = self.media_downloader(
                    inspection.metadata.canonical_url, session.job_dir, **options
                )
            result = self.normalizer(source, session.preview_path)
            _require_exact_result(result, session.preview_path, "preview")
            ready_snapshot = JobSnapshot(
                stage="preview_ready",
                url=session.url,
                preview_id=preview_id,
                progress_percent=100.0,
                title=inspection.metadata.title,
                width=result.probe.width,
                height=result.probe.height,
            )
            if session.auto_finalize:
                self._set_worker_snapshot(
                    session, replace(ready_snapshot, stage="processing")
                )
                self._run_finalize(preview_id, Framing())
            else:
                self._finish_worker(session, ready_snapshot)
        except Exception as error:
            failure = map_job_error(error)
            logger.exception("Preview preparation failed with %s", failure.error_code)
            self._cleanup_path(session.job_dir)
            self._finish_worker(
                session,
                JobSnapshot(
                    stage="failed",
                    url=session.url,
                    preview_id=preview_id,
                    progress_percent=self._progress_percent(preview_id),
                    title=session.metadata.title if session.metadata else None,
                    error_code=failure.error_code,
                    error_message=failure.error_message,
                ),
            )
        finally:
            self._ensure_worker_finished(session, failure)

    def _run_finalize(self, preview_id: str, framing: Framing) -> None:
        session = self._session_for_worker(preview_id)
        if session is None or session.metadata is None:
            return
        record: VideoRecord | None = None
        placed_path: Path | None = None
        failure: JobFailure | None = None
        reservation_baseline: VideoRecord | None = None
        reservation_baseline_verified = False
        reservation_attempted = False
        try:
            self._validated_finalize_preview(session)
            try:
                if session.record_id is not None:
                    reservation_baseline = self.repository.get_by_id(session.record_id)
                else:
                    reservation_baseline = self.repository.get_by_platform_video_id(
                        session.metadata.platform, session.metadata.video_id
                    )
                reservation_baseline_verified = True
            except Exception:
                logger.warning("Could not capture pre-reservation state", exc_info=True)
            reservation_attempted = True
            reservation = self.catalog.reserve(
                session.metadata,
                allow_duplicate=session.allow_duplicate,
                retry_record_id=session.record_id,
            )
            record = reservation.record
            session.record_id = record.id
            if reservation.duplicate:
                self._cleanup_path(session.job_dir)
                self._finish_worker(
                    session,
                    replace(
                        session.snapshot,
                        stage="duplicate",
                        record_id=record.id,
                        location=reservation.location,
                        progress_percent=record.progress_percent,
                    ),
                )
                return
            self._set_finalize_stage(session, "checking", record.id, None)
            record = self.repository.transition(record.id, "downloading", progress_percent=0.0)
            self._set_finalize_stage(session, "downloading", record.id, 0.0)
            record = self.repository.transition(record.id, "processing", progress_percent=100.0)
            self._set_finalize_stage(session, "processing", record.id, 100.0)
            final_temp = session.job_dir / "final.mp4"
            final_temp.unlink(missing_ok=True)
            preview_path = self._validated_finalize_preview(session)
            result = self.renderer(preview_path, final_temp, framing)
            _require_exact_result(result, final_temp, "final media")
            filename = self.library.safe_filename(
                record.platform, record.platform_video_id, record.title
            )
            thumbnail_path = self._thumbnail(session.metadata.thumbnail_url, record)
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
                record = self.repository.transition(
                    record.id,
                    "bank",
                    file_path=str(relative_path),
                    thumbnail_path=str(thumbnail_path) if thumbnail_path else None,
                    file_size=final_path.stat().st_size,
                    width=result.probe.width,
                    height=result.probe.height,
                    downloaded_at=datetime.now(UTC).isoformat(),
                    progress_percent=100.0,
                    error_code=None,
                    error_message=None,
                )
                placed_path = None
            try:
                self.library.finish_placement(session.job_dir)
            except OSError:
                logger.warning("Committed placement journal will be reconciled at startup", exc_info=True)
            self._cleanup_path(session.job_dir)
            self._finish_worker(
                session,
                replace(
                    session.snapshot,
                    stage="completed",
                    record_id=record.id,
                    location=str(relative_path),
                    progress_percent=100.0,
                ),
            )
        except Exception as error:
            failure = map_job_error(error)
            logger.exception("Preview finalization failed with %s", failure.error_code)
            session.recovery_required = record is not None
            try:
                self._recover_finalize_failure(
                    session,
                    record,
                    placed_path,
                    failure,
                    reservation_attempted=reservation_attempted,
                    reservation_baseline=reservation_baseline,
                    reservation_baseline_verified=reservation_baseline_verified,
                )
            except Exception:
                session.recovery_required = True
                logger.exception("Could not resolve failed finalization state")
        finally:
            self._ensure_worker_finished(session, failure)

    def _progress_hook(self, preview_id: str, event: dict[str, Any]) -> None:
        downloaded = _positive_number(event.get("downloaded_bytes"))
        total = _positive_number(event.get("total_bytes")) or _positive_number(
            event.get("total_bytes_estimate")
        )
        speed = _positive_number(event.get("speed"))
        with self._lock:
            session = self._session
            if session is None or session.preview_id != preview_id:
                return
            percent = session.snapshot.progress_percent
            if downloaded is not None and total is not None:
                percent = max(0.0, min(100.0, downloaded * 100.0 / total))
            self._set_session_snapshot_locked(
                session,
                replace(
                    session.snapshot,
                    stage="downloading",
                    progress_percent=percent,
                    speed_bytes_per_second=speed,
                    total_bytes=int(total) if total is not None else session.snapshot.total_bytes,
                ),
            )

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

    def _recover_finalize_failure(
        self,
        session: PreviewSession,
        record: VideoRecord | None,
        placed_path: Path | None,
        failure: JobFailure,
        *,
        reservation_attempted: bool,
        reservation_baseline: VideoRecord | None,
        reservation_baseline_verified: bool,
    ) -> None:
        current: VideoRecord | None = None
        if record is None and reservation_attempted:
            reserved, recovery_required = self._reconcile_ambiguous_reservation(
                session, reservation_baseline, reservation_baseline_verified
            )
            if reserved is not None:
                session.record_id = reserved.id
            session.recovery_required = recovery_required
            if recovery_required:
                self._publish_failed(session, reserved, failure)
                return
        if placed_path is not None and record is not None:
            try:
                current = self.repository.get_by_id(record.id)
            except Exception:
                logger.exception("Could not verify Bank transition state")
                self._publish_failed(session, record, failure)
                return
            if current is not None and current.status == "bank":
                if self._record_owns_path(current, placed_path):
                    session.recovery_required = False
                    try:
                        self.library.finish_placement(session.job_dir)
                    except OSError:
                        logger.warning(
                            "Committed placement journal will be reconciled at startup",
                            exc_info=True,
                        )
                    self._cleanup_path(session.job_dir)
                    self._finish_worker(
                        session,
                        replace(
                            session.snapshot,
                            stage="completed",
                            record_id=current.id,
                            location=current.file_path,
                            progress_percent=100.0,
                            error_code=None,
                            error_message=None,
                        ),
                    )
                    return
                logger.error("Bank transition ownership is ambiguous; keeping placement evidence")
                self._publish_failed(session, current, failure)
                return
            try:
                rolled_back = session.job_dir / "rolled-back.mp4"
                rolled_back.unlink(missing_ok=True)
                self.library.return_completed_to_temp(placed_path, rolled_back)
                self.library.finish_placement(session.job_dir)
                rolled_back.unlink(missing_ok=True)
            except Exception:
                logger.exception("Could not roll back uncommitted Bank file")

        if not (session.job_dir / "placement.json").exists():
            try:
                (session.job_dir / "final.mp4").unlink(missing_ok=True)
            except OSError:
                logger.exception("Could not remove failed final media")
        if record is not None:
            try:
                current = current or self.repository.get_by_id(record.id)
                if current is not None and current.status in {
                    "checking",
                    "downloading",
                    "processing",
                }:
                    try:
                        current = self.repository.transition(
                            current.id,
                            "failed",
                            error_code=failure.error_code,
                            error_message=failure.error_message,
                        )
                    except Exception:
                        current = self.repository.get_by_id(record.id)
                        if current is None or current.status != "failed":
                            raise
                if current is None or current.status != "failed":
                    session.recovery_required = True
                elif not (session.job_dir / "placement.json").exists():
                    session.recovery_required = False
            except Exception:
                session.recovery_required = True
                logger.exception("Could not persist failed finalization state")
        self._publish_failed(session, current or record, failure)

    def _reconcile_ambiguous_reservation(
        self,
        session: PreviewSession,
        baseline: VideoRecord | None,
        baseline_verified: bool,
    ) -> tuple[VideoRecord | None, bool]:
        try:
            if session.record_id is not None:
                current = self.repository.get_by_id(session.record_id)
                if current is None:
                    return None, True
                if current.status == "failed":
                    return current, False
                return current, True
            metadata = session.metadata
            if metadata is None:
                return None, True
            current = self.repository.get_by_platform_video_id(
                metadata.platform, metadata.video_id
            )
        except Exception:
            logger.exception("Could not reconcile ambiguous reservation")
            return None, True

        if not baseline_verified:
            return None, True
        if _same_record_state(current, baseline):
            return None, False
        if current is not None and current.status in {
            "checking",
            "downloading",
            "processing",
        }:
            return current, True
        if current is not None and current.status == "failed":
            return None, False
        return None, True

    def _publish_failed(
        self,
        session: PreviewSession,
        record: VideoRecord | None,
        failure: JobFailure,
    ) -> None:
        self._finish_worker(
            session,
            replace(
                session.snapshot,
                stage="failed",
                record_id=record.id if record else session.record_id,
                progress_percent=self._progress_percent(session.preview_id),
                error_code=failure.error_code,
                error_message=failure.error_message,
            ),
        )

    def _record_owns_path(self, record: VideoRecord, relative_path: Path) -> bool:
        if record.file_path != str(relative_path):
            return False
        try:
            return self.library.resolve_relative_path(relative_path).is_file()
        except Exception:
            return False

    def _set_finalize_stage(
        self, session: PreviewSession, stage: str, record_id: int | None, progress: float | None
    ) -> None:
        self._set_worker_snapshot(
            session,
            replace(
                session.snapshot,
                stage=stage,
                record_id=record_id,
                progress_percent=progress,
                error_code=None,
                error_message=None,
            ),
        )

    def _set_worker_snapshot(self, session: PreviewSession, snapshot: JobSnapshot) -> None:
        with self._lock:
            if self._session is session:
                self._set_session_snapshot_locked(session, snapshot)

    def _finish_worker(self, session: PreviewSession, snapshot: JobSnapshot) -> None:
        with self._lock:
            if self._session is session:
                self._set_session_snapshot_locked(session, snapshot)
                self._worker_active = False

    def _ensure_worker_finished(
        self, session: PreviewSession, failure: JobFailure | None
    ) -> None:
        with self._lock:
            if self._session is not session or not self._worker_active:
                return
            if session.snapshot.stage in {"checking", "downloading", "processing"}:
                failure = failure or map_job_error(RuntimeError("Preview worker failed"))
                self._set_session_snapshot_locked(
                    session,
                    replace(
                        session.snapshot,
                        stage="failed",
                        record_id=session.record_id,
                        error_code=failure.error_code,
                        error_message=failure.error_message,
                    ),
                )
            self._worker_active = False

    def _set_session_snapshot_locked(
        self, session: PreviewSession, snapshot: JobSnapshot
    ) -> None:
        session.snapshot = snapshot
        session.touched_at = time.monotonic()
        self._snapshot = snapshot

    def _session_for_worker(self, preview_id: str) -> PreviewSession | None:
        with self._lock:
            if self._session is None or self._session.preview_id != preview_id:
                return None
            return self._session

    def _validated_finalize_preview(self, session: PreviewSession) -> Path:
        if (session.job_dir / "placement.json").exists():
            raise PreviewInvalidStateError("Placement evidence requires startup recovery")
        return self._validated_preview_path(session)

    def _validated_preview_path(self, session: PreviewSession) -> Path:
        try:
            temp_dir = self.library.temp_dir.resolve(strict=True)
            if _is_link(session.job_dir) or _is_link(session.preview_path):
                raise PreviewInvalidStateError("Preview paths cannot be links")
            resolved_job = session.job_dir.resolve(strict=True)
            expected_job = temp_dir / session.preview_id
            if resolved_job != expected_job or not resolved_job.is_dir():
                raise PreviewInvalidStateError("Preview directory is outside managed temp")
            resolved_preview = session.preview_path.resolve(strict=True)
            if resolved_preview.parent != resolved_job or not resolved_preview.is_file():
                raise PreviewInvalidStateError("Preview media is missing or invalid")
            return resolved_preview
        except FileNotFoundError as error:
            raise PreviewInvalidStateError("Preview media is missing or invalid") from error

    def _session_for_locked(self, preview_id: str) -> PreviewSession:
        self._expire_locked(preview_id)
        if preview_id in self._expired_ids:
            raise PreviewExpiredError("Preview session expired")
        if self._session is None or self._session.preview_id != preview_id:
            raise PreviewNotFoundError("Preview session was not found")
        self._session.touched_at = time.monotonic()
        return self._session

    def _expire_locked(self, requested_id: str | None = None) -> None:
        session = self._session
        if session is None or self._worker_active:
            return
        if time.monotonic() - session.touched_at <= PREVIEW_TTL_SECONDS:
            return
        self._expired_ids.add(session.preview_id)
        if self._cleanup_session_locked(session):
            self._session = None
        else:
            session.snapshot = replace(session.snapshot, stage="expired")
            self._snapshot = session.snapshot
        if requested_id == session.preview_id:
            raise PreviewExpiredError("Preview session expired")

    def _cleanup_session_locked(self, session: PreviewSession) -> bool:
        if session.recovery_required or (session.job_dir / "placement.json").exists():
            return False
        return self._cleanup_path(session.job_dir)

    @staticmethod
    def _cleanup_path(job_dir: Path) -> bool:
        if not job_dir.exists():
            return True
        if (job_dir / "placement.json").exists():
            return False
        try:
            shutil.rmtree(job_dir)
        except OSError:
            logger.warning("Could not remove preview directory %s", job_dir, exc_info=True)
        if job_dir.exists():
            logger.warning("Preview directory still exists after cleanup: %s", job_dir)
            return False
        return True

    def _progress_percent(self, preview_id: str) -> float | None:
        with self._lock:
            if self._session is None or self._session.preview_id != preview_id:
                return None
            return self._session.snapshot.progress_percent


def map_job_error(error: Exception) -> JobFailure:
    """Map internal/external failures to stable UI-safe categories."""
    text = _error_text(error)
    if isinstance(error, OSError) and error.errno == errno.ENOSPC or "no space left" in text:
        return JobFailure("disk_full", "The library disk is full. Free space and retry.", error)
    if isinstance(error, MediaProcessingError):
        return JobFailure(
            "ffmpeg",
            "The video could not be converted to a compatible MP4. Retry or update FFmpeg.",
            error,
        )
    if isinstance(error, SingleVideoNotSupportedError):
        return JobFailure(
            "single_video_required", "Use one link that resolves to exactly one video.", error
        )
    if isinstance(error, UnsupportedUrlError) or "unsupported url" in text:
        return JobFailure(
            "unsupported",
            "Use one supported public TikTok, Instagram Reel, YouTube, or Pinterest video link.",
            error,
        )
    if any(term in text for term in ("private", "log in", "login", "sign in", "cookies")):
        return JobFailure(
            "login_required",
            "This video is private or requires login, which is not supported.",
            error,
        )
    if any(term in text for term in ("country", "geo", "region")):
        return JobFailure(
            "geo_restricted", "This video is not available in the current region.", error
        )
    if re.search(r"\bage[- ]restricted\b|confirm your age|age verification|\bover 18\b", text):
        return JobFailure(
            "age_restricted",
            "This age-restricted video cannot be downloaded without login.",
            error,
        )
    if any(term in text for term in ("unavailable", "removed", "deleted", "not available")):
        return JobFailure(
            "unavailable", "The video is unavailable or has been removed.", error
        )
    if any(term in text for term in ("timeout", "timed out", "network", "connection", "http error")):
        return JobFailure(
            "network", "The network request failed. Check the connection and retry.", error
        )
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


def _same_record_state(left: VideoRecord | None, right: VideoRecord | None) -> bool:
    if left is None or right is None:
        return left is right
    return (
        left.id,
        left.copy_number,
        left.status,
    ) == (
        right.id,
        right.copy_number,
        right.status,
    )


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _require_exact_result(result: MediaResult, expected: Path, label: str) -> None:
    if (
        result.path.absolute() != expected.absolute()
        or _is_link(result.path)
        or not result.path.is_file()
    ):
        raise MediaProcessingError(f"The {label} processor returned an invalid output path")
