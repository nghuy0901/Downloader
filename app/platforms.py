"""Strict classification for supported public video URLs."""

from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit


class UnsupportedUrlError(ValueError):
    """The URL is not a supported single public video link."""


@dataclass(frozen=True, slots=True)
class PlatformHint:
    platform: str
    normalized_url: str
    video_id: str | None


def classify_url(url: str) -> PlatformHint:
    """Return a trusted, query-free URL for a supported single video."""
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except (TypeError, ValueError) as error:
        raise UnsupportedUrlError("Enter a supported public video URL") from error
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or port is not None
    ):
        raise UnsupportedUrlError("Enter a supported public video URL")

    host = parsed.hostname.lower()
    if "//" in parsed.path:
        raise UnsupportedUrlError("Enter a supported public video URL")
    path = [part for part in parsed.path.split("/") if part]
    if (
        host in {"tiktok.com", "www.tiktok.com", "m.tiktok.com"}
        and len(path) == 3
        and path[0].startswith("@")
        and _tiktok_user(path[0][1:])
    ):
        if path[1] == "video" and path[2].isdigit():
            return _hint("tiktok", host, f"/@{path[0][1:]}/video/{path[2]}", path[2])
    if host in {"vm.tiktok.com", "vt.tiktok.com"} and len(path) == 1 and _code(path[0]):
        return _hint("tiktok", host, f"/{path[0]}")
    if host in {"tiktok.com", "www.tiktok.com"} and len(path) == 2 and path[0] == "t" and _code(path[1]):
        return _hint("tiktok", host, f"/t/{path[1]}")
    if host in {"instagram.com", "www.instagram.com"} and len(path) == 2:
        if path[0] in {"p", "reel", "reels"} and _code(path[1]):
            return _hint("instagram", host, f"/{path[0]}/{path[1]}", path[1])
    if host in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
        if path == ["watch"]:
            video_ids = parse_qs(parsed.query, keep_blank_values=True).get("v", [])
            if len(video_ids) == 1 and _youtube_id(video_ids[0]):
                return _hint("youtube", host, f"/watch?v={video_ids[0]}", video_ids[0])
        if len(path) == 2 and path[0] in {"shorts", "live"} and _youtube_id(path[1]):
            return _hint("youtube", host, f"/{path[0]}/{path[1]}", path[1])
    if host == "pin.it" and len(path) == 1 and _code(path[0]) and len(path[0]) <= 64:
        return _hint("pinterest", host, f"/{path[0]}")
    if (
        host in {"pinterest.com", "www.pinterest.com"}
        and len(path) in {2, 3}
        and path[0] == "pin"
        and path[1].isascii()
        and path[1].isdigit()
        and len(path[1]) <= 32
        and (len(path) == 2 or path[2] == "sent")
    ):
        return _hint("pinterest", "www.pinterest.com", f"/pin/{path[1]}/", path[1])
    if host == "youtu.be" and len(path) == 1 and _youtube_id(path[0]):
        return _hint("youtube", host, f"/{path[0]}", path[0])
    raise UnsupportedUrlError("Enter a supported public video URL")


def _hint(platform: str, host: str, path: str, video_id: str | None = None) -> PlatformHint:
    return PlatformHint(
        platform=platform, normalized_url=f"https://{host}{path}", video_id=video_id
    )


def _code(value: str) -> bool:
    return bool(value) and all(character.isascii() and (character.isalnum() or character in "_-") for character in value)


def _youtube_id(value: str) -> bool:
    return len(value) == 11 and _code(value)


def _tiktok_user(value: str) -> bool:
    return bool(value) and all(
        character.isascii() and (character.isalnum() or character in "_.-") for character in value
    )
