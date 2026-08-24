(function () {
  "use strict";

  const helpers = globalThis.DownloadUI;
  const platformNames = { youtube: "YouTube", instagram: "Instagram", tiktok: "TikTok" };
  const stageNames = {
    checking: "Đang kiểm tra",
    downloading: "Đang tải xuống",
    processing: "Đang xử lý",
    completed: "Đã hoàn tất",
    failed: "Tải thất bại",
    duplicate: "Video đã có trong kho",
  };
  const errorNames = {
    unsupported_url: "Liên kết này không thuộc TikTok, Instagram Reel hoặc YouTube.",
    download_busy: "Một video khác đang được tải. Vui lòng chờ hoàn tất.",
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
    jobActive: false,
    jobSubmitting: false,
    jobKey: null,
    displayedProgress: 0,
    pollTimer: null,
    lastTerminalKey: null,
    lastFocus: null,
  };

  const el = {};

  document.addEventListener("DOMContentLoaded", init);

  function init() {
    [
      "download-form", "download-url", "download-button", "predicted-platform",
      "job-card", "job-stage", "job-percent", "progress-fill", "job-meta",
      "download-notice", "bank-count", "used-count", "search-input", "platform-filter",
      "select-all", "range-label", "batch-bar", "selected-count", "move-button",
      "video-list", "library-notice", "previous-page", "next-page", "page-label",
      "player-dialog", "player-title", "player-close", "video-player", "player-notice",
      "settings-open", "settings-dialog", "settings-close", "settings-list", "settings-notice",
    ].forEach((id) => { el[id] = document.getElementById(id); });

    el["download-url"].addEventListener("input", updatePredictedPlatform);
    el["download-form"].addEventListener("submit", submitDownload);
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
    window.addEventListener("beforeunload", stopPolling);

    loadVideos();
    syncCurrentDownload();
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
    if (state.jobSubmitting || state.jobActive) return;
    const url = el["download-url"].value.trim();
    if (!url) {
      setNotice(el["download-notice"], "Hãy dán một liên kết video.", "error");
      el["download-url"].focus();
      return;
    }
    state.jobSubmitting = true;
    updateDownloadButton();
    setNotice(el["download-notice"], "Đang gửi yêu cầu…");
    try {
      const snapshot = await api("/api/downloads", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url }),
      });
      state.jobSubmitting = false;
      state.jobActive = true;
      state.jobKey = null;
      state.displayedProgress = 0;
      setNotice(el["download-notice"], "");
      renderJob(snapshot);
      schedulePoll(600);
    } catch (error) {
      state.jobSubmitting = false;
      state.jobActive = false;
      setNotice(el["download-notice"], humanError(error), "error");
    }
    updateDownloadButton();
  }

  async function syncCurrentDownload() {
    try {
      const snapshot = await api("/api/downloads/current");
      renderJob(snapshot);
      if (isActiveStage(snapshot.stage)) {
        state.jobActive = true;
        updateDownloadButton();
        schedulePoll(900);
      }
    } catch (error) {
      if (error.status !== 404) setNotice(el["download-notice"], "Không đọc được trạng thái tải hiện tại.", "error");
    }
  }

  function renderJob(snapshot) {
    const key = `${snapshot.record_id || "pending"}:${snapshot.url || ""}`;
    if (state.jobKey !== key) {
      state.jobKey = key;
      state.displayedProgress = 0;
    }
    state.displayedProgress = helpers.monotonicProgress(state.displayedProgress, snapshot.progress_percent);
    el["job-card"].hidden = false;
    el["job-stage"].textContent = stageNames[snapshot.stage] || "Đang xử lý";
    el["job-percent"].textContent = `${Math.round(state.displayedProgress)}%`;
    el["progress-fill"].style.width = `${state.displayedProgress}%`;
    const progress = el["progress-fill"].parentElement;
    progress.setAttribute("aria-valuenow", String(Math.round(state.displayedProgress)));

    const meta = [];
    if (snapshot.speed_bytes_per_second) meta.push(`${formatBytes(snapshot.speed_bytes_per_second)}/giây`);
    if (snapshot.total_bytes) meta.push(`Tổng ${formatBytes(snapshot.total_bytes)}`);
    el["job-meta"].textContent = meta.join(" · ");

    if (snapshot.stage === "failed") setNotice(el["download-notice"], helpers.downloadFailureMessage(snapshot.error_code), "error");
    if (snapshot.stage === "duplicate") setNotice(el["download-notice"], helpers.duplicateMessage(snapshot.location), "error");
    if (snapshot.stage === "completed") setNotice(el["download-notice"], "Đã tải xong và đưa video vào Bank.", "success");
  }

  function schedulePoll(delay) {
    stopPolling();
    state.pollTimer = window.setTimeout(pollDownload, delay);
  }

  async function pollDownload() {
    state.pollTimer = null;
    try {
      const snapshot = await api("/api/downloads/current");
      renderJob(snapshot);
      state.jobActive = isActiveStage(snapshot.stage);
      updateDownloadButton();
      if (state.jobActive) {
        schedulePoll(900);
      } else {
        const terminalKey = `${snapshot.stage}:${snapshot.record_id || "none"}:${snapshot.url || ""}`;
        if (state.lastTerminalKey !== terminalKey) {
          state.lastTerminalKey = terminalKey;
          if (snapshot.stage === "completed" || snapshot.stage === "duplicate") loadVideos();
        }
      }
    } catch (error) {
      if (error.status === 404) {
        state.jobActive = false;
        updateDownloadButton();
      } else {
        setNotice(el["download-notice"], "Mất kết nối khi đọc tiến độ. Đang thử lại…", "error");
        schedulePoll(1800);
      }
    }
  }

  function stopPolling() {
    if (state.pollTimer !== null) window.clearTimeout(state.pollTimer);
    state.pollTimer = null;
  }

  function isActiveStage(stage) { return ["checking", "downloading", "processing"].includes(stage); }

  function updateDownloadButton() {
    const busy = state.jobSubmitting || state.jobActive;
    el["download-button"].disabled = busy;
    el["download-url"].disabled = busy;
    el["download-button"].textContent = state.jobSubmitting ? "Đang gửi…" : (state.jobActive ? "Đang tải…" : "Tải xuống");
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

  function humanError(error) { return errorNames[error.code] || (error.status === 422 ? "Dữ liệu gửi lên không hợp lệ." : "Không thể kết nối với ứng dụng."); }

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
