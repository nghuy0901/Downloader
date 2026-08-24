"""Prepare supported links for the local video catalog."""

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

from app.database import VideoRecord, VideoRepository
from app.downloader import MediaMetadata, MetadataExtractionError, extract_metadata
from app.platforms import classify_url


@dataclass(frozen=True, slots=True)
class PreparationResult:
    record: VideoRecord
    metadata: MediaMetadata
    duplicate: bool
    location: str


class VideoCatalog:
    """Registers metadata while respecting the repository's status lifecycle."""

    def __init__(
        self,
        repository: VideoRepository,
        *,
        metadata_extractor: Callable[[str], MediaMetadata] = extract_metadata,
    ) -> None:
        self.repository = repository
        self.metadata_extractor = metadata_extractor

    def prepare(self, url: str) -> PreparationResult:
        hint = classify_url(url)
        if hint.video_id is not None:
            existing = self.repository.get_latest_blocking(hint.platform, hint.video_id)
            if existing is not None:
                return PreparationResult(
                    record=existing,
                    metadata=_metadata_from_record(existing),
                    duplicate=True,
                    location=existing.status,
                )
        metadata = self.metadata_extractor(hint.normalized_url)
        if metadata.platform != hint.platform:
            raise MetadataExtractionError("The link resolved to a different platform")
        existing = self.repository.get_latest_blocking(metadata.platform, metadata.video_id)
        if existing is None:
            existing = self.repository.get_by_platform_video_id(metadata.platform, metadata.video_id)
        if existing is not None:
            return self._existing(existing, metadata)
        try:
            record = self.repository.insert(_record(metadata))
        except sqlite3.IntegrityError:
            winner = self.repository.get_latest_blocking(metadata.platform, metadata.video_id)
            if winner is None:
                winner = self.repository.get_by_platform_video_id(
                    metadata.platform, metadata.video_id
                )
            if winner is None:
                raise
            return self._existing(winner, metadata)
        return PreparationResult(record=record, metadata=metadata, duplicate=False, location="new")

    def _existing(self, record: VideoRecord, metadata: MediaMetadata) -> PreparationResult:
        if self.repository.blocks_duplicate(record):
            return PreparationResult(record=record, metadata=metadata, duplicate=True, location=record.status)
        try:
            retried = self.repository.transition(record.id, "checking", **_metadata_changes(metadata))
        except ValueError:
            winner = self.repository.get_by_id(record.id)
            if winner is None or winner.status == "failed":
                raise
            return PreparationResult(record=winner, metadata=metadata, duplicate=True, location=winner.status)
        return PreparationResult(record=retried, metadata=metadata, duplicate=False, location="retry")


def _record(metadata: MediaMetadata) -> VideoRecord:
    return VideoRecord(
        platform=metadata.platform,
        platform_video_id=metadata.video_id,
        source_url=metadata.source_url,
        canonical_url=metadata.canonical_url,
        title=metadata.title,
        uploader=metadata.uploader,
        duration_seconds=metadata.duration_seconds,
        width=metadata.width,
        height=metadata.height,
    )


def _metadata_from_record(record: VideoRecord) -> MediaMetadata:
    return MediaMetadata(
        platform=record.platform,
        video_id=record.platform_video_id,
        source_url=record.source_url,
        canonical_url=record.canonical_url,
        title=record.title,
        uploader=record.uploader,
        duration_seconds=record.duration_seconds,
        width=record.width,
        height=record.height,
        thumbnail_url=None,
    )


def _metadata_changes(metadata: MediaMetadata) -> dict[str, object]:
    return {
        "source_url": metadata.source_url,
        "canonical_url": metadata.canonical_url,
        "title": metadata.title,
        "uploader": metadata.uploader,
        "duration_seconds": metadata.duration_seconds,
        "width": metadata.width,
        "height": metadata.height,
    }
