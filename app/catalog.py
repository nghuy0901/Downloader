"""Inspect supported links and reserve local video catalog records."""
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


@dataclass(frozen=True, slots=True)
class InspectionResult:
    metadata: MediaMetadata
    duplicate: VideoRecord | None
    location: str | None


@dataclass(frozen=True, slots=True)
class ReservationResult:
    record: VideoRecord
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

    def inspect(self, url: str, *, allow_duplicate: bool = False) -> InspectionResult:
        hint = classify_url(url)
        if hint.video_id is not None and not allow_duplicate:
            existing = self.repository.get_latest_blocking(hint.platform, hint.video_id)
            if existing is not None:
                return InspectionResult(_metadata_from_record(existing), existing, existing.status)
        metadata = self.metadata_extractor(hint.normalized_url)
        if metadata.platform != hint.platform:
            raise MetadataExtractionError("The link resolved to a different platform")
        existing = self.repository.get_latest_blocking(metadata.platform, metadata.video_id)
        return InspectionResult(metadata, existing, existing.status if existing else None)

    def reserve(
        self,
        metadata: MediaMetadata,
        *,
        allow_duplicate: bool,
        retry_record_id: int | None = None,
    ) -> ReservationResult:
        record, duplicate, location = self.repository.reserve_download(
            _record(metadata), allow_duplicate=allow_duplicate, retry_record_id=retry_record_id
        )
        if duplicate:
            return ReservationResult(record, True, location)
        if location == "retry":
            try:
                record = self.repository.transition(record.id, "checking", **_metadata_changes(metadata))
            except ValueError:
                winner = self.repository.get_latest_blocking(metadata.platform, metadata.video_id)
                if winner is None:
                    raise
                return ReservationResult(winner, True, winner.status)
        return ReservationResult(record, False, location)

    def prepare(self, url: str) -> PreparationResult:
        inspection = self.inspect(url)
        if inspection.duplicate is not None:
            return PreparationResult(
                record=inspection.duplicate,
                metadata=inspection.metadata,
                duplicate=True,
                location=inspection.location or inspection.duplicate.status,
            )
        reservation = self.reserve(inspection.metadata, allow_duplicate=False)
        return PreparationResult(
            record=reservation.record,
            metadata=inspection.metadata,
            duplicate=reservation.duplicate,
            location=reservation.location,
        )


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
