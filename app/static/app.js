/* CDT Panel — Apple iOS Native Frontend Controller */
(() => {
  const state = {
    overview: null,
    templates: [],
    tplGroups: [],
    activeTab: "groups",
    logMode: "events",
    pollTimer: null,
    transitionPollTimer: null,
    transitionPollTries: 0,
    draggingGroupId: null,
    dragTarget: null,
    reorderingGroups: false,
    groupSecretReqId: 0,
    accountSecretReqId: 0,
  };

  const $ = (id) => document.getElementById(id);

  // ---------- Inline SF-style SVG Icons (zero CDN dependency) ----------
  const ICONS = {
    moon: `<svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M15.8 11.9A6.5 6.5 0 0 1 8.1 4.2a6.5 6.5 0 1 0 7.7 7.7Z" stroke="currentColor" stroke-width="1.65" stroke-linejoin="round"/></svg>`,
    sun: `<svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><circle cx="10" cy="10" r="3.4" stroke="currentColor" stroke-width="1.65"/><path d="M10 2.8v1.6M10 15.6v1.6M2.8 10h1.6M15.6 10h1.6M4.9 4.9l1.1 1.1M14 14l1.1 1.1M15.1 4.9 14 6M6 14l-1.1 1.1" stroke="currentColor" stroke-width="1.65" stroke-linecap="round"/></svg>`,
    eye: `<svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M2.5 10s2.8-4.8 7.5-4.8 7.5 4.8 7.5 4.8-2.8 4.8-7.5 4.8S2.5 10 2.5 10Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/><circle cx="10" cy="10" r="2.2" stroke="currentColor" stroke-width="1.5"/></svg>`,
    eyeOff: `<svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M3.2 3.2 16.8 16.8M8.3 5.4A7.7 7.7 0 0 1 10 5.2c4.7 0 7.5 4.8 7.5 4.8a13 13 0 0 1-2.6 3M5.1 7A12.8 12.8 0 0 0 2.5 10s2.8 4.8 7.5 4.8c1 0 2-.2 2.9-.6" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
    globe: `<svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><circle cx="10" cy="10" r="6.8" stroke="currentColor" stroke-width="1.6"/><path d="M3.5 10h13M10 3.2c2 1.9 2.9 4.2 2.9 6.8S12 14.9 10 16.8C8 14.9 7.1 12.6 7.1 10S8 5.1 10 3.2Z" stroke="currentColor" stroke-width="1.5"/></svg>`,
    server: `<svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><rect x="3.5" y="4" width="13" height="4.8" rx="1.8" stroke="currentColor" stroke-width="1.6"/><rect x="3.5" y="11.2" width="13" height="4.8" rx="1.8" stroke="currentColor" stroke-width="1.6"/><circle cx="6.5" cy="6.4" r="0.85" fill="currentColor"/><circle cx="6.5" cy="13.6" r="0.85" fill="currentColor"/></svg>`,
    gauge: `<svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M4.2 14.4a6.8 6.8 0 1 1 11.6 0" stroke="currentColor" stroke-width="1.65" stroke-linecap="round"/><path d="M10 11.4 13.4 7.5" stroke="currentColor" stroke-width="1.75" stroke-linecap="round"/><circle cx="10" cy="12" r="1.4" fill="currentColor"/></svg>`,
    alert: `<svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M10 3.4 2.9 15.8h14.2L10 3.4Z" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/><path d="M10 8.2v3.6" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/><circle cx="10" cy="13.8" r="0.9" fill="currentColor"/></svg>`,
    lock: `<svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><rect x="4.5" y="9" width="11" height="7.5" rx="2.4" stroke="currentColor" stroke-width="1.6"/><path d="M7 9V6.8a3 3 0 0 1 6 0V9" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>`,
    swap: `<svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M4.5 7.5h11m0 0-2.8-2.8m2.8 2.8-2.8 2.8M15.5 12.5h-11m0 0 2.8-2.8m-2.8 2.8 2.8 2.8" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
    dots: `<svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><circle cx="5" cy="10" r="1.4" fill="currentColor"/><circle cx="10" cy="10" r="1.4" fill="currentColor"/><circle cx="15" cy="10" r="1.4" fill="currentColor"/></svg>`,
    grip: `<svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><circle cx="7.5" cy="5.5" r="1.25" fill="currentColor"/><circle cx="12.5" cy="5.5" r="1.25" fill="currentColor"/><circle cx="7.5" cy="10" r="1.25" fill="currentColor"/><circle cx="12.5" cy="10" r="1.25" fill="currentColor"/><circle cx="7.5" cy="14.5" r="1.25" fill="currentColor"/><circle cx="12.5" cy="14.5" r="1.25" fill="currentColor"/></svg>`,
    arrowUp: `<svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="m5.5 12 4.5-4.5 4.5 4.5" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
    arrowDown: `<svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="m5.5 8 4.5 4.5 4.5-4.5" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
    copy: `<svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><rect x="7" y="7" width="9" height="9" rx="1.8" stroke="currentColor" stroke-width="1.5"/><path d="M13 7V5.4A1.4 1.4 0 0 0 11.6 4H5.4A1.4 1.4 0 0 0 4 5.4v6.2A1.4 1.4 0 0 0 5.4 13H7" stroke="currentColor" stroke-width="1.5"/></svg>`,
    check: `<svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="m4.8 10.4 3.4 3.4 7-7.4" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
    play: `<svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M7.2 4.9 15.6 10 7.2 15.1V4.9Z" fill="currentColor" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/></svg>`,
    stop: `<svg viewBox="0 0 20 20" fill="none" aria-hidden="true"><rect x="5.5" y="5.5" width="9" height="9" rx="2.3" fill="currentColor"/></svg>`,
  };

  // ---------- Theme (Apple iOS Light Default + Dark Mode) ----------
  function renderThemeIcons(theme) {
    const icon = theme === "dark" ? ICONS.sun : ICONS.moon;
    if ($("btn-theme")) $("btn-theme").innerHTML = icon;
    if ($("btn-auth-theme")) $("btn-auth-theme").innerHTML = icon;
  }

  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("cdt_theme", theme);
    renderThemeIcons(theme);
  }

  function toggleTheme() {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    applyTheme(next);
  }

  applyTheme(localStorage.getItem("cdt_theme") || "light");
  $("btn-theme").addEventListener("click", toggleTheme);
  $("btn-auth-theme")?.addEventListener("click", toggleTheme);

  $("btn-toggle-auth-pwd")?.addEventListener("click", () => {
    const input = $("auth-password");
    const isPwd = input.type === "password";
    input.type = isPwd ? "text" : "password";
    $("btn-toggle-auth-pwd").innerHTML = isPwd ? ICONS.eyeOff : ICONS.eye;
  });

  // ---------- Helpers ----------
  function toast(msg, kind = "info") {
    const dotClass = kind === "ok" ? "dot-green" : kind === "err" ? "dot-red" : "dot-orange";
    const el = document.createElement("div");
    el.className = "toast";
    el.innerHTML = `<span class="dot ${dotClass}"></span><span>${esc(msg)}</span>`;
    $("toast-container").appendChild(el);
    setTimeout(() => {
      el.classList.add("is-leaving");
      setTimeout(() => el.remove(), 220);
    }, 3400);
  }

  async function copyText(text) {
    const value = String(text ?? "");
    if (!value) return false;
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(value);
        return true;
      } catch {
        // Fallback below
      }
    }
    const ta = document.createElement("textarea");
    ta.value = value;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch {
      ok = false;
    }
    ta.remove();
    return ok;
  }

  document.querySelectorAll(".input-copy-btn").forEach((btn) => {
    btn.innerHTML = ICONS.copy;
  });

  document.addEventListener("click", async (e) => {
    const inputCopyBtn = e.target.closest(".input-copy-btn[data-copy-target]");
    if (inputCopyBtn) {
      const target = $(inputCopyBtn.dataset.copyTarget);
      const val = target?.value?.trim() || "";
      if (!val) {
        toast("内容为空", "info");
        return;
      }
      if (await copyText(val)) {
        inputCopyBtn.innerHTML = ICONS.check;
        inputCopyBtn.classList.add("is-copied");
        toast("已复制到剪贴板", "ok");
        setTimeout(() => {
          inputCopyBtn.innerHTML = ICONS.copy;
          inputCopyBtn.classList.remove("is-copied");
        }, 1500);
      } else {
        toast("复制失败，请手动复制", "err");
      }
      return;
    }

    const copyEl = e.target.closest("[data-copy-text]");
    if (copyEl) {
      const val = copyEl.dataset.copyText || "";
      if (!val) return;
      if (await copyText(val)) {
        copyEl.classList.add("is-copied");
        toast(`已复制 ${val}`, "ok");
        setTimeout(() => {
          copyEl.classList.remove("is-copied");
        }, 1200);
      } else {
        toast("复制失败", "err");
      }
    }
  });

  async function withButtonBusy(btn, fn) {
    if (!btn) return fn();
    const prevDisabled = btn.disabled;
    btn.disabled = true;
    btn.classList.add("is-busy");
    try {
      return await fn();
    } finally {
      btn.disabled = prevDisabled;
      btn.classList.remove("is-busy");
    }
  }

  let activeConfirmResolver = null;
  function confirmDialog({ title = "确认操作", message = "", confirmText = "确认", danger = false } = {}) {
    if (activeConfirmResolver) {
      activeConfirmResolver(false);
      activeConfirmResolver = null;
    }
    const modal = $("modal-confirm");
    const okBtn = $("btn-confirm-ok");
    $("confirm-title").textContent = title;
    $("confirm-message").textContent = message;
    okBtn.textContent = confirmText;
    okBtn.classList.toggle("btn-danger", Boolean(danger));
    okBtn.classList.toggle("btn-primary", !danger);
    modal.classList.remove("hidden");
    requestAnimationFrame(() => okBtn.focus());

    return new Promise((resolve) => {
      activeConfirmResolver = (accepted) => {
        modal.classList.add("hidden");
        activeConfirmResolver = null;
        resolve(accepted);
      };
    });
  }

  $("btn-confirm-ok")?.addEventListener("click", () => activeConfirmResolver?.(true));
  document.querySelectorAll("[data-confirm-cancel]").forEach((el) => {
    el.addEventListener("click", () => activeConfirmResolver?.(false));
  });

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function formatBytes(bytes) {
    if (!bytes || bytes <= 0) return "0 B";
    const units = ["B", "KB", "MB", "GB"];
    let i = 0;
    let v = bytes;
    while (v >= 1024 && i < units.length - 1) {
      v /= 1024;
      i++;
    }
    return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
  }

  function formatTimeShort(iso) {
    if (!iso) return "";
    return String(iso).replace("T", " ").slice(5, 16);
  }

  function formatApiError(data, status) {
    if (Array.isArray(data?.detail)) {
      const parts = data.detail
        .map((item) => {
          if (typeof item === "string") return item;
          const msg = item?.msg || JSON.stringify(item);
          const loc = Array.isArray(item?.loc)
            ? item.loc.filter((p) => !["body", "query", "path", "header", "cookie"].includes(p))
            : [];
          const field = [...loc].reverse().find((p) => typeof p === "string" && p.trim());
          return field ? `${field}: ${msg}` : msg;
        })
        .filter(Boolean);
      if (parts.length) return parts.join("；");
    }
    if (typeof data?.detail === "string" && data.detail.trim()) return data.detail;
    if (typeof data?.message === "string" && data.message.trim()) return data.message;
    return `HTTP ${status}`;
  }

  function expandWeekdays(spec) {
    const all = () => new Set(["1", "2", "3", "4", "5", "6", "7"]);
    const raw = String(spec ?? "").trim();
    if (!raw || raw === "*") return all();
    const out = new Set();
    for (const token of raw.split(",")) {
      const part = token.trim();
      if (!part) continue;
      if (part === "*") return all();
      const range = part.match(/^([1-7])\s*-\s*([1-7])$/);
      if (range) {
        const start = Number(range[1]);
        const end = Number(range[2]);
        if (start <= end) {
          for (let d = start; d <= end; d++) out.add(String(d));
        } else {
          for (let d = start; d <= 7; d++) out.add(String(d));
          for (let d = 1; d <= end; d++) out.add(String(d));
        }
      } else if (/^[1-7]$/.test(part)) {
        out.add(part);
      }
    }
    return out.size ? out : all();
  }

  function bindClearableToken(inputId, hintId, btnId) {
    const input = $(inputId);
    const hint = $(hintId);
    const btn = $(btnId);
    if (!input || !hint || !btn) return;

    const resetClear = (restoreSaved = false) => {
      delete input.dataset.clear;
      if (restoreSaved) {
        input.value = input.dataset.savedValue || "";
      }
      hint.textContent = "";
      hint.classList.remove("text-danger");
      btn.textContent = "清空";
      btn.classList.remove("is-undo");
      btn.classList.toggle("hidden", !input.value.trim());
    };

    btn.addEventListener("click", (e) => {
      e.preventDefault();
      if (input.dataset.clear === "1") {
        resetClear(true);
      } else {
        input.dataset.clear = "1";
        input.dataset.dirty = "1";
        input.value = "";
        hint.textContent = "保存后将清空";
        hint.classList.add("text-danger");
        btn.textContent = "撤销";
        btn.classList.add("is-undo");
      }
    });

    input.addEventListener("input", () => {
      input.dataset.dirty = "1";
      if (input.dataset.clear === "1") {
        resetClear(false);
      } else {
        btn.classList.toggle("hidden", !input.value.trim());
      }
    });
  }

  function setTokenFieldState(inputId, hintId, btnId, opts = {}) {
    const { hasToken = false, value = "", loading = false } = opts;
    const input = $(inputId);
    const hint = $(hintId);
    const btn = $(btnId);
    if (!input || !hint) return;
    delete input.dataset.clear;
    delete input.dataset.dirty;

    if (loading) {
      input.value = "";
      input.dataset.loaded = "0";
      input.dataset.savedValue = "";
      hint.textContent = hasToken ? "加载中..." : "";
      hint.classList.remove("text-danger");
      if (btn) {
        btn.textContent = "清空";
        btn.classList.remove("is-undo");
        btn.classList.toggle("hidden", !hasToken);
      }
      return;
    }

    const plain = value || "";
    input.value = plain;
    input.dataset.loaded = "1";
    input.dataset.savedValue = plain;
    hint.textContent = "";
    hint.classList.remove("text-danger");
    if (btn) {
      btn.textContent = "清空";
      btn.classList.remove("is-undo");
      btn.classList.toggle("hidden", !plain);
    }
  }

  bindClearableToken("grp-cf-token", "grp-cf-token-hint", "btn-clear-cf-token");
  bindClearableToken("grp-tg-token", "grp-tg-token-hint", "btn-clear-tg-token");
  bindClearableToken("set-tg-token", "set-tg-token-hint", "btn-clear-global-tg-token");

  async function api(url, opts = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
    const res = await fetch(url, { ...opts, headers, credentials: "same-origin" });
    if (res.status === 401 && !url.startsWith("/api/auth/")) {
      showAuth(false);
      throw new Error("请重新登录");
    }
    const text = await res.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { detail: text };
    }
    if (!res.ok) throw new Error(formatApiError(data, res.status));
    return data;
  }

  function closeAllMenus(except) {
    document.querySelectorAll("details.menu[open]").forEach((m) => {
      if (m !== except) m.removeAttribute("open");
    });
  }

  document.addEventListener("click", (e) => {
    const closeEl = e.target.closest("[data-close]");
    if (closeEl?.dataset?.close) closeModal(closeEl.dataset.close);
    const insideMenu = e.target.closest("details.menu");
    closeAllMenus(insideMenu);
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (activeConfirmResolver) {
        activeConfirmResolver(false);
        return;
      }
      const regionMenu = $("acc-region-menu");
      if (regionMenu && !regionMenu.classList.contains("hidden")) {
        closeRegionMenu();
        return;
      }
      document.querySelectorAll(".modal:not(.hidden)").forEach((m) => m.classList.add("hidden"));
      closeAllMenus(null);
      setSidebarOpen(false);
    }
  });

  function setSidebarOpen(open) {
    const shell = $("app-shell");
    if (!shell) return;
    shell.classList.toggle("sidebar-open", Boolean(open));
    $("btn-mobile-menu")?.setAttribute("aria-expanded", open ? "true" : "false");
  }

  $("btn-mobile-menu")?.addEventListener("click", () => setSidebarOpen(true));
  $("btn-mobile-close")?.addEventListener("click", () => setSidebarOpen(false));
  $("sidebar-backdrop")?.addEventListener("click", () => setSidebarOpen(false));

  // ---------- Auth ----------
  function clearTransitionPoll() {
    if (state.transitionPollTimer) {
      clearTimeout(state.transitionPollTimer);
      state.transitionPollTimer = null;
    }
    state.transitionPollTries = 0;
  }

  function hasTransitionalAccount(data) {
    for (const g of data?.groups || []) {
      for (const a of g.accounts || []) {
        if (a.last_status === "Starting" || a.last_status === "Stopping") {
          return true;
        }
      }
    }
    return false;
  }

  function scheduleTransitionPoll(resetTries = true) {
    if (resetTries) state.transitionPollTries = 0;
    if (state.transitionPollTimer) {
      clearTimeout(state.transitionPollTimer);
      state.transitionPollTimer = null;
    }
    if (!state.overview || !hasTransitionalAccount(state.overview)) return;
    if (state.transitionPollTries >= 18) return;
    state.transitionPollTimer = setTimeout(async () => {
      state.transitionPollTimer = null;
      state.transitionPollTries += 1;
      if (
        state.activeTab === "groups" &&
        state.draggingGroupId === null &&
        !state.reorderingGroups &&
        !document.querySelector("#groups-container details.menu[open], .modal:not(.hidden)")
      ) {
        await loadOverview(true);
      }
      if (state.overview && hasTransitionalAccount(state.overview) && state.transitionPollTries < 18) {
        scheduleTransitionPoll(false);
      }
    }, 3500);
  }

  function showAuth(needsSetup) {
    clearTransitionPoll();
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
    $("app-shell").classList.add("hidden");
    $("auth-screen").classList.remove("hidden");
    $("auth-confirm-wrap").classList.toggle("hidden", !needsSetup);
    $("auth-heading").textContent = needsSetup ? "初始化 CDT Panel" : "CDT Panel";
    const submitLabel = $("auth-submit-label");
    if (submitLabel) submitLabel.textContent = needsSetup ? "创建管理员" : "登录";
    else $("auth-submit-btn").textContent = needsSetup ? "创建管理员" : "登录";
    const pwdInput = $("auth-password");
    const confirmInput = $("auth-password-confirm");
    if (needsSetup) {
      pwdInput.setAttribute("minlength", "6");
      confirmInput.setAttribute("minlength", "6");
    } else {
      pwdInput.removeAttribute("minlength");
      confirmInput.removeAttribute("minlength");
    }
    confirmInput.value = "";
    confirmInput.required = !!needsSetup;
    $("auth-form").dataset.mode = needsSetup ? "setup" : "login";
  }

  async function boot() {
    try {
      const auth = await api("/api/auth/status");
      $("nav-version").textContent = `v${auth.version}`;
      if (auth.username && $("sidebar-username")) {
        $("sidebar-username").textContent = auth.username;
      }
      if (auth.needs_setup) showAuth(true);
      else if (!auth.authenticated) showAuth(false);
      else enterApp();
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function enterApp() {
    $("auth-screen").classList.add("hidden");
    $("app-shell").classList.remove("hidden");
    loadOverview();
    loadSettings();
    if (!state.pollTimer) {
      state.pollTimer = setInterval(() => {
        if (state.activeTab === "groups") {
          if (
            state.draggingGroupId === null &&
            !state.reorderingGroups &&
            !document.querySelector("#groups-container details.menu[open], .modal:not(.hidden)")
          ) {
            loadOverview(true);
          }
        } else if (state.activeTab === "logs") {
          loadLogsView(true);
        }
      }, 15000);
    }
  }

  $("auth-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const mode = e.target.dataset.mode;
    const username = $("auth-username").value.trim();
    const password = $("auth-password").value;
    if (mode === "setup" && password !== $("auth-password-confirm").value) {
      toast("两次密码不一致", "err");
      return;
    }
    try {
      await api(mode === "setup" ? "/api/auth/setup" : "/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ username, password }),
      });
      $("auth-password").value = "";
      $("auth-password-confirm").value = "";
      if (username && $("sidebar-username")) {
        $("sidebar-username").textContent = username;
      }
      enterApp();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btn-logout").addEventListener("click", async () => {
    try {
      await api("/api/auth/logout", { method: "POST" });
      showAuth(false);
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // ---------- Tabs ----------
  const TAB_TITLES = { groups: "轮换组", logs: "日志", settings: "设置" };

  function switchTab(tab) {
    state.activeTab = tab;
    document.querySelectorAll(".nav-item").forEach((btn) => {
      const active = btn.dataset.tab === tab;
      btn.classList.toggle("active", active);
      if (active) btn.setAttribute("aria-current", "page");
      else btn.removeAttribute("aria-current");
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("hidden", panel.id !== `tab-${tab}`);
    });
    if ($("mobile-tab-title")) {
      $("mobile-tab-title").textContent = TAB_TITLES[tab] || "CDT Panel";
    }
    setSidebarOpen(false);
    if (tab === "groups") loadOverview();
    if (tab === "logs") loadLogsView();
    if (tab === "settings") loadSettings();
  }

  $("nav-tabs").addEventListener("click", (e) => {
    const btn = e.target.closest(".nav-item");
    if (btn) switchTab(btn.dataset.tab);
  });

  function scrollToGroupCard(gid) {
    const el = document.querySelector(`[data-testid="group-${gid}"]`);
    if (!el) return;
    el.scrollIntoView({ behavior: "smooth", block: "start" });
    el.classList.remove("is-highlighted");
    void el.offsetWidth;
    el.classList.add("is-highlighted");
    setTimeout(() => el.classList.remove("is-highlighted"), 1200);
  }

  $("sidebar-endpoints-list")?.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-jump-gid]");
    if (!btn) return;
    const gid = Number(btn.dataset.jumpGid);
    setSidebarOpen(false);
    if (state.activeTab !== "groups") {
      switchTab("groups");
      setTimeout(() => scrollToGroupCard(gid), 180);
    } else {
      scrollToGroupCard(gid);
    }
  });

  // ---------- Groups Overview ----------
  async function loadOverview(silent = false) {
    const refreshBtn = !silent ? $("btn-refresh") : null;
    refreshBtn?.classList.add("is-spinning");
    try {
      const data = await api("/api/overview");
      state.overview = data;
      renderOverview(data);
    } catch (err) {
      if (!silent) toast(err.message, "err");
    } finally {
      refreshBtn?.classList.remove("is-spinning");
    }
  }

  $("bento-logs-card")?.addEventListener("click", () => switchTab("logs"));
  $("bento-logs-card")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      switchTab("logs");
    }
  });

  function getYearMonthInTimezone(tz) {
    const now = new Date();
    try {
      const parts = new Intl.DateTimeFormat("en-US", {
        timeZone: tz || "Asia/Shanghai",
        year: "numeric",
        month: "2-digit",
      }).formatToParts(now);
      const year = Number(parts.find((p) => p.type === "year")?.value);
      const month = Number(parts.find((p) => p.type === "month")?.value);
      if (year && month) return { year, month };
    } catch {
      // Fallback to local clock
    }
    return { year: now.getFullYear(), month: now.getMonth() + 1 };
  }

  function monthlySplitDayRanges(daysInMonth, count) {
    if (!count || count <= 0) return [];
    const base = Math.floor(daysInMonth / count);
    const rem = daysInMonth % count;
    const ranges = [];
    let cursor = 1;
    for (let idx = 0; idx < count; idx++) {
      const span = base + (idx < rem ? 1 : 0);
      if (span <= 0) {
        ranges.push(null);
      } else {
        ranges.push([cursor, cursor + span - 1]);
        cursor += span;
      }
    }
    return ranges;
  }

  function formatSchedule(acc, group) {
    if (group.schedule_mode === "monthly_split") {
      if (!acc.enabled) return "已禁用";
      const enabledOrdered = (group.accounts || [])
        .filter((a) => a.enabled)
        .sort(
          (a, b) =>
            (Number(a.priority ?? 1) - Number(b.priority ?? 1)) ||
            (Number(a.id) - Number(b.id))
        );
      const idx = enabledOrdered.findIndex((a) => a.id === acc.id);
      if (idx < 0) return "备用";
      const { year, month } = getYearMonthInTimezone(group.timezone);
      const daysInMonth = new Date(year, month, 0).getDate();
      const ranges = monthlySplitDayRanges(daysInMonth, enabledOrdered.length);
      const span = ranges[idx];
      if (!span) return "备用";
      return span[0] === span[1] ? `本月 ${span[0]} 日` : `本月 ${span[0]}–${span[1]} 日`;
    }
    if (group.schedule_mode === "round_robin_days") {
      if (!acc.enabled) return "已禁用";
      return Number(group.round_robin_days) === 1
        ? `按天轮换 · #${acc.priority}`
        : `每 ${group.round_robin_days} 天 · #${acc.priority}`;
    }
    const rules = acc.schedules || [];
    if (!rules.length) return "备用";
    const dayMap = { 1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六", 7: "日" };
    return rules
      .map((r) => {
        const wSet = expandWeekdays(r.weekdays);
        const w = ["1", "2", "3", "4", "5", "6", "7"].filter((d) => wSet.has(d));
        const wStr = w.length > 0 && w.length < 7 ? ` 周${w.map((x) => dayMap[x] || x).join("")}` : "";
        const dom = r.days_of_month && r.days_of_month !== "*" ? ` ${r.days_of_month}` : "";
        return `${r.start_time}–${r.end_time}${wStr}${dom}`;
      })
      .join(" / ");
  }

  function groupBadgeInfo(group) {
    if (!group.enabled) return { cls: "badge-slate", icon: ICONS.moon };
    return { cls: "badge-blue", icon: ICONS.globe };
  }

  function groupAlertTag(group) {
    const mode = group.runtime_state?.mode;
    if (!group.enabled) return `<span class="status-pill pill-muted">已关闭</span>`;
    if (group.is_running_check) return `<span class="status-pill pill-blue">检查中</span>`;
    if (mode === "failover") return `<span class="status-pill pill-orange">故障转移</span>`;
    if (mode === "circuit_breaker" || mode === "circuit_breaker_pending") {
      return `<span class="status-pill pill-red">已熔断</span>`;
    }
    return "";
  }

  function renderSidebarEndpoints(groups) {
    if ($("sidebar-group-count")) {
      $("sidebar-group-count").textContent = String(groups.length);
    }
    if ($("sidebar-endpoints-count")) {
      $("sidebar-endpoints-count").textContent = String(groups.length);
    }
    const list = $("sidebar-endpoints-list");
    if (!list) return;
    if (!groups.length) {
      list.innerHTML = `<div class="sidebar-empty">暂无轮换组</div>`;
      return;
    }
    list.innerHTML = groups
      .map((g) => {
        const mode = g.runtime_state?.mode;
        const hasErr = (g.accounts || []).some((a) => Boolean(a.last_error));
        const runningAcc = (g.accounts || []).find((a) => a.last_status === "Running");
        let dotCls = "dot-muted";
        if (!g.enabled) {
          dotCls = "dot-muted";
        } else if (mode === "circuit_breaker" || mode === "circuit_breaker_pending" || hasErr) {
          dotCls = "dot-red";
        } else if (mode === "failover" || g.manual_active_account_id != null) {
          dotCls = "dot-orange";
        } else if (runningAcc) {
          dotCls = "dot-green dot-live";
        }

        return `
        <button type="button" class="sidebar-ep-head" data-jump-gid="${g.id}" title="定位到 ${esc(g.name)}">
          <span class="dot ${dotCls}" aria-hidden="true"></span>
          <span class="sidebar-ep-name">${esc(g.name)}</span>
        </button>`;
      })
      .join("");
  }

  function renderOverview(data) {
    renderSidebarEndpoints(data.groups || []);
    const s = data.stats;
    const totalUsed = Number(s.total_traffic_gb || 0);
    $("kpi-groups").textContent = s.group_count;
    $("kpi-accounts").textContent = s.account_count;
    $("kpi-running").textContent = s.running_instances;
    $("kpi-traffic").textContent = `${totalUsed.toFixed(2)} GiB`;

    // Monthly traffic quota meter
    let totalQuota = 0;
    let hasCircuitBreaker = false;
    for (const g of data.groups || []) {
      const mode = g.runtime_state?.mode;
      if (mode === "circuit_breaker" || mode === "circuit_breaker_pending") hasCircuitBreaker = true;
      for (const a of g.accounts || []) {
        totalQuota += Number(a.traffic_threshold_gb ?? g.default_traffic_threshold_gb ?? 0);
      }
    }
    const trafficPct = totalQuota > 0 ? Math.min(100, Math.round((totalUsed / totalQuota) * 100)) : 0;
    const trafficBar = $("kpi-traffic-bar");
    if (trafficBar) {
      trafficBar.style.width = `${trafficPct}%`;
      trafficBar.classList.toggle("danger", hasCircuitBreaker || trafficPct >= 100);
    }
    if ($("kpi-traffic-pct")) $("kpi-traffic-pct").textContent = `${trafficPct}%`;

    // Log disk usage & mini bar
    const logBytes = data.log_stats?.total_bytes || 0;
    const maxLog = (data.log_stats?.max_bytes_per_file || 0) * ((data.log_stats?.backup_count || 0) + 1);
    const logPct = maxLog > 0 ? Math.min(100, (logBytes / maxLog) * 100) : 0;
    $("kpi-log-size").textContent = formatBytes(logBytes);
    if ($("kpi-log-cap")) $("kpi-log-cap").textContent = maxLog > 0 ? `/ ${formatBytes(maxLog)}` : "";
    if ($("kpi-log-bar")) $("kpi-log-bar").style.width = `${logPct.toFixed(1)}%`;
    $("log-disk-badge").textContent = `${formatBytes(logBytes)} / ${formatBytes(maxLog)}`;

    const container = $("groups-container");
    if (!data.groups.length) {
      container.innerHTML = `<div class="empty-block">暂无轮换组</div>`;
      return;
    }

    const totalGroups = data.groups.length;
    container.innerHTML = data.groups
      .map((g, idx) => {
        const mode = g.runtime_state?.mode;
        const pinned = g.accounts.find((a) => a.id === g.manual_active_account_id);
        const hasErr = g.accounts.some((a) => Boolean(a.last_error));
        const hasRunning = g.accounts.some((a) => a.last_status === "Running");
        let groupDotCls = "dot-muted";
        if (!g.enabled) {
          groupDotCls = "dot-muted";
        } else if (mode === "circuit_breaker" || mode === "circuit_breaker_pending" || hasErr) {
          groupDotCls = "dot-red";
        } else if (mode === "failover" || pinned) {
          groupDotCls = "dot-orange";
        } else if (hasRunning) {
          groupDotCls = "dot-green dot-live";
        }

        const modePill =
          g.schedule_mode === "monthly_split"
            ? `<span class="meta-pill">按月均分</span>`
            : g.schedule_mode === "round_robin_days"
              ? `<span class="meta-pill">${Number(g.round_robin_days) > 1 ? `每 ${g.round_robin_days} 天轮换` : "按天轮换"}</span>`
              : "";

        const domainPill =
          g.cloudflare_enabled && g.cloudflare_record_name
            ? `<button type="button" class="meta-pill meta-pill-copy mono" data-copy-text="${esc(g.cloudflare_record_name)}" title="点击复制域名">${esc(g.cloudflare_record_name)}</button>`
            : "";

        const rowsHtml = g.accounts.length
          ? `<div class="account-rows">${g.accounts
              .map((a) => {
                const th = a.traffic_threshold_gb ?? g.default_traffic_threshold_gb;
                const used = a.last_traffic_gb ?? 0;
                const pct = th > 0 ? Math.min(100, (used / th) * 100) : 0;
                const hasIssue = Boolean(a.last_error) || (th > 0 && used >= th);
                const barCls = hasIssue ? "danger" : "ok";

                let rowDotCls = "dot-muted";
                let pillCls = "pill-muted";
                let statusText = a.last_status || "—";

                if (a.last_error) {
                  rowDotCls = "dot-red";
                  pillCls = "pill-red";
                  statusText = "异常";
                } else if (a.last_status === "Running") {
                  rowDotCls = "dot-green dot-live";
                  pillCls = "pill-green";
                  statusText = "运行中";
                } else if (a.last_status === "Starting") {
                  rowDotCls = "dot-orange";
                  pillCls = "pill-blue";
                  statusText = "开机中";
                } else if (a.last_status === "Stopping") {
                  rowDotCls = "dot-orange";
                  pillCls = "pill-orange";
                  statusText = "关机中";
                } else if (a.last_status === "Stopped" && a.last_stopped_mode === "StopCharging") {
                  rowDotCls = "dot-muted";
                  pillCls = "pill-muted";
                  statusText = "节省停机";
                } else if (a.last_status === "Stopped") {
                  rowDotCls = "dot-muted";
                  pillCls = "pill-muted";
                  statusText = "已关机";
                }

                const trafficTextCls = hasIssue ? "danger" : "ok";
                const isRunning = a.last_status === "Running";
                const isStarting = a.last_status === "Starting";
                const isStopping = a.last_status === "Stopping";
                const powerDisabled = isStarting || isStopping;
                const powerAct = isRunning ? "power-off" : "power-on";
                const powerIcon = isRunning || isStopping ? ICONS.stop : ICONS.play;
                const powerStateCls = isStarting
                  ? "is-starting"
                  : isStopping
                    ? "is-stopping"
                    : isRunning
                      ? "is-stop"
                      : "is-play";
                const powerTip = isStarting
                  ? "正在开机中"
                  : isStopping
                    ? "正在关机中"
                    : isRunning
                      ? "关机"
                      : "开机";
                const powerAria = isStarting
                  ? `${a.label} 正在开机中`
                  : isStopping
                    ? `${a.label} 正在关机中`
                    : isRunning
                      ? `关机 ${a.label}`
                      : `开机 ${a.label}`;

                return `
                <div class="account-row ${!a.enabled ? "is-disabled" : ""}" data-testid="account-row-${a.id}">
                  <div class="acc-primary">
                    <span class="dot acc-dot ${rowDotCls}" aria-hidden="true"></span>
                    <div class="acc-id-stack">
                      <div class="acc-name-line">
                        <span class="acc-label">${esc(a.label)}</span>
                        <span class="acc-prio">#${a.priority}</span>
                      </div>
                      <span class="acc-sub-mono mono">
                        <span class="copyable-text" data-copy-text="${esc(a.instance_id)}" title="点击复制实例 ID">${esc(a.instance_id)}</span>
                      </span>
                      ${a.last_error ? `<span class="acc-error-text" title="${esc(a.last_error)}">${esc(a.last_error)}</span>` : ""}
                    </div>
                  </div>
                  <div class="acc-net">
                    ${
                      a.last_public_ip
                        ? `<span class="acc-ip copyable-text mono" data-copy-text="${esc(a.last_public_ip)}" title="点击复制 IP">${esc(a.last_public_ip)}</span>`
                        : `<span class="acc-ip mono">—</span>`
                    }
                    <span class="status-pill ${pillCls}" title="${a.last_error ? esc(a.last_error) : ""}">${esc(statusText)}</span>
                  </div>
                  <div class="acc-traffic">
                    <div class="traffic-line">
                      <span class="traffic-val mono ${trafficTextCls}">${a.last_traffic_gb != null ? Number(a.last_traffic_gb).toFixed(1) : "—"} / ${th} GiB</span>
                      <span class="sched-pill mono" title="${esc(formatSchedule(a, g))}">${esc(formatSchedule(a, g))}</span>
                    </div>
                    <div class="traffic-bar"><div class="traffic-fill ${barCls}" style="width:${pct}%"></div></div>
                  </div>
                  <div class="row-actions">
                    <button class="btn btn-outline btn-xs" data-act="pin" data-gid="${g.id}" data-aid="${a.id}" ${!a.enabled ? 'disabled title="请先启用该账号"' : ""}>切换</button>
                    <button class="btn btn-ghost btn-xs" data-act="edit-acc" data-gid="${g.id}" data-aid="${a.id}">编辑</button>
                    <details class="menu">
                      <summary class="icon-pill icon-pill-xs" aria-label="更多操作">${ICONS.dots}</summary>
                      <div class="menu-list">
                        <button class="menu-item" data-act="test-acc" data-aid="${a.id}">测试连接</button>
                        <div class="menu-sep"></div>
                        <button class="menu-item text-danger" data-act="del-acc" data-aid="${a.id}">删除账号</button>
                      </div>
                    </details>
                    <button type="button" class="acc-power-btn ${powerStateCls}" data-act="${powerAct}" data-gid="${g.id}" data-aid="${a.id}" data-tip="${esc(powerTip)}" aria-label="${esc(powerAria)}" ${powerDisabled ? "disabled" : ""}>${powerIcon}</button>
                  </div>
                </div>`;
              })
              .join("")}</div>`
          : `<div class="empty-block">暂无账号</div>`;

        return `
        <article class="group-block ${!g.enabled ? "is-disabled" : ""}" data-testid="group-${g.id}" data-gid="${g.id}">
          <header class="group-head">
            <div class="group-identity">
              ${totalGroups > 1 ? `<span class="group-drag-handle" title="拖拽调整位置" aria-label="拖拽调整位置">${ICONS.grip}</span>` : ""}
              <span class="dot group-dot ${groupDotCls}" aria-hidden="true"></span>
              <h2 class="group-name">${esc(g.name)}</h2>
              ${groupAlertTag(g)}
              ${modePill}
              ${domainPill}
            </div>
            <div class="actions">
              ${
                totalGroups > 1
                  ? `<div class="order-seg" role="group" aria-label="调整位置">
                      <button type="button" class="order-seg-btn" data-act="move-group-up" data-gid="${g.id}" title="上移" aria-label="上移" ${idx === 0 ? "disabled" : ""}>${ICONS.arrowUp}</button>
                      <span class="order-seg-sep" aria-hidden="true"></span>
                      <button type="button" class="order-seg-btn" data-act="move-group-down" data-gid="${g.id}" title="下移" aria-label="下移" ${idx === totalGroups - 1 ? "disabled" : ""}>${ICONS.arrowDown}</button>
                    </div>`
                  : ""
              }
              <div class="group-power-seg" role="group" aria-label="轮换组检查开关">
                <button type="button" class="group-power-btn ${g.enabled ? "is-active is-active-on" : ""}" data-act="enable-group" data-gid="${g.id}" aria-pressed="${g.enabled}"><span class="group-power-dot" aria-hidden="true"></span><span>开启</span></button>
                <button type="button" class="group-power-btn ${!g.enabled ? "is-active is-active-off" : ""}" data-act="disable-group" data-gid="${g.id}" aria-pressed="${!g.enabled}">关闭</button>
              </div>
              <button class="btn btn-ghost btn-sm" data-act="edit-group" data-gid="${g.id}">编辑</button>
              <button class="btn btn-outline btn-sm" data-act="add-acc" data-gid="${g.id}">+ 账号</button>
              <details class="menu">
                <summary class="icon-pill" aria-label="轮换组操作">${ICONS.dots}</summary>
                <div class="menu-list">
                  <button class="menu-item" data-act="auto-split" data-gid="${g.id}">均分 24 小时</button>
                  <button class="menu-item${g.schedule_mode === "monthly_split" ? " is-active" : ""}" data-act="monthly-split" data-gid="${g.id}">按月均分${g.schedule_mode === "monthly_split" ? " ✓" : ""}</button>
                  <button class="menu-item${g.schedule_mode === "round_robin_days" ? " is-active" : ""}" data-act="daily-rotate" data-gid="${g.id}">按天轮换${g.schedule_mode === "round_robin_days" ? " ✓" : ""}</button>
                  <div class="menu-sep"></div>
                  ${g.cloudflare_enabled ? `<button class="menu-item" data-act="test-cf" data-gid="${g.id}">测试 Cloudflare</button>` : ""}
                  <button class="menu-item" data-act="test-tg" data-gid="${g.id}">测试 Telegram</button>
                  <div class="menu-sep"></div>
                  <button class="menu-item text-danger" data-act="del-group" data-gid="${g.id}">删除轮换组</button>
                </div>
              </details>
            </div>
          </header>
          ${
            pinned
              ? `<div class="pin-bar">
                  <span class="pin-bar-left">${ICONS.lock}<span>已锁定：<strong>${esc(pinned.label)}</strong></span></span>
                  <button class="btn btn-pill btn-xs pin-restore-btn" data-act="unpin" data-gid="${g.id}">恢复自动</button>
                </div>`
              : ""
          }
          ${rowsHtml}
        </article>`;
      })
      .join("");
  }

  async function commitGroupOrder(newIds) {
    if (state.reorderingGroups || !state.overview?.groups) return;
    const currentIds = state.overview.groups.map((g) => g.id);
    if (currentIds.length === newIds.length && currentIds.every((id, i) => id === newIds[i])) return;

    const byId = new Map(state.overview.groups.map((g) => [g.id, g]));
    const reordered = newIds.map((id) => byId.get(id)).filter(Boolean);
    if (reordered.length !== state.overview.groups.length) return;

    state.overview.groups = reordered;
    renderOverview(state.overview);
    state.reorderingGroups = true;

    try {
      const res = await api("/api/groups/reorder", {
        method: "PUT",
        body: JSON.stringify({ group_ids: newIds }),
      });
      if (Array.isArray(res.groups)) {
        state.overview.groups = res.groups;
        state.tplGroups = res.groups;
        renderOverview(state.overview);
        renderTemplateGroupSelector();
      }
      toast("轮换组位置已更新", "ok");
    } catch (err) {
      toast(err.message, "err");
      loadOverview(true);
    } finally {
      state.reorderingGroups = false;
    }
  }

  $("groups-container").addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-act]");
    if (!btn) return;
    closeAllMenus(null);
    const act = btn.dataset.act;
    const gid = Number(btn.dataset.gid);
    const aid = Number(btn.dataset.aid);

    try {
      if (act === "move-group-up" || act === "move-group-down") {
        const groups = state.overview?.groups || [];
        const idx = groups.findIndex((x) => x.id === gid);
        const targetIdx = act === "move-group-up" ? idx - 1 : idx + 1;
        if (idx >= 0 && targetIdx >= 0 && targetIdx < groups.length) {
          const newIds = groups.map((x) => x.id);
          [newIds[idx], newIds[targetIdx]] = [newIds[targetIdx], newIds[idx]];
          await commitGroupOrder(newIds);
        }
      } else if (act === "enable-group" || act === "disable-group") {
        const targetEnabled = act === "enable-group";
        const grp = state.overview?.groups?.find((x) => x.id === gid);
        if (grp && grp.enabled === targetEnabled) return;
        const seg = btn.closest(".group-power-seg");
        const segBtns = seg ? Array.from(seg.querySelectorAll("button")) : [btn];
        segBtns.forEach((b) => {
          b.disabled = true;
        });
        try {
          const res = await api(`/api/groups/${gid}/enabled`, {
            method: "POST",
            body: JSON.stringify({ enabled: targetEnabled }),
          });
          toast(
            res.message || (targetEnabled ? "已开启轮换组检查" : "已关闭轮换组检查"),
            "ok"
          );
          await loadOverview(true);
          if (targetEnabled && res.triggered) {
            setTimeout(() => loadOverview(true), 1500);
          }
        } finally {
          segBtns.forEach((b) => {
            b.disabled = false;
          });
        }
      } else if (act === "power-on" || act === "power-off") {
        const powerAction = act === "power-on" ? "start" : "stop";
        await withButtonBusy(btn, async () => {
          toast(powerAction === "start" ? "正在发送开机指令..." : "正在发送关机指令...", "info");
          const res = await api(`/api/accounts/${aid}/power`, {
            method: "POST",
            body: JSON.stringify({ action: powerAction }),
          });
          toast(res.detail || (res.ok ? "操作成功" : "操作失败"), res.ok ? "ok" : "err");
          await loadOverview(true);
          scheduleTransitionPoll(true);
        });
      } else if (act === "add-acc") {
        openAccountModal(gid, null);
      } else if (act === "edit-acc") {
        const g = state.overview.groups.find((x) => x.id === gid);
        const a = g?.accounts.find((x) => x.id === aid);
        if (a) openAccountModal(gid, a);
      } else if (act === "del-acc") {
        const ok = await confirmDialog({
          title: "删除账号",
          message: "确定删除该账号？删除后其调度时段也将一并移除。",
          confirmText: "删除",
          danger: true,
        });
        if (!ok) return;
        await api(`/api/accounts/${aid}`, { method: "DELETE" });
        toast("已删除", "ok");
        loadOverview();
      } else if (act === "test-acc") {
        toast("正在测试连接...", "info");
        await withButtonBusy(btn, async () => {
          const res = await api(`/api/accounts/${aid}/test`, { method: "POST" });
          toast(res.detail, res.ok ? "ok" : "err");
          loadOverview(true);
        });
      } else if (act === "pin") {
        await withButtonBusy(btn, async () => {
          const res = await api(`/api/groups/${gid}/pin`, {
            method: "POST",
            body: JSON.stringify({ account_id: aid, run_immediately: true }),
          });
          toast(res.message || "已切换并锁定", res.triggered === false ? "info" : "ok");
          loadOverview();
        });
      } else if (act === "unpin") {
        await withButtonBusy(btn, async () => {
          const res = await api(`/api/groups/${gid}/pin`, {
            method: "POST",
            body: JSON.stringify({ account_id: null, run_immediately: true }),
          });
          toast(res.message || "已恢复自动轮换", res.triggered === false ? "info" : "ok");
          loadOverview();
        });
      } else if (act === "auto-split") {
        await withButtonBusy(btn, async () => {
          await api(`/api/groups/${gid}/auto-split`, { method: "POST" });
          toast("已均分 24 小时时段", "ok");
          loadOverview();
        });
      } else if (act === "monthly-split") {
        await withButtonBusy(btn, async () => {
          await api(`/api/groups/${gid}/strategy`, {
            method: "POST",
            body: JSON.stringify({ strategy: "monthly_split" }),
          });
          toast("已切换为按月均分", "ok");
          loadOverview();
        });
      } else if (act === "daily-rotate") {
        await withButtonBusy(btn, async () => {
          await api(`/api/groups/${gid}/strategy`, {
            method: "POST",
            body: JSON.stringify({ strategy: "round_robin_days" }),
          });
          toast("已切换为按天轮换", "ok");
          loadOverview();
        });
      } else if (act === "edit-group") {
        const g = state.overview.groups.find((x) => x.id === gid);
        if (g) openGroupModal(g);
      } else if (act === "del-group") {
        const g = state.overview?.groups.find((x) => x.id === gid);
        const ok = await confirmDialog({
          title: "删除轮换组",
          message: `确定删除轮换组「${g?.name || gid}」及其下属全部账号？此操作不可撤销。`,
          confirmText: "删除",
          danger: true,
        });
        if (!ok) return;
        await api(`/api/groups/${gid}`, { method: "DELETE" });
        toast("已删除", "ok");
        loadOverview();
      } else if (act === "test-cf") {
        await withButtonBusy(btn, async () => {
          const res = await api(`/api/groups/${gid}/test-cloudflare`, { method: "POST" });
          toast(res.detail, res.ok ? "ok" : "err");
        });
      } else if (act === "test-tg") {
        await withButtonBusy(btn, async () => {
          const res = await api(`/api/groups/${gid}/test-telegram`, { method: "POST" });
          toast(res.detail, res.ok ? "ok" : "err");
        });
      }
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // Delegated HTML5 drag-and-drop for group reordering
  (() => {
    const container = $("groups-container");
    const clearDragVisuals = () => {
      container.querySelectorAll(".group-block").forEach((el) => {
        el.draggable = false;
        el.classList.remove("is-dragging", "drag-over-top", "drag-over-bottom");
      });
    };

    container.addEventListener("pointerdown", (e) => {
      const handle = e.target.closest(".group-drag-handle");
      if (!handle) return;
      const card = handle.closest(".group-block");
      if (card) card.draggable = true;
    });

    container.addEventListener("pointerup", () => {
      if (state.draggingGroupId === null) clearDragVisuals();
    });

    container.addEventListener("dragstart", (e) => {
      const card = e.target.closest(".group-block");
      if (!card || !card.draggable) {
        e.preventDefault();
        return;
      }
      state.draggingGroupId = Number(card.dataset.gid);
      state.dragTarget = null;
      closeAllMenus(null);
      if (e.dataTransfer) {
        e.dataTransfer.effectAllowed = "move";
        e.dataTransfer.setData("text/plain", String(state.draggingGroupId));
      }
      requestAnimationFrame(() => card.classList.add("is-dragging"));
    });

    container.addEventListener("dragover", (e) => {
      if (state.draggingGroupId === null) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
      const target = e.target.closest(".group-block");
      if (!target || Number(target.dataset.gid) === state.draggingGroupId) {
        container.querySelectorAll(".drag-over-top, .drag-over-bottom").forEach((el) => {
          el.classList.remove("drag-over-top", "drag-over-bottom");
        });
        state.dragTarget = null;
        return;
      }
      const rect = target.getBoundingClientRect();
      const placeAfter = e.clientY - rect.top > rect.height / 2;
      container.querySelectorAll(".drag-over-top, .drag-over-bottom").forEach((el) => {
        if (el !== target) el.classList.remove("drag-over-top", "drag-over-bottom");
      });
      target.classList.toggle("drag-over-top", !placeAfter);
      target.classList.toggle("drag-over-bottom", placeAfter);
      state.dragTarget = { gid: Number(target.dataset.gid), placeAfter };
    });

    container.addEventListener("dragleave", (e) => {
      if (!e.relatedTarget || !container.contains(e.relatedTarget)) {
        container.querySelectorAll(".drag-over-top, .drag-over-bottom").forEach((el) => {
          el.classList.remove("drag-over-top", "drag-over-bottom");
        });
      }
    });

    container.addEventListener("drop", (e) => {
      if (state.draggingGroupId === null) return;
      e.preventDefault();
      const draggedId = state.draggingGroupId;
      const targetInfo = state.dragTarget;
      state.draggingGroupId = null;
      state.dragTarget = null;
      clearDragVisuals();

      if (!targetInfo || targetInfo.gid === draggedId || !state.overview?.groups) return;
      const ids = state.overview.groups.map((g) => g.id).filter((id) => id !== draggedId);
      const targetIdx = ids.indexOf(targetInfo.gid);
      if (targetIdx < 0) return;
      const insertIdx = targetInfo.placeAfter ? targetIdx + 1 : targetIdx;
      ids.splice(insertIdx, 0, draggedId);
      commitGroupOrder(ids);
    });

    container.addEventListener("dragend", () => {
      state.draggingGroupId = null;
      state.dragTarget = null;
      clearDragVisuals();
    });
  })();

  // ---------- Modals ----------
  function openModal(id) {
    const modal = $(id);
    modal.classList.remove("hidden");
    const body = modal.querySelector(".modal-body");
    if (body) body.scrollTop = 0;
    requestAnimationFrame(() => {
      const target = modal.querySelector(
        'input:not([type="hidden"]):not([type="checkbox"]):not([disabled]), textarea:not([disabled])'
      );
      if (target && target.offsetParent !== null) target.focus();
    });
  }
  function closeModal(id) {
    if (id === "modal-account") closeRegionMenu();
    $(id).classList.add("hidden");
  }

  function syncRRFields() {
    const mode = $("grp-schedule-mode").value;
    $("grp-rr-row").classList.toggle("hidden", mode !== "round_robin_days");
    $("grp-monthly-hint")?.classList.toggle("hidden", mode !== "monthly_split");
  }
  $("grp-schedule-mode").addEventListener("change", syncRRFields);

  function openGroupModal(group) {
    const reqId = ++state.groupSecretReqId;
    $("modal-group-title").textContent = group ? `编辑轮换组 · ${group.name}` : "新建轮换组";
    $("grp-id").value = group ? group.id : "";
    $("grp-name").value = group ? group.name : "";
    $("grp-timezone").value = group ? group.timezone : "Asia/Shanghai";
    $("grp-enabled").checked = group ? group.enabled : true;
    $("grp-schedule-mode").value = group ? group.schedule_mode : "time_rules";
    $("grp-rr-days").value = group ? group.round_robin_days : 1;
    const todayLocal = new Date();
    const todayStr = `${todayLocal.getFullYear()}-${String(todayLocal.getMonth() + 1).padStart(2, "0")}-${String(todayLocal.getDate()).padStart(2, "0")}`;
    $("grp-rr-anchor").value = group ? group.round_robin_anchor : todayStr;
    $("grp-threshold").value = group ? group.default_traffic_threshold_gb : 188;
    $("grp-interval").value = group ? group.check_interval_seconds : 60;
    $("grp-dns-grace").value = group ? group.dns_grace_seconds : 180;
    $("grp-verify-timeout").value = group ? group.verify_timeout_seconds : 600;
    $("grp-hc-port").value = group ? group.healthcheck_port : 0;

    $("grp-cf-enabled").checked = group ? group.cloudflare_enabled : false;
    $("grp-cf-disclosure").open = !!(group && group.cloudflare_enabled);
    if ($("grp-adv-disclosure")) $("grp-adv-disclosure").open = false;
    setTokenFieldState("grp-cf-token", "grp-cf-token-hint", "btn-clear-cf-token", {
      hasToken: Boolean(group?.has_cloudflare_api_token),
      value: "",
      loading: Boolean(group?.has_cloudflare_api_token),
    });
    $("grp-cf-zone").value = group ? group.cloudflare_zone_id : "";
    $("grp-cf-record").value = group ? group.cloudflare_record_id : "";
    $("grp-cf-name").value = group ? group.cloudflare_record_name : "";

    setTokenFieldState("grp-tg-token", "grp-tg-token-hint", "btn-clear-tg-token", {
      hasToken: Boolean(group?.has_telegram_bot_token),
      value: "",
      loading: Boolean(group?.has_telegram_bot_token),
    });
    $("grp-tg-chat").value = group ? group.telegram_chat_id : "";

    syncRRFields();
    openModal("modal-group");

    if (group) {
      api(`/api/groups/${group.id}/secrets`)
        .then((secrets) => {
          if (
            reqId !== state.groupSecretReqId ||
            $("modal-group").classList.contains("hidden") ||
            $("grp-id").value !== String(group.id)
          ) {
            return;
          }
          const applyPlain = (inputId, hintId, btnId, plain) => {
            const input = $(inputId);
            if (!input) return;
            const val = plain || "";
            if (input.dataset.dirty !== "1") {
              setTokenFieldState(inputId, hintId, btnId, {
                hasToken: Boolean(val),
                value: val,
                loading: false,
              });
            } else {
              input.dataset.loaded = "1";
              input.dataset.savedValue = val;
            }
          };
          applyPlain("grp-cf-token", "grp-cf-token-hint", "btn-clear-cf-token", secrets.cloudflare_api_token);
          applyPlain("grp-tg-token", "grp-tg-token-hint", "btn-clear-tg-token", secrets.telegram_bot_token);
        })
        .catch((err) => {
          if (reqId !== state.groupSecretReqId) return;
          if ($("grp-cf-token").dataset.dirty !== "1") {
            $("grp-cf-token-hint").textContent = group.has_cloudflare_api_token
              ? group.cloudflare_api_token_masked || "已配置"
              : "";
          }
          if ($("grp-tg-token").dataset.dirty !== "1") {
            $("grp-tg-token-hint").textContent = group.has_telegram_bot_token
              ? group.telegram_bot_token_masked || "已配置"
              : "";
          }
          toast(err.message, "err");
        });
    }
  }

  $("btn-new-group").addEventListener("click", () => openGroupModal(null));
  $("btn-refresh").addEventListener("click", () => loadOverview());
  $("btn-import-env").addEventListener("click", () => {
    $("imp-env-text").value = "";
    openModal("modal-import");
  });

  $("group-form").addEventListener(
    "invalid",
    (e) => {
      let el = e.target.closest("details");
      while (el) {
        el.open = true;
        el = el.parentElement?.closest("details");
      }
    },
    true
  );

  $("group-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = $("grp-id").value;
    const payload = {
      name: $("grp-name").value.trim(),
      timezone: $("grp-timezone").value.trim() || "Asia/Shanghai",
      enabled: $("grp-enabled").checked,
      schedule_mode: $("grp-schedule-mode").value,
      round_robin_days: Number($("grp-rr-days").value) || 1,
      round_robin_anchor: $("grp-rr-anchor").value || "2026-01-01",
      default_traffic_threshold_gb: Number($("grp-threshold").value) || 188,
      check_interval_seconds: Number($("grp-interval").value) || 60,
      dns_grace_seconds: Number($("grp-dns-grace").value) || 0,
      verify_timeout_seconds: Number($("grp-verify-timeout").value) || 600,
      healthcheck_port: Number($("grp-hc-port").value) || 0,
      cloudflare_enabled: $("grp-cf-enabled").checked,
      cloudflare_zone_id: $("grp-cf-zone").value.trim(),
      cloudflare_record_id: $("grp-cf-record").value.trim(),
      cloudflare_record_name: $("grp-cf-name").value.trim(),
      telegram_chat_id: $("grp-tg-chat").value.trim(),
    };
    const cfInput = $("grp-cf-token");
    const cfToken = cfInput.value.trim();
    if (cfInput.dataset.clear === "1") payload.cloudflare_api_token = "";
    else if (cfInput.dataset.loaded === "1" || !id || cfToken) payload.cloudflare_api_token = cfToken;

    const tgInput = $("grp-tg-token");
    const tgToken = tgInput.value.trim();
    if (tgInput.dataset.clear === "1") payload.telegram_bot_token = "";
    else if (tgInput.dataset.loaded === "1" || !id || tgToken) payload.telegram_bot_token = tgToken;

    const submitBtn = e.target.querySelector('button[type="submit"]');
    try {
      await withButtonBusy(submitBtn, async () => {
        await api(id ? `/api/groups/${id}` : "/api/groups", {
          method: id ? "PUT" : "POST",
          body: JSON.stringify(payload),
        });
      });
      toast("已保存", "ok");
      closeModal("modal-group");
      loadOverview();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // Account Modal
  const REGION_GROUPS = [
    {
      label: "亚太（含中国香港）",
      items: [
        { id: "cn-hongkong", note: "香港" },
        { id: "ap-southeast-1", note: "新加坡" },
        { id: "ap-northeast-1", note: "日本（东京）" },
        { id: "ap-northeast-2", note: "韩国（首尔）" },
        { id: "ap-southeast-3", note: "马来西亚（吉隆坡）" },
        { id: "ap-southeast-8", note: "马来西亚（柔佛）" },
        { id: "ap-southeast-5", note: "印度尼西亚（雅加达）" },
        { id: "ap-southeast-6", note: "菲律宾（马尼拉）" },
        { id: "ap-southeast-7", note: "泰国（曼谷）" },
      ],
    },
    {
      label: "中国内地",
      items: [
        { id: "cn-hangzhou", note: "华东1（杭州）" },
        { id: "cn-shanghai", note: "华东2（上海）" },
        { id: "cn-nanjing", note: "华东5（南京）" },
        { id: "cn-fuzhou", note: "华东6（福州）" },
        { id: "cn-wuhan-lr", note: "华中1（武汉）" },
        { id: "cn-qingdao", note: "华北1（青岛）" },
        { id: "cn-beijing", note: "华北2（北京）" },
        { id: "cn-zhangjiakou", note: "华北3（张家口）" },
        { id: "cn-huhehaote", note: "华北5（呼和浩特）" },
        { id: "cn-wulanchabu", note: "华北6（乌兰察布）" },
        { id: "cn-shenzhen", note: "华南1（深圳）" },
        { id: "cn-heyuan", note: "华南2（河源）" },
        { id: "cn-guangzhou", note: "华南3（广州）" },
        { id: "cn-chengdu", note: "西南1（成都）" },
      ],
    },
    {
      label: "美洲",
      items: [
        { id: "us-west-1", note: "美国（硅谷）" },
        { id: "us-east-1", note: "美国（弗吉尼亚）" },
        { id: "na-south-1", note: "墨西哥" },
        { id: "sa-east-1", note: "巴西（圣保罗）" },
      ],
    },
    {
      label: "欧洲",
      items: [
        { id: "eu-central-1", note: "德国（法兰克福）" },
        { id: "eu-west-1", note: "英国（伦敦）" },
        { id: "eu-west-2", note: "法国（巴黎）" },
        { id: "eu-west-3", note: "荷兰（阿姆斯特丹）" },
      ],
    },
    {
      label: "中东",
      items: [
        { id: "me-east-1", note: "阿联酋（迪拜）" },
        { id: "me-central-1", note: "沙特（利雅得）" },
      ],
    },
  ];

  let regionMenuMouseDownInside = false;

  function renderRegionMenu(filterText) {
    const menu = $("acc-region-menu");
    const input = $("acc-region");
    if (!menu || !input) return;

    const q = (filterText || "").trim().toLowerCase();
    const currentVal = input.value.trim();
    const blocks = [];

    for (const grp of REGION_GROUPS) {
      const matched = q
        ? grp.items.filter(
            (item) =>
              item.id.toLowerCase().includes(q) ||
              item.note.toLowerCase().includes(q) ||
              grp.label.toLowerCase().includes(q)
          )
        : grp.items;
      if (!matched.length) continue;

      const optsHtml = matched
        .map((item) => {
          const sel = item.id === currentVal;
          return `<button type="button" class="combobox-option${sel ? " is-selected" : ""}" role="option" aria-selected="${sel}" data-region-id="${esc(item.id)}"><span class="combobox-opt-id">${esc(item.id)}</span><span class="combobox-opt-right"><span class="combobox-opt-note">${esc(item.note)}</span>${sel ? `<span class="combobox-opt-check" aria-hidden="true">${ICONS.check}</span>` : ""}</span></button>`;
        })
        .join("");

      blocks.push(
        `<div class="combobox-group"><div class="combobox-group-label">${esc(grp.label)}</div>${optsHtml}</div>`
      );
    }

    if (!blocks.length && q) {
      blocks.push(
        `<div class="combobox-custom">将直接使用自定义地域 <code class="mono">${esc(input.value.trim())}</code></div>`
      );
    }
    menu.innerHTML = blocks.join("");
  }

  function positionRegionMenu() {
    const menu = $("acc-region-menu");
    const input = $("acc-region");
    if (!menu || !input || menu.classList.contains("hidden")) return;

    const rect = input.getBoundingClientRect();
    const width = Math.min(Math.max(rect.width, 260), window.innerWidth - 16);
    const left = Math.min(Math.max(8, rect.left), Math.max(8, window.innerWidth - width - 8));
    const spaceBelow = Math.max(0, window.innerHeight - rect.bottom - 10);
    const spaceAbove = Math.max(0, rect.top - 10);
    const openUpward = spaceBelow < 200 && spaceAbove > spaceBelow;
    const maxHeight = Math.min(280, Math.max(120, openUpward ? spaceAbove : spaceBelow));

    menu.style.width = `${width}px`;
    menu.style.left = `${left}px`;
    menu.style.maxHeight = `${maxHeight}px`;

    if (openUpward) {
      const menuHeight = Math.min(menu.scrollHeight || maxHeight, maxHeight);
      menu.style.top = `${Math.max(8, rect.top - menuHeight - 5)}px`;
    } else {
      menu.style.top = `${rect.bottom + 5}px`;
    }
  }

  function closeRegionMenu() {
    const menu = $("acc-region-menu");
    const combo = $("acc-region-combo");
    const input = $("acc-region");
    if (menu) menu.classList.add("hidden");
    if (combo) combo.classList.remove("is-open");
    if (input) input.setAttribute("aria-expanded", "false");
  }

  function openRegionMenu(showAll = false) {
    const menu = $("acc-region-menu");
    const combo = $("acc-region-combo");
    const input = $("acc-region");
    if (!menu || !combo || !input) return;

    renderRegionMenu(showAll ? "" : input.value);
    menu.classList.remove("hidden");
    combo.classList.add("is-open");
    input.setAttribute("aria-expanded", "true");
    positionRegionMenu();

    if (showAll) {
      const selected = menu.querySelector(".combobox-option.is-selected");
      if (selected) selected.scrollIntoView({ block: "nearest" });
    }
  }

  function selectRegion(regionId) {
    const input = $("acc-region");
    if (!input) return;
    input.value = regionId;
    closeRegionMenu();
  }

  (() => {
    const input = $("acc-region");
    const toggle = $("acc-region-toggle");
    const menu = $("acc-region-menu");
    if (!input || !toggle || !menu) return;

    input.addEventListener("focus", () => openRegionMenu(true));
    input.addEventListener("click", () => {
      if (menu.classList.contains("hidden")) openRegionMenu(true);
    });
    input.addEventListener("input", () => openRegionMenu(false));
    input.addEventListener("blur", () => {
      if (regionMenuMouseDownInside) return;
      closeRegionMenu();
    });

    input.addEventListener("keydown", (e) => {
      const isOpen = !menu.classList.contains("hidden");
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        if (!isOpen) {
          openRegionMenu(true);
          return;
        }
        const opts = Array.from(menu.querySelectorAll(".combobox-option"));
        if (!opts.length) return;
        const curIdx = opts.findIndex((el) => el.classList.contains("is-active"));
        const fallbackIdx = opts.findIndex((el) => el.classList.contains("is-selected"));
        let nextIdx;
        if (curIdx >= 0) {
          nextIdx = e.key === "ArrowDown" ? (curIdx + 1) % opts.length : (curIdx - 1 + opts.length) % opts.length;
        } else if (fallbackIdx >= 0) {
          nextIdx = fallbackIdx;
        } else {
          nextIdx = e.key === "ArrowDown" ? 0 : opts.length - 1;
        }
        opts.forEach((el) => el.classList.remove("is-active"));
        opts[nextIdx].classList.add("is-active");
        opts[nextIdx].scrollIntoView({ block: "nearest" });
      } else if (e.key === "Enter" && isOpen) {
        const active = menu.querySelector(".combobox-option.is-active");
        if (active) {
          e.preventDefault();
          selectRegion(active.dataset.regionId || "");
        }
      } else if (e.key === "Escape" && isOpen) {
        e.preventDefault();
        e.stopPropagation();
        closeRegionMenu();
      }
    });

    toggle.addEventListener("mousedown", (e) => {
      e.preventDefault();
      if (menu.classList.contains("hidden")) {
        input.focus();
        openRegionMenu(true);
      } else {
        closeRegionMenu();
      }
    });

    menu.addEventListener("mousedown", (e) => {
      regionMenuMouseDownInside = true;
      const opt = e.target.closest(".combobox-option");
      if (opt) {
        e.preventDefault();
        selectRegion(opt.dataset.regionId || "");
      }
    });

    window.addEventListener("mouseup", () => {
      regionMenuMouseDownInside = false;
    });

    document.addEventListener("mousedown", (e) => {
      if (menu.classList.contains("hidden")) return;
      if (e.target.closest("#acc-region-combo") || e.target.closest("#acc-region-menu")) return;
      closeRegionMenu();
    });

    window.addEventListener("resize", () => positionRegionMenu());
    $("modal-account")?.querySelector(".modal-body")?.addEventListener("scroll", () => {
      positionRegionMenu();
    });
  })();

  function addScheduleRow(rule = {}) {
    const row = document.createElement("div");
    row.className = "sched-row";
    const selected = expandWeekdays(rule.weekdays);
    const days = [["1","一"],["2","二"],["3","三"],["4","四"],["5","五"],["6","六"],["7","日"]];
    row.innerHTML = `
      <div class="sched-grid">
        <div class="field"><label>名称</label><input type="text" class="sc-name" value="${esc(rule.name || "")}" /></div>
        <div class="field"><label>开始</label><input type="text" class="sc-start mono" placeholder="00:00" value="${esc(rule.start_time || "00:00")}" /></div>
        <div class="field"><label>结束</label><input type="text" class="sc-end mono" placeholder="24:00" value="${esc(rule.end_time || "12:00")}" /></div>
        <div class="field"><label>日期</label><input type="text" class="sc-dom mono" placeholder="* / odd / even / 1-15" value="${esc(rule.days_of_month || "*")}" /></div>
        <button type="button" class="icon-pill icon-pill-sm sc-remove" aria-label="删除时段">&times;</button>
      </div>
      <div class="weekday-strip">
        ${days.map(([v, t]) => `<label class="day-btn"><input type="checkbox" class="sc-wd" value="${v}" ${selected.has(v) ? "checked" : ""}/><span>周${t}</span></label>`).join("")}
      </div>`;
    row.querySelector(".sc-remove").addEventListener("click", () => row.remove());
    $("schedule-rows").appendChild(row);
  }

  $("btn-add-schedule-row").addEventListener("click", () => addScheduleRow());

  $("acc-sk").addEventListener("input", () => {
    $("acc-sk").dataset.dirty = "1";
  });

  function openAccountModal(groupId, account) {
    const reqId = ++state.accountSecretReqId;
    $("modal-account-title").textContent = account ? account.label : "添加账号";
    $("acc-id").value = account ? account.id : "";
    $("acc-group-id").value = groupId;
    $("acc-label").value = account ? account.label : "";
    const g = state.overview?.groups.find((x) => x.id === groupId);
    $("acc-priority").value = account ? account.priority : (g?.accounts.length || 0) + 1;
    $("acc-enabled").checked = account ? account.enabled : true;
    $("acc-ak").value = account ? account.access_key_id : "";
    const skInput = $("acc-sk");
    delete skInput.dataset.dirty;
    skInput.value = "";
    skInput.required = !account;
    skInput.placeholder = account ? "留空则保持原值" : "";
    skInput.dataset.loaded = account ? "0" : "1";
    $("acc-sk-hint").textContent = account?.has_access_key_secret ? "加载中..." : "";
    $("acc-region").value = (account && account.region_id) ? account.region_id : "";
    closeRegionMenu();
    $("acc-instance").value = account ? account.instance_id : "";
    $("acc-threshold").value = account?.traffic_threshold_gb ?? "";

    $("schedule-rows").innerHTML = "";
    const rules = account
      ? (account.schedules || [])
      : [{ start_time: "00:00", end_time: "12:00", weekdays: "1,2,3,4,5,6,7", days_of_month: "*" }];
    rules.forEach((r) => addScheduleRow(r));
    openModal("modal-account");

    if (account) {
      api(`/api/accounts/${account.id}/secrets`)
        .then((secrets) => {
          if (
            reqId !== state.accountSecretReqId ||
            $("modal-account").classList.contains("hidden") ||
            $("acc-id").value !== String(account.id)
          ) {
            return;
          }
          if (skInput.dataset.dirty !== "1") {
            skInput.value = secrets.access_key_secret || "";
          }
          skInput.dataset.loaded = "1";
          $("acc-sk-hint").textContent = "";
        })
        .catch((err) => {
          if (reqId !== state.accountSecretReqId) return;
          if (skInput.dataset.dirty !== "1") {
            $("acc-sk-hint").textContent = account.has_access_key_secret
              ? account.access_key_secret_masked || ""
              : "";
          }
          toast(err.message, "err");
        });
    }
  }

  $("account-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = $("acc-id").value;
    const gid = $("acc-group-id").value;
    const timeRe = /^(?:([01]?\d|2[0-3]):[0-5]\d|24:00)$/;
    const schedules = [];
    for (const [idx, row] of Array.from(document.querySelectorAll("#schedule-rows .sched-row")).entries()) {
      const startInput = row.querySelector(".sc-start");
      const endInput = row.querySelector(".sc-end");
      const startTime = startInput.value.trim() || "00:00";
      const endTime = endInput.value.trim() || "24:00";
      if (!timeRe.test(startTime) || !timeRe.test(endTime)) {
        toast("时间格式应为 HH:MM（如 08:00 或 24:00）", "err");
        (!timeRe.test(startTime) ? startInput : endInput).focus();
        return;
      }
      const wds = Array.from(row.querySelectorAll(".sc-wd:checked")).map((c) => c.value);
      schedules.push({
        name: row.querySelector(".sc-name").value.trim(),
        start_time: startTime,
        end_time: endTime,
        weekdays: wds.length ? wds.join(",") : "1,2,3,4,5,6,7",
        days_of_month: row.querySelector(".sc-dom").value.trim() || "*",
        priority: idx + 1,
      });
    }

    const regionId = $("acc-region").value.trim().split(/\s+/)[0] || "";
    if (!regionId) {
      toast("请选择或输入地域 ID", "err");
      $("acc-region").focus();
      return;
    }

    const thRaw = $("acc-threshold").value.trim();
    const payload = {
      label: $("acc-label").value.trim(),
      priority: Number($("acc-priority").value) || 1,
      enabled: $("acc-enabled").checked,
      access_key_id: $("acc-ak").value.trim(),
      region_id: regionId,
      instance_id: $("acc-instance").value.trim(),
      traffic_threshold_gb: thRaw ? Number(thRaw) : null,
      schedules,
    };
    const sk = $("acc-sk").value.trim();
    if (sk) payload.access_key_secret = sk;

    const submitBtn = e.target.querySelector('button[type="submit"]');
    try {
      await withButtonBusy(submitBtn, async () => {
        await api(id ? `/api/accounts/${id}` : `/api/groups/${gid}/accounts`, {
          method: id ? "PUT" : "POST",
          body: JSON.stringify(payload),
        });
      });
      toast("已保存", "ok");
      closeModal("modal-account");
      loadOverview();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("import-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const submitBtn = e.target.querySelector('button[type="submit"]');
    try {
      await withButtonBusy(submitBtn, async () => {
        await api("/api/groups/import-env", {
          method: "POST",
          body: JSON.stringify({
            group_name: $("imp-group-name").value.trim(),
            env_text: $("imp-env-text").value,
          }),
        });
      });
      toast("导入完成", "ok");
      closeModal("modal-import");
      loadOverview();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // ---------- Logs & Events ----------
  function setLogMode(mode) {
    state.logMode = mode;
    const isRaw = mode === "raw";
    $("subtab-events-btn").classList.toggle("active", !isRaw);
    $("subtab-rawlogs-btn").classList.toggle("active", isRaw);
    $("subtab-events-btn").setAttribute("aria-selected", String(!isRaw));
    $("subtab-rawlogs-btn").setAttribute("aria-selected", String(isRaw));
    $("events-view").classList.toggle("hidden", isRaw);
    $("rawlogs-view").classList.toggle("hidden", !isRaw);
    $("log-search-wrap").classList.toggle("hidden", !isRaw);
    $("btn-download-log").classList.toggle("hidden", !isRaw);
    loadLogsView();
  }

  $("subtab-events-btn").addEventListener("click", () => setLogMode("events"));
  $("subtab-rawlogs-btn").addEventListener("click", () => setLogMode("raw"));
  $("log-level-select").addEventListener("change", () => loadLogsView(false));
  $("btn-refresh-logs-view").addEventListener("click", () => loadLogsView(false));
  $("log-search-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      loadLogsView(false);
    }
  });
  $("log-search-input").addEventListener("search", () => loadLogsView(false));

  function hasSelectionInLogs() {
    const sel = window.getSelection?.();
    if (!sel || !sel.toString()) return false;
    const tabLogs = $("tab-logs");
    if (!tabLogs) return false;
    return Boolean(
      (sel.anchorNode && tabLogs.contains(sel.anchorNode)) ||
      (sel.focusNode && tabLogs.contains(sel.focusNode))
    );
  }

  async function loadLogsView(isAutoPoll = false) {
    const autoPoll = isAutoPoll === true;
    if (autoPoll && hasSelectionInLogs()) return;
    const refreshBtn = !autoPoll ? $("btn-refresh-logs-view") : null;
    refreshBtn?.classList.add("is-spinning");
    const level = $("log-level-select").value;
    try {
      if (state.logMode === "events") {
        const events = await api(`/api/events?level=${encodeURIComponent(level)}&limit=100`);
        if (autoPoll && hasSelectionInLogs()) return;
        const box = $("events-list");
        if (!events.length) {
          box.innerHTML = `<div class="empty-block">暂无事件</div>`;
          return;
        }
        box.innerHTML = events
          .map((ev) => {
            const isErr = ev.level === "ERROR";
            const isWarn = ev.level === "WARNING";
            const dotCls = isErr ? "dot-red" : isWarn ? "dot-orange" : "dot-green";
            const detailCls = isErr ? "error" : isWarn ? "warn" : "";
            return `
            <div class="event-row">
              <span class="event-dot-col" aria-hidden="true"><span class="dot ${dotCls}"></span></span>
              <div class="event-content">
                <div class="event-top">
                  <span class="event-summary">${esc(ev.summary)}</span>
                  ${ev.group_name ? `<span class="event-group">${esc(ev.group_name)}</span>` : ""}
                  <span class="event-time">${esc(formatTimeShort(ev.created_at))}</span>
                </div>
                ${ev.detail ? `<div class="event-detail ${detailCls}">${esc(ev.detail)}</div>` : ""}
              </div>
            </div>`;
          })
          .join("");
      } else {
        const q = $("log-search-input").value.trim();
        const data = await api(
          `/api/logs?level=${encodeURIComponent(level)}&search=${encodeURIComponent(q)}&limit=400`
        );
        if (autoPoll && hasSelectionInLogs()) return;
        const maxLog = (data.stats?.max_bytes_per_file || 0) * ((data.stats?.backup_count || 0) + 1);
        $("log-disk-badge").textContent = `${formatBytes(data.stats?.total_bytes || 0)} / ${formatBytes(maxLog)}`;
        const box = $("rawlogs-box");
        const wasNearBottom = !autoPoll || (box.scrollHeight - box.scrollTop - box.clientHeight < 48);
        const lines = (data.entries || []).map((r) => `${r.ts} [${r.level}] ${r.logger}: ${r.message}`);
        box.textContent = lines.length ? lines.join("\n") : "暂无日志";
        if (wasNearBottom) box.scrollTop = box.scrollHeight;
      }
    } catch (err) {
      if (!autoPoll) toast(err.message, "err");
    } finally {
      refreshBtn?.classList.remove("is-spinning");
    }
  }

  $("btn-clear-logs-view").addEventListener("click", async () => {
    try {
      if (state.logMode === "events") {
        const ok = await confirmDialog({
          title: "清空事件记录",
          message: "确定清空所有历史事件记录？",
          confirmText: "清空",
          danger: true,
        });
        if (!ok) return;
        await api("/api/events", { method: "DELETE" });
        toast("已清空", "ok");
      } else {
        const ok = await confirmDialog({
          title: "清空磁盘日志",
          message: "确定清空所有磁盘运行日志文件？",
          confirmText: "清空",
          danger: true,
        });
        if (!ok) return;
        const res = await api("/api/logs", { method: "DELETE" });
        toast(`已释放 ${formatBytes(res.freed_bytes)}`, "ok");
      }
      loadLogsView(false);
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // ---------- Settings, Templates & Updater ----------
  async function loadSettings() {
    try {
      const [settings, secrets, upd, templates, groups] = await Promise.all([
        api("/api/settings"),
        api("/api/settings/secrets"),
        api("/api/updater/status"),
        api("/api/templates"),
        api("/api/groups"),
      ]);
      setTokenFieldState("set-tg-token", "set-tg-token-hint", "btn-clear-global-tg-token", {
        hasToken: Boolean(settings.has_global_telegram_bot_token),
        value: secrets.global_telegram_bot_token || "",
        loading: false,
      });
      $("set-tg-chat-id").value = settings.global_telegram_chat_id || "";
      $("set-event-retention").value = settings.event_retention_count || 2000;
      $("pwd-new-user").value = settings.admin_username || "admin";
      if ($("sidebar-username")) {
        $("sidebar-username").textContent = settings.admin_username || "admin";
      }

      state.tplGroups = groups || [];
      renderTemplateGroupSelector();
      state.templates = templates || [];
      renderTemplateSelector();
      renderUpdater(upd);
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function renderTemplateGroupSelector() {
    const sel = $("tpl-group-select");
    if (!sel) return;
    const prev = sel.value;
    const groups = state.tplGroups || [];
    const hasPrev =
      prev === ""
        ? sel.options.length > 0
        : groups.some((g) => String(g.id) === prev);

    let selectedVal;
    if (hasPrev) {
      selectedVal = prev;
    } else if (groups.length) {
      const preferred = groups.find((g) => g.enabled) || groups[0];
      selectedVal = String(preferred.id);
    } else {
      selectedVal = "";
    }

    const groupOpts = groups
      .map(
        (g) =>
          `<option value="${esc(g.id)}" ${
            String(g.id) === selectedVal ? "selected" : ""
          }>实时：${esc(g.name)}</option>`
      )
      .join("");
    const sampleOpt = `<option value="" ${
      selectedVal === "" ? "selected" : ""
    }>示例数据</option>`;
    sel.innerHTML = groupOpts + sampleOpt;
  }

  function selectedTemplateGroupId() {
    const val = $("tpl-group-select")?.value ?? "";
    return val ? Number(val) : null;
  }

  function renderTemplateSelector(keepKey) {
    const sel = $("tpl-select");
    const current = keepKey || sel.value || state.templates[0]?.key || "";
    sel.innerHTML = state.templates
      .map(
        (t) =>
          `<option value="${esc(t.key)}" ${t.key === current ? "selected" : ""}>${esc(t.label)}${
            t.customized ? " · 已自定义" : ""
          }</option>`
      )
      .join("");
    showSelectedTemplate();
  }

  function showSelectedTemplate() {
    const key = $("tpl-select").value;
    const item = state.templates.find((t) => t.key === key);
    if (!item) return;
    $("tpl-content").value = item.content || "";
    $("tpl-vars").innerHTML = (item.variables || [])
      .map((v) => `<button type="button" class="var-chip" data-var="{${esc(v)}}">{${esc(v)}}</button>`)
      .join("");
    previewTemplate(true);
  }

  $("tpl-select").addEventListener("change", showSelectedTemplate);
  $("tpl-group-select").addEventListener("change", () => previewTemplate(false));

  $("tpl-vars").addEventListener("click", (e) => {
    const chip = e.target.closest(".var-chip");
    if (!chip) return;
    const ta = $("tpl-content");
    const token = chip.dataset.var;
    const start = ta.selectionStart ?? ta.value.length;
    const end = ta.selectionEnd ?? ta.value.length;
    ta.value = ta.value.slice(0, start) + token + ta.value.slice(end);
    ta.focus();
    ta.selectionStart = ta.selectionEnd = start + token.length;
  });

  $("tpl-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const key = $("tpl-select").value;
    if (!key) return;
    try {
      state.templates = await api("/api/templates", {
        method: "PUT",
        body: JSON.stringify({ templates: { [key]: $("tpl-content").value } }),
      });
      renderTemplateSelector(key);
      toast("模板已保存", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btn-tpl-reset").addEventListener("click", async () => {
    const key = $("tpl-select").value;
    if (!key) return;
    try {
      state.templates = await api("/api/templates/reset", {
        method: "POST",
        body: JSON.stringify({ key }),
      });
      renderTemplateSelector(key);
      toast("已恢复默认模板", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  function renderTelegramSafeHtml(raw) {
    let safe = esc(raw || "");
    for (const tag of ["b", "i", "code", "u", "s"]) {
      const re = new RegExp(`&lt;${tag}&gt;([\\s\\S]*?)&lt;/${tag}&gt;`, "g");
      safe = safe.replace(re, `<${tag}>$1</${tag}>`);
    }
    return safe;
  }

  async function previewTemplate(silent = false) {
    try {
      const res = await api("/api/templates/preview", {
        method: "POST",
        body: JSON.stringify({
          content: $("tpl-content").value,
          send: false,
          group_id: selectedTemplateGroupId(),
          fetch_bills: true,
        }),
      });
      const box = $("tpl-preview-box");
      box.innerHTML = renderTelegramSafeHtml(res.rendered || "");
      box.classList.remove("hidden");
      $("tpl-preview-placeholder")?.classList.add("hidden");
    } catch (err) {
      if (!silent) toast(err.message, "err");
    }
  }

  $("btn-tpl-preview").addEventListener("click", () => previewTemplate(false));

  $("btn-tpl-send").addEventListener("click", async () => {
    const btn = $("btn-tpl-send");
    btn.disabled = true;
    try {
      const res = await api("/api/templates/preview", {
        method: "POST",
        body: JSON.stringify({
          content: $("tpl-content").value,
          send: true,
          group_id: selectedTemplateGroupId(),
          fetch_bills: true,
        }),
      });
      if (res.rendered) {
        const box = $("tpl-preview-box");
        box.innerHTML = renderTelegramSafeHtml(res.rendered);
        box.classList.remove("hidden");
        $("tpl-preview-placeholder")?.classList.add("hidden");
      }
      toast(res.detail || (res.ok ? "已发送" : "发送失败"), res.ok ? "ok" : "err");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  function renderUpdater(upd) {
    $("upd-current").textContent = `v${upd.current_version}`;
    const st = $("upd-status-text");
    const applyBtn = $("btn-apply-update");
    st.classList.remove("is-error");
    if (upd.can_self_update === false) {
      applyBtn.disabled = true;
      applyBtn.title = "Docker 环境请使用 docker compose 更新";
    } else {
      applyBtn.disabled = false;
      applyBtn.title = "";
    }
    if (upd.last_error) {
      st.textContent = "检查失败";
      st.title = upd.last_error;
      st.classList.add("is-error");
    } else if (upd.has_update && upd.latest_version) {
      st.textContent = `→ ${upd.latest_version}`;
      st.title = upd.release_notes || "";
    } else if (upd.checked_at) {
      st.textContent = "已是最新";
      st.title = "";
    } else if (upd.can_self_update === false) {
      st.textContent = "Docker 模式";
      st.title = "Docker 环境请使用 docker compose 更新";
    } else {
      st.textContent = "";
      st.title = "";
    }
  }

  $("btn-check-update").addEventListener("click", async () => {
    const btn = $("btn-check-update");
    btn.disabled = true;
    try {
      const upd = await api("/api/updater/check", { method: "POST" });
      renderUpdater(upd);
      if (upd.last_error) toast(upd.last_error, "err");
      else if (upd.has_update) toast(`发现新版本 ${upd.latest_version}`, "ok");
      else toast("当前已是最新", "ok");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  $("btn-apply-update").addEventListener("click", async () => {
    const ok = await confirmDialog({
      title: "应用更新",
      message: "将拉取最新版本并自动重启服务，期间面板会短暂断开。",
      confirmText: "立即更新",
      danger: false,
    });
    if (!ok) return;
    const btn = $("btn-apply-update");
    btn.disabled = true;
    try {
      const res = await api("/api/updater/apply", { method: "POST" });
      toast(res.message, res.ok ? "ok" : "err");
      if (res.ok && res.restarting) setTimeout(() => location.reload(), 4500);
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  $("tg-settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const submitBtn = e.target.querySelector('button[type="submit"]');
    const payload = {
      global_telegram_chat_id: $("set-tg-chat-id").value.trim(),
    };
    const tokInput = $("set-tg-token");
    const tok = tokInput.value.trim();
    if (tokInput.dataset.clear === "1") payload.global_telegram_bot_token = "";
    else if (tokInput.dataset.loaded === "1" || tok) payload.global_telegram_bot_token = tok;
    try {
      await withButtonBusy(submitBtn, async () => {
        await api("/api/settings", { method: "PUT", body: JSON.stringify(payload) });
      });
      toast("已保存", "ok");
      loadSettings();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("retention-settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const submitBtn = e.target.querySelector('button[type="submit"]');
    const count = Number($("set-event-retention").value) || 2000;
    try {
      await withButtonBusy(submitBtn, async () => {
        await api("/api/settings", {
          method: "PUT",
          body: JSON.stringify({ event_retention_count: count }),
        });
      });
      toast("已保存", "ok");
      loadSettings();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btn-test-global-tg").addEventListener("click", async () => {
    const btn = $("btn-test-global-tg");
    try {
      await withButtonBusy(btn, async () => {
        const res = await api("/api/settings/test-telegram", { method: "POST" });
        toast(res.detail, res.ok ? "ok" : "err");
      });
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("password-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const submitBtn = e.target.querySelector('button[type="submit"]');
    try {
      const res = await withButtonBusy(submitBtn, () =>
        api("/api/auth/change-password", {
          method: "POST",
          body: JSON.stringify({
            current_password: $("pwd-current").value,
            new_username: $("pwd-new-user").value.trim() || null,
            new_password: $("pwd-new-pass").value,
          }),
        })
      );
      if (res.username && $("sidebar-username")) {
        $("sidebar-username").textContent = res.username;
      }
      $("pwd-current").value = "";
      $("pwd-new-pass").value = "";
      toast("密码已更新", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  boot();
})();
