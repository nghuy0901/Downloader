(function (root, factory) {
  const helpers = factory();
  if (typeof module === "object" && module.exports) module.exports = helpers;
  root.DownloadUI = helpers;
})(typeof globalThis === "object" ? globalThis : this, function () {
  "use strict";

  const downloadErrorMessages = Object.freeze({
    disk_full: "Ổ đĩa thư viện đã đầy. Hãy giải phóng dung lượng rồi thử lại.",
    ffmpeg: "Không thể chuyển video thành MP4 tương thích. Hãy thử lại hoặc cập nhật FFmpeg.",
    login_required: "Video riêng tư hoặc yêu cầu đăng nhập nên ứng dụng không thể tải.",
    geo_restricted: "Video không khả dụng tại khu vực hiện tại.",
    age_restricted: "Video giới hạn độ tuổi cần đăng nhập nên ứng dụng không thể tải.",
    unavailable: "Video không còn khả dụng hoặc đã bị gỡ.",
    network: "Kết nối mạng thất bại. Hãy kiểm tra kết nối rồi thử lại.",
    general: "Tải video thất bại. Hãy thử lại hoặc cập nhật yt-dlp.",
    unsupported: "Liên kết này không thuộc TikTok, Instagram, YouTube hoặc Pinterest.",
    preview_not_found: "Phiên xem trước không còn tồn tại.",
    preview_expired: "Phiên xem trước đã hết hạn. Hãy dán lại liên kết.",
    preview_state: "Video đang ở bước khác nên chưa thể thực hiện thao tác này.",
    preview_unavailable: "Không đọc được video xem trước.",
    single_video_required: "Liên kết phải là một bài công khai chứa đúng một video.",
  });

  const previewStageLabels = Object.freeze({
    checking: "Đang kiểm tra",
    downloading: "Đang tải xuống",
    preview_ready: "Sẵn sàng căn khung",
    processing: "Đang xử lý",
    completed: "Đã hoàn tất",
    failed: "Thất bại",
    cancelled: "Đã hủy",
    duplicate: "Video đã có trong lịch sử",
  });

  const previewAspects = Object.freeze({
    "16:9": 16 / 9,
    "4:3": 4 / 3,
    "4:5": 4 / 5,
    "3:4": 3 / 4,
    "2:3": 2 / 3,
    "1:1": 1,
    "9:16": 9 / 16,
  });

  function classifyPlatform(value) {
    let url;
    try {
      url = new URL(String(value).trim());
    } catch (_) {
      return null;
    }
    const host = url.hostname.toLowerCase().replace(/^www\./, "");
    if (host === "youtu.be" || host === "youtube.com" || host.endsWith(".youtube.com")) return "youtube";
    if (host === "instagram.com" || host.endsWith(".instagram.com")) return "instagram";
    if (host === "tiktok.com" || host.endsWith(".tiktok.com")) return "tiktok";
    if (host === "pinterest.com" || host === "pin.it") return "pinterest";
    return null;
  }

  function monotonicProgress(previous, next) {
    const oldValue = Number.isFinite(Number(previous)) ? Number(previous) : 0;
    const newValue = Number.isFinite(Number(next)) ? Number(next) : oldValue;
    return Math.min(100, Math.max(0, oldValue, newValue));
  }

  function uniqueIds(ids) {
    return [...new Set(ids.map(Number).filter(Number.isInteger))];
  }

  function summarizeMoveResults(results, errorNames) {
    const successes = results.filter((result) => result.success);
    const failures = results.filter((result) => !result.success);
    const parts = [];
    if (successes.length) parts.push(`Đã chuyển ${successes.length} video.`);
    if (failures.length) {
      parts.push(failures.map((result) => `#${result.id}: ${errorNames[result.error.code] || "Không chuyển được"}`).join(" "));
    }
    return { message: parts.join(" "), hasFailures: failures.length > 0 };
  }

  function shouldCloseDialog(key, isOpen) {
    return key === "Escape" && Boolean(isOpen);
  }

  function downloadFailureMessage(code) {
    return downloadErrorMessages[code] || "Tải video thất bại. Hãy thử lại.";
  }

  function duplicateConfirmationMessage(location) {
    if (location === "used" || location === "bank") {
      const label = location === "used" ? "Used" : "Bank";
      return `Video này đã có trong lịch sử và hiện nằm trong ${label}. Bạn có muốn tải thêm một bản mới không?`;
    }
    return "Video này đã có trong lịch sử. Bạn có muốn tải thêm một bản mới không?";
  }

  function previewStageLabel(stage) {
    return previewStageLabels[stage] || "Đang xử lý";
  }

  function nextTabIndex(current, key, count) {
    if (key === "Home") return 0;
    if (key === "End") return count - 1;
    if (key === "ArrowRight") return (current + 1) % count;
    if (key === "ArrowLeft") return (current - 1 + count) % count;
    return null;
  }

  function beginListLoad(selected, preserveNotice, renderSelection) {
    selected.clear();
    renderSelection();
    return { preserveNotice: Boolean(preserveNotice) };
  }

  function clamp01(value) {
    const number = Number(value);
    if (!Number.isFinite(number)) return 0;
    return Math.min(1, Math.max(0, number));
  }

  function cropFocusFromDrag(x, y, deltaX, deltaY, overflowX, overflowY) {
    return {
      x: overflowX > 0 ? clamp01(x - deltaX / overflowX) : 0.5,
      y: overflowY > 0 ? clamp01(y - deltaY / overflowY) : 0.5,
    };
  }

  function cropOverflow(sourceWidth, sourceHeight, frameWidth, frameHeight) {
    const width = Number(sourceWidth);
    const height = Number(sourceHeight);
    const renderedWidth = Number(frameWidth);
    const renderedHeight = Number(frameHeight);
    if (![width, height, renderedWidth, renderedHeight].every((value) => Number.isFinite(value) && value > 0)) {
      return { x: 0, y: 0 };
    }
    const sourceAspect = width / height;
    const frameAspect = renderedWidth / renderedHeight;
    if (sourceAspect > frameAspect) {
      return { x: renderedHeight * sourceAspect - renderedWidth, y: 0 };
    }
    if (sourceAspect < frameAspect) {
      return { x: 0, y: renderedWidth / sourceAspect - renderedHeight };
    }
    return { x: 0, y: 0 };
  }

  function previewAspectRatio(ratio, width, height) {
    if (previewAspects[ratio]) return previewAspects[ratio];
    const sourceWidth = Number(width);
    const sourceHeight = Number(height);
    if (ratio === "original" && Number.isFinite(sourceWidth) && sourceWidth > 0
        && Number.isFinite(sourceHeight) && sourceHeight > 0) {
      return sourceWidth / sourceHeight;
    }
    return 16 / 9;
  }

  function previewFocusStatus(x, y) {
    return `Vị trí cắt: ngang ${Math.round(clamp01(x) * 100)}%, dọc ${Math.round(clamp01(y) * 100)}%.`;
  }

  function shouldResyncVideoTimes(foregroundTime, backgroundTime, threshold = 0.08) {
    const values = [foregroundTime, backgroundTime, threshold].map(Number);
    if (!values.every(Number.isFinite) || values[2] <= 0) return false;
    return Math.abs(values[0] - values[1]) > values[2];
  }

  function previewFinalizePayload(ratio, mode, focus) {
    const safeRatio = ratio === "original" || previewAspects[ratio] ? ratio : "original";
    return {
      ratio: safeRatio,
      mode: safeRatio === "original" ? null : (mode === "crop" ? "crop" : "fit"),
      focus_x: clamp01(focus && focus.x),
      focus_y: clamp01(focus && focus.y),
    };
  }

  function nudgeCropFocus(x, y, key, step = 0.02) {
    const focusX = clamp01(x);
    const focusY = clamp01(y);
    const numericStep = Number(step);
    // Keep keyboard nudges safe when callers pass an invalid step.
    const safeStep = Number.isFinite(numericStep) && numericStep >= 0 ? numericStep : 0.02;
    const moves = {
      ArrowLeft: [-safeStep, 0], ArrowRight: [safeStep, 0],
      ArrowUp: [0, -safeStep], ArrowDown: [0, safeStep],
    };
    if (!moves[key]) return { x: focusX, y: focusY };
    return {
      x: clamp01(focusX + moves[key][0]),
      y: clamp01(focusY + moves[key][1]),
    };
  }

  return {
    classifyPlatform,
    monotonicProgress,
    uniqueIds,
    summarizeMoveResults,
    shouldCloseDialog,
    downloadFailureMessage,
    duplicateConfirmationMessage,
    previewStageLabel,
    nextTabIndex,
    beginListLoad,
    clamp01,
    cropFocusFromDrag,
    cropOverflow,
    nudgeCropFocus,
    previewAspectRatio,
    previewFocusStatus,
    shouldResyncVideoTimes,
    previewFinalizePayload,
  };
});
