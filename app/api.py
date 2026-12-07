"""JSON and managed-media endpoints for the local UI."""

import mimetypes
import math
import os
import re
import shutil
import subprocess
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO, Literal

import anyio
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    StrictBool,
    StrictFloat,
    field_validator,
    model_validator,
)
from yt_dlp.version import __version__ as yt_dlp_version

from app.config import Settings
from app.database import VideoRecord, VideoRepository
from app.jobs import (
    DownloadBusyError,
    PreviewExpiredError,
    PreviewInvalidStateError,
    PreviewNotFoundError,
)
from app.library import (
    Library,
    LibraryMoveRollbackError,
    LibraryPathError,
    ManagedFileMissingError,
)
from app.platforms import UnsupportedUrlError, classify_url
from app.media import Framing


class MoveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[PositiveInt] = Field(min_length=1)
    destination: Literal["bank", "used"]


class DownloadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=4096)


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=4096)
    allow_duplicate: StrictBool = False


class FinalizeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ratio: Literal["original", "16:9", "4:3", "4:5", "3:4", "2:3", "1:1", "9:16"]
    mode: Literal["fit", "crop"] | None = None
    focus_x: StrictFloat = 0.5
    focus_y: StrictFloat = 0.5

    @field_validator("focus_x", "focus_y")
    @classmethod
    def focus_must_be_finite_and_normalized(cls, value: float) -> float:
        if not math.isfinite(value) or not 0.0 <= value <= 1.0:
            raise ValueError("Focus must be finite and between zero and one")
        return value

    @model_validator(mode="after")
    def mode_must_match_ratio(self) -> "FinalizeRequest":
        if self.ratio == "original" and self.mode is not None:
            raise ValueError("Original framing does not accept a mode")
        if self.ratio != "original" and self.mode is None:
            raise ValueError("Framed video requires fit or crop mode")
        return self

    def framing(self) -> Framing:
        return Framing(self.ratio, self.mode, self.focus_x, self.focus_y)


class PreviewPathUnavailableError(RuntimeError):
    """The manager-provided preview path failed API boundary validation."""


def install_routes(
    app: FastAPI, settings: Settings, library: Library, repository: VideoRepository
) -> None:
    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, error: RequestValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": _json_safe(error.errors())})

    @app.get("/api/videos")
    def list_videos(
        status: Literal["bank", "used"] = "bank",
        search: str | None = Query(default=None, max_length=200),
        platform: Literal["tiktok", "instagram", "youtube", "pinterest"] | None = None,
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=50, ge=1, le=100),
    ) -> dict[str, object]:
        with library.operation_lock:
            _reconcile_library(repository, library)
            records, total = repository.list_videos(
                status=status,
                search=search.strip() if search else None,
                platform=platform,
                page=page,
                page_size=page_size,
            )
            items = [_video_item(record) for record in records]
            return {
                "items": items,
                "page": page,
                "page_size": page_size,
                "count": len(items),
                "total": total,
                "counts": repository.count_library_statuses(),
            }

    @app.post("/api/videos/move")
    def move_videos(payload: MoveRequest) -> dict[str, list[dict[str, object]]]:
        with library.operation_lock:
            seen: set[int] = set()
            results: list[dict[str, object]] = []
            for video_id in payload.ids:
                if video_id in seen:
                    results.append(
                        _move_error(video_id, "duplicate_id", "Duplicate id was not moved twice")
                    )
                    continue
                seen.add(video_id)
                results.append(_move_one(repository, library, video_id, payload.destination))
            return {"results": results}

    @app.get("/api/videos/{video_id}")
    def read_video(video_id: int) -> dict[str, object]:
        record = repository.get_by_id(video_id)
        if record is None:
            raise HTTPException(status_code=404, detail={"code": "not_found"})
        record = _reconcile_record(repository, library, record)
        if library.move_recovery_pending(record.id):
            raise HTTPException(status_code=503, detail={"code": "move_recovery_required"})
        if record.status == "missing":
            raise HTTPException(status_code=404, detail={"code": "file_missing"})
        if record.status not in {"bank", "used"}:
            raise HTTPException(status_code=409, detail={"code": "not_library_video"})
        return _video_item(record)

    @app.get("/api/videos/{video_id}/thumbnail", response_class=FileResponse)
    def thumbnail(video_id: int) -> FileResponse:
        record = repository.get_by_id(video_id)
        if record is None or not record.thumbnail_path:
            raise HTTPException(status_code=404, detail={"code": "thumbnail_not_found"})
        try:
            path = library.managed_thumbnail_path(Path(record.thumbnail_path))
        except (FileNotFoundError, LibraryPathError, OSError):
            raise HTTPException(status_code=404, detail={"code": "thumbnail_not_found"}) from None
        media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return FileResponse(path, media_type=media_type)

    @app.api_route("/api/videos/{video_id}/stream", methods=["GET", "HEAD"])
    def stream_video(video_id: int, request: Request) -> Response:
        with library.operation_lock:
            record = repository.get_by_id(video_id)
            if record is None:
                raise HTTPException(status_code=404, detail={"code": "not_found"})
            record = _reconcile_record(repository, library, record)
            if library.move_recovery_pending(record.id):
                raise HTTPException(status_code=503, detail={"code": "move_recovery_required"})
            if record.status == "missing":
                raise HTTPException(status_code=404, detail={"code": "file_missing"})
            if record.status not in {"bank", "used"} or not record.file_path:
                raise HTTPException(status_code=409, detail={"code": "not_streamable"})
            try:
                path = library.managed_video_path(Path(record.file_path), record.status)
            except ManagedFileMissingError:
                _mark_missing(repository, record)
                raise HTTPException(status_code=404, detail={"code": "file_missing"}) from None
            except LibraryPathError:
                raise HTTPException(status_code=404, detail={"code": "unsafe_file_path"}) from None
            except OSError:
                raise HTTPException(status_code=503, detail={"code": "file_unavailable"}) from None
            try:
                return _stream_path(path, request)
            except FileNotFoundError:
                _mark_missing(repository, record)
                raise HTTPException(status_code=404, detail={"code": "file_missing"}) from None
            except OSError:
                raise HTTPException(status_code=503, detail={"code": "file_unavailable"}) from None

    @app.get("/api/settings")
    def read_settings() -> dict[str, object]:
        return {
            "library_root": settings.library_display_root or str(library.root),
            "localhost_url": f"http://127.0.0.1:{settings.app_port}",
            "app_port": settings.app_port,
            "yt_dlp_version": yt_dlp_version,
            "ffmpeg_version": _ffmpeg_version(),
            "writable": os.access(library.root, os.W_OK),
            "free_disk_bytes": shutil.disk_usage(library.root).free,
        }

    @app.post("/api/downloads", status_code=202)
    def start_download(payload: DownloadRequest) -> dict[str, object]:
        url = payload.url.strip()
        try:
            classify_url(url)
        except UnsupportedUrlError as error:
            raise HTTPException(
                status_code=422,
                detail={"code": "unsupported_url", "message": str(error)},
            ) from None
        try:
            return asdict(app.state.manager.start(url))
        except DownloadBusyError as error:
            raise HTTPException(
                status_code=409, detail={"code": "download_busy", "message": str(error)}
            ) from None

    @app.get("/api/downloads/current")
    def current_download() -> dict[str, object]:
        snapshot = app.state.manager.get_snapshot()
        if snapshot is None:
            raise HTTPException(status_code=404, detail={"code": "no_download"})
        return asdict(snapshot)

    @app.post("/api/previews", status_code=202)
    def create_preview(payload: PreviewRequest) -> dict[str, object]:
        url = payload.url.strip()
        try:
            classify_url(url)
            return asdict(app.state.manager.prepare(url, payload.allow_duplicate))
        except (UnsupportedUrlError, DownloadBusyError) as error:
            raise _preview_http_error(error) from None

    @app.get("/api/previews/current")
    def current_preview() -> dict[str, object]:
        snapshot = app.state.manager.current_snapshot()
        if snapshot is None:
            raise HTTPException(status_code=404, detail={"code": "preview_not_found"})
        return asdict(snapshot)

    @app.get("/api/previews/{preview_id}")
    def read_preview(preview_id: str) -> dict[str, object]:
        try:
            return asdict(app.state.manager.status(preview_id))
        except (
            DownloadBusyError,
            PreviewExpiredError,
            PreviewNotFoundError,
            PreviewInvalidStateError,
        ) as error:
            raise _preview_http_error(error) from None

    @app.api_route("/api/previews/{preview_id}/stream", methods=["GET", "HEAD"])
    def stream_preview(preview_id: str, request: Request) -> Response:
        try:
            path = app.state.manager.preview_path(preview_id)
        except (PreviewExpiredError, PreviewNotFoundError) as error:
            raise _preview_http_error(error) from None
        except PreviewInvalidStateError:
            raise HTTPException(status_code=404, detail={"code": "preview_unavailable"}) from None
        try:
            return _stream_path(_preview_stream_path(library, preview_id, path), request)
        except (PreviewPathUnavailableError, FileNotFoundError):
            raise HTTPException(status_code=404, detail={"code": "preview_unavailable"}) from None
        except OSError:
            raise HTTPException(status_code=503, detail={"code": "preview_unavailable"}) from None

    @app.post("/api/previews/{preview_id}/finalize", status_code=202)
    def finalize_preview(preview_id: str, payload: FinalizeRequest) -> dict[str, object]:
        try:
            return asdict(app.state.manager.finalize(preview_id, payload.framing()))
        except (
            DownloadBusyError,
            PreviewExpiredError,
            PreviewNotFoundError,
            PreviewInvalidStateError,
        ) as error:
            raise _preview_http_error(error) from None

    @app.delete("/api/previews/{preview_id}")
    def cancel_preview(preview_id: str) -> dict[str, object]:
        try:
            return asdict(app.state.manager.cancel(preview_id))
        except (
            DownloadBusyError,
            PreviewExpiredError,
            PreviewNotFoundError,
            PreviewInvalidStateError,
        ) as error:
            raise _preview_http_error(error) from None


def _video_item(record: VideoRecord) -> dict[str, object]:
    return {
        "id": record.id,
        "platform": record.platform,
        "platform_video_id": record.platform_video_id,
        "title": record.title,
        "uploader": record.uploader,
        "duration_seconds": record.duration_seconds,
        "width": record.width,
        "height": record.height,
        "file_size": record.file_size,
        "status": record.status,
        "downloaded_at": record.downloaded_at,
        "used_at": record.used_at,
        "video_url": f"/api/videos/{record.id}/stream" if record.status in {"bank", "used"} else None,
        "thumbnail_url": f"/api/videos/{record.id}/thumbnail" if record.thumbnail_path else None,
    }


def _reconcile_library(repository: VideoRepository, library: Library) -> None:
    with library.operation_lock:
        for status in ("bank", "used"):
            for record in repository.list_by_status(status):
                _reconcile_record(repository, library, record)


def _reconcile_record(
    repository: VideoRepository, library: Library, record: VideoRecord
) -> VideoRecord:
    with library.operation_lock:
        if record.status not in {"bank", "used"}:
            return record
        current = repository.get_by_id(record.id)
        if current is None or current.status not in {"bank", "used"}:
            return current or record
        if library.move_recovery_pending(current.id):
            return current
        if not current.file_path:
            return _mark_missing(repository, current)
        try:
            library.managed_video_path(Path(current.file_path), current.status)
        except ManagedFileMissingError:
            return _mark_missing(repository, current)
        except (LibraryPathError, OSError):
            return current
        return current


def _mark_missing(repository: VideoRepository, record: VideoRecord) -> VideoRecord:
    if record.status == "missing":
        return record
    try:
        return repository.transition(
            record.id,
            "missing",
            error_code="file_missing",
            error_message="The managed video file is missing.",
        )
    except ValueError:
        return repository.get_by_id(record.id) or record


def _move_one(
    repository: VideoRepository, library: Library, video_id: int, destination: str
) -> dict[str, object]:
    with library.operation_lock:
        record = repository.get_by_id(video_id)
        if record is None:
            return _move_error(video_id, "not_found", "Video does not exist")
        if record.status == "missing":
            return _move_error(video_id, "file_missing", "The managed video file is missing")
        if record.status not in {"bank", "used"} or record.status == destination:
            return _move_error(video_id, "invalid_state", f"Cannot move {record.status} to {destination}")
        if not record.file_path:
            _mark_missing(repository, record)
            return _move_error(video_id, "file_missing", "The managed video file is missing")
        try:
            journal = library.new_move_journal(video_id)
        except FileExistsError:
            return _move_error(
                video_id,
                "move_recovery_required",
                "A previous move must be recovered at startup before retrying",
            )
        except (LibraryPathError, OSError):
            return _move_error(video_id, "file_unavailable", "The managed library is unavailable")
        try:
            library.managed_video_path(Path(record.file_path), record.status)
            moved_path = library.move_between(
                Path(record.file_path),
                destination,
                record.platform,
                record.platform_video_id,
                journal=journal,
                record_id=record.id,
            )
        except ManagedFileMissingError:
            _finish_move_journal(library, journal)
            _mark_missing(repository, record)
            return _move_error(video_id, "file_missing", "The managed video file is missing")
        except LibraryMoveRollbackError:
            return _move_error(
                video_id,
                "move_recovery_required",
                "The move could not be completed and will be recovered at startup",
            )
        except LibraryPathError:
            _finish_move_journal(library, journal)
            return _move_error(video_id, "move_failed", "The managed video file could not be moved")
        except OSError:
            if journal.exists():
                return _move_error(
                    video_id,
                    "move_recovery_required",
                    "The move journal could not be completed and requires startup recovery",
                )
            return _move_error(video_id, "file_unavailable", "The managed video file is unavailable")
        try:
            updated = repository.transition(
                record.id,
                destination,
                file_path=str(moved_path),
                used_at=datetime.now(UTC).isoformat() if destination == "used" else None,
            )
        except Exception:
            try:
                current = repository.get_by_id(record.id)
            except Exception:
                return _move_error(
                    video_id,
                    "move_recovery_required",
                    "The move database state is unavailable and requires startup recovery",
                )
            try:
                current_path = (
                    library.resolve_relative_path(Path(current.file_path))
                    if current is not None and current.file_path
                    else None
                )
                moved_absolute = library.resolve_relative_path(moved_path)
                source_absolute = library.resolve_relative_path(Path(record.file_path))
            except (LibraryPathError, OSError):
                return _move_error(
                    video_id,
                    "move_recovery_required",
                    "The move database path requires startup recovery",
                )
            if current is not None and current.status == destination and current_path == moved_absolute:
                _finish_move_journal(library, journal)
                return {"id": video_id, "success": True, "status": current.status}
            if current is None or current.status != record.status or current_path != source_absolute:
                return _move_error(
                    video_id,
                    "move_recovery_required",
                    "The move database state requires startup recovery",
                )
            try:
                library.restore_move(
                    moved_path,
                    Path(record.file_path),
                    record.status,
                    journal=journal,
                    record_id=record.id,
                )
            except Exception:
                return _move_error(
                    video_id,
                    "move_recovery_required",
                    "The move could not be rolled back and will be recovered at startup",
                )
            _finish_move_journal(library, journal)
            return _move_error(
                video_id, "database_update_failed", "The library database could not be updated"
            )
        _finish_move_journal(library, journal)
        return {"id": video_id, "success": True, "status": updated.status}


def _move_error(video_id: int, code: str, message: str) -> dict[str, object]:
    return {"id": video_id, "success": False, "error": {"code": code, "message": message}}


def _finish_move_journal(library: Library, journal: Path) -> None:
    try:
        library.finish_move(journal)
    except OSError:
        pass


def _json_safe(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, BaseException):
        return str(value)
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, tuple):
        return [_json_safe(item) for item in value]
    return value


def _preview_http_error(error: Exception) -> HTTPException:
    if isinstance(error, UnsupportedUrlError):
        return HTTPException(status_code=422, detail={"code": "unsupported_url"})
    if isinstance(error, DownloadBusyError):
        return HTTPException(status_code=409, detail={"code": "download_busy"})
    if isinstance(error, PreviewExpiredError):
        return HTTPException(status_code=410, detail={"code": "preview_expired"})
    if isinstance(error, PreviewNotFoundError):
        return HTTPException(status_code=404, detail={"code": "preview_not_found"})
    return HTTPException(status_code=409, detail={"code": "preview_state"})


def _preview_stream_path(library: Library, preview_id: str, path: Path) -> Path:
    root = library.root.resolve(strict=True)
    metadata_dir = library.metadata_dir
    temp_dir = library.temp_dir
    expected_metadata = root / ".downloader"
    expected_temp = expected_metadata / "tmp"
    expected = temp_dir / preview_id / "preview.mp4"
    if (
        metadata_dir != expected_metadata
        or temp_dir != expected_temp
        or any(entry.is_symlink() or entry.is_junction() for entry in (metadata_dir, temp_dir))
        or path != expected
        or any(entry.is_symlink() or entry.is_junction() for entry in (path.parent, path))
        or metadata_dir.resolve(strict=True) != expected_metadata
        or temp_dir.resolve(strict=True) != expected_temp
        or path.resolve(strict=True) != expected
    ):
        raise PreviewPathUnavailableError("Preview path is unavailable")
    return expected


class _OwnedStreamResponse(StreamingResponse):
    def __init__(
        self, handle: BinaryIO, start: int, length: int, **kwargs: Any
    ) -> None:
        self._handle = handle
        super().__init__(_file_chunks(handle, start, length), **kwargs)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._handle.close()


def _stream_path(path: Path, request: Request) -> Response:
    headers = {"Accept-Ranges": "bytes"}
    if request.method == "HEAD":
        size = path.stat().st_size
        headers["Content-Length"] = str(size)
        return Response(status_code=200, headers=headers, media_type="video/mp4")
    handle = path.open("rb")
    try:
        size = os.fstat(handle.fileno()).st_size
    except BaseException:
        handle.close()
        raise
    byte_range = _parse_range(request.headers.get("range"), size)
    if byte_range is None:
        start, end, status_code = 0, size - 1, 200
    elif byte_range is False:
        headers["Content-Range"] = f"bytes */{size}"
        handle.close()
        return Response(status_code=416, headers=headers)
    else:
        start, end = byte_range
        status_code = 206
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    length = max(0, end - start + 1)
    headers["Content-Length"] = str(length)
    return _OwnedStreamResponse(
        handle,
        start,
        length,
        status_code=status_code,
        headers=headers,
        media_type="video/mp4",
    )


def _parse_range(header: str | None, size: int) -> tuple[int, int] | None | Literal[False]:
    if header is None:
        return None
    unit, separator, value = header.partition("=")
    if unit.casefold() != "bytes":
        return None
    if not separator:
        return False
    match = re.fullmatch(r"(\d*)-(\d*)", value)
    if match is None or size == 0:
        return False
    start_text, end_text = match.groups()
    if not start_text and not end_text:
        return False
    if not start_text:
        if _range_at_least(end_text, size):
            return 0, size - 1
        suffix = _range_number(end_text)
        if suffix == 0:
            return False
        return max(0, size - suffix), size - 1
    if _range_at_least(start_text, size):
        return False
    start = _range_number(start_text)
    end = size - 1 if not end_text or _range_at_least(end_text, size) else _range_number(end_text)
    if end < start:
        return False
    return start, min(end, size - 1)


def _range_at_least(value: str, limit: int) -> bool:
    normalized = value.lstrip("0") or "0"
    limit_text = str(limit)
    return len(normalized) > len(limit_text) or (
        len(normalized) == len(limit_text) and normalized >= limit_text
    )


def _range_number(value: str) -> int:
    return int(value.lstrip("0") or "0")


async def _file_chunks(handle: BinaryIO, start: int, length: int):
    remaining = length
    await anyio.to_thread.run_sync(handle.seek, start)
    while remaining:
        chunk = await anyio.to_thread.run_sync(handle.read, min(64 * 1024, remaining))
        if not chunk:
            break
        remaining -= len(chunk)
        yield chunk


def _ffmpeg_version() -> str:
    try:
        result = subprocess.run(
            ["ffmpeg", "-version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            shell=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "unavailable"
    first_line = result.stdout.splitlines()
    return first_line[0] if first_line else "unavailable"
