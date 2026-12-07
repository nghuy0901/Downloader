from copy import deepcopy
from dataclasses import asdict, fields
from gc import collect
from inspect import signature
from json import dumps as json_dumps
from pathlib import Path
from pickle import dumps as pickle_dumps
from weakref import ref

import pytest

import app.downloader as downloader_module
from app.downloader import (
    MediaDownloadError,
    MediaMetadata,
    MetadataExtractionError,
    PlaylistNotSupportedError,
    download_media,
    extract_metadata,
    metadata_from_info,
    select_download_formats,
)


def test_cookie_transfer_does_not_expand_the_public_api() -> None:
    metadata_parameters = (
        "platform",
        "video_id",
        "source_url",
        "canonical_url",
        "title",
        "uploader",
        "duration_seconds",
        "width",
        "height",
        "thumbnail_url",
        "download_info",
    )

    assert tuple(field.name for field in fields(MediaMetadata)) == metadata_parameters
    assert MediaMetadata.__match_args__ == metadata_parameters
    assert tuple(signature(MediaMetadata).parameters) == metadata_parameters
    assert tuple(signature(download_media).parameters) == (
        "url",
        "job_dir",
        "info",
        "progress_hook",
        "postprocessor_hook",
        "client_factory",
    )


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
    raw_info = {"extractor": "youtube", "id": "abc", "title": "Clip"}

    class Client:
        def __init__(self, options: dict[str, object]) -> None:
            captured["options"] = options
            self.cookiejar: list[object] = []

        def __enter__(self) -> "Client":
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def extract_info(self, url: str, *, download: bool) -> dict[str, object]:
            captured["url"] = url
            captured["download"] = download
            return raw_info

    monkeypatch.setattr("app.downloader.yt_dlp.YoutubeDL", Client)

    metadata = extract_metadata("https://youtu.be/abc")

    assert metadata.platform == "youtube"
    assert captured["url"] == "https://youtu.be/abc"
    assert captured["download"] is False
    assert captured["options"] == {"noplaylist": True, "quiet": True, "no_warnings": True}
    assert metadata.download_info is raw_info


def test_extract_metadata_removes_ytdlp_serialized_cookie_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    serialized_cookie = "sessionid=fresh-session; Domain=.tiktok.com; Path=/; Secure"
    captured: dict[str, dict[str, object]] = {}
    base_client = downloader_module.yt_dlp.YoutubeDL
    raw_info = {
        "extractor": "tiktok",
        "id": "123",
        "title": "Clip",
        "url": "https://v16.tiktok.com/video.mp4",
        "ext": "mp4",
        "vcodec": "h264",
        "acodec": "aac",
        "width": 720,
        "height": 1280,
        "formats": [
            {
                "format_id": "main",
                "url": "https://v16.tiktok.com/video.mp4",
                "ext": "mp4",
                "vcodec": "h264",
                "acodec": "aac",
                "width": 720,
                "height": 1280,
            }
        ],
    }

    class ControlledYDL(base_client):
        def extract_info(self, _: str, *, download: bool) -> dict[str, object]:
            assert download is False
            self._load_cookies(serialized_cookie, autoscope=False)
            processed = self.process_ie_result(deepcopy(raw_info), download=False)
            processed["nested"] = {
                "requested_formats": [{"cookies": serialized_cookie, "format_id": "nested"}],
                "cookies_note": "keep this unrelated field",
                "unrelated": {"cookies": {"enabled": True}},
            }
            captured["leaky"] = deepcopy(processed)
            captured["returned"] = processed
            return processed

    class DownloadYDL(base_client):
        def extract_info(self, *_: object, **__: object) -> dict[str, object]:
            raise AssertionError("download must not extract the URL a second time")

        def process_info(self, _: dict[str, object]) -> None:
            captured["download_cookie"] = {
                "value": next(iter(self.cookiejar)).value,
            }
            (tmp_path / "job" / "123.mp4").write_bytes(b"media")

    monkeypatch.setattr(downloader_module.yt_dlp, "YoutubeDL", ControlledYDL)

    metadata = extract_metadata("https://www.tiktok.com/@creator/video/123")
    leaky = captured["leaky"]
    info = metadata.download_info

    assert leaky["cookies"] == serialized_cookie
    assert leaky["formats"][0]["cookies"] == serialized_cookie  # type: ignore[index]
    assert info is captured["returned"]
    assert "cookies" not in info
    assert "cookies" not in info["formats"][0]  # type: ignore[index]
    assert "cookies" not in info["nested"]["requested_formats"][0]  # type: ignore[index]
    assert info["nested"]["cookies_note"] == "keep this unrelated field"  # type: ignore[index]
    assert info["nested"]["unrelated"]["cookies"] == {"enabled": True}  # type: ignore[index]
    assert "fresh-session" not in json_dumps(asdict(metadata), default=str)

    cookies = downloader_module._take_download_cookies(metadata)
    output = downloader_module._download_media(
        metadata.canonical_url,
        tmp_path / "job",
        info=info,
        cookies=cookies,
        client_factory=DownloadYDL,
    )

    assert output.name == "123.mp4"
    assert captured["download_cookie"] == {"value": "fresh-session"}
    assert metadata.download_info is info
    assert "cookies" not in info
    assert "cookies" not in info["formats"][0]  # type: ignore[index]
    assert "fresh-session" not in json_dumps(asdict(metadata), default=str)
    assert b"fresh-session" not in pickle_dumps(metadata)


def test_info_container_copy_is_cycle_safe_and_preserves_opaque_leaves() -> None:
    class Opaque:
        def __deepcopy__(self, _: object) -> object:
            raise AssertionError("opaque leaves must not be deep-copied")

    opaque = Opaque()
    info: dict[str, object] = {"formats": [{"opaque": opaque}]}
    info["cycle"] = info

    copied = downloader_module._copy_info_containers(info)

    assert copied is not info
    assert copied["formats"] is not info["formats"]
    assert copied["formats"][0] is not info["formats"][0]  # type: ignore[index]
    assert copied["formats"][0]["opaque"] is opaque  # type: ignore[index]
    assert copied["cycle"] is copied


def test_extracted_cookie_state_is_copied_into_the_reused_info_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw_info = {"extractor": "tiktok", "id": "123", "title": "Clip"}
    clients: dict[str, object] = {}
    closed: list[object] = []
    original_close = downloader_module.yt_dlp.YoutubeDL.close

    def extract_info(client: object, _: str, *, download: bool) -> dict[str, object]:
        assert download is False
        clients["extract"] = client
        client._load_cookies(  # type: ignore[attr-defined]
            "sessionid=fresh-session; Domain=.tiktok.com; Path=/; Secure", autoscope=False
        )
        return raw_info

    def process_ie_result(
        client: object, info: dict[str, object], *, download: bool
    ) -> dict[str, object]:
        assert info == raw_info
        assert download is True
        clients["download"] = client
        cookie = next(iter(client.cookiejar))  # type: ignore[attr-defined]
        assert (cookie.name, cookie.value) == ("sessionid", "fresh-session")
        extract_cookie = next(iter(clients["extract"].cookiejar))  # type: ignore[attr-defined]
        assert cookie is not extract_cookie
        output = tmp_path / "job" / "123.mp4"
        output.write_bytes(b"media")
        return info

    def close(client: object) -> None:
        closed.append(client)
        original_close(client)  # type: ignore[arg-type]

    monkeypatch.setattr(downloader_module.yt_dlp.YoutubeDL, "extract_info", extract_info)
    monkeypatch.setattr(downloader_module.yt_dlp.YoutubeDL, "process_ie_result", process_ie_result)
    monkeypatch.setattr(downloader_module.yt_dlp.YoutubeDL, "close", close)

    metadata = extract_metadata("https://www.tiktok.com/@creator/video/123")

    assert metadata.download_info is raw_info
    assert "fresh-session" not in json_dumps(asdict(metadata), default=str)
    assert "fresh-session" not in repr(deepcopy(metadata))
    assert b"fresh-session" not in pickle_dumps(metadata)

    cookies = downloader_module._take_download_cookies(metadata)
    output = downloader_module._download_media(
        metadata.canonical_url,
        tmp_path / "job",
        info=metadata.download_info,
        cookies=cookies,
    )

    assert output.name == "123.mp4"
    assert closed == [clients["extract"], clients["download"]]
    assert downloader_module._take_download_cookies(metadata) == ()


def test_cookie_registry_consumes_once_by_metadata_identity() -> None:
    first = metadata_from_info("https://youtu.be/x", {"extractor": "youtube", "id": "x"})
    second = metadata_from_info("https://youtu.be/x", {"extractor": "youtube", "id": "x"})

    assert first == second
    downloader_module._remember_download_cookies(first, ("first-secret",))
    downloader_module._remember_download_cookies(second, ("second-secret",))

    assert downloader_module._take_download_cookies(first) == ("first-secret",)
    assert downloader_module._take_download_cookies(first) == ()
    assert downloader_module._take_download_cookies(second) == ("second-secret",)


def test_cookie_registry_cleans_unconsumed_state_when_metadata_is_collected() -> None:
    metadata = metadata_from_info("https://youtu.be/x", {"extractor": "youtube", "id": "x"})
    metadata_id = id(metadata)
    downloader_module._remember_download_cookies(metadata, ("session-secret",))
    metadata_ref = ref(metadata)

    assert metadata_id in downloader_module._download_cookie_registry

    del metadata
    collect()

    assert metadata_ref() is None
    assert metadata_id not in downloader_module._download_cookie_registry


def test_extract_metadata_rejects_playlist_results(monkeypatch: pytest.MonkeyPatch) -> None:
    closed = False

    class Client:
        def __init__(self, _: dict[str, object]) -> None:
            pass

        def __enter__(self) -> "Client":
            return self

        def __exit__(self, *_: object) -> None:
            nonlocal closed
            closed = True

        def extract_info(self, _: str, *, download: bool) -> dict[str, object]:
            assert download is False
            return {"_type": "playlist", "entries": []}

    monkeypatch.setattr("app.downloader.yt_dlp.YoutubeDL", Client)

    with pytest.raises(PlaylistNotSupportedError):
        extract_metadata("https://www.youtube.com/watch?v=abc")

    assert closed is True


@pytest.mark.parametrize(
    ("info", "error_type", "error_name"),
    [
        ({"_type": "multi_video", "entries": []}, PlaylistNotSupportedError, "PlaylistNotSupportedError"),
        ({"ext": "jpg"}, MetadataExtractionError, "SingleVideoNotSupportedError"),
        ({"vcodec": "none"}, MetadataExtractionError, "SingleVideoNotSupportedError"),
        ({"formats": [{"vcodec": "none", "acodec": "mp4a"}]}, MetadataExtractionError, "SingleVideoNotSupportedError"),
    ],
)
def test_extract_metadata_rejects_results_that_are_not_one_video(
    info: dict[str, object], error_type: type[MetadataExtractionError], error_name: str
) -> None:
    class Client:
        def __init__(self, _: dict[str, object]) -> None:
            self.cookiejar: list[object] = []

        def __enter__(self) -> "Client":
            return self

        def __exit__(self, *_: object) -> None:
            return None

        def extract_info(self, _: str, *, download: bool) -> dict[str, object]:
            assert download is False
            return {"extractor": "instagram", "id": "post", **info}

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr("app.downloader.yt_dlp.YoutubeDL", Client)

        with pytest.raises(error_type, match="single video") as caught:
            extract_metadata("https://www.instagram.com/p/post")

    assert type(caught.value).__name__ == error_name


def test_format_selector_prefers_compatible_video_and_audio_with_orientation_caps() -> None:
    formats = [
        {"format_id": "4k", "ext": "mp4", "vcodec": "avc1.640033", "acodec": "none", "width": 3840, "height": 2160, "tbr": 9000},
        {"format_id": "landscape", "ext": "mp4", "vcodec": "avc1.640028", "acodec": "none", "width": 1920, "height": 1080, "tbr": 5000},
        {"format_id": "portrait-too-wide", "ext": "mp4", "vcodec": "avc1.640028", "acodec": "none", "width": 1200, "height": 1920, "tbr": 6000},
        {"format_id": "portrait", "ext": "webm", "vcodec": "vp9", "acodec": "none", "width": 1080, "height": 1920, "tbr": 4000},
        {"format_id": "aac", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 128},
        {"format_id": "opus", "ext": "webm", "vcodec": "none", "acodec": "opus", "abr": 160},
    ]

    selected = list(select_download_formats({"formats": formats}))

    assert len(selected) == 1
    assert [item["format_id"] for item in selected[0]["requested_formats"]] == [
        "landscape",
        "aac",
    ]


def test_format_selector_supports_portrait_up_to_1080_by_1920_without_unbounded_fallback() -> None:
    formats = [
        {"format_id": "portrait-2k", "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a", "width": 1440, "height": 2560, "tbr": 8000},
        {"format_id": "portrait-1080", "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a", "width": 1080, "height": 1920, "tbr": 5000},
    ]

    selected = list(select_download_formats({"formats": formats}))

    assert selected[0]["format_id"] == "portrait-1080"


def test_format_selector_fails_when_only_unbounded_video_exists() -> None:
    formats = [
        {"format_id": "4k", "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a", "width": 3840, "height": 2160},
    ]

    with pytest.raises(MediaDownloadError, match="1080-class limit"):
        list(select_download_formats({"formats": formats}))


def test_format_selector_prefers_separate_aac_over_progressive_incompatible_audio() -> None:
    formats = [
        {"format_id": "progressive-opus", "ext": "mp4", "vcodec": "avc1", "acodec": "opus", "width": 1920, "height": 1080, "tbr": 6000},
        {"format_id": "video-only", "ext": "mp4", "vcodec": "avc1", "acodec": "none", "width": 1920, "height": 1080, "tbr": 5000},
        {"format_id": "aac", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 128},
    ]

    selected = list(select_download_formats({"formats": formats}))

    assert [item["format_id"] for item in selected[0]["requested_formats"]] == [
        "video-only",
        "aac",
    ]


def test_format_selector_rejects_video_when_no_audio_option_is_available() -> None:
    formats = [
        {"format_id": "unknown", "ext": "mov", "vcodec": None, "acodec": None, "width": 640, "height": 360, "tbr": 500},
    ]

    with pytest.raises(MediaDownloadError, match="audio"):
        list(select_download_formats({"formats": formats}))


def test_format_selector_keeps_incompatible_fallback_merge_in_a_safe_container() -> None:
    formats = [
        {"format_id": "vp8", "format": "VP8", "ext": "webm", "vcodec": "vp8", "acodec": "none", "width": 1280, "height": 720, "tbr": 1000},
        {"format_id": "vorbis", "format": "Vorbis", "ext": "webm", "vcodec": "none", "acodec": "vorbis", "abr": 128},
    ]

    selected = list(select_download_formats({"formats": formats}))

    assert selected[0]["ext"] == "webm"


def test_format_selector_prefers_bounded_1080_quality_over_low_resolution_h264() -> None:
    formats = [
        {"format_id": "h264-360", "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a", "width": 640, "height": 360, "tbr": 800},
        {"format_id": "vp9-1080", "ext": "webm", "vcodec": "vp9", "acodec": "opus", "width": 1920, "height": 1080, "tbr": 3500},
    ]

    selected = list(select_download_formats({"formats": formats}))

    assert selected[0]["format_id"] == "vp9-1080"


def test_download_media_uses_python_api_hooks_and_returns_the_single_output(tmp_path: Path) -> None:
    captured: dict[str, object] = {}
    progress_events: list[dict[str, object]] = []
    postprocessor_events: list[dict[str, object]] = []

    class FakeYoutubeDL:
        def __init__(self, options: dict[str, object]) -> None:
            captured.update(options)

        def __enter__(self) -> "FakeYoutubeDL":
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def extract_info(self, url: str, *, download: bool) -> dict[str, object]:
            assert url == "https://youtu.be/video"
            assert download is True
            output = tmp_path / "job" / "video.mp4"
            output.parent.mkdir(exist_ok=True)
            output.write_bytes(b"media")
            captured["progress_hooks"][0]({"status": "finished", "filename": str(output)})  # type: ignore[index]
            captured["postprocessor_hooks"][0]({"status": "finished", "info_dict": {"filepath": str(output)}})  # type: ignore[index]
            return {"id": "video", "filepath": str(output), "requested_downloads": [{"filepath": str(output)}]}

    output = download_media(
        "https://youtu.be/video",
        tmp_path / "job",
        progress_hook=progress_events.append,
        postprocessor_hook=postprocessor_events.append,
        client_factory=FakeYoutubeDL,
    )

    assert output == tmp_path / "job" / "video.mp4"
    assert captured["noplaylist"] is True
    assert captured["quiet"] is True
    assert captured["format"] is select_download_formats
    assert captured["outtmpl"] == str(tmp_path / "job" / "%(id)s.%(ext)s")
    assert "merge_output_format" not in captured
    assert progress_events[0]["status"] == "finished"
    assert postprocessor_events[0]["status"] == "finished"


def test_download_media_processes_reused_info_without_extracting_again(tmp_path: Path) -> None:
    raw_info = {
        "extractor": "tiktok",
        "id": "123",
        "title": "Clip",
        "formats": [
            {
                "format_id": "download",
                "ext": "mp4",
                "vcodec": "avc1",
                "acodec": "mp4a",
                "width": 720,
                "height": 1280,
            }
        ],
    }
    captured: dict[str, object] = {}

    class FakeYoutubeDL:
        def __init__(self, options: dict[str, object]) -> None:
            captured["options"] = options

        def __enter__(self) -> "FakeYoutubeDL":
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def extract_info(self, *_: object, **__: object) -> dict[str, object]:
            raise AssertionError("download must not extract the URL a second time")

        def process_ie_result(
            self, info: dict[str, object], *, download: bool
        ) -> dict[str, object]:
            captured["info"] = info
            captured["download"] = download
            output = tmp_path / "job" / "123.mp4"
            output.write_bytes(b"media")
            return info

    output = download_media(
        "https://www.tiktok.com/@creator/video/123",
        tmp_path / "job",
        info=raw_info,
        client_factory=FakeYoutubeDL,
    )

    options = captured["options"]
    processed_info = captured["info"]
    assert output == tmp_path / "job" / "123.mp4"
    assert processed_info == raw_info
    assert processed_info is not raw_info
    assert processed_info["formats"] is not raw_info["formats"]  # type: ignore[index]
    assert captured["download"] is True
    assert options["format"] is select_download_formats  # type: ignore[index]
    assert options["outtmpl"] == str(tmp_path / "job" / "%(id)s.%(ext)s")  # type: ignore[index]


def test_download_media_wraps_reused_info_processing_errors(tmp_path: Path) -> None:
    raw_info = {"extractor": "tiktok", "id": "123", "title": "Clip"}
    closed = False

    class BrokenYoutubeDL:
        def __init__(self, _: dict[str, object]) -> None:
            pass

        def __enter__(self) -> "BrokenYoutubeDL":
            return self

        def __exit__(self, *_: object) -> None:
            nonlocal closed
            closed = True

        def extract_info(self, *_: object, **__: object) -> dict[str, object]:
            raise AssertionError("download must not extract the URL a second time")

        def process_ie_result(self, *_: object, **__: object) -> dict[str, object]:
            raise TimeoutError("download timed out")

    with pytest.raises(MediaDownloadError) as caught:
        download_media(
            "https://www.tiktok.com/@creator/video/123",
            tmp_path / "job",
            info=raw_info,
            client_factory=BrokenYoutubeDL,
        )

    assert isinstance(caught.value.cause, TimeoutError)
    assert closed is True


def test_download_media_validates_reused_info_output_count(tmp_path: Path) -> None:
    class MissingYoutubeDL:
        def __init__(self, _: dict[str, object]) -> None:
            pass

        def __enter__(self) -> "MissingYoutubeDL":
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def extract_info(self, *_: object, **__: object) -> dict[str, object]:
            raise AssertionError("download must not extract the URL a second time")

        def process_ie_result(
            self, info: dict[str, object], *, download: bool
        ) -> dict[str, object]:
            assert download is True
            return info

    with pytest.raises(MediaDownloadError, match="exactly one media file"):
        download_media(
            "https://www.tiktok.com/@creator/video/123",
            tmp_path / "job",
            info={"extractor": "tiktok", "id": "123", "title": "Clip"},
            client_factory=MissingYoutubeDL,
        )


def test_download_media_rejects_missing_or_multiple_final_outputs(tmp_path: Path) -> None:
    class MissingYoutubeDL:
        def __init__(self, _: dict[str, object]) -> None:
            pass

        def __enter__(self) -> "MissingYoutubeDL":
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def extract_info(self, _: str, *, download: bool) -> dict[str, object]:
            assert download is True
            return {"id": "video"}

    with pytest.raises(MediaDownloadError, match="exactly one media file"):
        download_media("https://youtu.be/video", tmp_path / "missing", client_factory=MissingYoutubeDL)

    class MultipleYoutubeDL(MissingYoutubeDL):
        def extract_info(self, _: str, *, download: bool) -> dict[str, object]:
            job_dir = tmp_path / "multiple"
            job_dir.mkdir(exist_ok=True)
            (job_dir / "one.mp4").write_bytes(b"one")
            (job_dir / "two.mkv").write_bytes(b"two")
            return {"id": "video"}

    with pytest.raises(MediaDownloadError, match="exactly one media file"):
        download_media("https://youtu.be/video", tmp_path / "multiple", client_factory=MultipleYoutubeDL)


def test_download_media_resolves_the_default_ytdlp_factory_at_call_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Client:
        def __init__(self, _: dict[str, object]) -> None:
            pass

        def __enter__(self) -> "Client":
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def extract_info(self, _: str, *, download: bool) -> dict[str, object]:
            assert download is True
            (tmp_path / "job" / "video.mp4").write_bytes(b"video")
            return {"id": "video"}

    monkeypatch.setattr("app.downloader.yt_dlp.YoutubeDL", Client)

    assert download_media("https://youtu.be/video", tmp_path / "job").name == "video.mp4"


def test_pinterest_direct_mp4_without_reported_audio_codec():
    direct = {
        "format_id": "V_720P", "width": 1080, "height": 1920,
        "vcodec": None, "acodec": None, "protocol": "https", "ext": "mp4",
    }
    oversized = {**direct, "format_id": "too-large", "width": 2160, "height": 3840}
    assert list(select_download_formats({
        "formats": [oversized, direct],
    }, pinterest_source=True)) == [direct]
    with pytest.raises(MediaDownloadError):
        list(select_download_formats({"extractor_key": "Youtube", "formats": [direct]}))
