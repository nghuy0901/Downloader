import pytest

from app.platforms import UnsupportedUrlError, classify_url


@pytest.mark.parametrize(
    ("url", "platform", "normalized_url", "video_id"),
    [
        ("https://www.tiktok.com/@creator/video/1234567890?is_copy_url=1", "tiktok", "https://www.tiktok.com/@creator/video/1234567890", "1234567890"),
        ("https://m.tiktok.com/@creator/video/1234567890", "tiktok", "https://m.tiktok.com/@creator/video/1234567890", "1234567890"),
        ("https://tiktok.com/@creator/video/1234567890", "tiktok", "https://tiktok.com/@creator/video/1234567890", "1234567890"),
        ("https://vm.tiktok.com/ZMabc123/", "tiktok", "https://vm.tiktok.com/ZMabc123", None),
        ("https://vt.tiktok.com/ZMabc123", "tiktok", "https://vt.tiktok.com/ZMabc123", None),
        ("https://www.tiktok.com/t/ZMabc123?lang=en", "tiktok", "https://www.tiktok.com/t/ZMabc123", None),
        ("https://tiktok.com/t/ZMabc123", "tiktok", "https://tiktok.com/t/ZMabc123", None),
        ("https://www.instagram.com/reel/CxYz_12/?igsh=tracking", "instagram", "https://www.instagram.com/reel/CxYz_12", "CxYz_12"),
        ("https://instagram.com/reels/CxYz_12", "instagram", "https://instagram.com/reels/CxYz_12", "CxYz_12"),
        ("https://www.instagram.com/p/DT9-OHYE-In/?utm_source=ig_web_copy_link", "instagram", "https://www.instagram.com/p/DT9-OHYE-In", "DT9-OHYE-In"),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL123", "youtube", "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://youtube.com/shorts/dQw4w9WgXcQ?feature=share", "youtube", "https://youtube.com/shorts/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://www.youtube.com/live/dQw4w9WgXcQ", "youtube", "https://www.youtube.com/live/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
        ("https://pin.it/Test123/?s=4", "pinterest", "https://pin.it/Test123", None),
        ("https://pinterest.com/pin/617837642700702684/sent/?sender=1", "pinterest", "https://www.pinterest.com/pin/617837642700702684/", "617837642700702684"),
        ("https://youtu.be/dQw4w9WgXcQ?t=42", "youtube", "https://youtu.be/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ],
)
def test_classify_url_accepts_only_single_video_forms(
    url: str, platform: str, normalized_url: str, video_id: str | None
) -> None:
    hint = classify_url(url)

    assert hint.platform == platform
    assert hint.normalized_url == normalized_url
    assert hint.video_id == video_id


@pytest.mark.parametrize(
    "url",
    [
        "http://youtube.com/watch?v=dQw4w9WgXcQ",
        "ftp://youtube.com/watch?v=dQw4w9WgXcQ",
        "https://user@youtube.com/watch?v=dQw4w9WgXcQ",
        "https://youtube.com:443/watch?v=dQw4w9WgXcQ",
        "https://youtube.com.evil.example/watch?v=dQw4w9WgXcQ",
        "https://youtube.com/watch?list=PL123",
        "https://youtube.com/playlist?list=PL123",
        "https://youtube.com/channel/UC123",
        "https://youtube.com/@creator",
        "https://youtu.be/",
        "https://youtu.be/x",
        "https://youtube.com/watch?v=x",
        "https://youtu.be//dQw4w9WgXcQ",
        "https://www.tiktok.com/@creator",
        "https://www.tiktok.com/@/video/1234567890",
        "https://www.tiktok.com/@creator/video/not-a-number",
        "https://www.tiktok.com/tag/cats",
        "https://vm.tiktok.com/",
        "https://www.instagram.com/p/",
        "https://www.instagram.com/p/DT9-OHYE-In/extra",
        "https://www.instagram.com/p/invalid%2Fcode/",
        "https://instagram.com/explore/tags/cats",
        "https://instagram.com/reel/",
        "https://instagram.com.evil.example/reel/CxYz_12",
        "https://pin.it.example.org/Test123",
        "https://pin.it/extra/Test123",
        "https://pin.it/%2Fcode",
        "https://www.pinterest.com/creator/board/",
        "https://www.pinterest.com/pin/123/other/",
        "https://www.pinterest.com/pin/１２３/",
    ],
)
def test_classify_url_rejects_unsupported_or_unsafe_urls(url: str) -> None:
    with pytest.raises(UnsupportedUrlError):
        classify_url(url)
