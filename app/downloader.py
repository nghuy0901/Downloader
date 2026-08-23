"""Metadata-only wrapper around yt-dlp."""

from dataclasses import dataclass
from typing import Any

try:
    import yt_dlp
except ModuleNotFoundError:  # Allows the metadata boundary to be unit tested without the runtime extra.
    class _MissingYtDlp:
        class YoutubeDL:
            def __init__(self, *_: object, **__: object) -> None:
                raise ModuleNotFoundError("yt-dlp is required to extract video metadata")

    yt_dlp = _MissingYtDlp()  # type: ignore[assignment]


class MetadataExtractionError(RuntimeError):
    """yt-dlp could not provide usable metadata for a supported link."""

    def __init__(self, message: str, *, cause: Exception | None = None) -> None:
        super().__init__(message)
        self.cause = cause


class PlaylistNotSupportedError(MetadataExtractionError):
    """The result represents a playlist instead of one video."""


@dataclass(frozen=True, slots=True)
class MediaMetadata:
    platform: str
    video_id: str
    source_url: str
    canonical_url: str
    title: str
    uploader: str | None
    duration_seconds: float | None
    width: int | None
    height: int | None
    thumbnail_url: str | None


def extract_metadata(url: str) -> MediaMetadata:
    """Extract one video's metadata without downloading media or playlists."""
    try:
        with yt_dlp.YoutubeDL({"noplaylist": True, "quiet": True, "no_warnings": True}) as client:
            info = client.extract_info(url, download=False)
        if not isinstance(info, dict):
            raise MetadataExtractionError("The link did not resolve to a video")
        if info.get("_type") == "playlist" or info.get("entries") is not None:
            raise PlaylistNotSupportedError("Playlists are not supported")
        return metadata_from_info(url, info)
    except MetadataExtractionError:
        raise
    except Exception as error:
        raise MetadataExtractionError("Unable to read video metadata", cause=error) from error


def metadata_from_info(source_url: str, info: dict[str, Any]) -> MediaMetadata:
    """Map yt-dlp's extractor dictionary to the small application model."""
    platform = _platform(info)
    video_id = _text(info.get("id"))
    if video_id is None:
        raise MetadataExtractionError("The video metadata did not include an id")
    title = _text(info.get("title")) or video_id
    return MediaMetadata(
        platform=platform,
        video_id=video_id,
        source_url=source_url,
        canonical_url=_text(info.get("webpage_url")) or source_url,
        title=title,
        uploader=_text(info.get("uploader")) or _text(info.get("channel")),
        duration_seconds=_number(info.get("duration")),
        width=_integer(info.get("width")),
        height=_integer(info.get("height")),
        thumbnail_url=_text(info.get("thumbnail")),
    )


def _platform(info: dict[str, Any]) -> str:
    names = (info.get("extractor_key"), info.get("extractor"))
    for name in names:
        if not isinstance(name, str):
            continue
        platform = {"tiktok": "tiktok", "instagram": "instagram", "youtube": "youtube"}.get(name.lower())
        if platform is not None:
            return platform
    raise MetadataExtractionError("The link resolved to an unsupported platform")


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _integer(value: object) -> int | None:
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else None
