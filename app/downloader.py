"""Small Python API boundary around yt-dlp metadata and media downloads."""

from collections.abc import Callable, Iterator
from copy import copy
from dataclasses import dataclass, field
from functools import partial
from http.cookiejar import Cookie
from pathlib import Path
from threading import Lock
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from weakref import ReferenceType, ref

import yt_dlp

from app.platforms import UnsupportedUrlError, classify_url


class MetadataExtractionError(RuntimeError):
    """yt-dlp could not provide usable metadata for a supported link."""

    def __init__(self, message: str, *, cause: Exception | None = None) -> None:
        super().__init__(message)
        self.cause = cause


class SingleVideoNotSupportedError(MetadataExtractionError):
    """The public link does not resolve to exactly one downloadable video."""


class PlaylistNotSupportedError(SingleVideoNotSupportedError):
    """The result represents a playlist instead of one video."""


class MediaDownloadError(RuntimeError):
    """yt-dlp did not produce one usable media file."""

    def __init__(self, message: str, *, cause: Exception | None = None) -> None:
        super().__init__(message)
        self.cause = cause


@dataclass(frozen=True, slots=True, weakref_slot=True)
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
    download_info: dict[str, Any] | None = field(default=None, repr=False, compare=False)


_download_cookie_registry: dict[
    int, tuple[ReferenceType[MediaMetadata], tuple[Cookie, ...]]
] = {}
_download_cookie_lock = Lock()


def _remember_download_cookies(
    metadata: MediaMetadata, cookies: tuple[Cookie, ...]
) -> None:
    if not cookies:
        return
    metadata_id = id(metadata)

    def cleanup(reference: ReferenceType[MediaMetadata]) -> None:
        with _download_cookie_lock:
            current = _download_cookie_registry.get(metadata_id)
            if current is not None and current[0] is reference:
                _download_cookie_registry.pop(metadata_id, None)

    reference = ref(metadata, cleanup)
    with _download_cookie_lock:
        _download_cookie_registry[metadata_id] = (reference, cookies)


def _take_download_cookies(metadata: MediaMetadata) -> tuple[Cookie, ...]:
    with _download_cookie_lock:
        entry = _download_cookie_registry.pop(id(metadata), None)
    if entry is None or entry[0]() is not metadata:
        return ()
    return entry[1]


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _resolve_pinterest_short_url(url: str) -> str:
    hint = classify_url(url)
    if hint.platform != "pinterest" or hint.video_id is not None:
        raise MetadataExtractionError("Expected a Pinterest short URL")
    code = urlsplit(hint.normalized_url).path[1:]
    request = Request(
        f"https://api.pinterest.com/url_shortener/{code}/redirect/",
        method="HEAD",
    )
    try:
        with build_opener(_NoRedirect()).open(request, timeout=8):
            raise MetadataExtractionError("Pinterest did not return a Pin link")
    except HTTPError as error:
        with error:
            if error.code not in {301, 302, 303, 307, 308}:
                raise MetadataExtractionError("The Pinterest short link is unavailable", cause=error) from error
            target = error.headers.get("Location", "")
    try:
        destination = classify_url(target)
    except UnsupportedUrlError as error:
        raise MetadataExtractionError("The Pinterest short link did not resolve to a Pin") from error
    if destination.platform != "pinterest" or destination.video_id is None:
        raise MetadataExtractionError("The Pinterest short link did not resolve to a Pin")
    return destination.normalized_url


def extract_metadata(url: str) -> MediaMetadata:
    """Extract one video's metadata without downloading media or playlists."""
    try:
        host = urlsplit(url).hostname
        options = {"noplaylist": True, "quiet": True, "no_warnings": True}
        if host in {"pin.it", "www.pinterest.com", "pinterest.com"}:
            options["allowed_extractors"] = ["Pinterest"]
        extraction_url = _resolve_pinterest_short_url(url) if host == "pin.it" else url
        with yt_dlp.YoutubeDL(options) as client:
            info = client.extract_info(extraction_url, download=False)
            if not isinstance(info, dict):
                raise MetadataExtractionError("The link did not resolve to a video")
            _validate_single_video_info(info)
            cookies = tuple(copy(cookie) for cookie in client.cookiejar)
            _remove_serialized_cookies(info)
        metadata = metadata_from_info(url, info)
        _remember_download_cookies(metadata, cookies)
        return metadata
    except MetadataExtractionError:
        raise
    except Exception as error:
        raise MetadataExtractionError("Unable to read video metadata", cause=error) from error


def _validate_single_video_info(info: dict[str, Any]) -> None:
    if info.get("_type") in {"playlist", "multi_video"} or info.get("entries") is not None:
        raise PlaylistNotSupportedError("Only a single video is supported")
    if (
        str(info.get("ext") or "").lower() in {"jpg", "jpeg", "png", "webp"}
        or info.get("vcodec") == "none"
        or (
            info.get("formats") is not None
            and not any(
                isinstance(item, dict) and item.get("vcodec") not in (None, "none")
                for item in info["formats"]
            )
        )
    ):
        raise SingleVideoNotSupportedError("Only a single video is supported")


def _remove_serialized_cookies(value: object) -> None:
    if isinstance(value, dict):
        if isinstance(value.get("cookies"), str):
            value.pop("cookies")
        for item in value.values():
            _remove_serialized_cookies(item)
    elif isinstance(value, list):
        for item in value:
            _remove_serialized_cookies(item)


def _copy_info_containers(
    value: object, memo: dict[int, object] | None = None
) -> object:
    memo = {} if memo is None else memo
    existing = memo.get(id(value))
    if existing is not None:
        return existing
    if isinstance(value, dict):
        copied: dict[object, object] = {}
        memo[id(value)] = copied
        copied.update(
            (key, _copy_info_containers(item, memo)) for key, item in value.items()
        )
        return copied
    if isinstance(value, list):
        copied_list: list[object] = []
        memo[id(value)] = copied_list
        copied_list.extend(_copy_info_containers(item, memo) for item in value)
        return copied_list
    return value


def select_download_formats(context: dict[str, Any], *, pinterest_source: bool = False) -> Iterator[dict[str, Any]]:
    """Select one bounded source, preferring browser-compatible codecs and containers."""
    formats = context.get("formats") or []
    videos = [item for item in formats if _is_video(item) and _within_resolution_cap(item)]
    if not videos:
        raise MediaDownloadError("No video format is available within the 1080-class limit")
    audios = [item for item in formats if _is_audio(item)]
    progressive = [item for item in videos if item.get("acodec") not in (None, "none")]
    video_only = [item for item in videos if item.get("acodec") in (None, "none")]
    best_progressive = max(progressive, key=_video_score) if progressive else None
    if not audios:
        if best_progressive is None and pinterest_source:
            # Pinterest's direct MP4 often omits codec metadata. FFprobe
            # verifies the actual video and audio after it is downloaded.
            direct = [
                item for item in videos
                if item.get("acodec") is None
                and item.get("protocol") == "https"
                and item.get("ext") == "mp4"
            ]
            if direct:
                yield max(direct, key=_video_score)
                return
        if best_progressive is None:
            raise MediaDownloadError("No audio format is available for this video")
        yield best_progressive
        return
    if not video_only:
        yield best_progressive
        return
    video = max(video_only, key=_video_score)
    audio = max(audios, key=_audio_score)
    if best_progressive is not None and _video_score(best_progressive) >= _merged_score(video, audio):
        yield best_progressive
        return
    yield {
        "format_id": f"{video.get('format_id')}+{audio.get('format_id')}",
        "format": "+".join(
            str(value) for value in (video.get("format"), audio.get("format")) if value
        ),
        "ext": _merge_extension(video, audio),
        "requested_formats": [video, audio],
        "protocol": "+".join(
            str(value) for value in (video.get("protocol"), audio.get("protocol")) if value
        ),
        "width": video.get("width"),
        "height": video.get("height"),
        "vcodec": video.get("vcodec"),
        "acodec": audio.get("acodec"),
        "tbr": float(video.get("tbr") or 0) + float(audio.get("tbr") or audio.get("abr") or 0),
    }


def download_media(
    url: str,
    job_dir: Path,
    *,
    info: dict[str, Any] | None = None,
    progress_hook: Callable[[dict[str, Any]], None] | None = None,
    postprocessor_hook: Callable[[dict[str, Any]], None] | None = None,
    client_factory: Callable[[dict[str, Any]], Any] | None = None,
) -> Path:
    """Download exactly one video into an isolated job directory."""
    return _download_media(
        url,
        job_dir,
        info=info,
        progress_hook=progress_hook,
        postprocessor_hook=postprocessor_hook,
        client_factory=client_factory,
    )


def _download_media(
    url: str,
    job_dir: Path,
    *,
    info: dict[str, Any] | None = None,
    cookies: tuple[Cookie, ...] = (),
    progress_hook: Callable[[dict[str, Any]], None] | None = None,
    postprocessor_hook: Callable[[dict[str, Any]], None] | None = None,
    client_factory: Callable[[dict[str, Any]], Any] | None = None,
) -> Path:
    pinterest_source = urlsplit(url).hostname in {"www.pinterest.com", "pinterest.com"}
    job_dir.mkdir(parents=True, exist_ok=True)
    options: dict[str, Any] = {
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "format": partial(select_download_formats, pinterest_source=True) if pinterest_source else select_download_formats,
        "outtmpl": str(job_dir / "%(id)s.%(ext)s"),
        "progress_hooks": [progress_hook] if progress_hook else [],
        "postprocessor_hooks": [postprocessor_hook] if postprocessor_hook else [],
    }
    try:
        with (client_factory or yt_dlp.YoutubeDL)(options) as client:
            for cookie in cookies:
                client.cookiejar.set_cookie(copy(cookie))
            if info is None:
                client.extract_info(url, download=True)
            else:
                client.process_ie_result(_copy_info_containers(info), download=True)
    except MediaDownloadError:
        raise
    except Exception as error:
        raise MediaDownloadError("Unable to download the video", cause=error) from error
    outputs = [path for path in job_dir.rglob("*") if _is_final_media_file(path)]
    if len(outputs) != 1:
        raise MediaDownloadError("The download did not produce exactly one media file")
    return outputs[0]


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
        download_info=info,
    )


def _platform(info: dict[str, Any]) -> str:
    names = (info.get("extractor_key"), info.get("extractor"))
    for name in names:
        if not isinstance(name, str):
            continue
        platform = {"tiktok": "tiktok", "instagram": "instagram", "youtube": "youtube", "pinterest": "pinterest"}.get(name.lower())
        if platform is not None:
            return platform
    raise MetadataExtractionError("The link resolved to an unsupported platform")


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _integer(value: object) -> int | None:
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else None


def _is_video(item: object) -> bool:
    return (
        isinstance(item, dict)
        and item.get("vcodec") != "none"
        and isinstance(item.get("width"), (int, float))
        and isinstance(item.get("height"), (int, float))
    )


def _is_audio(item: object) -> bool:
    return (
        isinstance(item, dict)
        and item.get("vcodec") == "none"
        and item.get("acodec") not in (None, "none")
    )


def _within_resolution_cap(item: dict[str, Any]) -> bool:
    width = item.get("width")
    height = item.get("height")
    if not isinstance(width, (int, float)) or not isinstance(height, (int, float)):
        return False
    if width >= height:
        return width <= 1920 and height <= 1080
    return width <= 1080 and height <= 1920


def _video_score(item: dict[str, Any]) -> tuple[float, float, bool, bool, bool, float]:
    codec = str(item.get("vcodec") or "").lower()
    audio = str(item.get("acodec") or "").lower()
    return (
        float(item.get("width") or 0) * float(item.get("height") or 0),
        float(item.get("fps") or 0),
        codec.startswith(("avc1", "h264")),
        item.get("ext") == "mp4",
        audio.startswith(("mp4a", "aac")),
        float(item.get("tbr") or 0),
    )


def _audio_score(item: dict[str, Any]) -> tuple[bool, bool, float]:
    codec = str(item.get("acodec") or "").lower()
    return (
        codec.startswith(("mp4a", "aac")),
        item.get("ext") in {"m4a", "mp4"},
        float(item.get("abr") or item.get("tbr") or 0),
    )


def _merged_score(
    video: dict[str, Any], audio: dict[str, Any]
) -> tuple[float, float, bool, bool, bool, float]:
    video_score = _video_score(video)
    audio_codec = str(audio.get("acodec") or "").lower()
    return (
        video_score[0],
        video_score[1],
        video_score[2],
        video_score[3],
        audio_codec.startswith(("mp4a", "aac")),
        video_score[5],
    )


def _merge_extension(video: dict[str, Any], audio: dict[str, Any]) -> str:
    video_codec = str(video.get("vcodec") or "").lower()
    audio_codec = str(audio.get("acodec") or "").lower()
    if (
        video.get("ext") in {"mp4", "m4v", "mov"}
        and audio.get("ext") in {"m4a", "mp4"}
        and video_codec.startswith(("avc1", "h264"))
        and audio_codec.startswith(("mp4a", "aac"))
    ):
        return "mp4"
    if video.get("ext") == audio.get("ext") == "webm":
        return "webm"
    return "mkv"


def _is_final_media_file(path: Path) -> bool:
    if not path.is_file() or path.is_symlink():
        return False
    return path.suffix.lower() not in {
        ".part",
        ".ytdl",
        ".json",
        ".jpg",
        ".jpeg",
        ".png",
        ".webp",
        ".description",
    }
