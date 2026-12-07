(function () {
  "use strict";

  const helpers = globalThis.DownloadUI;
  const previewStorageKey = "local-video-downloader.preview.v1";
  const previewDiscoveryWindowMs = 12000;
  let previewStorageReadable = true;
  let previewStorageWritable = true;
  const platformNames = { youtube: "YouTube", instagram: "Instagram", tiktok: "TikTok", pinterest: "Pinterest" };
  const errorNames = {
    unsupported_url: "Liên kết này không thuộc TikTok, Instagram, YouTube hoặc Pinterest.",
    download_busy: "Một video khác đang được tải. Vui lòng chờ hoàn tất.",
    preview_not_found: "Phiên xem trước không còn tồn tại.",
    preview_expired: "Phiên xem trước đã hết hạn. Hãy dán lại liên kết.",
    preview_state: "Video đang ở bước khác nên chưa thể thực hiện thao tác này.",
    preview_unavailable: "Không đọc được video xem trước.",
    single_video_required: "Liên kết phải là một bài công khai chứa đúng một video.",
    duplicate_id: "Video bị lặp trong yêu cầu.",
    not_found: "Video không còn trong mục lục.",
    file_missing: "Tệp video không còn trên ổ đĩa.",
    invalid_state: "Video không thể chuyển từ trạng thái hiện tại.",
    move_failed: "Không thể chuyển tệp video.",
    move_recovery_required: "Thao tác trước cần khởi động lại ứng dụng để phục hồi.",
    file_unavailable: "Thư viện video hiện không truy cập được.",
    database_update_failed: "Không thể cập nhật mục lục video.",
  };

  const state = {
    status: "bank",
    search: "",
    platform: "",
    page: 1,
    pageSize: 12,
    total: 0,
    counts: { bank: 0, used: 0 },
    items: [],
    selected: new Set(),
    listRequest: 0,
    previewId: null,
    previewStage: null,
    previewUrl: "",
    previewFocus: { x: 0.5, y: 0.5 },
    previewSourceSize: { width: 0, height: 0 },
    previewPoll: null,
    previewRequest: 0,
    previewSubmitting: false,
    previewFinalizing: false,
    previewConfirming: false,
    confirmedDuplicateId: null,
    confirmedDuplicateDeadline: null,
    drag: null,
    displayedProgress: 0,
    lastFocus: null,
  };

  const el = {};

  document.addEventListener("DOMContentLoaded", init);

  function init() {
    [
      "download-form", "download-url", "download-button", "predicted-platform",
      "job-card", "job-stage", "job-percent", "progress-fill", "job-meta",
      "preview-panel", "preview-frame", "preview-background", "preview-video",
      "preview-drag-surface", "preview-ratio", "preview-mode", "preview-mode-fit",
      "preview-mode-crop", "preview-save", "preview-cancel", "preview-focus-status",
      "download-notice", "bank-count", "used-count", "search-input", "platform-filter",
      "select-all", "range-label", "batch-bar", "selected-count", "move-button",
      "video-list", "library-notice", "previous-page", "next-page", "page-label",
      "player-dialog", "player-title", "player-close", "video-player", "player-notice",
      "settings-open", "settings-dialog", "settings-close", "settings-list", "settings-notice",
    ].forEach((id) => { el[id] = document.getElementById(id); });

    el["download-url"].addEventListener("input", updatePredictedPlatform);
    el["download-form"].addEventListener("submit", submitDownload);
    el["preview-ratio"].addEventListener("change", updatePreviewFraming);
    el["preview-mode"].addEventListener("change", updatePreviewFraming);
    el["preview-save"].addEventListener("click", finalizePreview);
    el["preview-cancel"].addEventListener("click", cancelPreview);
    el["preview-drag-surface"].addEventListener("pointerdown", startCropDrag);
    el["preview-drag-surface"].addEventListener("pointermove", moveCropDrag);
    el["preview-drag-surface"].addEventListener("pointerup", endCropDrag);
    el["preview-drag-surface"].addEventListener("pointercancel", endCropDrag);
    el["preview-drag-surface"].addEventListener("lostpointercapture", endCropDrag);
    el["preview-drag-surface"].addEventListener("keydown", nudgeCrop);
    el["preview-video"].addEventListener("loadedmetadata", updatePreviewMetadata);
    el["preview-video"].addEventListener("error", () => {
      setNotice(el["download-notice"], helpers.downloadFailureMessage("preview_unavailable"), "error");
    });
    el["preview-video"].addEventListener("play", playPreviewBackground);
    el["preview-video"].addEventListener("pause", pausePreviewBackground);
    el["preview-video"].addEventListener("seeking", alignPreviewTime);
    el["preview-video"].addEventListener("seeked", alignPreviewTime);
    el["preview-video"].addEventListener("ratechange", alignPreviewRate);
    el["preview-video"].addEventListener("timeupdate", correctPreviewDrift);
    document.querySelectorAll("[role=tab]").forEach((tab) => {
      tab.addEventListener("click", switchTab);
      tab.addEventListener("keydown", navigateTabs);
    });
    el["search-input"].addEventListener("input", debounceSearch);
    el["platform-filter"].addEventListener("change", changePlatform);
    el["select-all"].addEventListener("change", toggleAllVisible);
    el["move-button"].addEventListener("click", moveSelected);
    el["previous-page"].addEventListener("click", () => changePage(-1));
    el["next-page"].addEventListener("click", () => changePage(1));
    el["player-close"].addEventListener("click", () => el["player-dialog"].close());
    el["player-dialog"].addEventListener("close", cleanupPlayer);
    el["player-dialog"].addEventListener("click", closeOnBackdrop);
    el["video-player"].addEventListener("error", () => setNotice(el["player-notice"], "Không thể phát video. Tệp có thể đã bị di chuyển hoặc xóa.", "error"));
    el["settings-open"].addEventListener("click", openSettings);
    el["settings-close"].addEventListener("click", () => el["settings-dialog"].close());
    el["settings-dialog"].addEventListener("click", closeOnBackdrop);
    el["settings-dialog"].addEventListener("close", restoreFocus);
    document.addEventListener("keydown", closeDialogOnEscape);
    window.addEventListener("beforeunload", stopPreviewPolling);

    resetPreviewControls();
    loadVideos();
    restoreStoredPreview();
  }

  function readStoredPreview() {
    let raw;
    try {
      raw = window.localStorage.getItem(previewStorageKey);
    } catch (_) {
      previewStorageReadable = false;
      return null;
    }
    previewStorageReadable = true;
    if (raw === null) return null;
    try {
      const stored = JSON.parse(raw);
      if (stored && !Array.isArray(stored) && typeof stored.url === "string" && stored.url.trim()) {
        if (typeof stored.previewId === "string" && stored.previewId.trim()) {
          return { previewId: stored.previewId.trim(), url: stored.url.trim() };
        }
        const startedAt = Number(stored.startedAt);
        if (stored.state === "starting" && Number.isFinite(startedAt) && startedAt >= 0
            && startedAt <= Date.now() + previewDiscoveryWindowMs) {
          const marker = { state: "starting", url: stored.url.trim(), startedAt };
          if (stored.allowDuplicate === true
              && typeof stored.confirmedDuplicateId === "string"
              && stored.confirmedDuplicateId.trim()) {
            marker.allowDuplicate = true;
            marker.confirmedDuplicateId = stored.confirmedDuplicateId.trim();
          }
          return marker;
        }
      }
      discardStoredPreview();
      return null;
    } catch (_) {
      discardStoredPreview();
      return null;
    }
  }

  function writeStoredPreview(stored) {
    try {
      window.localStorage.setItem(previewStorageKey, JSON.stringify(stored));
      previewStorageWritable = true;
    } catch (_) {
      previewStorageWritable = false;
    }
  }

  function discardStoredPreview() {
    try {
      window.localStorage.removeItem(previewStorageKey);
    } catch (_) { /* Storage cleanup is best effort. */ }
  }

  function sameStartingPreview(first, second) {
    return first && second && first.state === "starting" && second.state === "starting"
      && first.url === second.url && first.startedAt === second.startedAt
      && Boolean(first.allowDuplicate) === Boolean(second.allowDuplicate)
      && (first.confirmedDuplicateId || "") === (second.confirmedDuplicateId || "");
  }

  function sameLiveStartingPreview(first, second) {
    return sameStartingPreview(first, second)
      && Date.now() < second.startedAt + previewDiscoveryWindowMs;
  }

  function storeStartingPreview(url, replacePreviewId, allowDuplicate) {
    const stored = readStoredPreview();
    if (stored && stored.previewId && stored.previewId !== replacePreviewId) return null;
    const marker = { state: "starting", url, startedAt: Date.now() };
    if (allowDuplicate && replacePreviewId) {
      marker.allowDuplicate = true;
      marker.confirmedDuplicateId = replacePreviewId;
    }
    writeStoredPreview(marker);
    return marker;
  }

  function storePreview(previewId, url, expectedMarker) {
    const stored = readStoredPreview();
    if (stored && stored.previewId && stored.previewId !== previewId
        && (!expectedMarker || !expectedMarker.recoverKnownDuplicate
            || stored.previewId !== expectedMarker.confirmedDuplicateId)) return false;
    if (expectedMarker && !stored && previewStorageReadable && previewStorageWritable) return false;
    if (stored && stored.state === "starting"
        && !sameLiveStartingPreview(stored, expectedMarker)) return false;
    writeStoredPreview({ previewId, url });
    return true;
  }

  function removeStoredPreview(expected) {
    if (!expected) return;
    const stored = readStoredPreview();
    const matches = typeof expected === "string"
      ? stored && stored.previewId === expected
      : sameStartingPreview(stored, expected);
    if (matches) discardStoredPreview();
  }

  async function restoreStoredPreview(stored = readStoredPreview(), deferDiscovery = false) {
    if (!stored) return false;
    if (stored.state === "starting") {
      const deadline = Math.min(
        stored.startedAt + previewDiscoveryWindowMs, Date.now() + previewDiscoveryWindowMs
      );
      if (Date.now() >= deadline) {
        removeStoredPreview(stored);
        return false;
      }
      state.confirmedDuplicateId = stored.allowDuplicate ? stored.confirmedDuplicateId : null;
      state.confirmedDuplicateDeadline = stored.allowDuplicate ? deadline : null;
      beginPreviewRecovery(stored.url, true);
      const requestId = ++state.previewRequest;
      if (deferDiscovery) scheduleCurrentDiscovery(stored, requestId, deadline);
      else await discoverCurrentPreview(stored, requestId, deadline);
      return true;
    }
    await restoreKnownPreview(stored);
    return true;
  }

  async function handoffStoredPreview(expectedMarker, deferDiscovery = false, currentPreviewId = null) {
    const latest = readStoredPreview();
    if (!previewStorageReadable || (!latest && !previewStorageWritable)) return false;
    if (currentPreviewId && latest && latest.previewId === currentPreviewId) return false;
    if (expectedMarker && expectedMarker.recoverKnownDuplicate && latest
        && latest.previewId === expectedMarker.confirmedDuplicateId) return false;
    const unchanged = expectedMarker
      ? sameStartingPreview(latest, expectedMarker)
      : latest === null;
    if (unchanged) return false;
    if (!await restoreStoredPreview(latest, deferDiscovery)) {
      resetPreviewSession({ focusUrl: true, clearUrl: false });
    }
    return true;
  }

  function beginPreviewRecovery(url, submitting) {
    stopPreviewPolling();
    cleanupPreviewMedia();
    state.previewId = null;
    state.previewStage = null;
    state.previewUrl = url;
    state.previewSubmitting = submitting;
    state.previewFinalizing = false;
    state.displayedProgress = 0;
    el["preview-panel"].hidden = true;
    el["download-url"].value = url;
    updatePredictedPlatform();
    updateDownloadButton();
  }

  async function restoreKnownPreview(stored) {
    const requestId = ++state.previewRequest;
    state.previewId = stored.previewId;
    state.previewStage = null;
    state.previewUrl = stored.url;
    state.previewSubmitting = false;
    state.previewFinalizing = false;
    state.displayedProgress = 0;
    el["download-url"].value = stored.url;
    updatePredictedPlatform();
    updateDownloadButton();
    setNotice(el["download-notice"], "Đang khôi phục phiên xem trước…");
    try {
      const snapshot = await api(`/api/previews/${encodeURIComponent(stored.previewId)}`);
      if (!isCurrentPreview(stored.previewId, requestId)) return;
      await renderPreviewSnapshot(snapshot, stored.previewId, requestId);
    } catch (error) {
      if (!isCurrentPreview(stored.previewId, requestId)) return;
      if (isTerminalPreviewError(error)) {
        setNotice(el["download-notice"], humanError(error), "error");
        resetPreviewSession({ preserveNotice: true, focusUrl: true });
      } else {
        setNotice(el["download-notice"], "Mất kết nối khi đọc tiến độ. Đang thử lại…", "error");
        schedulePreviewPoll(stored.previewId, requestId, 1800);
      }
    }
  }

  async function discoverCurrentPreview(marker, requestId, deadline, fallbackError) {
    if (requestId !== state.previewRequest || state.previewId) return;
    try {
      const snapshot = await api("/api/previews/current");
      if (requestId !== state.previewRequest || state.previewId) return;
      const previewId = typeof snapshot.preview_id === "string" ? snapshot.preview_id.trim() : "";
      const url = typeof snapshot.url === "string" && snapshot.url.trim()
        ? snapshot.url.trim() : state.previewUrl;
      if (!previewId) throw new Error("Current preview has no identifier");
      if (marker && marker.recoverKnownDuplicate && Date.now() >= deadline) {
        if (await handoffStoredPreview(marker, true)) return;
        abandonPreviewStart(fallbackError);
        return;
      }
      if (snapshot.stage === "duplicate" && marker && marker.allowDuplicate) {
        if (await handoffStoredPreview(marker, true)) return;
        if (Date.now() < deadline) {
          setNotice(el["download-notice"], "Đang tìm lại phiên tải đã xác nhận…", "error");
          scheduleCurrentDiscovery(marker, requestId, deadline, fallbackError);
        } else {
          removeStoredPreview(marker);
          abandonPreviewStart(fallbackError);
        }
        return;
      }
      if (await handoffStoredPreview(marker, true, previewId)) return;
      if (!storePreview(previewId, url, marker)) {
        if (!await handoffStoredPreview(marker, true, previewId)) {
          removeStoredPreview(marker);
          resetPreviewSession({ focusUrl: true, clearUrl: false });
        }
        return;
      }
      state.previewSubmitting = false;
      state.previewId = previewId;
      state.previewUrl = url;
      el["download-url"].value = url;
      updatePredictedPlatform();
      setNotice(el["download-notice"], "");
      await renderPreviewSnapshot(snapshot, previewId, requestId);
    } catch (error) {
      if (requestId !== state.previewRequest || state.previewId) return;
      if (await handoffStoredPreview(marker, true)) return;
      if (Date.now() < deadline) {
        setNotice(el["download-notice"], "Đang tìm lại phiên xem trước…", "error");
        scheduleCurrentDiscovery(marker, requestId, deadline, fallbackError);
        return;
      }
      removeStoredPreview(marker);
      abandonPreviewStart(fallbackError);
    }
  }

  function scheduleCurrentDiscovery(marker, requestId, deadline, fallbackError) {
    stopPreviewPolling();
    state.previewPoll = window.setTimeout(
      () => discoverCurrentPreview(marker, requestId, deadline, fallbackError), 800
    );
  }

  function abandonPreviewStart(error) {
    state.previewSubmitting = false;
    state.previewStage = null;
    state.confirmedDuplicateId = null;
    state.confirmedDuplicateDeadline = null;
    el["preview-panel"].hidden = true;
    el["job-card"].hidden = true;
    setNotice(
      el["download-notice"],
      error ? humanError(error) : "Không tìm thấy phiên xem trước đang khởi tạo. Hãy thử lại.",
      "error"
    );
    updateDownloadButton();
    el["download-url"].focus();
  }

  async function api(path, options) {
    const response = await fetch(path, options);
    let payload = null;
    try { payload = await response.json(); } catch (_) { /* Non-JSON errors use a generic message. */ }
    if (!response.ok) {
      const detail = payload && payload.detail ? payload.detail : payload;
      const error = new Error(detail && detail.message ? detail.message : "Yêu cầu không thành công");
      error.status = response.status;
      error.code = detail && detail.code;
      throw error;
    }
    return payload;
  }

  function updatePredictedPlatform() {
    const platform = helpers.classifyPlatform(el["download-url"].value);
    const badge = el["predicted-platform"];
    badge.dataset.platform = platform || "";
    badge.classList.toggle("is-neutral", !platform);
    badge.textContent = platform ? platformNames[platform] : (el["download-url"].value.trim() ? "Không hỗ trợ" : "Chưa nhận diện");
  }

  async function submitDownload(event) {
    event.preventDefault();
    if (state.previewSubmitting || state.previewId) return;
    const url = el["download-url"].value.trim();
    if (!url) {
      setNotice(el["download-notice"], "Hãy dán một liên kết video.", "error");
      el["download-url"].focus();
      return;
    }
    setNotice(el["download-notice"], "");
    await requestPreview(url, false);
  }

  async function requestPreview(url, allowDuplicate) {
    const replacedPreviewId = allowDuplicate ? state.previewId : null;
    const marker = storeStartingPreview(url, replacedPreviewId, allowDuplicate);
    const requestId = ++state.previewRequest;
    stopPreviewPolling();
    cleanupPreviewMedia();
    state.previewId = null;
    state.previewStage = null;
    state.previewUrl = url;
    state.previewSubmitting = true;
    state.previewFinalizing = false;
    if (allowDuplicate) {
      state.confirmedDuplicateDeadline = (marker ? marker.startedAt : Date.now()) + previewDiscoveryWindowMs;
    } else {
      state.confirmedDuplicateId = null;
      state.confirmedDuplicateDeadline = null;
    }
    state.displayedProgress = 0;
    el["preview-panel"].hidden = true;
    updateDownloadButton();
    setNotice(el["download-notice"], "Đang gửi yêu cầu…");
    try {
      const snapshot = await api("/api/previews", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url, allow_duplicate: allowDuplicate }),
      });
      if (requestId !== state.previewRequest) return;
      state.previewSubmitting = false;
      state.previewId = snapshot.preview_id;
      if (!storePreview(snapshot.preview_id, url, marker)) {
        const latest = readStoredPreview();
        state.previewId = null;
        if (!await restoreStoredPreview(latest)) {
          resetPreviewSession({ focusUrl: true, clearUrl: false });
        }
        return;
      }
      setNotice(el["download-notice"], "");
      await renderPreviewSnapshot(snapshot, snapshot.preview_id, requestId);
    } catch (error) {
      if (requestId !== state.previewRequest) return;
      state.previewId = null;
      state.previewStage = null;
      el["job-card"].hidden = true;
      if (error.code === "download_busy" || !error.status || error.status >= 500) {
        const deadline = (marker ? marker.startedAt : Date.now()) + previewDiscoveryWindowMs;
        await discoverCurrentPreview(marker, requestId, deadline, error);
      } else {
        removeStoredPreview(marker);
        abandonPreviewStart(error);
      }
    }
  }

  function renderJob(snapshot) {
    state.displayedProgress = helpers.monotonicProgress(state.displayedProgress, snapshot.progress_percent);
    el["job-card"].hidden = false;
    el["job-stage"].textContent = helpers.previewStageLabel(snapshot.stage);
    el["job-percent"].textContent = `${Math.round(state.displayedProgress)}%`;
    el["progress-fill"].style.width = `${state.displayedProgress}%`;
    const progress = el["progress-fill"].parentElement;
    progress.setAttribute("aria-valuenow", String(Math.round(state.displayedProgress)));

    const meta = [];
    if (snapshot.speed_bytes_per_second) meta.push(`${formatBytes(snapshot.speed_bytes_per_second)}/giây`);
    if (snapshot.total_bytes) meta.push(`Tổng ${formatBytes(snapshot.total_bytes)}`);
    el["job-meta"].textContent = meta.join(" · ");

  }

  async function renderPreviewSnapshot(snapshot, previewId, requestId) {
    if (!isCurrentPreview(previewId, requestId)) return;
    state.previewStage = snapshot.stage;
    updateDownloadButton();
    if (["checking", "downloading", "processing"].includes(snapshot.stage)) {
      renderJob(snapshot);
      setPreviewControlsDisabled(true);
      schedulePreviewPoll(previewId, requestId, 800);
      return;
    }
    stopPreviewPolling();
    if (snapshot.stage === "duplicate") {
      await confirmDuplicate(snapshot, previewId, requestId);
      return;
    }
    if (snapshot.stage === "preview_ready") {
      showPreview(snapshot, previewId);
      return;
    }
    if (snapshot.stage === "failed") {
      if (!el["preview-video"].hasAttribute("src") && hasPreviewDimensions(snapshot)) {
        attachPreviewStream(snapshot, previewId);
      }
      const hasPreview = el["preview-video"].hasAttribute("src");
      setNotice(el["download-notice"], helpers.downloadFailureMessage(snapshot.error_code), "error");
      if (hasPreview) {
        el["preview-panel"].hidden = false;
        setPreviewControlsDisabled(false);
      } else {
        resetPreviewSession({ preserveNotice: true, focusUrl: true, clearUrl: false });
      }
      return;
    }
    if (snapshot.stage === "completed") {
      setNotice(el["download-notice"], "Đã xử lý xong và đưa video vào Bank.", "success");
      loadVideos();
      resetPreviewSession({ preserveNotice: true, focusUrl: true });
      return;
    }
    if (snapshot.stage === "cancelled") resetPreviewSession({ focusUrl: true });
  }

  function schedulePreviewPoll(previewId, requestId, delay) {
    stopPreviewPolling();
    state.previewPoll = window.setTimeout(() => pollPreview(previewId, requestId), delay);
  }

  async function pollPreview(previewId, requestId) {
    state.previewPoll = null;
    if (!isCurrentPreview(previewId, requestId)) return;
    try {
      const snapshot = await api(`/api/previews/${encodeURIComponent(previewId)}`);
      if (!isCurrentPreview(previewId, requestId)) return;
      await renderPreviewSnapshot(snapshot, previewId, requestId);
    } catch (error) {
      if (!isCurrentPreview(previewId, requestId)) return;
      if (isTerminalPreviewError(error)) {
        setNotice(el["download-notice"], humanError(error), "error");
        resetPreviewSession({ preserveNotice: true, focusUrl: true });
      } else {
        setNotice(el["download-notice"], "Mất kết nối khi đọc tiến độ. Đang thử lại…", "error");
        schedulePreviewPoll(previewId, requestId, 1800);
      }
    }
  }

  function stopPreviewPolling() {
    if (state.previewPoll !== null) window.clearTimeout(state.previewPoll);
    state.previewPoll = null;
  }

  function isCurrentPreview(previewId, requestId) {
    return state.previewId === previewId && state.previewRequest === requestId;
  }

  async function confirmDuplicate(snapshot, previewId, requestId) {
    stopPreviewPolling();
    if (state.previewConfirming) return;
    if (state.confirmedDuplicateId === previewId) {
      const deadline = state.confirmedDuplicateDeadline;
      beginPreviewRecovery(state.previewUrl, true);
      const recoveryRequestId = ++state.previewRequest;
      if (Number.isFinite(deadline) && Date.now() < deadline) {
        const marker = {
          state: "starting",
          url: state.previewUrl,
          startedAt: deadline - previewDiscoveryWindowMs,
          allowDuplicate: true,
          confirmedDuplicateId: previewId,
          recoverKnownDuplicate: true,
        };
        setNotice(el["download-notice"], "Đang tìm lại phiên tải đã xác nhận…", "error");
        scheduleCurrentDiscovery(marker, recoveryRequestId, deadline);
      } else {
        abandonPreviewStart();
      }
      return;
    }
    state.previewConfirming = true;
    state.confirmedDuplicateId = previewId;
    const confirmed = window.confirm(helpers.duplicateConfirmationMessage(snapshot.location));
    state.previewConfirming = false;
    if (!isCurrentPreview(previewId, requestId)) return;
    if (!confirmed) {
      resetPreviewSession({ focusUrl: true });
      return;
    }
    await requestPreview(state.previewUrl, true);
  }

  function showPreview(snapshot, previewId) {
    attachPreviewStream(snapshot, previewId);
    setPreviewControlsDisabled(false);
    setNotice(el["download-notice"], "Video đã sẵn sàng. Hãy chọn khung rồi lưu.");
  }

  function hasPreviewDimensions(snapshot) {
    return [snapshot.width, snapshot.height].every((value) => Number.isFinite(Number(value)) && Number(value) > 0);
  }

  function attachPreviewStream(snapshot, previewId) {
    el["job-card"].hidden = true;
    setSourceSize(snapshot.width, snapshot.height);
    const streamUrl = `/api/previews/${encodeURIComponent(previewId)}/stream`;
    const foreground = el["preview-video"];
    const background = el["preview-background"];
    const sourceChanged = foreground.getAttribute("src") !== streamUrl;
    if (sourceChanged) {
      foreground.src = streamUrl;
      background.src = streamUrl;
      background.muted = true;
      background.playsInline = true;
      foreground.load();
      background.load();
      state.previewFocus = { x: 0.5, y: 0.5 };
    }
    el["preview-panel"].hidden = false;
    updatePreviewFraming();
  }

  function updatePreviewMetadata() {
    setSourceSize(el["preview-video"].videoWidth, el["preview-video"].videoHeight);
    updatePreviewFraming();
  }

  function setSourceSize(width, height) {
    const sourceWidth = Number(width);
    const sourceHeight = Number(height);
    if (Number.isFinite(sourceWidth) && sourceWidth > 0 && Number.isFinite(sourceHeight) && sourceHeight > 0) {
      state.previewSourceSize = { width: sourceWidth, height: sourceHeight };
    }
  }

  function updatePreviewFraming() {
    const ratio = el["preview-ratio"].value;
    const mode = el["preview-mode-crop"].checked ? "crop" : "fit";
    const aspect = helpers.previewAspectRatio(
      ratio, state.previewSourceSize.width, state.previewSourceSize.height
    );
    el["preview-frame"].style.setProperty("--preview-aspect", String(aspect));
    el["preview-frame"].classList.toggle("is-original", ratio === "original");
    el["preview-frame"].classList.toggle("is-fit", ratio !== "original" && mode === "fit");
    el["preview-frame"].classList.toggle("is-crop", ratio !== "original" && mode === "crop");
    const isOriginal = ratio === "original";
    el["preview-mode"].hidden = isOriginal;
    el["preview-mode"].disabled = isOriginal;
    if (isOriginal || mode === "fit") state.previewFocus = { x: 0.5, y: 0.5 };
    el["preview-drag-surface"].hidden = isOriginal || mode !== "crop";
    updatePreviewFocus();
  }

  function updatePreviewFocus() {
    const x = helpers.clamp01(state.previewFocus.x);
    const y = helpers.clamp01(state.previewFocus.y);
    state.previewFocus = { x, y };
    el["preview-frame"].style.setProperty("--focus-x", `${x * 100}%`);
    el["preview-frame"].style.setProperty("--focus-y", `${y * 100}%`);
    el["preview-focus-status"].textContent = helpers.previewFocusStatus(x, y);
  }

  function cropIsActive() {
    return !el["preview-panel"].hidden && !el["preview-drag-surface"].hidden
      && el["preview-frame"].classList.contains("is-crop")
      && !state.previewFinalizing
      && !["checking", "downloading", "processing"].includes(state.previewStage);
  }

  function startCropDrag(event) {
    if (!cropIsActive()
        || event.isPrimary === false
        || (event.button !== undefined && event.button !== 0)) return;
    state.drag = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      focus: { ...state.previewFocus },
    };
    el["preview-drag-surface"].setPointerCapture(event.pointerId);
    el["preview-drag-surface"].classList.add("is-grabbing");
  }

  function moveCropDrag(event) {
    if (!cropIsActive() || !state.drag || state.drag.pointerId !== event.pointerId) return;
    const overflow = currentCropOverflow();
    state.previewFocus = helpers.cropFocusFromDrag(
      state.drag.focus.x,
      state.drag.focus.y,
      event.clientX - state.drag.startX,
      event.clientY - state.drag.startY,
      overflow.x,
      overflow.y
    );
    updatePreviewFocus();
  }

  function currentCropOverflow() {
    return helpers.cropOverflow(
      state.previewSourceSize.width,
      state.previewSourceSize.height,
      el["preview-frame"].clientWidth,
      el["preview-frame"].clientHeight
    );
  }

  function endCropDrag(event) {
    if (!state.drag || state.drag.pointerId !== event.pointerId) return;
    if (el["preview-drag-surface"].hasPointerCapture(event.pointerId)) {
      el["preview-drag-surface"].releasePointerCapture(event.pointerId);
    }
    state.drag = null;
    el["preview-drag-surface"].classList.remove("is-grabbing");
  }

  function nudgeCrop(event) {
    if (!cropIsActive() || !["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(event.key)) return;
    const overflow = currentCropOverflow();
    const horizontal = ["ArrowLeft", "ArrowRight"].includes(event.key);
    if ((horizontal ? overflow.x : overflow.y) <= 0) return;
    event.preventDefault();
    const step = event.shiftKey ? 0.1 : 0.02;
    state.previewFocus = helpers.nudgeCropFocus(
      state.previewFocus.x, state.previewFocus.y, event.key, step
    );
    updatePreviewFocus();
  }

  function playPreviewBackground() {
    const foreground = el["preview-video"];
    const background = el["preview-background"];
    setPreviewTime(background, foreground.currentTime);
    background.playbackRate = foreground.playbackRate;
    const playback = background.play();
    if (playback) playback.catch(() => {});
  }

  function pausePreviewBackground() {
    const background = el["preview-background"];
    background.pause();
  }

  function alignPreviewTime() {
    const foreground = el["preview-video"];
    const background = el["preview-background"];
    if (helpers.shouldResyncVideoTimes(foreground.currentTime, background.currentTime, 0.05)) {
      setPreviewTime(background, foreground.currentTime);
    }
  }

  function correctPreviewDrift() {
    const foreground = el["preview-video"];
    const background = el["preview-background"];
    if (foreground.paused !== false
        || !foreground.hasAttribute("src")
        || !background.hasAttribute("src")) return;
    if (helpers.shouldResyncVideoTimes(foreground.currentTime, background.currentTime, 0.08)) {
      setPreviewTime(background, foreground.currentTime);
    }
  }

  function setPreviewTime(video, time) {
    try {
      video.currentTime = time;
    } catch (_) { /* Media can reject seeks until metadata is available. */ }
  }

  function alignPreviewRate() {
    el["preview-background"].playbackRate = el["preview-video"].playbackRate;
  }

  async function finalizePreview() {
    const previewId = state.previewId;
    const requestId = state.previewRequest;
    if (!previewId || state.previewFinalizing) return;
    const ratio = el["preview-ratio"].value;
    const mode = el["preview-mode-crop"].checked ? "crop" : "fit";
    const payload = helpers.previewFinalizePayload(ratio, mode, state.previewFocus);
    state.previewFinalizing = true;
    setPreviewControlsDisabled(true);
    setNotice(el["download-notice"], "Đang lưu video…");
    try {
      const snapshot = await api(`/api/previews/${encodeURIComponent(previewId)}/finalize`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!isCurrentPreview(previewId, requestId)) return;
      state.previewFinalizing = false;
      await renderPreviewSnapshot(snapshot, previewId, requestId);
    } catch (error) {
      if (!isCurrentPreview(previewId, requestId)) return;
      state.previewFinalizing = false;
      setNotice(el["download-notice"], humanError(error), "error");
      if (isTerminalPreviewError(error)) {
        resetPreviewSession({ preserveNotice: true, focusUrl: true });
        return;
      }
      await reconcilePreviewAfterMutation(previewId, requestId, error);
    }
  }

  async function cancelPreview() {
    const previewId = state.previewId;
    const requestId = state.previewRequest;
    if (!previewId || state.previewStage === "completed") return;
    stopPreviewPolling();
    setPreviewControlsDisabled(true);
    try {
      await api(`/api/previews/${encodeURIComponent(previewId)}`, { method: "DELETE" });
      if (!isCurrentPreview(previewId, requestId)) return;
      resetPreviewSession({ focusUrl: true });
    } catch (error) {
      if (!isCurrentPreview(previewId, requestId)) return;
      setNotice(el["download-notice"], humanError(error), "error");
      if (isTerminalPreviewError(error)) {
        resetPreviewSession({ preserveNotice: true, focusUrl: true });
      } else {
        await reconcilePreviewAfterMutation(previewId, requestId, error);
      }
    }
  }

  async function reconcilePreviewAfterMutation(previewId, requestId, mutationError) {
    if (!isCurrentPreview(previewId, requestId)) return;
    try {
      const snapshot = await api(`/api/previews/${encodeURIComponent(previewId)}`);
      if (!isCurrentPreview(previewId, requestId)) return;
      state.previewFinalizing = false;
      await renderPreviewSnapshot(snapshot, previewId, requestId);
      if (isCurrentPreview(previewId, requestId) && snapshot.stage === "preview_ready") {
        setNotice(el["download-notice"], humanError(mutationError), "error");
      }
    } catch (error) {
      if (!isCurrentPreview(previewId, requestId)) return;
      if (isTerminalPreviewError(error)) {
        setNotice(el["download-notice"], humanError(error), "error");
        resetPreviewSession({ preserveNotice: true, focusUrl: true });
        return;
      }
      schedulePreviewPoll(previewId, requestId, 900);
    }
  }

  function setPreviewControlsDisabled(disabled) {
    el["preview-ratio"].disabled = disabled;
    el["preview-mode-fit"].disabled = disabled;
    el["preview-mode-crop"].disabled = disabled;
    el["preview-save"].disabled = disabled;
    el["preview-cancel"].disabled = disabled;
  }

  function resetPreviewControls() {
    el["preview-ratio"].value = "original";
    el["preview-mode-fit"].checked = true;
    el["preview-mode-crop"].checked = false;
    state.previewFocus = { x: 0.5, y: 0.5 };
    state.previewSourceSize = { width: 0, height: 0 };
    updatePreviewFraming();
    setPreviewControlsDisabled(false);
  }

  function cleanupPreviewMedia() {
    [el["preview-video"], el["preview-background"]].forEach((video) => {
      if (!video) return;
      video.pause();
      video.removeAttribute("src");
      video.load();
    });
  }

  function resetPreviewSession({ preserveNotice = false, focusUrl = false, clearUrl = true } = {}) {
    const previewId = state.previewId;
    ++state.previewRequest;
    stopPreviewPolling();
    cleanupPreviewMedia();
    removeStoredPreview(previewId);
    state.previewId = null;
    state.previewStage = null;
    state.previewUrl = "";
    state.previewSubmitting = false;
    state.previewFinalizing = false;
    state.previewConfirming = false;
    state.confirmedDuplicateId = null;
    state.confirmedDuplicateDeadline = null;
    state.drag = null;
    state.displayedProgress = 0;
    el["preview-panel"].hidden = true;
    el["job-card"].hidden = true;
    resetPreviewControls();
    if (clearUrl) {
      el["download-form"].reset();
      updatePredictedPlatform();
    }
    if (!preserveNotice) setNotice(el["download-notice"], "");
    updateDownloadButton();
    if (focusUrl) el["download-url"].focus();
  }

  function updateDownloadButton() {
    const busy = state.previewSubmitting || Boolean(state.previewId);
    el["download-button"].disabled = busy;
    el["download-url"].disabled = busy;
    el["download-button"].textContent = state.previewSubmitting ? "Đang gửi…" : (state.previewId ? "Đang xử lý…" : "Tải xuống");
  }

  async function loadVideos({ preserveNotice = false } = {}) {
    const loadContext = helpers.beginListLoad(state.selected, preserveNotice, renderSelection);
    const requestId = ++state.listRequest;
    el["video-list"].setAttribute("aria-busy", "true");
    el["video-list"].replaceChildren();
    if (!loadContext.preserveNotice) setNotice(el["library-notice"], "");
    const params = new URLSearchParams({ status: state.status, page: String(state.page), page_size: String(state.pageSize) });
    if (state.search) params.set("search", state.search);
    if (state.platform) params.set("platform", state.platform);
    try {
      const payload = await api(`/api/videos?${params}`);
      if (requestId !== state.listRequest) return;
      if (!payload.items.length && payload.total > 0 && state.page > 1) {
        state.page -= 1;
        loadVideos(loadContext);
        return;
      }
      state.items = deduplicateItems(payload.items);
      state.total = payload.total;
      state.counts = payload.counts;
      renderCounts();
      renderVideos();
    } catch (_) {
      if (requestId !== state.listRequest) return;
      state.items = [];
      state.total = 0;
      renderVideos();
      setNotice(el["library-notice"], "Không mở được mục lục. Hãy thử tải lại trang.", "error");
    }
  }

  function deduplicateItems(items) {
    const seen = new Set();
    return items.filter((item) => {
      if (seen.has(item.id)) return false;
      seen.add(item.id);
      return true;
    });
  }

  function renderCounts() {
    el["bank-count"].textContent = String(state.counts.bank || 0);
    el["used-count"].textContent = String(state.counts.used || 0);
  }

  function renderVideos() {
    el["video-list"].removeAttribute("aria-busy");
    el["video-list"].replaceChildren();
    if (!state.items.length) {
      const empty = node("div", "empty-state");
      empty.append(node("strong", "", state.search || state.platform ? "Không tìm thấy video phù hợp" : (state.status === "bank" ? "Bank đang trống" : "Chưa có video đã dùng")));
      empty.append(node("span", "", state.search || state.platform ? "Thử đổi từ khóa hoặc bộ lọc." : "Video sẽ xuất hiện tại đây sau khi được tải hoặc chuyển mục."));
      el["video-list"].append(empty);
    } else {
      state.items.forEach((item, index) => el["video-list"].append(videoRow(item, index)));
    }
    renderSelection();
    renderPagination();
  }

  function videoRow(item, index) {
    const row = node("article", "video-row");
    row.style.animationDelay = `${Math.min(index * 35, 280)}ms`;

    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.className = "row-check";
    checkbox.checked = state.selected.has(item.id);
    checkbox.setAttribute("aria-label", `Chọn ${item.title || "video"}`);
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) state.selected.add(item.id); else state.selected.delete(item.id);
      renderSelection();
    });

    const thumbButton = node("button", "thumbnail-button");
    thumbButton.type = "button";
    thumbButton.setAttribute("aria-label", `Phát ${item.title || "video"}`);
    const thumb = node("span", "thumbnail", "▶");
    if (item.thumbnail_url) {
      const image = document.createElement("img");
      image.src = item.thumbnail_url;
      image.alt = "";
      image.loading = "lazy";
      image.addEventListener("error", () => image.remove(), { once: true });
      thumb.append(image);
    }
    thumbButton.append(thumb);
    thumbButton.addEventListener("click", () => openPlayer(item, thumbButton));

    const identity = node("div", "video-identity");
    const titleButton = node("button", "title-button video-title", item.title || "Video không có tiêu đề");
    titleButton.type = "button";
    titleButton.addEventListener("click", () => openPlayer(item, titleButton));
    const sub = node("div", "row-sub");
    const badge = node("span", "platform-badge", platformNames[item.platform] || item.platform);
    badge.dataset.platform = item.platform;
    sub.append(badge, node("span", "", item.uploader || "Không rõ người đăng"));
    identity.append(titleButton, sub);

    const mediaData = node("div", "row-data");
    mediaData.append(dataBlock("Thời lượng", formatDuration(item.duration_seconds)), dataBlock("Dung lượng", formatBytes(item.file_size)));
    const dateData = node("div", "row-data");
    dateData.append(dataBlock(state.status === "used" ? "Đã dùng" : "Đã tải", formatDate(state.status === "used" ? item.used_at : item.downloaded_at)));
    row.append(checkbox, thumbButton, identity, mediaData, dateData);
    return row;
  }

  function dataBlock(label, value) {
    const block = node("div");
    block.append(node("strong", "", label), document.createTextNode(value));
    return block;
  }

  function renderSelection() {
    const visibleIds = state.items.map((item) => item.id);
    const selectedVisible = visibleIds.filter((id) => state.selected.has(id)).length;
    el["select-all"].checked = visibleIds.length > 0 && selectedVisible === visibleIds.length;
    el["select-all"].indeterminate = selectedVisible > 0 && selectedVisible < visibleIds.length;
    el["select-all"].disabled = !visibleIds.length;
    el["batch-bar"].hidden = state.selected.size === 0;
    el["selected-count"].textContent = `${state.selected.size} video đã chọn`;
    el["move-button"].textContent = state.status === "bank" ? "Chuyển sang Used" : "Chuyển về Bank";
  }

  function toggleAllVisible() {
    state.items.forEach((item) => {
      if (el["select-all"].checked) state.selected.add(item.id); else state.selected.delete(item.id);
    });
    renderVideos();
  }

  async function moveSelected() {
    const ids = helpers.uniqueIds([...state.selected]);
    if (!ids.length) return;
    const destination = state.status === "bank" ? "used" : "bank";
    el["move-button"].disabled = true;
    el["move-button"].textContent = "Đang chuyển…";
    try {
      const payload = await api("/api/videos/move", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids, destination }),
      });
      const summary = helpers.summarizeMoveResults(payload.results, errorNames);
      setNotice(el["library-notice"], summary.message, summary.hasFailures ? "error" : "success");
      await loadVideos({ preserveNotice: true });
    } catch (error) {
      setNotice(el["library-notice"], humanError(error), "error");
    } finally {
      el["move-button"].disabled = false;
      renderSelection();
    }
  }

  function switchTab(event) {
    const status = event.currentTarget.dataset.status;
    if (status === state.status) return;
    state.status = status;
    state.page = 1;
    document.querySelectorAll("[role=tab]").forEach((tab) => {
      const selected = tab.dataset.status === status;
      tab.setAttribute("aria-selected", String(selected));
      tab.tabIndex = selected ? 0 : -1;
    });
    document.getElementById("library-content").setAttribute("aria-labelledby", event.currentTarget.id);
    loadVideos();
  }

  function navigateTabs(event) {
    const tabs = [...document.querySelectorAll("[role=tab]")];
    const next = helpers.nextTabIndex(tabs.indexOf(event.currentTarget), event.key, tabs.length);
    if (next === null) return;
    event.preventDefault();
    tabs[next].focus();
    tabs[next].click();
  }

  let searchTimer = null;
  function debounceSearch() {
    window.clearTimeout(searchTimer);
    searchTimer = window.setTimeout(() => {
      state.search = el["search-input"].value.trim();
      state.page = 1;
      loadVideos();
    }, 350);
  }

  function changePlatform() {
    state.platform = el["platform-filter"].value;
    state.page = 1;
    loadVideos();
  }

  function changePage(offset) {
    const pages = Math.max(1, Math.ceil(state.total / state.pageSize));
    state.page = Math.min(pages, Math.max(1, state.page + offset));
    loadVideos();
    document.getElementById("library-title").focus({ preventScroll: true });
  }

  function renderPagination() {
    const pages = Math.max(1, Math.ceil(state.total / state.pageSize));
    const start = state.total ? (state.page - 1) * state.pageSize + 1 : 0;
    const end = Math.min(state.page * state.pageSize, state.total);
    el["range-label"].textContent = state.total ? `${start}–${end} / ${state.total} video` : "0 video";
    el["page-label"].textContent = `Trang ${state.page} / ${pages}`;
    el["previous-page"].disabled = state.page <= 1;
    el["next-page"].disabled = state.page >= pages;
  }

  function openPlayer(item, trigger) {
    state.lastFocus = trigger;
    el["player-title"].textContent = item.title || "Video";
    setNotice(el["player-notice"], "");
    el["video-player"].src = item.video_url;
    el["player-dialog"].showModal();
    el["player-close"].focus();
  }

  function cleanupPlayer() {
    el["video-player"].pause();
    el["video-player"].removeAttribute("src");
    el["video-player"].load();
    restoreFocus();
  }

  async function openSettings(event) {
    state.lastFocus = event.currentTarget;
    el["settings-dialog"].showModal();
    el["settings-close"].focus();
    el["settings-list"].setAttribute("aria-busy", "true");
    el["settings-list"].replaceChildren();
    setNotice(el["settings-notice"], "");
    try {
      const settings = await api("/api/settings");
      const rows = [
        ["Thư mục thư viện", settings.library_root],
        ["Địa chỉ localhost", settings.localhost_url],
        ["yt-dlp", settings.yt_dlp_version],
        ["FFmpeg", settings.ffmpeg_version],
        ["Có thể ghi", settings.writable ? "Có" : "Không"],
        ["Dung lượng trống", formatBytes(settings.free_disk_bytes)],
      ];
      rows.forEach(([term, value]) => {
        const row = node("div");
        row.append(node("dt", "", term), node("dd", "", value == null ? "—" : String(value)));
        el["settings-list"].append(row);
      });
    } catch (_) {
      setNotice(el["settings-notice"], "Không đọc được thiết lập hệ thống.", "error");
    } finally {
      el["settings-list"].removeAttribute("aria-busy");
    }
  }

  function closeOnBackdrop(event) { if (event.target === event.currentTarget) event.currentTarget.close(); }
  function closeDialogOnEscape(event) {
    const dialog = el["player-dialog"].open ? el["player-dialog"] : (el["settings-dialog"].open ? el["settings-dialog"] : null);
    if (helpers.shouldCloseDialog(event.key, Boolean(dialog))) {
      event.preventDefault();
      dialog.close();
    }
  }
  function restoreFocus() { if (state.lastFocus && state.lastFocus.isConnected) state.lastFocus.focus(); state.lastFocus = null; }

  function previewErrorCode(error) {
    if (error.code) return error.code;
    if (error.status === 404) return "preview_not_found";
    if (error.status === 410) return "preview_expired";
    return null;
  }

  function isTerminalPreviewError(error) {
    return ["preview_not_found", "preview_expired"].includes(previewErrorCode(error));
  }

  function humanError(error) {
    return errorNames[previewErrorCode(error)]
      || (error.status === 422 ? "Dữ liệu gửi lên không hợp lệ." : "Không thể kết nối với ứng dụng.");
  }

  function formatDuration(seconds) {
    if (!Number.isFinite(Number(seconds)) || Number(seconds) < 0) return "—";
    const total = Math.round(Number(seconds));
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const remaining = total % 60;
    return hours ? `${hours}:${String(minutes).padStart(2, "0")}:${String(remaining).padStart(2, "0")}` : `${minutes}:${String(remaining).padStart(2, "0")}`;
  }

  function formatBytes(bytes) {
    const value = Number(bytes);
    if (!Number.isFinite(value) || value < 0) return "—";
    if (value < 1024) return `${Math.round(value)} B`;
    const units = ["KB", "MB", "GB", "TB"];
    let size = value / 1024;
    let unit = 0;
    while (size >= 1024 && unit < units.length - 1) { size /= 1024; unit += 1; }
    return `${size >= 10 ? size.toFixed(0) : size.toFixed(1)} ${units[unit]}`;
  }

  function formatDate(value) {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return "—";
    return new Intl.DateTimeFormat("vi-VN", { dateStyle: "short", timeStyle: "short" }).format(date);
  }

  function setNotice(target, message, tone) {
    target.textContent = message;
    target.classList.toggle("is-error", tone === "error");
    target.classList.toggle("is-success", tone === "success");
  }

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }
})();
