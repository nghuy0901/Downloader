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


def test_preview_markup_and_responsive_crop_styles_are_declared() -> None:
    static_dir = Path(__file__).parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "app.css").read_text(encoding="utf-8")

    for identifier in (
        "preview-panel",
        "preview-frame",
        "preview-background",
        "preview-video",
        "preview-drag-surface",
        "preview-ratio",
        "preview-mode",
        "preview-mode-fit",
        "preview-mode-crop",
        "preview-save",
        "preview-cancel",
        "preview-drag-instructions",
        "preview-focus-status",
    ):
        assert f'id="{identifier}"' in html
        assert html.count(f'id="{identifier}"') == 1

    assert re.search(r'<section id="preview-panel"[^>]*\bhidden\b', html)
    assert 'value="original"' in html
    for ratio in ("16:9", "4:5", "2:3", "1:1", "9:16"):
        assert f'value="{ratio}"' in html
    assert 'value="fit" checked' in html
    assert 'value="crop"' in html
    assert 'aria-label="Kéo hoặc dùng phím mũi tên để căn vùng cắt"' in html
    assert 'aria-label="Video xem trước"' in html
    assert 'aria-controls="preview-video"' in html
    assert 'aria-describedby="preview-drag-instructions preview-focus-status"' in html
    assert 'id="preview-focus-status" class="sr-only" role="status" aria-live="polite"' in html
    assert "Tâm vùng cắt: 50% ngang, 50% dọc." in html
    assert ".sr-only" in css

    assert "--preview-aspect" in css
    assert "--focus-x" in css and "--focus-y" in css
    assert re.search(r"\.preview-frame\s*\{[^}]*aspect-ratio", css, re.DOTALL)
    assert ".preview-frame.is-original" in css
    assert ".preview-frame.is-fit" in css
    assert ".preview-frame.is-crop" in css
    assert re.search(r"\.preview-frame\.is-crop\s+#preview-video\s*\{[^}]*object-fit:\s*cover", css, re.DOTALL)
    assert "object-position: var(--focus-x) var(--focus-y)" in css
    assert re.search(r"#preview-drag-surface\s*\{[^}]*inset:\s*0\s+0\s+52px", css, re.DOTALL)
    assert "@media (max-width: 520px)" in css
    assert "@media (prefers-reduced-motion: reduce)" in css


def test_preview_sizing_preserves_ratio_and_controls_wrap_at_any_panel_width() -> None:
    css = (Path(__file__).parents[1] / "app" / "static" / "app.css").read_text(encoding="utf-8")
    frame_rule = re.search(r"\.preview-frame\s*\{([^}]+)\}", css, re.DOTALL)
    controls_rule = re.search(r"\.preview-controls\s*\{([^}]+)\}", css, re.DOTALL)

    assert frame_rule is not None
    assert "--preview-aspect: 1.7777778" in frame_rule.group(1)
    assert "--preview-safe-aspect: max(0.1, var(--preview-aspect, 1.7777778))" in frame_rule.group(1)
    assert "aspect-ratio: var(--preview-safe-aspect)" in frame_rule.group(1)
    assert "calc(min(68vh, 520px) * var(--preview-safe-aspect))" in frame_rule.group(1)
    assert "block-size: auto" in frame_rule.group(1)
    assert "block-size: min(" not in frame_rule.group(1)
    assert "max-height" not in frame_rule.group(1)
    assert controls_rule is not None
    assert "repeat(auto-fit, minmax(min(100%, 150px), 1fr))" in controls_rule.group(1)
    assert ".preview-controls fieldset label { display: block;" in css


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
  duplicateFallback: helpers.duplicateConfirmationMessage('missing'),
  duplicateUsed: helpers.duplicateConfirmationMessage('used'),
  duplicateBank: helpers.duplicateConfirmationMessage('bank'),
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
        "duplicateFallback": "Video này đã có trong lịch sử. Bạn có muốn tải thêm một bản mới không?",
        "duplicateUsed": "Video này đã có trong lịch sử và hiện nằm trong Used. Bạn có muốn tải thêm một bản mới không?",
        "duplicateBank": "Video này đã có trong lịch sử và hiện nằm trong Bank. Bạn có muốn tải thêm một bản mới không?",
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


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_ui_helpers_cover_preview_copy_geometry_and_finalize_payload() -> None:
    helper = Path(__file__).parents[1] / "app" / "static" / "ui_helpers.js"
    script = f"""
const helpers = require({json.dumps(str(helper))});
const result = {{
  stages: Object.fromEntries([
    'checking', 'downloading', 'preview_ready', 'processing',
    'completed', 'failed', 'cancelled', 'duplicate', 'unknown',
  ].map(stage => [stage, helpers.previewStageLabel(stage)])),
  errors: Object.fromEntries([
    'preview_not_found', 'preview_expired', 'preview_state',
    'preview_unavailable', 'single_video_required',
  ].map(code => [code, helpers.downloadFailureMessage(code)])),
  aspects: {{
    original: helpers.previewAspectRatio('original', 1080, 1920),
    originalFallback: helpers.previewAspectRatio('original', 0, NaN),
    wide: helpers.previewAspectRatio('16:9', 1, 1),
    portrait: helpers.previewAspectRatio('4:5', 1, 1),
    tall: helpers.previewAspectRatio('2:3', 1, 1),
    square: helpers.previewAspectRatio('1:1', 1, 1),
    story: helpers.previewAspectRatio('9:16', 1, 1),
  }},
  overflow: {{
    wide: helpers.cropOverflow(1920, 1080, 400, 400),
    tall: helpers.cropOverflow(1080, 1920, 400, 400),
    invalid: helpers.cropOverflow(0, 1080, 400, 400),
  }},
  focusStatus: helpers.previewFocusStatus(0.496, 0.504),
  finalize: {{
    original: helpers.previewFinalizePayload('original', 'crop', {{ x: 0.2, y: 0.8 }}),
    crop: helpers.previewFinalizePayload('9:16', 'crop', {{ x: 0.25, y: 0.75 }}),
    safe: helpers.previewFinalizePayload('bad', 'bad', {{ x: Infinity, y: -1 }}),
  }},
}};
process.stdout.write(JSON.stringify(result));
"""
    result = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True
    )

    assert json.loads(result.stdout) == {
        "stages": {
            "checking": "Đang kiểm tra",
            "downloading": "Đang tải xuống",
            "preview_ready": "Sẵn sàng căn khung",
            "processing": "Đang xử lý",
            "completed": "Đã hoàn tất",
            "failed": "Thất bại",
            "cancelled": "Đã hủy",
            "duplicate": "Video đã có trong lịch sử",
            "unknown": "Đang xử lý",
        },
        "errors": {
            "preview_not_found": "Phiên xem trước không còn tồn tại.",
            "preview_expired": "Phiên xem trước đã hết hạn. Hãy dán lại liên kết.",
            "preview_state": "Video đang ở bước khác nên chưa thể thực hiện thao tác này.",
            "preview_unavailable": "Không đọc được video xem trước.",
            "single_video_required": "Liên kết phải là một bài công khai chứa đúng một video.",
        },
        "aspects": {
            "original": 0.5625,
            "originalFallback": 1.7777777777777777,
            "wide": 1.7777777777777777,
            "portrait": 0.8,
            "tall": 0.6666666666666666,
            "square": 1,
            "story": 0.5625,
        },
        "overflow": {
            "wide": {"x": 311.1111111111111, "y": 0},
            "tall": {"x": 0, "y": 311.1111111111111},
            "invalid": {"x": 0, "y": 0},
        },
        "focusStatus": "Vị trí cắt: ngang 50%, dọc 50%.",
        "finalize": {
            "original": {"ratio": "original", "mode": None, "focus_x": 0.2, "focus_y": 0.8},
            "crop": {"ratio": "9:16", "mode": "crop", "focus_x": 0.25, "focus_y": 0.75},
            "safe": {"ratio": "original", "mode": None, "focus_x": 0, "focus_y": 0},
        },
    }


def test_app_javascript_orchestrates_preview_framing_without_legacy_download_routes() -> None:
    javascript = (Path(__file__).parents[1] / "app" / "static" / "app.js").read_text(encoding="utf-8")

    assert 'api("/api/previews"' in javascript
    assert "requestPreview(url, false)" in javascript
    assert "requestPreview(state.previewUrl, true)" in javascript
    assert "allow_duplicate: allowDuplicate" in javascript
    assert 'window.confirm(helpers.duplicateConfirmationMessage(snapshot.location))' in javascript
    assert javascript.count("window.confirm(") == 1
    assert javascript.index("requestPreview(url, false)") < javascript.index("window.confirm(")
    assert javascript.index("window.confirm(") < javascript.index("requestPreview(state.previewUrl, true)")
    assert 'encodeURIComponent(previewId)' in javascript
    assert '/stream`' in javascript
    assert '/finalize`' in javascript
    assert 'method: "DELETE"' in javascript
    assert "/api/downloads" not in javascript
    assert "state.previewRequest === requestId" in javascript
    assert "state.previewId === previewId" in javascript

    assert 'helpers.previewFinalizePayload(ratio, mode, state.previewFocus)' in javascript
    assert 'el["preview-ratio"].addEventListener("change", updatePreviewFraming)' in javascript
    assert 'el["preview-mode"].addEventListener("change", updatePreviewFraming)' in javascript
    assert 'el["preview-drag-surface"].addEventListener("pointerdown", startCropDrag)' in javascript
    assert 'el["preview-drag-surface"].addEventListener("pointermove", moveCropDrag)' in javascript
    assert 'el["preview-drag-surface"].addEventListener("keydown", nudgeCrop)' in javascript
    assert "event.shiftKey ? 0.1 : 0.02" in javascript

    for event_name in ("play", "pause", "seeking", "seeked", "ratechange"):
        assert f'el["preview-video"].addEventListener("{event_name}"' in javascript
    assert 'helpers.downloadFailureMessage("preview_unavailable")' in javascript
    assert "background.play()" in javascript
    assert "background.pause()" in javascript
    assert 'removeAttribute("src")' in javascript
    assert ".load()" in javascript

    cancel = re.search(r"async function cancelPreview\(\) \{(.+?)\n  \}", javascript, re.DOTALL)
    assert cancel is not None
    assert cancel.group(1).index('state.previewStage === "completed"') < cancel.group(1).index("stopPreviewPolling()")
    assert cancel.group(1).index("stopPreviewPolling()") < cancel.group(1).index('method: "DELETE"')
    assert "resetPreviewSession({ focusUrl: true })" in cancel.group(1)
    assert 'el["download-form"].reset()' in javascript


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_ui_helpers_calculate_crop_focus_without_mutating_inputs() -> None:
    helper = Path(__file__).parents[1] / "app" / "static" / "ui_helpers.js"
    script = f"""
const helpers = require({json.dumps(str(helper))});
const original = {{ x: 0.5, y: 0.5 }};
const invalidInput = {{ x: '2', y: Infinity, step: -1 }};
const unknownFirst = helpers.nudgeCropFocus(invalidInput.x, invalidInput.y, 'Enter', invalidInput.step);
const unknownSecond = helpers.nudgeCropFocus(invalidInput.x, invalidInput.y, 'Enter', invalidInput.step);
const result = {{
  clamp: [
    helpers.clamp01(-1), helpers.clamp01(2), helpers.clamp01('0.4'),
    helpers.clamp01(NaN), helpers.clamp01(Infinity),
  ],
  dragged: helpers.cropFocusFromDrag(0.5, 0.5, 25, -10, 100, 50),
  clampedDrag: helpers.cropFocusFromDrag(0.1, 0.9, 999, -999, 100, 100),
  noOverflow: helpers.cropFocusFromDrag(0.1, 0.9, 10, 10, 0, -1),
  arrows: {{
    left: helpers.nudgeCropFocus(0.5, 0.5, 'ArrowLeft'),
    right: helpers.nudgeCropFocus(0.5, 0.5, 'ArrowRight'),
    up: helpers.nudgeCropFocus(0.5, 0.5, 'ArrowUp'),
    down: helpers.nudgeCropFocus(0.5, 0.5, 'ArrowDown'),
    edge: helpers.nudgeCropFocus(0, 1, 'ArrowLeft'),
    ignored: helpers.nudgeCropFocus(original.x, original.y, 'Enter'),
    custom: helpers.nudgeCropFocus(0.5, 0.5, 'ArrowDown', 0.1),
    strings: helpers.nudgeCropFocus('0.4', '0.6', 'ArrowRight', '0.1'),
    nanInfinity: helpers.nudgeCropFocus(NaN, Infinity, 'Enter'),
    negativeStep: helpers.nudgeCropFocus(0.5, 0.5, 'ArrowRight', -1),
    infinityStep: helpers.nudgeCropFocus(0.5, 0.5, 'ArrowRight', Infinity),
    zeroStep: helpers.nudgeCropFocus(0.5, 0.5, 'ArrowRight', 0),
  }},
  returnsNewObject: unknownFirst !== unknownSecond,
  unknown: unknownFirst,
  invalidInput,
  original,
}};
process.stdout.write(JSON.stringify(result));
"""
    result = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=True
    )

    assert json.loads(result.stdout) == {
        "clamp": [0, 1, 0.4, 0, 0],
        "dragged": {"x": 0.25, "y": 0.7},
        "clampedDrag": {"x": 0, "y": 1},
        "noOverflow": {"x": 0.5, "y": 0.5},
        "arrows": {
            "left": {"x": 0.48, "y": 0.5},
            "right": {"x": 0.52, "y": 0.5},
            "up": {"x": 0.5, "y": 0.48},
            "down": {"x": 0.5, "y": 0.52},
            "edge": {"x": 0, "y": 1},
            "ignored": {"x": 0.5, "y": 0.5},
            "custom": {"x": 0.5, "y": 0.6},
            "strings": {"x": 0.5, "y": 0.6},
            "nanInfinity": {"x": 0, "y": 0},
            "negativeStep": {"x": 0.52, "y": 0.5},
            "infinityStep": {"x": 0.52, "y": 0.5},
            "zeroStep": {"x": 0.5, "y": 0.5},
        },
        "returnsNewObject": True,
        "unknown": {"x": 1, "y": 0},
        "invalidInput": {"x": "2", "y": None, "step": -1},
        "original": {"x": 0.5, "y": 0.5},
    }
