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
    assert 'src="/static/ui_helpers.js?v=pinterest-1"' in index.text
    assert 'src="/static/app.js?v=pinterest-1"' in index.text
    assert 'href="/static/app.css?v=pinterest-1"' in index.text
    assert 'href="/static/favicon.svg"' in index.text
    assert "Kho video" in index.text
    assert "Liên kết video TikTok, Instagram, YouTube hoặc Pinterest" in index.text
    assert "Instagram Reel" not in index.text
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
    for ratio in ("16:9", "4:3", "4:5", "3:4", "2:3", "1:1", "9:16"):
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
    assert re.search(r"#preview-drag-surface\s*\{[^}]*touch-action:\s*none", css, re.DOTALL)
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
    'preview_unavailable', 'single_video_required', 'unsupported',
  ].map(code => [code, helpers.downloadFailureMessage(code)])),
  aspects: {{
    original: helpers.previewAspectRatio('original', 1080, 1920),
    originalFallback: helpers.previewAspectRatio('original', 0, NaN),
    wide: helpers.previewAspectRatio('16:9', 1, 1),
    standardLandscape: helpers.previewAspectRatio('4:3', 1, 1),
    portrait: helpers.previewAspectRatio('4:5', 1, 1),
    standardPortrait: helpers.previewAspectRatio('3:4', 1, 1),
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
  resync: [
    helpers.shouldResyncVideoTimes(10, 9.8),
    helpers.shouldResyncVideoTimes(10, 9.95),
    helpers.shouldResyncVideoTimes(NaN, 9),
    helpers.shouldResyncVideoTimes(10, Infinity),
    helpers.shouldResyncVideoTimes(10, 9.95, 0.04),
    helpers.shouldResyncVideoTimes(10, 9.95, -1),
  ],
  finalize: {{
    original: helpers.previewFinalizePayload('original', 'crop', {{ x: 0.2, y: 0.8 }}),
    standardLandscape: helpers.previewFinalizePayload('4:3', 'fit', {{ x: 0.1, y: 0.9 }}),
    standardPortrait: helpers.previewFinalizePayload('3:4', 'crop', {{ x: 0.2, y: 0.8 }}),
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
            "unsupported": "Liên kết này không thuộc TikTok, Instagram, YouTube hoặc Pinterest.",
        },
        "aspects": {
            "original": 0.5625,
            "originalFallback": 1.7777777777777777,
            "wide": 1.7777777777777777,
            "standardLandscape": 1.3333333333333333,
            "portrait": 0.8,
            "standardPortrait": 0.75,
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
        "resync": [True, False, False, False, True, False],
        "finalize": {
            "original": {"ratio": "original", "mode": None, "focus_x": 0.2, "focus_y": 0.8},
            "standardLandscape": {
                "ratio": "4:3", "mode": "fit", "focus_x": 0.1, "focus_y": 0.9
            },
            "standardPortrait": {
                "ratio": "3:4", "mode": "crop", "focus_x": 0.2, "focus_y": 0.8
            },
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
    assert 'api("/api/previews/current")' in javascript
    assert "/api/downloads" not in javascript
    assert "state.previewRequest === requestId" in javascript
    assert "state.previewId === previewId" in javascript

    assert 'helpers.previewFinalizePayload(ratio, mode, state.previewFocus)' in javascript
    assert 'el["preview-ratio"].addEventListener("change", updatePreviewFraming)' in javascript
    assert 'el["preview-mode"].addEventListener("change", updatePreviewFraming)' in javascript
    assert 'el["preview-drag-surface"].addEventListener("pointerdown", startCropDrag)' in javascript
    assert 'el["preview-drag-surface"].addEventListener("pointermove", moveCropDrag)' in javascript
    assert 'el["preview-drag-surface"].addEventListener("lostpointercapture", endCropDrag)' in javascript
    assert 'el["preview-drag-surface"].addEventListener("keydown", nudgeCrop)' in javascript
    assert "event.shiftKey ? 0.1 : 0.02" in javascript

    for event_name in ("play", "pause", "seeking", "seeked", "ratechange", "timeupdate"):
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


def run_ui_mutation_scenario(scenario: str) -> dict[str, object]:
    app = Path(__file__).parents[1] / "app" / "static" / "app.js"
    helper = Path(__file__).parents[1] / "app" / "static" / "ui_helpers.js"
    harness = r"""
const fs = require('node:fs');
const vm = require('node:vm');
const helpers = require(__HELPER__);
const appSource = fs.readFileSync(__APP__, 'utf8');

class FakeClassList {
  constructor() { this.values = new Set(); }
  add(name) { this.values.add(name); }
  remove(name) { this.values.delete(name); }
  contains(name) { return this.values.has(name); }
  toggle(name, force) {
    if (force === undefined ? !this.values.has(name) : force) this.values.add(name);
    else this.values.delete(name);
  }
}

class FakeElement {
  constructor(id, document) {
    this.id = id;
    this.document = document;
    this.listeners = {};
    this.attributes = new Map();
    this.dataset = {};
    this.classList = new FakeClassList();
    this.style = { width: '', values: {}, setProperty(name, value) { this.values[name] = value; } };
    this.parentElement = { setAttribute() {} };
    this.hidden = false;
    this.disabled = false;
    this.checked = false;
    this.value = '';
    this.textContent = '';
    this.clientWidth = 400;
    this.clientHeight = 400;
    this.videoWidth = 1920;
    this.videoHeight = 1080;
    this._currentTime = 0;
    this.throwOnTimeSet = false;
    this.playbackRate = 1;
    this.paused = true;
    this.capturedPointers = new Set();
    this.isConnected = true;
  }
  addEventListener(name, callback) { (this.listeners[name] ||= []).push(callback); }
  async fire(name, event = {}) {
    for (const callback of this.listeners[name] || []) await callback({ currentTarget: this, target: this, ...event });
  }
  append() {}
  replaceChildren() {}
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  removeAttribute(name) { this.attributes.delete(name); }
  hasAttribute(name) { return this.attributes.has(name); }
  getAttribute(name) { return this.attributes.has(name) ? this.attributes.get(name) : null; }
  set src(value) { this.attributes.set('src', String(value)); }
  get src() { return this.attributes.get('src') || ''; }
  set currentTime(value) {
    if (this.throwOnTimeSet) throw new Error('media metadata unavailable');
    this._currentTime = Number(value);
  }
  get currentTime() { return this._currentTime; }
  focus() { this.document.activeElement = this; }
  pause() { this.paused = true; }
  load() {}
  play() { this.paused = false; return Promise.resolve(); }
  setPointerCapture(pointerId) { this.capturedPointers.add(pointerId); }
  releasePointerCapture(pointerId) { this.capturedPointers.delete(pointerId); }
  hasPointerCapture(pointerId) { return this.capturedPointers.has(pointerId); }
}

function response(payload, status = 200) {
  return { ok: status >= 200 && status < 300, status, async json() { return payload; } };
}

function apiError(code, status) {
  return response({ detail: { code } }, status);
}

function memoryStorage(initial = {}) {
  const values = new Map(Object.entries(initial));
  return {
    getItem(key) { return values.has(key) ? values.get(key) : null; },
    setItem(key, value) { values.set(key, String(value)); },
    removeItem(key) { values.delete(key); },
    snapshot() { return Object.fromEntries(values); },
  };
}

async function boot(fetchHandler, options = {}) {
  const document = {
    activeElement: null,
    listeners: {},
    elements: {},
    addEventListener(name, callback) { (this.listeners[name] ||= []).push(callback); },
    querySelectorAll() { return []; },
    getElementById(id) { return this.elements[id] ||= new FakeElement(id, this); },
    createElement(tag) { return new FakeElement(tag, this); },
    createTextNode(text) { return { textContent: text }; },
  };
  const ids = [
    'download-form', 'download-url', 'download-button', 'predicted-platform',
    'job-card', 'job-stage', 'job-percent', 'progress-fill', 'job-meta',
    'preview-panel', 'preview-frame', 'preview-background', 'preview-video',
    'preview-drag-surface', 'preview-ratio', 'preview-mode', 'preview-mode-fit',
    'preview-mode-crop', 'preview-save', 'preview-cancel', 'preview-focus-status',
    'download-notice', 'bank-count', 'used-count', 'search-input', 'platform-filter',
    'select-all', 'range-label', 'batch-bar', 'selected-count', 'move-button',
    'video-list', 'library-notice', 'previous-page', 'next-page', 'page-label',
    'player-dialog', 'player-title', 'player-close', 'video-player', 'player-notice',
    'settings-open', 'settings-dialog', 'settings-close', 'settings-list', 'settings-notice',
  ];
  ids.forEach(id => document.getElementById(id));
  document.getElementById('preview-panel').hidden = true;
  document.getElementById('job-card').hidden = true;
  document.getElementById('preview-ratio').value = 'original';
  document.getElementById('preview-mode-fit').checked = true;
  document.getElementById('download-form').reset = () => { document.getElementById('download-url').value = ''; };

  let nextTimer = 1;
  const timers = new Map();
  const window = {
    confirm: options.confirm || (() => false),
    localStorage: options.storage || memoryStorage(),
    addEventListener() {},
    setTimeout(callback) { const id = nextTimer++; timers.set(id, callback); return id; },
    clearTimeout(id) { timers.delete(id); },
  };
  const requests = [];
  class TestDate extends Date {
    static now() { return options.now ? options.now() : Date.now(); }
  }
  const sandbox = {
    DownloadUI: helpers,
    document,
    window,
    console,
    URL,
    URLSearchParams,
    Intl,
    Date: TestDate,
    fetch: async (path, options = {}) => {
      requests.push({ path, method: options.method || 'GET', body: options.body || null });
      return fetchHandler(path, options);
    },
  };
  vm.runInNewContext(appSource, sandbox, { filename: 'app.js' });
  for (const callback of document.listeners.DOMContentLoaded || []) callback();
  for (let index = 0; index < 8; index += 1) await Promise.resolve();
  return {
    elements: document.elements,
    document,
    requests,
    timers,
    storage: window.localStorage,
    response,
    apiError,
    async submit(url) {
      document.getElementById('download-url').value = url;
      await document.getElementById('download-form').fire('submit', { preventDefault() {} });
    },
    async click(id) { await document.getElementById(id).fire('click'); },
    async runNextTimer() {
      const next = timers.entries().next().value;
      if (!next) return false;
      const [id, callback] = next;
      timers.delete(id);
      await callback();
      for (let index = 0; index < 8; index += 1) await Promise.resolve();
      return true;
    },
    async userPlay() {
      document.getElementById('preview-video').paused = false;
      await document.getElementById('preview-video').fire('play');
    },
  };
}

function ready(previewId) {
  return { stage: 'preview_ready', preview_id: previewId, width: 1920, height: 1080, progress_percent: 100 };
}

__SCENARIO__
"""
    script = (
        harness.replace("__HELPER__", json.dumps(str(helper)))
        .replace("__APP__", json.dumps(str(app)))
        .replace("__SCENARIO__", scenario)
    )
    result = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, encoding="utf-8", check=False
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
@pytest.mark.parametrize("action", ["finalize", "cancel"])
def test_reload_recovers_saved_preview_and_allows_terminal_action(action: str) -> None:
    action_request = (
        "await second.click('preview-save');"
        if action == "finalize"
        else "await second.click('preview-cancel');"
    )
    action_response = (
        "if (path.endsWith('/finalize')) return response({ ...ready('saved/id'), stage: 'completed' }, 202);"
        if action == "finalize"
        else "if (path === '/api/previews/saved%2Fid' && options.method === 'DELETE') return response({ stage: 'cancelled' });"
    )
    result = run_ui_mutation_scenario(
        f"""
(async () => {{
  const key = 'local-video-downloader.preview.v1';
  const storage = memoryStorage();
  const first = await boot(async (path, options) => {{
    if (path.startsWith('/api/videos?')) return response({{ items: [], total: 0, counts: {{ bank: 0, used: 0 }} }});
    if (path === '/api/previews') return response(ready('saved/id'), 202);
    throw new Error(`Unexpected first request ${{options.method || 'GET'}} ${{path}}`);
  }}, {{ storage }});
  await first.submit('https://youtu.be/saved');
  const savedBeforeReload = storage.snapshot()[key] || null;

  const second = await boot(async (path, options) => {{
    if (path.startsWith('/api/videos?')) return response({{ items: [], total: 0, counts: {{ bank: 0, used: 0 }} }});
    if (path === '/api/previews/saved%2Fid' && !options.method) return response(ready('saved/id'));
    {action_response}
    throw new Error(`Unexpected second request ${{options.method || 'GET'}} ${{path}}`);
  }}, {{ storage }});
  const sourceAfterReload = second.elements['preview-video'].getAttribute('src');
  {action_request}
  process.stdout.write(JSON.stringify({{
    savedBeforeReload: savedBeforeReload ? JSON.parse(savedBeforeReload) : null,
    recoveryRequests: second.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${{request.method}} ${{request.path}}`),
    sourceAfterReload,
    storageAfter: storage.snapshot(),
    panelHidden: second.elements['preview-panel'].hidden,
    inputDisabled: second.elements['download-url'].disabled,
    focusedUrl: second.document.activeElement === second.elements['download-url'],
  }}));
}})();
"""
    )

    expected_action = (
        "POST /api/previews/saved%2Fid/finalize"
        if action == "finalize"
        else "DELETE /api/previews/saved%2Fid"
    )
    assert result == {
        "savedBeforeReload": {"previewId": "saved/id", "url": "https://youtu.be/saved"},
        "recoveryRequests": ["GET /api/previews/saved%2Fid", expected_action],
        "sourceAfterReload": "/api/previews/saved%2Fid/stream",
        "storageAfter": {},
        "panelHidden": True,
        "inputDisabled": False,
        "focusedUrl": True,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
@pytest.mark.parametrize("action", ["finalize", "cancel"])
def test_reload_discovers_preview_when_post_response_is_lost(action: str) -> None:
    action_request = (
        "await second.click('preview-save');"
        if action == "finalize"
        else "await second.click('preview-cancel');"
    )
    action_response = (
        "if (path.endsWith('/finalize')) return response({ ...ready('lost/id'), stage: 'completed', url: 'https://youtu.be/lost' }, 202);"
        if action == "finalize"
        else "if (path === '/api/previews/lost%2Fid' && options.method === 'DELETE') return response({ stage: 'cancelled' });"
    )
    result = run_ui_mutation_scenario(
        f"""
(async () => {{
  const key = 'local-video-downloader.preview.v1';
  const storage = memoryStorage();
  const lostResponse = new Promise(() => {{}});
  const first = await boot(async (path) => {{
    if (path.startsWith('/api/videos?')) return response({{ items: [], total: 0, counts: {{ bank: 0, used: 0 }} }});
    if (path === '/api/previews') return lostResponse;
    throw new Error(`Unexpected first request ${{path}}`);
  }}, {{ storage, now: () => 1000 }});
  first.submit('https://youtu.be/lost');
  await Promise.resolve();
  const marker = JSON.parse(storage.snapshot()[key]);

  const second = await boot(async (path, options) => {{
    if (path.startsWith('/api/videos?')) return response({{ items: [], total: 0, counts: {{ bank: 0, used: 0 }} }});
    if (path === '/api/previews/current') return response({{ ...ready('lost/id'), url: 'https://youtu.be/lost' }});
    {action_response}
    throw new Error(`Unexpected second request ${{options.method || 'GET'}} ${{path}}`);
  }}, {{ storage, now: () => 1000 }});
  const source = second.elements['preview-video'].getAttribute('src');
  {action_request}
  process.stdout.write(JSON.stringify({{
    marker,
    requests: second.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${{request.method}} ${{request.path}}`),
    source,
    storage: storage.snapshot(),
    inputDisabled: second.elements['download-url'].disabled,
  }}));
}})();
"""
    )

    expected_action = (
        "POST /api/previews/lost%2Fid/finalize"
        if action == "finalize"
        else "DELETE /api/previews/lost%2Fid"
    )
    assert result == {
        "marker": {
            "state": "starting",
            "url": "https://youtu.be/lost",
            "startedAt": 1000,
        },
        "requests": ["GET /api/previews/current", expected_action],
        "source": "/api/previews/lost%2Fid/stream",
        "storage": {},
        "inputDisabled": False,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
@pytest.mark.parametrize(
    "stored",
    [
        "not-json",
        "[]",
        '{"previewId":"","url":"https://youtu.be/a"}',
        '{"previewId":"id","url":"   "}',
        '{"state":"starting","url":"https://youtu.be/a","startedAt":"never"}',
        '{"state":"starting","url":"","startedAt":1000}',
        '{"state":"starting","url":"https://youtu.be/a","startedAt":9999999999999}',
    ],
)
def test_reload_discards_corrupt_preview_storage(stored: str) -> None:
    result = run_ui_mutation_scenario(
        f"""
(async () => {{
  const key = 'local-video-downloader.preview.v1';
  const storage = memoryStorage({{ [key]: {json.dumps(stored)} }});
  const app = await boot(async (path, options) => {{
    if (path.startsWith('/api/videos?')) return response({{ items: [], total: 0, counts: {{ bank: 0, used: 0 }} }});
    throw new Error(`Unexpected request ${{options.method || 'GET'}} ${{path}}`);
  }}, {{ storage }});
  process.stdout.write(JSON.stringify({{
    storage: storage.snapshot(),
    previewRequests: app.requests.filter(request => request.path.startsWith('/api/previews')).length,
    inputDisabled: app.elements['download-url'].disabled,
    panelHidden: app.elements['preview-panel'].hidden,
  }}));
}})();
"""
    )

    assert result == {
        "storage": {},
        "previewRequests": 0,
        "inputDisabled": False,
        "panelHidden": True,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
@pytest.mark.parametrize(
    ("code", "status", "message"),
    [
        ("preview_not_found", 404, "Phiên xem trước không còn tồn tại."),
        ("preview_expired", 410, "Phiên xem trước đã hết hạn. Hãy dán lại liên kết."),
    ],
)
def test_reload_terminal_preview_error_clears_storage_and_unlocks(
    code: str, status: int, message: str
) -> None:
    result = run_ui_mutation_scenario(
        f"""
(async () => {{
  const key = 'local-video-downloader.preview.v1';
  const storage = memoryStorage({{ [key]: JSON.stringify({{ previewId: 'stale/id', url: 'https://youtu.be/stale' }}) }});
  const app = await boot(async (path) => {{
    if (path.startsWith('/api/videos?')) return response({{ items: [], total: 0, counts: {{ bank: 0, used: 0 }} }});
    if (path === '/api/previews/stale%2Fid') return apiError({json.dumps(code)}, {status});
    throw new Error(`Unexpected request ${{path}}`);
  }}, {{ storage }});
  process.stdout.write(JSON.stringify({{
    storage: storage.snapshot(),
    notice: app.elements['download-notice'].textContent,
    panelHidden: app.elements['preview-panel'].hidden,
    inputDisabled: app.elements['download-url'].disabled,
    focusedUrl: app.document.activeElement === app.elements['download-url'],
    source: app.elements['preview-video'].getAttribute('src'),
    timerCount: app.timers.size,
  }}));
}})();
"""
    )

    assert result == {
        "storage": {},
        "notice": message,
        "panelHidden": True,
        "inputDisabled": False,
        "focusedUrl": True,
        "source": None,
        "timerCount": 0,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
@pytest.mark.parametrize(
    ("status", "message"),
    [
        (404, "Phiên xem trước không còn tồn tại."),
        (410, "Phiên xem trước đã hết hạn. Hãy dán lại liên kết."),
    ],
)
def test_reload_treats_status_only_404_or_410_as_terminal(
    status: int, message: str
) -> None:
    result = run_ui_mutation_scenario(
        f"""
(async () => {{
  const key = 'local-video-downloader.preview.v1';
  const storage = memoryStorage({{ [key]: JSON.stringify({{ previewId: 'status/id', url: 'https://youtu.be/status' }}) }});
  const app = await boot(async (path) => {{
    if (path.startsWith('/api/videos?')) return response({{ items: [], total: 0, counts: {{ bank: 0, used: 0 }} }});
    if (path === '/api/previews/status%2Fid') return response({{ detail: {{}} }}, {status});
    throw new Error(`Unexpected request ${{path}}`);
  }}, {{ storage }});
  process.stdout.write(JSON.stringify({{
    storage: storage.snapshot(),
    notice: app.elements['download-notice'].textContent,
    timerCount: app.timers.size,
    inputDisabled: app.elements['download-url'].disabled,
  }}));
}})();
"""
    )

    assert result == {
        "storage": {},
        "notice": message,
        "timerCount": 0,
        "inputDisabled": False,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_reload_transient_error_keeps_storage_and_schedules_poll() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const key = 'local-video-downloader.preview.v1';
  const stored = JSON.stringify({ previewId: 'retry/id', url: 'https://youtu.be/retry' });
  const storage = memoryStorage({ [key]: stored });
  const app = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews/retry%2Fid') throw new Error('network unavailable');
    throw new Error(`Unexpected request ${path}`);
  }, { storage });
  process.stdout.write(JSON.stringify({
    stored: storage.snapshot()[key] || null,
    timerCount: app.timers.size,
    inputDisabled: app.elements['download-url'].disabled,
  }));
})();
"""
    )

    assert result == {
        "stored": '{"previewId":"retry/id","url":"https://youtu.be/retry"}',
        "timerCount": 1,
        "inputDisabled": True,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_pending_marker_retries_current_discovery_then_adopts_preview() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const key = 'local-video-downloader.preview.v1';
  const storage = memoryStorage({ [key]: JSON.stringify({ state: 'starting', url: 'https://youtu.be/late', startedAt: 1000 }) });
  let currentCalls = 0;
  const app = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews/current') {
      currentCalls += 1;
      if (currentCalls === 1) return apiError('preview_not_found', 404);
      return response({ stage: 'checking', preview_id: 'late/id', url: 'https://youtu.be/late', progress_percent: 5 });
    }
    throw new Error(`Unexpected request ${path}`);
  }, { storage, now: () => 1000 });
  const timerBeforeRetry = app.timers.size;
  await app.runNextTimer();
  process.stdout.write(JSON.stringify({
    currentCalls,
    timerBeforeRetry,
    timerAfterDiscovery: app.timers.size,
    stored: JSON.parse(storage.snapshot()[key]),
    inputDisabled: app.elements['download-url'].disabled,
    stage: app.elements['job-stage'].textContent,
  }));
})();
"""
    )

    assert result == {
        "currentCalls": 2,
        "timerBeforeRetry": 1,
        "timerAfterDiscovery": 1,
        "stored": {"previewId": "late/id", "url": "https://youtu.be/late"},
        "inputDisabled": True,
        "stage": "Đang kiểm tra",
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_pending_marker_eventually_clears_and_unlocks_when_no_preview_exists() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const key = 'local-video-downloader.preview.v1';
  let now = 1000;
  const storage = memoryStorage({ [key]: JSON.stringify({ state: 'starting', url: 'https://youtu.be/missing', startedAt: 1000 }) });
  const app = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews/current') return apiError('preview_not_found', 404);
    throw new Error(`Unexpected request ${path}`);
  }, { storage, now: () => now });
  now = 14000;
  await app.runNextTimer();
  process.stdout.write(JSON.stringify({
    storage: storage.snapshot(),
    currentRequests: app.requests.filter(request => request.path === '/api/previews/current').length,
    timerCount: app.timers.size,
    inputDisabled: app.elements['download-url'].disabled,
    focusedUrl: app.document.activeElement === app.elements['download-url'],
    notice: app.elements['download-notice'].textContent,
  }));
})();
"""
    )

    assert result == {
        "storage": {},
        "currentRequests": 2,
        "timerCount": 0,
        "inputDisabled": False,
        "focusedUrl": True,
        "notice": "Không tìm thấy phiên xem trước đang khởi tạo. Hãy thử lại.",
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_old_starting_marker_is_discarded_without_discovery() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const key = 'local-video-downloader.preview.v1';
  const storage = memoryStorage({ [key]: JSON.stringify({ state: 'starting', url: 'https://youtu.be/old', startedAt: 1000 }) });
  const app = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    throw new Error(`Unexpected request ${path}`);
  }, { storage, now: () => 20000 });
  process.stdout.write(JSON.stringify({
    storage: storage.snapshot(),
    previewRequests: app.requests.filter(request => request.path.startsWith('/api/previews')).length,
    inputDisabled: app.elements['download-url'].disabled,
  }));
})();
"""
    )

    assert result == {"storage": {}, "previewRequests": 0, "inputDisabled": False}


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_download_busy_tab_adopts_current_without_erasing_shared_handle() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const key = 'local-video-downloader.preview.v1';
  const storage = memoryStorage();
  let storedAtPost = null;
  const app = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews') {
      storedAtPost = JSON.parse(storage.snapshot()[key]);
      return apiError('download_busy', 409);
    }
    if (path === '/api/previews/current') return response({ ...ready('shared/id'), url: 'https://youtu.be/shared' });
    throw new Error(`Unexpected request ${path}`);
  }, { storage, now: () => 1000 });
  storage.setItem(key, JSON.stringify({ previewId: 'shared/id', url: 'https://youtu.be/shared' }));
  await app.submit('https://youtu.be/other');
  process.stdout.write(JSON.stringify({
    storedAtPost,
    stored: JSON.parse(storage.snapshot()[key]),
    requests: app.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${request.method} ${request.path}`),
    source: app.elements['preview-video'].getAttribute('src'),
    inputDisabled: app.elements['download-url'].disabled,
  }));
})();
"""
    )

    assert result == {
        "storedAtPost": {"previewId": "shared/id", "url": "https://youtu.be/shared"},
        "stored": {"previewId": "shared/id", "url": "https://youtu.be/shared"},
        "requests": ["POST /api/previews", "GET /api/previews/current"],
        "source": "/api/previews/shared%2Fid/stream",
        "inputDisabled": True,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_valid_post_response_reconciles_newer_tab_starting_marker() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const key = 'local-video-downloader.preview.v1';
  const storage = memoryStorage();
  let resolveFirstPost = null;
  let resolveSecondPost = null;
  const firstPost = new Promise(resolve => { resolveFirstPost = resolve; });
  const secondPost = new Promise(resolve => { resolveSecondPost = resolve; });
  const live = { ...ready('shared/id'), url: 'https://youtu.be/first' };
  const first = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews') return firstPost;
    if (path === '/api/previews/current') return response(live);
    throw new Error(`Unexpected first request ${path}`);
  }, { storage, now: () => 1000 });
  const second = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews') return secondPost;
    if (path === '/api/previews/current') return response(live);
    throw new Error(`Unexpected second request ${path}`);
  }, { storage, now: () => 1001 });

  const firstSubmit = first.submit('https://youtu.be/first');
  const firstMarker = JSON.parse(storage.snapshot()[key]);
  const secondSubmit = second.submit('https://youtu.be/second');
  const secondMarker = JSON.parse(storage.snapshot()[key]);
  resolveFirstPost(response(live, 202));
  await firstSubmit;
  resolveSecondPost(apiError('download_busy', 409));
  await secondSubmit;

  process.stdout.write(JSON.stringify({
    firstMarker,
    secondMarker,
    stored: JSON.parse(storage.snapshot()[key]),
    firstRequests: first.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${request.method} ${request.path}`),
    secondRequests: second.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${request.method} ${request.path}`),
    firstSource: first.elements['preview-video'].getAttribute('src'),
    secondSource: second.elements['preview-video'].getAttribute('src'),
    firstPanelHidden: first.elements['preview-panel'].hidden,
    secondPanelHidden: second.elements['preview-panel'].hidden,
    firstInputDisabled: first.elements['download-url'].disabled,
    secondInputDisabled: second.elements['download-url'].disabled,
  }));
})();
"""
    )

    assert result == {
        "firstMarker": {
            "state": "starting",
            "url": "https://youtu.be/first",
            "startedAt": 1000,
        },
        "secondMarker": {
            "state": "starting",
            "url": "https://youtu.be/second",
            "startedAt": 1001,
        },
        "stored": {"previewId": "shared/id", "url": "https://youtu.be/first"},
        "firstRequests": ["POST /api/previews", "GET /api/previews/current"],
        "secondRequests": ["POST /api/previews", "GET /api/previews/current"],
        "firstSource": "/api/previews/shared%2Fid/stream",
        "secondSource": "/api/previews/shared%2Fid/stream",
        "firstPanelHidden": False,
        "secondPanelHidden": False,
        "firstInputDisabled": True,
        "secondInputDisabled": True,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_current_reconciliation_reschedules_for_newer_starting_marker() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const key = 'local-video-downloader.preview.v1';
  const storage = memoryStorage();
  let resolveFirstPost = null;
  let resolveSecondPost = null;
  let resolveFirstCurrent = null;
  const firstPost = new Promise(resolve => { resolveFirstPost = resolve; });
  const secondPost = new Promise(resolve => { resolveSecondPost = resolve; });
  const thirdPost = new Promise(() => {});
  const firstCurrent = new Promise(resolve => { resolveFirstCurrent = resolve; });
  const live = { ...ready('shared/id'), url: 'https://youtu.be/first' };
  let currentCalls = 0;
  const first = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews') return firstPost;
    if (path === '/api/previews/current') {
      currentCalls += 1;
      return currentCalls === 1 ? firstCurrent : response(live);
    }
    throw new Error(`Unexpected first request ${path}`);
  }, { storage, now: () => 1000 });
  let secondPostCount = 0;
  const second = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews') {
      secondPostCount += 1;
      return secondPostCount === 1 ? secondPost : thirdPost;
    }
    throw new Error(`Unexpected second request ${path}`);
  }, { storage, now: () => 1001 });

  const firstSubmit = first.submit('https://youtu.be/first');
  const secondSubmit = second.submit('https://youtu.be/second');
  resolveFirstPost(response(live, 202));
  for (let index = 0; index < 8; index += 1) await Promise.resolve();
  resolveSecondPost(apiError('unsupported_url', 422));
  await secondSubmit;
  second.submit('https://youtu.be/third');
  const thirdMarker = JSON.parse(storage.snapshot()[key]);
  resolveFirstCurrent(response(live));
  await firstSubmit;
  const timerBeforeRetry = first.timers.size;
  await first.runNextTimer();

  process.stdout.write(JSON.stringify({
    thirdMarker,
    stored: JSON.parse(storage.snapshot()[key]),
    firstRequests: first.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${request.method} ${request.path}`),
    secondRequests: second.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${request.method} ${request.path}`),
    currentCalls,
    timerBeforeRetry,
    timerAfterRetry: first.timers.size,
    source: first.elements['preview-video'].getAttribute('src'),
    panelHidden: first.elements['preview-panel'].hidden,
    inputDisabled: first.elements['download-url'].disabled,
  }));
})();
"""
    )

    assert result == {
        "thirdMarker": {
            "state": "starting",
            "url": "https://youtu.be/third",
            "startedAt": 1001,
        },
        "stored": {"previewId": "shared/id", "url": "https://youtu.be/first"},
        "firstRequests": [
            "POST /api/previews",
            "GET /api/previews/current",
            "GET /api/previews/current",
        ],
        "secondRequests": ["POST /api/previews", "POST /api/previews"],
        "currentCalls": 2,
        "timerBeforeRetry": 1,
        "timerAfterRetry": 0,
        "source": "/api/previews/shared%2Fid/stream",
        "panelHidden": False,
        "inputDisabled": True,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_current_error_hands_off_to_newer_known_preview() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const key = 'local-video-downloader.preview.v1';
  const marker = { state: 'starting', url: 'https://youtu.be/old', startedAt: 1000 };
  const storage = memoryStorage({ [key]: JSON.stringify(marker) });
  let resolveCurrent = null;
  const current = new Promise(resolve => { resolveCurrent = resolve; });
  const app = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews/current') return current;
    if (path === '/api/previews/new%2Fid') return response({ ...ready('new/id'), url: 'https://youtu.be/new' });
    throw new Error(`Unexpected request ${path}`);
  }, { storage, now: () => 1000 });
  storage.setItem(key, JSON.stringify({ previewId: 'new/id', url: 'https://youtu.be/new' }));
  resolveCurrent(apiError('preview_not_found', 404));
  for (let index = 0; index < 32; index += 1) await Promise.resolve();
  process.stdout.write(JSON.stringify({
    stored: JSON.parse(storage.snapshot()[key]),
    requests: app.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${request.method} ${request.path}`),
    source: app.elements['preview-video'].getAttribute('src'),
    panelHidden: app.elements['preview-panel'].hidden,
    inputDisabled: app.elements['download-url'].disabled,
    timerCount: app.timers.size,
  }));
})();
"""
    )

    assert result == {
        "stored": {"previewId": "new/id", "url": "https://youtu.be/new"},
        "requests": ["GET /api/previews/current", "GET /api/previews/new%2Fid"],
        "source": "/api/previews/new%2Fid/stream",
        "panelHidden": False,
        "inputDisabled": True,
        "timerCount": 0,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_current_error_hands_off_to_newer_marker_deadline() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const key = 'local-video-downloader.preview.v1';
  const oldMarker = { state: 'starting', url: 'https://youtu.be/old', startedAt: 1000 };
  const storage = memoryStorage({ [key]: JSON.stringify(oldMarker) });
  let now = 1000;
  let resolveCurrent = null;
  let currentCalls = 0;
  const current = new Promise(resolve => { resolveCurrent = resolve; });
  const app = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews/current') {
      currentCalls += 1;
      return currentCalls === 1 ? current : apiError('preview_not_found', 404);
    }
    throw new Error(`Unexpected request ${path}`);
  }, { storage, now: () => now });
  now = 5000;
  const newMarker = { state: 'starting', url: 'https://youtu.be/new', startedAt: now };
  storage.setItem(key, JSON.stringify(newMarker));
  resolveCurrent(apiError('preview_not_found', 404));
  for (let index = 0; index < 32; index += 1) await Promise.resolve();
  const timerAfterHandoff = app.timers.size;
  now = 13001;
  await app.runNextTimer();
  const timerAfterOldDeadline = app.timers.size;
  now = 17001;
  await app.runNextTimer();
  process.stdout.write(JSON.stringify({
    storage: storage.snapshot(),
    requests: app.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${request.method} ${request.path}`),
    currentCalls,
    timerAfterHandoff,
    timerAfterOldDeadline,
    timerAfterNewDeadline: app.timers.size,
    inputDisabled: app.elements['download-url'].disabled,
    panelHidden: app.elements['preview-panel'].hidden,
  }));
})();
"""
    )

    assert result == {
        "storage": {},
        "requests": [
            "GET /api/previews/current",
            "GET /api/previews/current",
            "GET /api/previews/current",
        ],
        "currentCalls": 3,
        "timerAfterHandoff": 1,
        "timerAfterOldDeadline": 1,
        "timerAfterNewDeadline": 0,
        "inputDisabled": False,
        "panelHidden": True,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
@pytest.mark.parametrize("replacement", [None, "not-json"])
def test_current_error_unlocks_when_expected_marker_disappears(replacement: str | None) -> None:
    replacement_js = "storage.removeItem(key);" if replacement is None else "storage.setItem(key, 'not-json');"
    result = run_ui_mutation_scenario(
        f"""
(async () => {{
  const key = 'local-video-downloader.preview.v1';
  const marker = {{ state: 'starting', url: 'https://youtu.be/old', startedAt: 1000 }};
  const storage = memoryStorage({{ [key]: JSON.stringify(marker) }});
  let resolveCurrent = null;
  const current = new Promise(resolve => {{ resolveCurrent = resolve; }});
  const app = await boot(async (path) => {{
    if (path.startsWith('/api/videos?')) return response({{ items: [], total: 0, counts: {{ bank: 0, used: 0 }} }});
    if (path === '/api/previews/current') return current;
    throw new Error(`Unexpected request ${{path}}`);
  }}, {{ storage, now: () => 1000 }});
  {replacement_js}
  resolveCurrent(apiError('preview_not_found', 404));
  for (let index = 0; index < 32; index += 1) await Promise.resolve();
  process.stdout.write(JSON.stringify({{
    storage: storage.snapshot(),
    requests: app.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${{request.method}} ${{request.path}}`),
    timerCount: app.timers.size,
    inputDisabled: app.elements['download-url'].disabled,
    panelHidden: app.elements['preview-panel'].hidden,
  }}));
}})();
"""
    )

    assert result == {
        "storage": {},
        "requests": ["GET /api/previews/current"],
        "timerCount": 0,
        "inputDisabled": False,
        "panelHidden": True,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
@pytest.mark.parametrize("replacement", ["removed", "corrupt", "expired"])
def test_current_success_does_not_resurrect_invalid_expected_marker(replacement: str) -> None:
    replacement_js = {
        "removed": "storage.removeItem(key);",
        "corrupt": "storage.setItem(key, 'not-json');",
        "expired": "now = 13001;",
    }[replacement]
    result = run_ui_mutation_scenario(
        f"""
(async () => {{
  const key = 'local-video-downloader.preview.v1';
  const marker = {{ state: 'starting', url: 'https://youtu.be/old', startedAt: 1000 }};
  const storage = memoryStorage({{ [key]: JSON.stringify(marker) }});
  let now = 1000;
  let resolveCurrent = null;
  const current = new Promise(resolve => {{ resolveCurrent = resolve; }});
  const app = await boot(async (path) => {{
    if (path.startsWith('/api/videos?')) return response({{ items: [], total: 0, counts: {{ bank: 0, used: 0 }} }});
    if (path === '/api/previews/current') return current;
    throw new Error(`Unexpected request ${{path}}`);
  }}, {{ storage, now: () => now }});
  {replacement_js}
  resolveCurrent(response({{ ...ready('old/id'), url: 'https://youtu.be/old' }}));
  for (let index = 0; index < 32; index += 1) await Promise.resolve();
  process.stdout.write(JSON.stringify({{
    storage: storage.snapshot(),
    requests: app.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${{request.method}} ${{request.path}}`),
    source: app.elements['preview-video'].getAttribute('src'),
    timerCount: app.timers.size,
    inputDisabled: app.elements['download-url'].disabled,
    panelHidden: app.elements['preview-panel'].hidden,
  }}));
}})();
"""
    )

    assert result == {
        "storage": {},
        "requests": ["GET /api/previews/current"],
        "source": None,
        "timerCount": 0,
        "inputDisabled": False,
        "panelHidden": True,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_confirmed_duplicate_discovery_hands_off_newer_known_preview() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const key = 'local-video-downloader.preview.v1';
  const marker = {
    state: 'starting',
    url: 'https://youtu.be/duplicate',
    startedAt: 1000,
    allowDuplicate: true,
    confirmedDuplicateId: 'duplicate/id',
  };
  const storage = memoryStorage({ [key]: JSON.stringify(marker) });
  let resolveCurrent = null;
  let confirms = 0;
  const current = new Promise(resolve => { resolveCurrent = resolve; });
  const app = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews/current') return current;
    if (path === '/api/previews/new%2Fid') return response({ ...ready('new/id'), url: 'https://youtu.be/new' });
    throw new Error(`Unexpected request ${path}`);
  }, {
    storage,
    now: () => 1000,
    confirm() { confirms += 1; return true; },
  });
  storage.setItem(key, JSON.stringify({ previewId: 'new/id', url: 'https://youtu.be/new' }));
  resolveCurrent(response({
    stage: 'duplicate',
    preview_id: 'duplicate/id',
    url: 'https://youtu.be/duplicate',
    location: 'bank',
  }));
  for (let index = 0; index < 32; index += 1) await Promise.resolve();
  process.stdout.write(JSON.stringify({
    stored: JSON.parse(storage.snapshot()[key]),
    requests: app.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${request.method} ${request.path}`),
    confirms,
    source: app.elements['preview-video'].getAttribute('src'),
    timerCount: app.timers.size,
    panelHidden: app.elements['preview-panel'].hidden,
  }));
})();
"""
    )

    assert result == {
        "stored": {"previewId": "new/id", "url": "https://youtu.be/new"},
        "requests": ["GET /api/previews/current", "GET /api/previews/new%2Fid"],
        "confirms": 0,
        "source": "/api/previews/new%2Fid/stream",
        "timerCount": 0,
        "panelHidden": False,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_confirmed_duplicate_discovery_hands_off_same_known_preview_id() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const key = 'local-video-downloader.preview.v1';
  const marker = {
    state: 'starting',
    url: 'https://youtu.be/duplicate',
    startedAt: 1000,
    allowDuplicate: true,
    confirmedDuplicateId: 'duplicate/id',
  };
  const storage = memoryStorage({ [key]: JSON.stringify(marker) });
  let resolveCurrent = null;
  let confirms = 0;
  const current = new Promise(resolve => { resolveCurrent = resolve; });
  const app = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews/current') return current;
    if (path === '/api/previews/duplicate%2Fid') {
      return response({ ...ready('duplicate/id'), url: 'https://youtu.be/duplicate' });
    }
    throw new Error(`Unexpected request ${path}`);
  }, {
    storage,
    now: () => 1000,
    confirm() { confirms += 1; return true; },
  });
  storage.setItem(key, JSON.stringify({ previewId: 'duplicate/id', url: 'https://youtu.be/duplicate' }));
  resolveCurrent(response({
    stage: 'duplicate',
    preview_id: 'duplicate/id',
    url: 'https://youtu.be/duplicate',
    location: 'bank',
  }));
  for (let index = 0; index < 32; index += 1) await Promise.resolve();
  process.stdout.write(JSON.stringify({
    stored: JSON.parse(storage.snapshot()[key]),
    requests: app.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${request.method} ${request.path}`),
    confirms,
    source: app.elements['preview-video'].getAttribute('src'),
    timerCount: app.timers.size,
    panelHidden: app.elements['preview-panel'].hidden,
  }));
})();
"""
    )

    assert result == {
        "stored": {"previewId": "duplicate/id", "url": "https://youtu.be/duplicate"},
        "requests": [
            "GET /api/previews/current",
            "GET /api/previews/duplicate%2Fid",
        ],
        "confirms": 0,
        "source": "/api/previews/duplicate%2Fid/stream",
        "timerCount": 0,
        "panelHidden": False,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_confirmed_duplicate_known_get_rediscovery_stays_bounded() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const key = 'local-video-downloader.preview.v1';
  const storage = memoryStorage();
  let confirms = 0;
  let postCount = 0;
  let currentCalls = 0;
  let resolveFirstCurrent = null;
  const firstCurrent = new Promise(resolve => { resolveFirstCurrent = resolve; });
  const duplicate = {
    stage: 'duplicate',
    preview_id: 'duplicate/id',
    url: 'https://youtu.be/duplicate',
    location: 'bank',
  };
  const app = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews') {
      postCount += 1;
      if (postCount === 1) return response(duplicate, 202);
      throw new Error('confirmed response lost');
    }
    if (path === '/api/previews/current') {
      currentCalls += 1;
      if (currentCalls === 1) return firstCurrent;
      return response({ ...ready('new/id'), url: 'https://youtu.be/duplicate' });
    }
    if (path === '/api/previews/duplicate%2Fid') return response(duplicate);
    throw new Error(`Unexpected request ${path}`);
  }, {
    storage,
    now: () => 1000,
    confirm() { confirms += 1; return true; },
  });
  const submission = app.submit('https://youtu.be/duplicate');
  for (let index = 0; index < 16; index += 1) await Promise.resolve();
  storage.setItem(key, JSON.stringify({ previewId: 'duplicate/id', url: 'https://youtu.be/duplicate' }));
  resolveFirstCurrent(response(duplicate));
  await submission;
  const timerAfterDuplicateGet = app.timers.size;
  await app.runNextTimer();
  process.stdout.write(JSON.stringify({
    confirms,
    postCount,
    currentCalls,
    stored: JSON.parse(storage.snapshot()[key]),
    requests: app.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${request.method} ${request.path}`),
    timerAfterDuplicateGet,
    timerAfterRecovery: app.timers.size,
    source: app.elements['preview-video'].getAttribute('src'),
    panelHidden: app.elements['preview-panel'].hidden,
    inputDisabled: app.elements['download-url'].disabled,
  }));
})();
"""
    )

    assert result == {
        "confirms": 1,
        "postCount": 2,
        "currentCalls": 2,
        "stored": {"previewId": "new/id", "url": "https://youtu.be/duplicate"},
        "requests": [
            "POST /api/previews",
            "POST /api/previews",
            "GET /api/previews/current",
            "GET /api/previews/duplicate%2Fid",
            "GET /api/previews/current",
        ],
        "timerAfterDuplicateGet": 1,
        "timerAfterRecovery": 0,
        "source": "/api/previews/new%2Fid/stream",
        "panelHidden": False,
        "inputDisabled": True,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_confirmed_duplicate_known_get_ignores_late_current_result() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const key = 'local-video-downloader.preview.v1';
  const storage = memoryStorage();
  let now = 1000;
  let confirms = 0;
  let postCount = 0;
  let currentCalls = 0;
  let resolveFirstCurrent = null;
  const firstCurrent = new Promise(resolve => { resolveFirstCurrent = resolve; });
  const duplicate = {
    stage: 'duplicate',
    preview_id: 'duplicate/id',
    url: 'https://youtu.be/duplicate',
    location: 'bank',
  };
  const app = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews') {
      postCount += 1;
      if (postCount === 1) return response(duplicate, 202);
      throw new Error('confirmed response lost');
    }
    if (path === '/api/previews/current') {
      currentCalls += 1;
      if (currentCalls === 1) return firstCurrent;
      return response({ ...ready('late/id'), url: 'https://youtu.be/duplicate' });
    }
    if (path === '/api/previews/duplicate%2Fid') return response(duplicate);
    throw new Error(`Unexpected request ${path}`);
  }, {
    storage,
    now: () => now,
    confirm() { confirms += 1; return true; },
  });
  const submission = app.submit('https://youtu.be/duplicate');
  for (let index = 0; index < 16; index += 1) await Promise.resolve();
  storage.setItem(key, JSON.stringify({ previewId: 'duplicate/id', url: 'https://youtu.be/duplicate' }));
  resolveFirstCurrent(response(duplicate));
  await submission;
  now = 13001;
  await app.runNextTimer();
  process.stdout.write(JSON.stringify({
    confirms,
    postCount,
    currentCalls,
    stored: JSON.parse(storage.snapshot()[key]),
    requests: app.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${request.method} ${request.path}`),
    timerCount: app.timers.size,
    source: app.elements['preview-video'].getAttribute('src'),
    panelHidden: app.elements['preview-panel'].hidden,
    inputDisabled: app.elements['download-url'].disabled,
  }));
})();
"""
    )

    assert result == {
        "confirms": 1,
        "postCount": 2,
        "currentCalls": 2,
        "stored": {"previewId": "duplicate/id", "url": "https://youtu.be/duplicate"},
        "requests": [
            "POST /api/previews",
            "POST /api/previews",
            "GET /api/previews/current",
            "GET /api/previews/duplicate%2Fid",
            "GET /api/previews/current",
        ],
        "timerCount": 0,
        "source": None,
        "panelHidden": True,
        "inputDisabled": False,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_confirmed_duplicate_late_current_restores_newer_owner() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const key = 'local-video-downloader.preview.v1';
  const storage = memoryStorage();
  let now = 1000;
  let postCount = 0;
  let currentCalls = 0;
  let resolveFirstCurrent = null;
  const firstCurrent = new Promise(resolve => { resolveFirstCurrent = resolve; });
  const duplicate = {
    stage: 'duplicate',
    preview_id: 'duplicate/id',
    url: 'https://youtu.be/duplicate',
    location: 'bank',
  };
  const app = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews') {
      postCount += 1;
      if (postCount === 1) return response(duplicate, 202);
      throw new Error('confirmed response lost');
    }
    if (path === '/api/previews/current') {
      currentCalls += 1;
      if (currentCalls === 1) return firstCurrent;
      return response({ ...ready('late/id'), url: 'https://youtu.be/duplicate' });
    }
    if (path === '/api/previews/duplicate%2Fid') return response(duplicate);
    if (path === '/api/previews/new%2Fid') return response({ ...ready('new/id'), url: 'https://youtu.be/new' });
    throw new Error(`Unexpected request ${path}`);
  }, {
    storage,
    now: () => now,
    confirm: () => true,
  });
  const submission = app.submit('https://youtu.be/duplicate');
  for (let index = 0; index < 16; index += 1) await Promise.resolve();
  storage.setItem(key, JSON.stringify({ previewId: 'duplicate/id', url: 'https://youtu.be/duplicate' }));
  resolveFirstCurrent(response(duplicate));
  await submission;
  now = 13001;
  storage.setItem(key, JSON.stringify({ previewId: 'new/id', url: 'https://youtu.be/new' }));
  await app.runNextTimer();
  process.stdout.write(JSON.stringify({
    currentCalls,
    stored: JSON.parse(storage.snapshot()[key]),
    requests: app.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${request.method} ${request.path}`),
    timerCount: app.timers.size,
    source: app.elements['preview-video'].getAttribute('src'),
    panelHidden: app.elements['preview-panel'].hidden,
    inputDisabled: app.elements['download-url'].disabled,
  }));
})();
"""
    )

    assert result == {
        "currentCalls": 2,
        "stored": {"previewId": "new/id", "url": "https://youtu.be/new"},
        "requests": [
            "POST /api/previews",
            "POST /api/previews",
            "GET /api/previews/current",
            "GET /api/previews/duplicate%2Fid",
            "GET /api/previews/current",
            "GET /api/previews/new%2Fid",
        ],
        "timerCount": 0,
        "source": "/api/previews/new%2Fid/stream",
        "panelHidden": False,
        "inputDisabled": True,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_ambiguous_post_error_discovers_and_adopts_current_preview() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const key = 'local-video-downloader.preview.v1';
  const storage = memoryStorage();
  const app = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews') throw new Error('response lost');
    if (path === '/api/previews/current') return response({ ...ready('recovered/id'), url: 'https://youtu.be/recovered' });
    throw new Error(`Unexpected request ${path}`);
  }, { storage, now: () => 1000 });
  await app.submit('https://youtu.be/recovered');
  process.stdout.write(JSON.stringify({
    stored: JSON.parse(storage.snapshot()[key]),
    requests: app.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${request.method} ${request.path}`),
    source: app.elements['preview-video'].getAttribute('src'),
    inputDisabled: app.elements['download-url'].disabled,
  }));
})();
"""
    )

    assert result == {
        "stored": {"previewId": "recovered/id", "url": "https://youtu.be/recovered"},
        "requests": ["POST /api/previews", "GET /api/previews/current"],
        "source": "/api/previews/recovered%2Fid/stream",
        "inputDisabled": True,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_stale_current_discovery_cannot_overwrite_newer_shared_preview() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const key = 'local-video-downloader.preview.v1';
  const marker = { state: 'starting', url: 'https://youtu.be/old', startedAt: 1000 };
  const storage = memoryStorage({ [key]: JSON.stringify(marker) });
  let resolveCurrent = null;
  const current = new Promise(resolve => { resolveCurrent = resolve; });
  const app = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews/current') return current;
    if (path === '/api/previews/new%2Fid') return response({ ...ready('new/id'), url: 'https://youtu.be/new' });
    throw new Error(`Unexpected request ${path}`);
  }, { storage, now: () => 1000 });
  storage.setItem(key, JSON.stringify({ previewId: 'new/id', url: 'https://youtu.be/new' }));
  resolveCurrent(response({ ...ready('old/id'), url: 'https://youtu.be/old' }));
  for (let index = 0; index < 32; index += 1) await Promise.resolve();
  process.stdout.write(JSON.stringify({
    stored: JSON.parse(storage.snapshot()[key]),
    requests: app.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${request.method} ${request.path}`),
    source: app.elements['preview-video'].getAttribute('src'),
  }));
})();
"""
    )

    assert result == {
        "stored": {"previewId": "new/id", "url": "https://youtu.be/new"},
        "requests": ["GET /api/previews/current", "GET /api/previews/new%2Fid"],
        "source": "/api/previews/new%2Fid/stream",
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
@pytest.mark.parametrize("action", ["finalize", "cancel"])
def test_terminal_action_does_not_clear_newer_shared_preview(action: str) -> None:
    action_request = (
        "await app.click('preview-save');"
        if action == "finalize"
        else "await app.click('preview-cancel');"
    )
    action_response = (
        "if (path.endsWith('/finalize')) return response({ ...ready('old/id'), stage: 'completed' }, 202);"
        if action == "finalize"
        else "if (path === '/api/previews/old%2Fid' && options.method === 'DELETE') return response({ stage: 'cancelled' });"
    )
    result = run_ui_mutation_scenario(
        f"""
(async () => {{
  const key = 'local-video-downloader.preview.v1';
  const storage = memoryStorage();
  const app = await boot(async (path, options) => {{
    if (path.startsWith('/api/videos?')) return response({{ items: [], total: 0, counts: {{ bank: 0, used: 0 }} }});
    if (path === '/api/previews') return response(ready('old/id'), 202);
    {action_response}
    throw new Error(`Unexpected request ${{options.method || 'GET'}} ${{path}}`);
  }}, {{ storage }});
  await app.submit('https://youtu.be/old');
  storage.setItem(key, JSON.stringify({{ previewId: 'new/id', url: 'https://youtu.be/new' }}));
  {action_request}
  process.stdout.write(JSON.stringify({{
    stored: JSON.parse(storage.snapshot()[key]),
    panelHidden: app.elements['preview-panel'].hidden,
    inputDisabled: app.elements['download-url'].disabled,
  }}));
}})();
"""
    )

    assert result == {
        "stored": {"previewId": "new/id", "url": "https://youtu.be/new"},
        "panelHidden": True,
        "inputDisabled": False,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_preview_remains_usable_when_browser_storage_throws() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const storage = {
    getItem() { throw new Error('storage blocked'); },
    setItem() { throw new Error('storage blocked'); },
    removeItem() { throw new Error('storage blocked'); },
  };
  const app = await boot(async (path, options) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews' && options.method === 'POST') return response(ready('blocked/id'), 202);
    if (path === '/api/previews/blocked%2Fid' && options.method === 'DELETE') return response({ stage: 'cancelled' });
    throw new Error(`Unexpected request ${options.method || 'GET'} ${path}`);
  }, { storage });
  await app.submit('https://youtu.be/blocked');
  const source = app.elements['preview-video'].getAttribute('src');
  await app.click('preview-cancel');
  process.stdout.write(JSON.stringify({
    source,
    previewRequests: app.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${request.method} ${request.path}`),
    panelHidden: app.elements['preview-panel'].hidden,
    inputDisabled: app.elements['download-url'].disabled,
  }));
})();
"""
    )

    assert result == {
        "source": "/api/previews/blocked%2Fid/stream",
        "previewRequests": ["POST /api/previews", "DELETE /api/previews/blocked%2Fid"],
        "panelHidden": True,
        "inputDisabled": False,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_preview_remains_usable_when_browser_storage_is_read_only() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const storage = {
    getItem() { return null; },
    setItem() { throw new Error('storage read only'); },
    removeItem() {},
  };
  const app = await boot(async (path, options) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews' && options.method === 'POST') return response(ready('readonly/id'), 202);
    if (path === '/api/previews/readonly%2Fid' && options.method === 'DELETE') return response({ stage: 'cancelled' });
    throw new Error(`Unexpected request ${options.method || 'GET'} ${path}`);
  }, { storage });
  await app.submit('https://youtu.be/readonly');
  const source = app.elements['preview-video'].getAttribute('src');
  await app.click('preview-cancel');
  process.stdout.write(JSON.stringify({
    source,
    previewRequests: app.requests.filter(request => request.path.startsWith('/api/previews')).map(request => `${request.method} ${request.path}`),
    panelHidden: app.elements['preview-panel'].hidden,
    inputDisabled: app.elements['download-url'].disabled,
  }));
})();
"""
    )

    assert result == {
        "source": "/api/previews/readonly%2Fid/stream",
        "previewRequests": ["POST /api/previews", "DELETE /api/previews/readonly%2Fid"],
        "panelHidden": True,
        "inputDisabled": False,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
@pytest.mark.parametrize("stage", ["failed", "processing"])
def test_reload_resumes_retryable_failed_or_processing_preview(stage: str) -> None:
    snapshot = (
        "{ ...ready('resume/id'), stage: 'failed', error_code: 'network' }"
        if stage == "failed"
        else "{ ...ready('resume/id'), stage: 'processing' }"
    )
    result = run_ui_mutation_scenario(
        f"""
(async () => {{
  const key = 'local-video-downloader.preview.v1';
  const storage = memoryStorage({{ [key]: JSON.stringify({{ previewId: 'resume/id', url: 'https://youtu.be/resume' }}) }});
  const app = await boot(async (path) => {{
    if (path.startsWith('/api/videos?')) return response({{ items: [], total: 0, counts: {{ bank: 0, used: 0 }} }});
    if (path === '/api/previews/resume%2Fid') return response({snapshot});
    throw new Error(`Unexpected request ${{path}}`);
  }}, {{ storage }});
  process.stdout.write(JSON.stringify({{
    panelHidden: app.elements['preview-panel'].hidden,
    source: app.elements['preview-video'].getAttribute('src'),
    saveDisabled: app.elements['preview-save'].disabled,
    timerCount: app.timers.size,
  }}));
}})();
"""
    )

    if stage == "failed":
        assert result == {
            "panelHidden": False,
            "source": "/api/previews/resume%2Fid/stream",
            "saveDisabled": False,
            "timerCount": 0,
        }
    else:
        assert result["timerCount"] == 1
        assert result["saveDisabled"] is True


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_timeupdate_corrects_only_playing_preview_drift_above_threshold() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const app = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews') return response(ready('drift/id'), 202);
    throw new Error(`Unexpected request ${path}`);
  });
  await app.submit('https://youtu.be/drift');
  const foreground = app.elements['preview-video'];
  const background = app.elements['preview-background'];

  foreground.paused = false;
  foreground.currentTime = 10;
  background.currentTime = 9.7;
  await foreground.fire('timeupdate');
  const corrected = background.currentTime;

  background.currentTime = 9.95;
  await foreground.fire('timeupdate');
  const belowThreshold = background.currentTime;

  foreground.paused = true;
  background.currentTime = 8;
  await foreground.fire('timeupdate');
  const paused = background.currentTime;

  foreground.paused = false;
  background.throwOnTimeSet = true;
  let invalidStateCaught = true;
  try { await foreground.fire('timeupdate'); } catch (_) { invalidStateCaught = false; }

  process.stdout.write(JSON.stringify({ corrected, belowThreshold, paused, invalidStateCaught }));
})();
"""
    )

    assert result == {
        "corrected": 10,
        "belowThreshold": 9.95,
        "paused": 8,
        "invalidStateCaught": True,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_crop_pointer_guards_and_capture_lifecycle() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const app = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews') return response(ready('pointer/id'), 202);
    throw new Error(`Unexpected request ${path}`);
  });
  await app.submit('https://youtu.be/pointer');
  app.elements['preview-ratio'].value = '1:1';
  await app.elements['preview-ratio'].fire('change');
  app.elements['preview-mode-fit'].checked = false;
  app.elements['preview-mode-crop'].checked = true;
  await app.elements['preview-mode'].fire('change');
  const surface = app.elements['preview-drag-surface'];
  let ignoredPrevented = 0;

  await surface.fire('pointerdown', { pointerId: 1, button: 2, isPrimary: true, preventDefault() { ignoredPrevented += 1; } });
  const rightCaptured = surface.hasPointerCapture(1);
  await surface.fire('pointerdown', { pointerId: 2, button: 0, isPrimary: false, preventDefault() { ignoredPrevented += 1; } });
  const secondaryCaptured = surface.hasPointerCapture(2);

  await surface.fire('pointerdown', { pointerId: 3, button: 0, isPrimary: true, clientX: 10, clientY: 10 });
  const touchCaptured = surface.hasPointerCapture(3);
  const grabbingDuringTouch = surface.classList.contains('is-grabbing');
  const focusBeforeLost = app.elements['preview-frame'].style.values['--focus-x'];
  surface.capturedPointers.delete(3);
  await surface.fire('lostpointercapture', { pointerId: 3 });
  await surface.fire('pointermove', { pointerId: 3, clientX: 200, clientY: 10 });
  const focusAfterLost = app.elements['preview-frame'].style.values['--focus-x'];
  const grabbingAfterLost = surface.classList.contains('is-grabbing');

  await surface.fire('pointerdown', { pointerId: 4, button: 0, isPrimary: true, clientX: 10, clientY: 10 });
  const normalCaptured = surface.hasPointerCapture(4);
  await surface.fire('pointerup', { pointerId: 4 });
  process.stdout.write(JSON.stringify({
    rightCaptured, secondaryCaptured, touchCaptured, grabbingDuringTouch,
    focusBeforeLost, focusAfterLost, grabbingAfterLost,
    normalCaptured, capturedAfterUp: surface.hasPointerCapture(4), ignoredPrevented,
  }));
})();
"""
    )

    assert result == {
        "rightCaptured": False,
        "secondaryCaptured": False,
        "touchCaptured": True,
        "grabbingDuringTouch": True,
        "focusBeforeLost": "50%",
        "focusAfterLost": "50%",
        "grabbingAfterLost": False,
        "normalCaptured": True,
        "capturedAfterUp": False,
        "ignoredPrevented": 0,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_crop_keyboard_nudges_only_axes_with_actual_overflow() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const app = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews') return response(ready('keyboard/id'), 202);
    throw new Error(`Unexpected request ${path}`);
  });
  await app.submit('https://youtu.be/keyboard');
  app.elements['preview-ratio'].value = '1:1';
  await app.elements['preview-ratio'].fire('change');
  app.elements['preview-mode-fit'].checked = false;
  app.elements['preview-mode-crop'].checked = true;
  await app.elements['preview-mode'].fire('change');
  const surface = app.elements['preview-drag-surface'];

  await surface.fire('keydown', { key: 'ArrowDown', shiftKey: false, preventDefault() {} });
  const landscapeY = app.elements['preview-frame'].style.values['--focus-y'];
  await surface.fire('keydown', { key: 'ArrowRight', shiftKey: false, preventDefault() {} });
  const landscapeX = app.elements['preview-frame'].style.values['--focus-x'];

  app.elements['preview-video'].videoWidth = 1080;
  app.elements['preview-video'].videoHeight = 1920;
  await app.elements['preview-video'].fire('loadedmetadata');
  await surface.fire('keydown', { key: 'ArrowRight', shiftKey: false, preventDefault() {} });
  const portraitX = app.elements['preview-frame'].style.values['--focus-x'];
  await surface.fire('keydown', { key: 'ArrowDown', shiftKey: false, preventDefault() {} });
  const portraitY = app.elements['preview-frame'].style.values['--focus-y'];

  process.stdout.write(JSON.stringify({ landscapeX, landscapeY, portraitX, portraitY }));
})();
"""
    )

    assert result == {
        "landscapeX": "52%",
        "landscapeY": "50%",
        "portraitX": "52%",
        "portraitY": "52%",
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_crop_pointer_and_keyboard_stop_during_finalize_and_processing() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  let resolveFinalize = null;
  const finalizeResponse = new Promise(resolve => { resolveFinalize = resolve; });
  const app = await boot(async (path) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews') return response(ready('locked/id'), 202);
    if (path.endsWith('/finalize')) return finalizeResponse;
    throw new Error(`Unexpected request ${path}`);
  });
  await app.submit('https://youtu.be/locked');
  app.elements['preview-ratio'].value = '1:1';
  await app.elements['preview-ratio'].fire('change');
  app.elements['preview-mode-fit'].checked = false;
  app.elements['preview-mode-crop'].checked = true;
  await app.elements['preview-mode'].fire('change');
  const surface = app.elements['preview-drag-surface'];

  const saving = app.click('preview-save');
  await Promise.resolve();
  await surface.fire('pointerdown', { pointerId: 1, button: 0, isPrimary: true, clientX: 10, clientY: 10 });
  await surface.fire('keydown', { key: 'ArrowRight', shiftKey: false, preventDefault() {} });
  const finalizingCaptured = surface.hasPointerCapture(1);
  const finalizingFocus = app.elements['preview-frame'].style.values['--focus-x'];

  resolveFinalize(response({ ...ready('locked/id'), stage: 'processing' }, 202));
  await saving;
  await surface.fire('pointerdown', { pointerId: 2, button: 0, isPrimary: true, clientX: 10, clientY: 10 });
  await surface.fire('keydown', { key: 'ArrowRight', shiftKey: false, preventDefault() {} });
  process.stdout.write(JSON.stringify({
    finalizingCaptured,
    finalizingFocus,
    processingCaptured: surface.hasPointerCapture(2),
    processingFocus: app.elements['preview-frame'].style.values['--focus-x'],
  }));
})();
"""
    )

    assert result == {
        "finalizingCaptured": False,
        "finalizingFocus": "50%",
        "processingCaptured": False,
        "processingFocus": "50%",
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
@pytest.mark.parametrize("accepted", [False, True])
def test_duplicate_confirmation_controls_second_request_and_stream(accepted: bool) -> None:
    result = run_ui_mutation_scenario(
        f"""
(async () => {{
  const key = 'local-video-downloader.preview.v1';
  const storage = memoryStorage();
  let app = null;
  let sourceAtConfirm = 'not-called';
  let confirms = 0;
  let postCount = 0;
  app = await boot(async (path) => {{
    if (path.startsWith('/api/videos?')) return response({{ items: [], total: 0, counts: {{ bank: 0, used: 0 }} }});
    if (path === '/api/previews') {{
      postCount += 1;
      if (postCount === 1) return response({{ stage: 'duplicate', preview_id: 'duplicate/id', location: 'bank' }}, 202);
      return response(ready('new/id'), 202);
    }}
    throw new Error(`Unexpected request ${{path}}`);
  }}, {{
    storage,
    confirm() {{
      confirms += 1;
      sourceAtConfirm = app.elements['preview-video'].getAttribute('src');
      return {str(accepted).lower()};
    }},
  }});
  await app.submit('https://youtu.be/duplicate');
  process.stdout.write(JSON.stringify({{
    confirms,
    sourceAtConfirm,
    postBodies: app.requests.filter(request => request.path === '/api/previews').map(request => JSON.parse(request.body)),
    finalSource: app.elements['preview-video'].getAttribute('src'),
    storage: storage.snapshot()[key] ? JSON.parse(storage.snapshot()[key]) : null,
    inputDisabled: app.elements['download-url'].disabled,
  }}));
}})();
"""
    )

    expected_bodies = [{"url": "https://youtu.be/duplicate", "allow_duplicate": False}]
    if accepted:
        expected_bodies.append({"url": "https://youtu.be/duplicate", "allow_duplicate": True})
    assert result["confirms"] == 1
    assert result["sourceAtConfirm"] is None
    assert result["postBodies"] == expected_bodies
    if accepted:
        assert result["finalSource"] == "/api/previews/new%2Fid/stream"
        assert result["storage"] == {"previewId": "new/id", "url": "https://youtu.be/duplicate"}
        assert result["inputDisabled"] is True
    else:
        assert result["finalSource"] is None
        assert result["storage"] is None
        assert result["inputDisabled"] is False


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_lost_confirmed_duplicate_post_does_not_confirm_or_post_again() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const key = 'local-video-downloader.preview.v1';
  const storage = memoryStorage();
  let confirms = 0;
  let postCount = 0;
  let currentCount = 0;
  const app = await boot(async (path, options) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews') {
      postCount += 1;
      if (postCount === 1) return response({ stage: 'duplicate', preview_id: 'duplicate/id', url: 'https://youtu.be/duplicate', location: 'bank' }, 202);
      if (postCount === 2) throw new Error('confirmed response lost');
      throw new Error('unexpected third preview POST');
    }
    if (path === '/api/previews/current') {
      currentCount += 1;
      if (currentCount === 1) return response({ stage: 'duplicate', preview_id: 'duplicate/id', url: 'https://youtu.be/duplicate', location: 'bank' });
      return response({ stage: 'checking', preview_id: 'new/id', url: 'https://youtu.be/duplicate', progress_percent: 5 });
    }
    throw new Error(`Unexpected request ${options.method || 'GET'} ${path}`);
  }, {
    storage,
    now: () => 1000,
    confirm() { confirms += 1; return true; },
  });
  await app.submit('https://youtu.be/duplicate');
  const timerAfterOldDuplicate = app.timers.size;
  const markerAfterOldDuplicate = JSON.parse(storage.snapshot()[key]);
  await app.runNextTimer();
  process.stdout.write(JSON.stringify({
    confirms,
    postBodies: app.requests.filter(request => request.path === '/api/previews').map(request => JSON.parse(request.body)),
    currentCount,
    timerAfterOldDuplicate,
    markerAfterOldDuplicate,
    timerAfterNewPreview: app.timers.size,
    stored: JSON.parse(storage.snapshot()[key]),
    stage: app.elements['job-stage'].textContent,
  }));
})();
"""
    )

    assert result == {
        "confirms": 1,
        "postBodies": [
            {"url": "https://youtu.be/duplicate", "allow_duplicate": False},
            {"url": "https://youtu.be/duplicate", "allow_duplicate": True},
        ],
        "currentCount": 2,
        "timerAfterOldDuplicate": 1,
        "markerAfterOldDuplicate": {
            "state": "starting",
            "url": "https://youtu.be/duplicate",
            "startedAt": 1000,
            "allowDuplicate": True,
            "confirmedDuplicateId": "duplicate/id",
        },
        "timerAfterNewPreview": 1,
        "stored": {"previewId": "new/id", "url": "https://youtu.be/duplicate"},
        "stage": "Đang kiểm tra",
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
@pytest.mark.parametrize(
    ("code", "status", "message"),
    [
        ("preview_not_found", 404, "Phiên xem trước không còn tồn tại."),
        ("preview_expired", 410, "Phiên xem trước đã hết hạn. Hãy dán lại liên kết."),
    ],
)
def test_finalize_terminal_session_errors_reset_and_focus_url(code: str, status: int, message: str) -> None:
    result = run_ui_mutation_scenario(
        f"""
(async () => {{
  const app = await boot(async (path, options) => {{
    if (path.startsWith('/api/videos?')) return response({{ items: [], total: 0, counts: {{ bank: 0, used: 0 }} }});
    if (path === '/api/previews') return response(ready('preview/id'), 202);
    if (path.endsWith('/finalize')) return apiError({json.dumps(code)}, {status});
    throw new Error(`Unexpected request ${{options.method || 'GET'}} ${{path}}`);
  }});
  await app.submit('https://youtu.be/abc123DEF45');
  await app.click('preview-save');
  process.stdout.write(JSON.stringify({{
    notice: app.elements['download-notice'].textContent,
    panelHidden: app.elements['preview-panel'].hidden,
    inputDisabled: app.elements['download-url'].disabled,
    focusedUrl: app.document.activeElement === app.elements['download-url'],
    foregroundSource: app.elements['preview-video'].getAttribute('src'),
    backgroundSource: app.elements['preview-background'].getAttribute('src'),
    timerCount: app.timers.size,
  }}));
}})();
"""
    )

    assert result == {
        "notice": message,
        "panelHidden": True,
        "inputDisabled": False,
        "focusedUrl": True,
        "foregroundSource": None,
        "backgroundSource": None,
        "timerCount": 0,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
@pytest.mark.parametrize("mutation", ["network", "preview_state"])
def test_finalize_ambiguous_response_reconciles_processing_and_polls(mutation: str) -> None:
    mutation_response = (
        "throw new Error('lost response');"
        if mutation == "network"
        else "return apiError('preview_state', 409);"
    )
    result = run_ui_mutation_scenario(
        f"""
(async () => {{
  const app = await boot(async (path, options) => {{
    if (path.startsWith('/api/videos?')) return response({{ items: [], total: 0, counts: {{ bank: 0, used: 0 }} }});
    if (path === '/api/previews') return response(ready('preview/id'), 202);
    if (path.endsWith('/finalize')) {{ {mutation_response} }}
    if (path === '/api/previews/preview%2Fid') return response({{ ...ready('preview/id'), stage: 'processing' }});
    throw new Error(`Unexpected request ${{options.method || 'GET'}} ${{path}}`);
  }});
  await app.submit('https://youtu.be/abc123DEF45');
  await app.click('preview-save');
  process.stdout.write(JSON.stringify({{
    requests: app.requests.map(request => `${{request.method}} ${{request.path}}`),
    stage: app.elements['job-stage'].textContent,
    timerCount: app.timers.size,
    panelHidden: app.elements['preview-panel'].hidden,
    inputDisabled: app.elements['download-url'].disabled,
  }}));
}})();
"""
    )

    assert result == {
        "requests": [
            "GET /api/videos?status=bank&page=1&page_size=12",
            "POST /api/previews",
            "POST /api/previews/preview%2Fid/finalize",
            "GET /api/previews/preview%2Fid",
        ],
        "stage": "Đang xử lý",
        "timerCount": 1,
        "panelHidden": False,
        "inputDisabled": True,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
@pytest.mark.parametrize("stage", ["preview_ready", "failed"])
def test_finalize_reconcile_preserves_stream_framing_and_retry_controls(stage: str) -> None:
    snapshot = (
        "ready('preview/id')"
        if stage == "preview_ready"
        else "{ ...ready('preview/id'), stage: 'failed', error_code: 'network' }"
    )
    result = run_ui_mutation_scenario(
        f"""
(async () => {{
  const app = await boot(async (path, options) => {{
    if (path.startsWith('/api/videos?')) return response({{ items: [], total: 0, counts: {{ bank: 0, used: 0 }} }});
    if (path === '/api/previews') return response(ready('preview/id'), 202);
    if (path.endsWith('/finalize')) return apiError('preview_state', 409);
    if (path === '/api/previews/preview%2Fid') return response({snapshot});
    throw new Error(`Unexpected request ${{options.method || 'GET'}} ${{path}}`);
  }});
  await app.submit('https://youtu.be/abc123DEF45');
  app.elements['preview-ratio'].value = '1:1';
  await app.elements['preview-ratio'].fire('change');
  app.elements['preview-mode-fit'].checked = false;
  app.elements['preview-mode-crop'].checked = true;
  await app.elements['preview-mode'].fire('change');
  await app.elements['preview-drag-surface'].fire('keydown', {{ key: 'ArrowRight', shiftKey: false, preventDefault() {{}} }});
  await app.click('preview-save');
  process.stdout.write(JSON.stringify({{
    source: app.elements['preview-video'].getAttribute('src'),
    ratio: app.elements['preview-ratio'].value,
    cropChecked: app.elements['preview-mode-crop'].checked,
    focusX: app.elements['preview-frame'].style.values['--focus-x'],
    saveDisabled: app.elements['preview-save'].disabled,
    cancelDisabled: app.elements['preview-cancel'].disabled,
    timerCount: app.timers.size,
  }}));
}})();
"""
    )

    assert result == {
        "source": "/api/previews/preview%2Fid/stream",
        "ratio": "1:1",
        "cropChecked": True,
        "focusX": "52%",
        "saveDisabled": False,
        "cancelDisabled": False,
        "timerCount": 0,
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_transient_reconcile_failure_schedules_same_preview_poll() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  const app = await boot(async (path, options) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews') return response(ready('preview/id'), 202);
    if (path.endsWith('/finalize')) throw new Error('lost mutation response');
    if (path === '/api/previews/preview%2Fid') throw new Error('reconcile unavailable');
    throw new Error(`Unexpected request ${options.method || 'GET'} ${path}`);
  });
  await app.submit('https://youtu.be/abc123DEF45');
  await app.click('preview-save');
  process.stdout.write(JSON.stringify({
    requests: app.requests.map(request => `${request.method} ${request.path}`),
    timerCount: app.timers.size,
    inputDisabled: app.elements['download-url'].disabled,
    panelHidden: app.elements['preview-panel'].hidden,
  }));
})();
"""
    )

    assert result["requests"][-1] == "GET /api/previews/preview%2Fid"
    assert result["timerCount"] == 1
    assert result["inputDisabled"] is True
    assert result["panelHidden"] is False


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
@pytest.mark.parametrize(
    ("reconciled", "terminal_message"),
    [
        ("missing", "Phiên xem trước không còn tồn tại."),
        ("expired", "Phiên xem trước đã hết hạn. Hãy dán lại liên kết."),
        ("preview_ready", None),
        ("processing", None),
    ],
)
def test_cancel_ambiguous_response_reconciles_server_state(
    reconciled: str, terminal_message: str | None
) -> None:
    reconcile_response = {
        "missing": "return apiError('preview_not_found', 404);",
        "expired": "return apiError('preview_expired', 410);",
        "preview_ready": "return response(ready('preview/id'));",
        "processing": "return response({ ...ready('preview/id'), stage: 'processing' });",
    }[reconciled]
    result = run_ui_mutation_scenario(
        f"""
(async () => {{
  const app = await boot(async (path, options) => {{
    if (path.startsWith('/api/videos?')) return response({{ items: [], total: 0, counts: {{ bank: 0, used: 0 }} }});
    if (path === '/api/previews') return response(ready('preview/id'), 202);
    if (path === '/api/previews/preview%2Fid' && options.method === 'DELETE') throw new Error('lost response');
    if (path === '/api/previews/preview%2Fid') {{ {reconcile_response} }}
    throw new Error(`Unexpected request ${{options.method || 'GET'}} ${{path}}`);
  }});
  await app.submit('https://youtu.be/abc123DEF45');
  await app.click('preview-cancel');
  process.stdout.write(JSON.stringify({{
    requests: app.requests.map(request => `${{request.method}} ${{request.path}}`),
    panelHidden: app.elements['preview-panel'].hidden,
    inputDisabled: app.elements['download-url'].disabled,
    saveDisabled: app.elements['preview-save'].disabled,
    cancelDisabled: app.elements['preview-cancel'].disabled,
    focusedUrl: app.document.activeElement === app.elements['download-url'],
    timerCount: app.timers.size,
    stage: app.elements['job-stage'].textContent,
    notice: app.elements['download-notice'].textContent,
    foregroundSource: app.elements['preview-video'].getAttribute('src'),
    backgroundSource: app.elements['preview-background'].getAttribute('src'),
  }}));
}})();
"""
    )

    assert result["requests"][-2:] == [
        "DELETE /api/previews/preview%2Fid",
        "GET /api/previews/preview%2Fid",
    ]
    if terminal_message is not None:
        assert result | {"requests": []} == {
            "requests": [],
            "panelHidden": True,
            "inputDisabled": False,
            "saveDisabled": False,
            "cancelDisabled": False,
            "focusedUrl": True,
            "timerCount": 0,
            "stage": "",
            "notice": terminal_message,
            "foregroundSource": None,
            "backgroundSource": None,
        }
    elif reconciled == "preview_ready":
        assert result["panelHidden"] is False
        assert result["inputDisabled"] is True
        assert result["saveDisabled"] is False
        assert result["cancelDisabled"] is False
        assert result["timerCount"] == 0
    else:
        assert result["panelHidden"] is False
        assert result["inputDisabled"] is True
        assert result["timerCount"] == 1
        assert result["stage"] == "Đang xử lý"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is unavailable")
def test_stale_reconcile_response_cannot_replace_new_preview() -> None:
    result = run_ui_mutation_scenario(
        r"""
(async () => {
  let previewCount = 0;
  let resolveOldGet = null;
  let oldGetStarted = false;
  const oldGet = new Promise(resolve => { resolveOldGet = resolve; });
  const app = await boot(async (path, options) => {
    if (path.startsWith('/api/videos?')) return response({ items: [], total: 0, counts: { bank: 0, used: 0 } });
    if (path === '/api/previews') return response(ready(++previewCount === 1 ? 'old/id' : 'new/id'), 202);
    if (path.endsWith('/finalize')) throw new Error('lost finalize response');
    if (path === '/api/previews/old%2Fid' && options.method === 'DELETE') return response({ stage: 'cancelled' });
    if (path === '/api/previews/old%2Fid') { oldGetStarted = true; return oldGet; }
    throw new Error(`Unexpected request ${options.method || 'GET'} ${path}`);
  });
  await app.submit('https://youtu.be/old');
  const finalize = app.click('preview-save');
  await Promise.resolve();
  await Promise.resolve();
  await app.click('preview-cancel');
  await app.submit('https://youtu.be/new');
  if (resolveOldGet) resolveOldGet(response({ ...ready('old/id'), stage: 'processing' }));
  await finalize;
  process.stdout.write(JSON.stringify({
    oldGetStarted,
    source: app.elements['preview-video'].getAttribute('src'),
    panelHidden: app.elements['preview-panel'].hidden,
    timerCount: app.timers.size,
  }));
})();
"""
    )

    assert result == {
        "oldGetStarted": True,
        "source": "/api/previews/new%2Fid/stream",
        "panelHidden": False,
        "timerCount": 0,
    }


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
