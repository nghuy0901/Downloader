import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def settings_for(root: Path) -> Settings:
    metadata_dir = root / ".downloader"
    return Settings(
        library_root=root,
        app_port=32123,
        bank_dir=root / "Bank",
        used_dir=root / "Used",
        metadata_dir=metadata_dir,
        thumbnails_dir=metadata_dir / "thumbnails",
        temp_dir=metadata_dir / "tmp",
    )


def test_root_serves_vietnamese_ui_and_static_assets(tmp_path: Path) -> None:
    app = create_app(settings_for(tmp_path / "library"))

    with TestClient(app) as client:
        index = client.get("/")
        css = client.get("/static/app.css")
        javascript = client.get("/static/app.js")
        favicon = client.get("/static/favicon.svg")

    assert index.status_code == 200
    assert index.headers["content-type"].startswith("text/html")
    assert index.headers["cache-control"] == "no-cache"
    assert '<html lang="vi">' in index.text
    assert 'src="/static/ui_helpers.js"' in index.text
    assert 'src="/static/app.js"' in index.text
    assert 'href="/static/app.css"' in index.text
    assert 'href="/static/favicon.svg"' in index.text
    assert "Kho video" in index.text
    assert 'aria-controls="library-content"' in index.text
    assert 'role="tabpanel"' in index.text
    assert 'id="library-content"' in index.text
    assert 'id="tab-bank" type="button" role="tab" aria-selected="true" tabindex="0"' in index.text
    assert 'id="tab-used" type="button" role="tab" aria-selected="false" tabindex="-1"' in index.text
    assert css.status_code == 200
    assert css.headers["content-type"].startswith("text/css")
    assert "--cobalt" in css.text
    assert "[hidden]" in css.text
    assert javascript.status_code == 200
    assert "javascript" in javascript.headers["content-type"]
    assert favicon.status_code == 200
    assert favicon.headers["content-type"].startswith("image/svg+xml")


def test_static_routes_do_not_shadow_health_or_api(tmp_path: Path) -> None:
    app = create_app(settings_for(tmp_path / "library"))

    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        videos = client.get("/api/videos")
        missing_asset = client.get("/static/not-there.js")
        missing_page = client.get("/not-an-app-route")

    assert videos.status_code == 200
    assert videos.json()["items"] == []
    assert missing_asset.status_code == 404
    assert missing_page.status_code == 404


def test_static_assets_are_declared_as_package_data() -> None:
    pyproject = Path(__file__).parents[1] / "pyproject.toml"
    content = pyproject.read_text(encoding="utf-8")

    assert "[tool.setuptools.package-data]" in content
    assert 'app = ["static/*"]' in content


def test_muted_text_meets_wcag_aa_on_paper() -> None:
    css = (Path(__file__).parents[1] / "app" / "static" / "app.css").read_text(encoding="utf-8")
    colors = dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", css))

    def luminance(color: str) -> float:
        channels = [int(color[index : index + 2], 16) / 255 for index in (1, 3, 5)]
        linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    foreground = luminance(colors["muted"])
    background = luminance(colors["paper"])
    contrast = (max(foreground, background) + 0.05) / (min(foreground, background) + 0.05)

    assert contrast >= 4.5


def test_download_button_meets_wcag_aa() -> None:
    css = (Path(__file__).parents[1] / "app" / "static" / "app.css").read_text(encoding="utf-8")
    colors = dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", css))
    button_rule = re.search(r"\.primary-button\s*\{([^}]+)\}", css)
    assert button_rule is not None
    background_name = re.search(r"background:\s*var\(--([\w-]+)\)", button_rule.group(1))
    assert background_name is not None

    def luminance(color: str) -> float:
        channels = [int(color[index : index + 2], 16) / 255 for index in (1, 3, 5)]
        linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    background = luminance(colors[background_name.group(1)])
    white = luminance("#ffffff")
    contrast = (max(background, white) + 0.05) / (min(background, white) + 0.05)

    assert contrast >= 4.5


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_ui_helpers_cover_platform_progress_and_unique_ids() -> None:
    helper = Path(__file__).parents[1] / "app" / "static" / "ui_helpers.js"
    script = f"""
const helpers = require({json.dumps(str(helper))});
const result = {{
  youtube: helpers.classifyPlatform('https://youtu.be/abc'),
  instagram: helpers.classifyPlatform('https://www.instagram.com/reel/abc/'),
  tiktok: helpers.classifyPlatform('https://vm.tiktok.com/abc/'),
  unsupported: helpers.classifyPlatform('https://example.com/video'),
  progress: helpers.monotonicProgress(72, 41),
  clamped: helpers.monotonicProgress(99, 123),
  ids: helpers.uniqueIds([4, 4, 2, 4, 2]),
  move: helpers.summarizeMoveResults([
    {{ id: 4, success: true, status: 'used' }},
    {{ id: 2, success: false, error: {{ code: 'file_missing' }} }},
  ], {{ file_missing: 'Tệp video không còn trên ổ đĩa.' }}),
  escape: helpers.shouldCloseDialog('Escape', true),
  otherKey: helpers.shouldCloseDialog('Enter', true),
  duplicateMissing: helpers.duplicateMessage('missing'),
  duplicateUsed: helpers.duplicateMessage('used'),
  arrowNext: helpers.nextTabIndex(0, 'ArrowRight', 2),
  arrowWrap: helpers.nextTabIndex(0, 'ArrowLeft', 2),
  home: helpers.nextTabIndex(1, 'Home', 2),
  end: helpers.nextTabIndex(0, 'End', 2),
  ignoredKey: helpers.nextTabIndex(0, 'Enter', 2),
  downloadErrors: Object.fromEntries(
    ['disk_full', 'ffmpeg', 'login_required', 'geo_restricted', 'age_restricted', 'unavailable', 'network', 'general']
      .map(code => [code, helpers.downloadFailureMessage(code)])
  ),
  unknownDownloadError: helpers.downloadFailureMessage('unexpected', 'Raw English backend error'),
  listLoad: (() => {{
    const selected = new Set([7, 9]);
    let renderedSelectionCount = -1;
    const context = helpers.beginListLoad(selected, true, () => {{ renderedSelectionCount = selected.size; }});
    return {{ selectedCount: selected.size, renderedSelectionCount, context }};
  }})(),
}};
process.stdout.write(JSON.stringify(result));
"""
    result = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True
    )

    assert json.loads(result.stdout) == {
        "youtube": "youtube",
        "instagram": "instagram",
        "tiktok": "tiktok",
        "unsupported": None,
        "progress": 72,
        "clamped": 100,
        "ids": [4, 2],
        "move": {
            "message": "Đã chuyển 1 video. #2: Tệp video không còn trên ổ đĩa.",
            "hasFailures": True,
        },
        "escape": True,
        "otherKey": False,
        "duplicateMissing": "Video này từng được tải nhưng tệp không còn tồn tại; lịch sử vẫn chặn tải trùng.",
        "duplicateUsed": "Video này đã có trong Used.",
        "arrowNext": 1,
        "arrowWrap": 1,
        "home": 0,
        "end": 1,
        "ignoredKey": None,
        "downloadErrors": {
            "disk_full": "Ổ đĩa thư viện đã đầy. Hãy giải phóng dung lượng rồi thử lại.",
            "ffmpeg": "Không thể chuyển video thành MP4 tương thích. Hãy thử lại hoặc cập nhật FFmpeg.",
            "login_required": "Video riêng tư hoặc yêu cầu đăng nhập nên ứng dụng không thể tải.",
            "geo_restricted": "Video không khả dụng tại khu vực hiện tại.",
            "age_restricted": "Video giới hạn độ tuổi cần đăng nhập nên ứng dụng không thể tải.",
            "unavailable": "Video không còn khả dụng hoặc đã bị gỡ.",
            "network": "Kết nối mạng thất bại. Hãy kiểm tra kết nối rồi thử lại.",
            "general": "Tải video thất bại. Hãy thử lại hoặc cập nhật yt-dlp.",
        },
        "unknownDownloadError": "Tải video thất bại. Hãy thử lại.",
        "listLoad": {
            "selectedCount": 0,
            "renderedSelectionCount": 0,
            "context": {"preserveNotice": True},
        },
    }
