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
    unsupported: "Liên kết này không thuộc TikTok, Instagram Reel hoặc YouTube.",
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

  function duplicateMessage(location) {
    if (location === "missing") {
      return "Video này từng được tải nhưng tệp không còn tồn tại; lịch sử vẫn chặn tải trùng.";
    }
    return `Video này đã có trong ${location === "used" ? "Used" : "Bank"}.`;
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
    duplicateMessage,
    nextTabIndex,
    beginListLoad,
    clamp01,
    cropFocusFromDrag,
    nudgeCropFocus,
  };
});
