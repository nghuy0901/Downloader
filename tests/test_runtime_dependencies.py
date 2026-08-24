import yt_dlp


def test_ytdlp_has_a_curl_cffi_impersonation_target() -> None:
    with yt_dlp.YoutubeDL({"quiet": True}) as client:
        targets = client._get_available_impersonate_targets()

    assert any(target.client == "chrome" and handler == "curl_cffi" for target, handler in targets)
