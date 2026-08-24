import json
from pathlib import Path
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
    }
