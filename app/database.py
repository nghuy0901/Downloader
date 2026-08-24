"""Small SQLite persistence layer for the local video library."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


INTERRUPTED_STATUSES = ("checking", "downloading", "processing")
VIDEO_STATUSES = frozenset({"checking", "downloading", "processing", "bank", "used", "missing", "failed"})
STATUS_TRANSITIONS = {
    "checking": frozenset({"downloading", "failed"}),
    "downloading": frozenset({"processing", "failed"}),
    "processing": frozenset({"bank", "failed"}),
    "bank": frozenset({"used", "missing"}),
    "used": frozenset({"bank", "missing"}),
    "failed": frozenset({"checking"}),
    "missing": frozenset(),
}


@dataclass(frozen=True, slots=True)
class VideoRecord:
    platform: str
    platform_video_id: str
    source_url: str
    canonical_url: str
    title: str
    status: str = "checking"
    id: int | None = None
    uploader: str | None = None
    duration_seconds: float | None = None
    width: int | None = None
    height: int | None = None
    file_size: int | None = None
    thumbnail_path: str | None = None
    file_path: str | None = None
    progress_percent: float | None = None
    error_code: str | None = None
    error_message: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    downloaded_at: str | None = None
    used_at: str | None = None
    copy_number: int = 1


class Database:
    """Creates short-lived, thread-safe SQLite connections for one library."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA busy_timeout = 5000")
            connection.execute("PRAGMA journal_mode = WAL")
            yield connection
        except BaseException:
            connection.rollback()
            raise
        else:
            connection.commit()
        finally:
            connection.close()

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as connection:
            table_exists = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'videos'"
            ).fetchone()
            if table_exists is None:
                _create_videos_table(connection)
                _create_video_indexes(connection)
                return

            columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(videos)").fetchall()
            }
            if "copy_number" in columns:
                _create_video_indexes(connection)
                return

            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute("ALTER TABLE videos RENAME TO videos_legacy")
                _create_videos_table(connection)
                _copy_legacy_videos(connection)
                connection.execute("DROP TABLE videos_legacy")
                _create_video_indexes(connection)
            except BaseException:
                connection.rollback()
                raise


def _create_videos_table(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE videos (
            id INTEGER PRIMARY KEY,
            platform TEXT NOT NULL,
            platform_video_id TEXT NOT NULL,
            copy_number INTEGER NOT NULL DEFAULT 1 CHECK (copy_number >= 1),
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
            UNIQUE(platform, platform_video_id, copy_number)
        )
        """
    )


def _copy_legacy_videos(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        INSERT INTO videos (
            id, platform, platform_video_id, copy_number, source_url, canonical_url, title,
            uploader, duration_seconds, width, height, file_size, thumbnail_path, file_path,
            status, progress_percent, error_code, error_message, created_at, updated_at,
            downloaded_at, used_at
        )
        SELECT
            id, platform, platform_video_id, 1, source_url, canonical_url, title,
            uploader, duration_seconds, width, height, file_size, thumbnail_path, file_path,
            status, progress_percent, error_code, error_message, created_at, updated_at,
            downloaded_at, used_at
        FROM videos_legacy
        """
    )


def _create_video_indexes(connection: sqlite3.Connection) -> None:
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_videos_status_updated_at "
        "ON videos(status, updated_at DESC)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_videos_platform_updated_at "
        "ON videos(platform, updated_at DESC)"
    )


class VideoRepository:
    """Video CRUD operations; every call owns and closes its SQLite connection."""

    _updatable_fields = frozenset(
        {
            "source_url",
            "canonical_url",
            "title",
            "uploader",
            "duration_seconds",
            "width",
            "height",
            "file_size",
            "thumbnail_path",
            "file_path",
            "progress_percent",
            "error_code",
            "error_message",
            "downloaded_at",
            "used_at",
        }
    )

    def __init__(self, database: Database) -> None:
        self.database = database

    def insert(self, record: VideoRecord) -> VideoRecord:
        with self.database.connection() as connection:
            record_id = self._insert_with_connection(connection, record)
        return self.get_by_id(record_id)  # type: ignore[return-value]

    @staticmethod
    def _insert_with_connection(connection: sqlite3.Connection, record: VideoRecord) -> int:
        now = _timestamp()
        values = _record_values(record)
        values["created_at"] = record.created_at or now
        values["updated_at"] = record.updated_at or now
        columns = ", ".join(values)
        placeholders = ", ".join(f":{column}" for column in values)
        cursor = connection.execute(
            f"INSERT INTO videos ({columns}) VALUES ({placeholders})", values
        )
        return cursor.lastrowid  # type: ignore[return-value]

    def get_by_id(self, video_id: int | None) -> VideoRecord | None:
        if video_id is None:
            return None
        with self.database.connection() as connection:
            row = connection.execute("SELECT * FROM videos WHERE id = ?", (video_id,)).fetchone()
        return _record_from_row(row) if row else None

    def get_by_platform_video_id(self, platform: str, platform_video_id: str) -> VideoRecord | None:
        with self.database.connection() as connection:
            row = connection.execute(
                "SELECT * FROM videos WHERE platform = ? AND platform_video_id = ? "
                "ORDER BY copy_number DESC LIMIT 1",
                (platform, platform_video_id),
            ).fetchone()
        return _record_from_row(row) if row else None

    def get_latest_blocking(self, platform: str, platform_video_id: str) -> VideoRecord | None:
        with self.database.connection() as connection:
            row = connection.execute(
                "SELECT * FROM videos "
                "WHERE platform = ? AND platform_video_id = ? AND status != 'failed' "
                "ORDER BY copy_number DESC LIMIT 1",
                (platform, platform_video_id),
            ).fetchone()
        return _record_from_row(row) if row else None

    def reserve_download(
        self,
        record: VideoRecord,
        *,
        allow_duplicate: bool,
        retry_record_id: int | None = None,
    ) -> tuple[VideoRecord, bool, str]:
        with self.database.connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if retry_record_id is not None:
                row = connection.execute(
                    "SELECT * FROM videos WHERE id = ?", (retry_record_id,)
                ).fetchone()
                if (
                    row is None
                    or row["platform"] != record.platform
                    or row["platform_video_id"] != record.platform_video_id
                    or row["status"] != "failed"
                ):
                    raise ValueError(
                        "retry_record_id must reference a failed record for the same source"
                    )
                return _record_from_row(row), False, "retry"

            blocking = connection.execute(
                "SELECT * FROM videos "
                "WHERE platform = ? AND platform_video_id = ? AND status != 'failed' "
                "ORDER BY copy_number DESC LIMIT 1",
                (record.platform, record.platform_video_id),
            ).fetchone()
            if blocking is not None and not allow_duplicate:
                blocking_record = _record_from_row(blocking)
                return blocking_record, True, blocking_record.status

            if blocking is None:
                failed = connection.execute(
                    "SELECT * FROM videos "
                    "WHERE platform = ? AND platform_video_id = ? AND status = 'failed' "
                    "ORDER BY copy_number DESC LIMIT 1",
                    (record.platform, record.platform_video_id),
                ).fetchone()
                if failed is not None:
                    return _record_from_row(failed), False, "retry"

            next_copy_number = connection.execute(
                "SELECT COALESCE(MAX(copy_number), 0) + 1 FROM videos "
                "WHERE platform = ? AND platform_video_id = ?",
                (record.platform, record.platform_video_id),
            ).fetchone()[0]
            record_id = self._insert_with_connection(
                connection, replace(record, id=None, copy_number=next_copy_number)
            )
            inserted = connection.execute(
                "SELECT * FROM videos WHERE id = ?", (record_id,)
            ).fetchone()
            location = "new" if next_copy_number == 1 else "copy"
            return _record_from_row(inserted), False, location

    def update(self, video_id: int | None, **changes: Any) -> VideoRecord:
        if video_id is None:
            raise KeyError("Video id is required")
        unknown_fields = set(changes) - self._updatable_fields
        if unknown_fields:
            raise ValueError(f"Video fields cannot be updated: {', '.join(sorted(unknown_fields))}")
        if not changes:
            record = self.get_by_id(video_id)
            if record is None:
                raise KeyError(f"Video {video_id} does not exist")
            return record
        return self._update_fields(video_id, changes)

    def transition(self, video_id: int | None, target_status: str, **changes: Any) -> VideoRecord:
        if video_id is None:
            raise KeyError("Video id is required")
        if target_status not in VIDEO_STATUSES:
            raise ValueError(f"Unknown target status: {target_status}")
        unknown_fields = set(changes) - self._updatable_fields
        if unknown_fields:
            raise ValueError(f"Video fields cannot be updated: {', '.join(sorted(unknown_fields))}")
        current = self.get_by_id(video_id)
        if current is None:
            raise KeyError(f"Video {video_id} does not exist")
        if target_status not in STATUS_TRANSITIONS[current.status]:
            raise ValueError(f"Transition from {current.status} to {target_status} is not allowed")
        changes["status"] = target_status
        if current.status == "failed" and target_status == "checking":
            changes.update(
                progress_percent=None,
                error_code=None,
                error_message=None,
                file_size=None,
                file_path=None,
                thumbnail_path=None,
                downloaded_at=None,
                used_at=None,
            )
        return self._update_fields(video_id, changes, expected_status=current.status)

    def _update_fields(
        self, video_id: int, changes: dict[str, Any], expected_status: str | None = None
    ) -> VideoRecord:
        changes["updated_at"] = _timestamp()
        assignments = ", ".join(f"{field} = :{field}" for field in changes)
        changes["id"] = video_id
        where = "id = :id"
        if expected_status is not None:
            changes["expected_status"] = expected_status
            where += " AND status = :expected_status"
        with self.database.connection() as connection:
            row = connection.execute(
                f"UPDATE videos SET {assignments} WHERE {where} RETURNING *", changes
            ).fetchone()
            if row is None:
                if expected_status is not None:
                    raise ValueError("Video state changed before the transition could be applied")
                raise KeyError(f"Video {video_id} does not exist")
        return _record_from_row(row)

    def list_videos(
        self,
        *,
        status: str | None = None,
        search: str | None = None,
        platform: str | None = None,
        page: int = 1,
        page_size: int = 50,
    ) -> tuple[list[VideoRecord], int]:
        if page < 1 or page_size < 1:
            raise ValueError("page and page_size must be positive")
        clauses: list[str] = []
        parameters: list[object] = []
        if status is not None:
            clauses.append("status = ?")
            parameters.append(status)
        if platform is not None:
            clauses.append("platform = ?")
            parameters.append(platform)
        if search:
            clauses.append("(title LIKE ? OR uploader LIKE ?)")
            term = f"%{search}%"
            parameters.extend((term, term))
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.database.connection() as connection:
            total = connection.execute(f"SELECT COUNT(*) FROM videos{where}", parameters).fetchone()[0]
            rows = connection.execute(
                f"SELECT * FROM videos{where} ORDER BY id DESC LIMIT ? OFFSET ?",
                [*parameters, page_size, (page - 1) * page_size],
            ).fetchall()
        return [_record_from_row(row) for row in rows], total

    def list_file_owners(self) -> list[VideoRecord]:
        with self.database.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM videos WHERE file_path IS NOT NULL"
            ).fetchall()
        return [_record_from_row(row) for row in rows]

    def list_by_status(self, status: str) -> list[VideoRecord]:
        with self.database.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM videos WHERE status = ? ORDER BY id DESC", (status,)
            ).fetchall()
        return [_record_from_row(row) for row in rows]

    def count_library_statuses(self) -> dict[str, int]:
        with self.database.connection() as connection:
            rows = connection.execute(
                "SELECT status, COUNT(*) AS count FROM videos "
                "WHERE status IN ('bank', 'used') GROUP BY status"
            ).fetchall()
        counts = {"bank": 0, "used": 0}
        counts.update({row["status"]: row["count"] for row in rows})
        return counts

    def recover_interrupted(self) -> int:
        message = "The previous operation was interrupted when the application stopped. Retry this video."
        placeholders = ", ".join("?" for _ in INTERRUPTED_STATUSES)
        with self.database.connection() as connection:
            cursor = connection.execute(
                f"""
                UPDATE videos
                SET status = 'failed', error_code = 'startup_interrupted',
                    error_message = ?, updated_at = ?
                WHERE status IN ({placeholders})
                """,
                (message, _timestamp(), *INTERRUPTED_STATUSES),
            )
        return cursor.rowcount

    @staticmethod
    def is_retryable(record: VideoRecord) -> bool:
        return record.status == "failed"

    @staticmethod
    def blocks_duplicate(record: VideoRecord) -> bool:
        return not VideoRepository.is_retryable(record)


def _timestamp() -> str:
    return datetime.now(UTC).isoformat()


def _record_values(record: VideoRecord) -> dict[str, object]:
    return {
        "platform": record.platform,
        "platform_video_id": record.platform_video_id,
        "copy_number": record.copy_number,
        "source_url": record.source_url,
        "canonical_url": record.canonical_url,
        "title": record.title,
        "uploader": record.uploader,
        "duration_seconds": record.duration_seconds,
        "width": record.width,
        "height": record.height,
        "file_size": record.file_size,
        "thumbnail_path": record.thumbnail_path,
        "file_path": record.file_path,
        "status": record.status,
        "progress_percent": record.progress_percent,
        "error_code": record.error_code,
        "error_message": record.error_message,
        "downloaded_at": record.downloaded_at,
        "used_at": record.used_at,
    }


def _record_from_row(row: sqlite3.Row) -> VideoRecord:
    return VideoRecord(**dict(row))
