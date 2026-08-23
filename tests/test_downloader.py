import pytest

from app.downloader import PlaylistNotSupportedError, extract_metadata, metadata_from_info


@pytest.mark.parametrize(
    ("source_url", "info", "platform"),
    [
        (
            "https://www.tiktok.com/@creator/video/123",
            {
                "extractor_key": "TikTok",
                "id": "123",
                "webpage_url": "https://www.tiktok.com/@creator/video/123",
                "title": "A TikTok clip",
                "uploader": "creator",
                "duration": 12.5,
                "width": 1080,
                "height": 1920,
                "thumbnail": "https://cdn.example/tiktok.jpg",
            },
            "tiktok",
        ),
        (
            "https://www.instagram.com/reel/CxYz_12",
            {
                "extractor": "Instagram",
                "id": "CxYz_12",
                "webpage_url": "https://www.instagram.com/reel/CxYz_12/",
                "title": "An Instagram reel",
                "uploader": "creator",
                "duration": 20,
                "width": 1080,
                "height": 1920,
                "thumbnail": "https://cdn.example/instagram.jpg",
            },
            "instagram",
        ),
        (
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            {
                "extractor_key": "Youtube",
                "id": "dQw4w9WgXcQ",
                "webpage_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "title": "A YouTube video",
                "uploader": "creator",
                "duration": 212.0,
                "width": 1920,
                "height": 1080,
                "thumbnail": "https://cdn.example/youtube.jpg",
            },
            "youtube",
        ),
    ],
)
def test_metadata_from_complete_platform_info(
    source_url: str, info: dict[str, object], platform: str
) -> None:
    metadata = metadata_from_info(source_url, info)

    assert metadata.platform == platform
    assert metadata.video_id == info["id"]
    assert metadata.source_url == source_url
    assert metadata.canonical_url == info["webpage_url"]
    assert metadata.title == info["title"]
    assert metadata.uploader == "creator"
    assert metadata.duration_seconds == info["duration"]
    assert metadata.width == info["width"]
    assert metadata.height == info["height"]
    assert metadata.thumbnail_url == info["thumbnail"]


def test_metadata_title_falls_back_to_video_id() -> None:
    metadata = metadata_from_info(
        "https://youtu.be/dQw4w9WgXcQ", {"extractor": "youtube", "id": "dQw4w9WgXcQ"}
    )

    assert metadata.title == "dQw4w9WgXcQ"
    assert metadata.canonical_url == "https://youtu.be/dQw4w9WgXcQ"


def test_extract_metadata_uses_metadata_only_client_options(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    class Client:
        def __init__(self, options: dict[str, object]) -> None:
            captured["options"] = options

        def __enter__(self) -> "Client":
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def extract_info(self, url: str, *, download: bool) -> dict[str, object]:
            captured["url"] = url
            captured["download"] = download
            return {"extractor": "youtube", "id": "abc", "title": "Clip"}

    monkeypatch.setattr("app.downloader.yt_dlp.YoutubeDL", Client)

    metadata = extract_metadata("https://youtu.be/abc")

    assert metadata.platform == "youtube"
    assert captured["url"] == "https://youtu.be/abc"
    assert captured["download"] is False
    assert captured["options"] == {"noplaylist": True, "quiet": True, "no_warnings": True}


def test_extract_metadata_rejects_playlist_results(monkeypatch: pytest.MonkeyPatch) -> None:
    class Client:
        def __init__(self, _: dict[str, object]) -> None:
            pass

        def __enter__(self) -> "Client":
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def extract_info(self, _: str, *, download: bool) -> dict[str, object]:
            assert download is False
            return {"_type": "playlist", "entries": []}

    monkeypatch.setattr("app.downloader.yt_dlp.YoutubeDL", Client)

    with pytest.raises(PlaylistNotSupportedError):
        extract_metadata("https://www.youtube.com/watch?v=abc")
