(function (root, factory) {
  const helpers = factory();
  if (typeof module === "object" && module.exports) module.exports = helpers;
  root.DownloadUI = helpers;
})(typeof globalThis === "object" ? globalThis : this, function () {
  "use strict";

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

  return { classifyPlatform, monotonicProgress, uniqueIds, summarizeMoveResults, shouldCloseDialog };
});
