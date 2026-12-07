/* CDT Panel — Tactile Minimalist Frontend Controller */
(() => {
  const ICONS = {
    sun: `<svg class="ico" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>`,
    moon: `<svg class="ico" viewBox="0 0 24 24"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></svg>`,
    refresh: `<svg class="ico" viewBox="0 0 24 24"><path d="M21 12a9 9 0 0 0-9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M3 12a9 9 0 0 0 9 9 9.75 9.75 0 0 0 6.74-2.74L21 16"/><path d="M16 16h5v5"/></svg>`,
    more: `<svg class="ico" viewBox="0 0 24 24"><circle cx="5" cy="12" r="1.2" fill="currentColor" stroke="none"/><circle cx="12" cy="12" r="1.2" fill="currentColor" stroke="none"/><circle cx="19" cy="12" r="1.2" fill="currentColor" stroke="none"/></svg>`,
    x: `<svg class="ico" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg>`,
  };

  const state = {
    overview: null,
    activeTab: "groups",
    logMode: "events",
    pollTimer: null,
    fastPollTimer: null,
    pendingChecks: new Set(),
  };

  const $ = (id) => document.getElementById(id);

  // Hydrate static SVG icon buttons
  document.querySelectorAll("[data-icon]").forEach((el) => {
    const svg = ICONS[el.dataset.icon];
    if (svg) el.innerHTML = svg;
  });

  // ---------- Theme ----------
  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("cdt_theme", theme);
    $("btn-theme").innerHTML = theme === "light" ? ICONS.moon : ICONS.sun;
  }
  applyTheme(localStorage.getItem("cdt_theme") || "dark");
  $("btn-theme").addEventListener("click", () => {
    applyTheme(document.documentElement.dataset.theme === "light" ? "dark" : "light");
  });

  // ---------- Helpers ----------
  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function toast(msg, kind = "info") {
    const dotClass = kind === "ok" ? "dot-green" : kind === "err" ? "dot-red" : "dot-amber";
    const el = document.createElement("div");
    el.className = "toast";
    el.innerHTML = `<span class="dot ${dotClass}"></span><span>${esc(msg)}</span>`;
    $("toast-container").appendChild(el);
    setTimeout(() => el.remove(), 3600);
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

  function formatRelativeTime(iso) {
    if (!iso) return "";
    const ts = Date.parse(iso);
    if (Number.isNaN(ts)) return formatTimeShort(iso);
    const diffSec = Math.round((Date.now() - ts) / 1000);
    if (diffSec < 15) return "刚刚";
    if (diffSec < 60) return `${diffSec} 秒前`;
    const mins = Math.floor(diffSec / 60);
    if (mins < 60) return `${mins} 分钟前`;
    const hrs = Math.floor(mins / 60);
    if (hrs < 24) return `${hrs} 小时前`;
    const days = Math.floor(hrs / 24);
    return `${days} 天前`;
  }

  // ---------- Dynamic Favicon & Document Title ----------
  function updatePageStatus(data) {
    const groups = data.groups || [];
    let level = "ok";
    let breakerCount = 0;
    let warnCount = 0;

    for (const g of groups) {
      if (!g.enabled) continue;
      const mode = g.runtime_state?.mode;
      if (mode === "circuit_breaker" || mode === "circuit_breaker_pending") {
        level = "err";
        breakerCount++;
      } else if (mode === "failover" || g.accounts.some((a) => a.last_error)) {
        if (level !== "err") level = "warn";
        warnCount++;
      }
    }

    const colorMap = { ok: "%2330c46c", warn: "%23e5a00d", err: "%23e5534b" };
    const fill = groups.length ? colorMap[level] : "%238a8a98";
    $("favicon").href = `data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Ccircle cx='8' cy='8' r='5' fill='${fill}'/%3E%3C/svg%3E`;

    if (breakerCount > 0) document.title = `[熔断 ${breakerCount}] CDT Panel`;
    else if (warnCount > 0) document.title = `[告警] CDT Panel`;
    else document.title = "CDT Panel";
  }

  // ---------- In-Panel Confirm Dialog ----------
  let confirmResolve = null;

  function confirmDialog({ title, body, okText = "确定", danger = false }) {
    return new Promise((resolve) => {
      confirmResolve = resolve;
      $("confirm-title").textContent = title;
      $("confirm-body").textContent = body || "";
      $("confirm-body").classList.toggle("hidden", !body);
      const okBtn = $("confirm-ok");
      okBtn.textContent = okText;
      okBtn.className = `btn btn-sm ${danger ? "btn-danger" : "btn-primary"}`;
      openModal("modal-confirm");
      okBtn.focus();
    });
  }

  function finishConfirm(answer) {
    closeModal("modal-confirm");
    if (confirmResolve) {
      const fn = confirmResolve;
      confirmResolve = null;
      fn(answer);
    }
  }

  $("confirm-ok").addEventListener("click", () => finishConfirm(true));
  $("confirm-cancel").addEventListener("click", () => finishConfirm(false));
  $("confirm-backdrop").addEventListener("click", () => finishConfirm(false));

  // ---------- API ----------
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
    if (!res.ok) throw new Error(data.detail || data.message || `HTTP ${res.status}`);
    return data;
  }

  function closeAllMenus(except) {
    document.querySelectorAll("details.menu[open]").forEach((m) => {
      if (m !== except) m.removeAttribute("open");
    });
  }

  document.addEventListener("click", (e) => {
    const closeBtn = e.target.closest("[data-close]");
    if (closeBtn) closeModal(closeBtn.dataset.close);
    closeAllMenus(e.target.closest("details.menu"));
  });

  // ---------- Keyboard Shortcuts ----------
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (!$("modal-confirm").classList.contains("hidden")) {
        finishConfirm(false);
        return;
      }
      document.querySelectorAll(".modal:not(.hidden)").forEach((m) => m.classList.add("hidden"));
      closeAllMenus(null);
      return;
    }

    // Ignore shortcuts when typing, holding modifiers, logged out, or modal open
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if ($("app-shell").classList.contains("hidden")) return;
    if (document.querySelector(".modal:not(.hidden)")) return;
    const tag = (e.target.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || e.target.isContentEditable) return;

    if (e.key === "1") switchTab("groups");
    else if (e.key === "2") switchTab("logs");
    else if (e.key === "3") switchTab("settings");
    else if (e.key.toLowerCase() === "n" && state.activeTab === "groups") {
      e.preventDefault();
      openGroupModal(null);
    } else if (e.key.toLowerCase() === "r") {
      e.preventDefault();
      if (state.activeTab === "groups") loadOverview();
      else if (state.activeTab === "logs") loadLogsView();
      else if (state.activeTab === "settings") loadSettings();
    }
  });

  // ---------- Auth ----------
  function showAuth(needsSetup) {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
    $("app-shell").classList.add("hidden");
    $("auth-screen").classList.remove("hidden");
    $("auth-confirm-wrap").classList.toggle("hidden", !needsSetup);
    $("auth-heading").textContent = needsSetup ? "初始化 CDT Panel" : "CDT Panel";
    $("auth-submit-btn").textContent = needsSetup ? "创建管理员" : "登录";
    $("auth-form").dataset.mode = needsSetup ? "setup" : "login";
  }

  async function boot() {
    try {
      const auth = await api("/api/auth/status");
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
        if (state.activeTab === "groups") loadOverview(true);
        else if (state.activeTab === "logs") loadLogsView();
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
      enterApp();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btn-logout").addEventListener("click", async () => {
    await api("/api/auth/logout", { method: "POST" });
    showAuth(false);
  });

  // ---------- Tabs ----------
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
    if (tab === "groups") loadOverview();
    if (tab === "logs") loadLogsView();
    if (tab === "settings") loadSettings();
  }

  $("nav-tabs").addEventListener("click", (e) => {
    const btn = e.target.closest(".nav-item");
    if (btn) switchTab(btn.dataset.tab);
  });
  $("nav-update-dot").addEventListener("click", () => switchTab("settings"));

  // ---------- Schedule Timeline & Duty Calculation ----------
  function parseHHMM(str) {
    const s = String(str || "").trim();
    if (s === "24:00") return 1440;
    const [h, m] = s.split(":").map(Number);
    if (Number.isNaN(h) || Number.isNaN(m)) return 0;
    return Math.max(0, Math.min(1440, h * 60 + m));
  }

  function formatHHMM(minutes) {
    const m = ((minutes % 1440) + 1440) % 1440;
    return `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
  }

  function getGroupClock(tz) {
    try {
      const parts = new Intl.DateTimeFormat("en-CA", {
        timeZone: tz || "Asia/Shanghai",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        weekday: "short",
        hour12: false,
      }).formatToParts(new Date());
      const get = (t) => parts.find((p) => p.type === t)?.value || "";
      const wdMap = { Mon: 1, Tue: 2, Wed: 3, Thu: 4, Fri: 5, Sat: 6, Sun: 7 };
      const hour = Number(get("hour")) % 24;
      const minute = Number(get("minute"));
      return {
        year: Number(get("year")),
        month: Number(get("month")),
        day: Number(get("day")),
        weekday: wdMap[get("weekday")] || 1,
        minutes: hour * 60 + minute,
      };
    } catch {
      const d = new Date();
      return {
        year: d.getFullYear(),
        month: d.getMonth() + 1,
        day: d.getDate(),
        weekday: d.getDay() === 0 ? 7 : d.getDay(),
        minutes: d.getHours() * 60 + d.getMinutes(),
      };
    }
  }

  function dayMatches(spec, day) {
    const s = String(spec || "*").trim().toLowerCase();
    if (!s || s === "*") return true;
    if (s === "odd") return day % 2 === 1;
    if (s === "even") return day % 2 === 0;
    return s.split(",").some((p) => {
      const part = p.trim();
      if (!part) return false;
      if (part.includes("-")) {
        const [a, b] = part.split("-").map(Number);
        return day >= a && day <= b;
      }
      return Number(part) === day;
    });
  }

  function weekdayMatches(spec, wd) {
    const s = String(spec || "*").trim();
    if (!s || s === "*") return true;
    return s.split(",").some((p) => Number(p.trim()) === wd);
  }

  function buildDaySegments(group, clock) {
    const enabled = (group.accounts || []).filter((a) => a.enabled);
    const segs = [];
    enabled.forEach((acc, accIdx) => {
      for (const rule of acc.schedules || []) {
        if (!weekdayMatches(rule.weekdays, clock.weekday) || !dayMatches(rule.days_of_month, clock.day)) {
          continue;
        }
        const s = parseHHMM(rule.start_time);
        const e = parseHHMM(rule.end_time);
        if (s === e) {
          segs.push({ acc, accIdx, start: 0, end: 1440 });
        } else if (s < e) {
          segs.push({ acc, accIdx, start: s, end: e });
        } else {
          // Overnight split across [0, e) and [s, 1440)
          segs.push({ acc, accIdx, start: 0, end: e });
          segs.push({ acc, accIdx, start: s, end: 1440 });
        }
      }
    });
    segs.sort((a, b) => a.start - b.start || a.acc.priority - b.acc.priority);
    return segs;
  }

  function computeDutySummary(group) {
    const enabled = (group.accounts || []).filter((a) => a.enabled);
    if (!enabled.length) return { dutyHtml: "", timelineHtml: "" };

    const rs = group.runtime_state || {};
    const activeId = rs.active_account_id;
    const activeAcc = enabled.find((a) => a.id === activeId);
    const clock = getGroupClock(group.timezone);

    if (group.schedule_mode === "round_robin_days") {
      const step = Math.max(1, Number(group.round_robin_days || 1));
      const anchorMs = Date.parse(`${group.round_robin_anchor || "2026-01-01"}T00:00:00Z`);
      const todayMs = Date.UTC(clock.year, clock.month - 1, clock.day);
      const deltaDays = Number.isNaN(anchorMs) ? 0 : Math.floor((todayMs - anchorMs) / 86400000);
      const modDay = ((deltaDays % step) + step) % step;
      const daysLeft = step - modDay;
      const curIdx = (((Math.floor(deltaDays / step)) % enabled.length) + enabled.length) % enabled.length;
      const nextAcc = enabled[(curIdx + 1) % enabled.length];

      const dutyParts = [];
      if (activeAcc) dutyParts.push(`<strong>${esc(activeAcc.label)}</strong> 值班中`);
      if (enabled.length > 1 && nextAcc && nextAcc.id !== activeId) {
        dutyParts.push(`${daysLeft} 天后 → ${esc(nextAcc.label)}`);
      }

      const segWidth = 100 / enabled.length;
      const nowPct = ((curIdx + (modDay + clock.minutes / 1440) / step) / enabled.length) * 100;
      const segsHtml = enabled
        .map((acc, idx) => {
          const isAct = acc.id === activeId;
          return `<div class="timeline-seg tone-${idx % 3} ${isAct ? "is-active" : ""}" style="left:${(idx * segWidth).toFixed(2)}%;width:${segWidth.toFixed(2)}%" title="${esc(acc.label)} · 每 ${step} 天轮换">${esc(acc.label)}</div>`;
        })
        .join("");

      return {
        dutyHtml: dutyParts.join(" · "),
        timelineHtml: `
          <div class="timeline-wrap">
            <div class="timeline-track" role="img" aria-label="每 ${step} 天循环排班">
              ${segsHtml}
              <div class="timeline-now" style="left:${Math.min(99.5, Math.max(0.5, nowPct)).toFixed(2)}%"></div>
            </div>
            <div class="timeline-ticks"><span>周期开始</span><span>每 ${step} 天切换</span><span>周期结束</span></div>
          </div>`,
      };
    }

    // time_rules mode
    const segs = buildDaySegments(group, clock);
    let nextLabel = "";
    let nextTime = "";
    if (segs.length > 1) {
      const upcoming = segs.find((s) => s.start > clock.minutes && s.acc.id !== activeId) || segs.find((s) => s.acc.id !== activeId);
      if (upcoming) {
        nextLabel = upcoming.acc.label;
        nextTime = formatHHMM(upcoming.start);
      }
    }

    const dutyParts = [];
    if (activeAcc) dutyParts.push(`<strong>${esc(activeAcc.label)}</strong> 值班中`);
    if (nextLabel && nextTime) dutyParts.push(`${nextTime} → ${esc(nextLabel)}`);

    if (!segs.length) {
      return { dutyHtml: dutyParts.join(" · "), timelineHtml: "" };
    }

    const nowPct = (clock.minutes / 1440) * 100;
    const segsHtml = segs
      .map((s) => {
        const left = (s.start / 1440) * 100;
        const width = Math.max(1, ((s.end - s.start) / 1440) * 100);
        const isAct = s.acc.id === activeId;
        const winText = `${formatHHMM(s.start)}–${s.end === 1440 ? "24:00" : formatHHMM(s.end)}`;
        return `<div class="timeline-seg tone-${s.accIdx % 3} ${isAct ? "is-active" : ""}" style="left:${left.toFixed(2)}%;width:${width.toFixed(2)}%" title="${esc(s.acc.label)} ${winText}">${width >= 10 ? esc(s.acc.label) : ""}</div>`;
      })
      .join("");

    return {
      dutyHtml: dutyParts.join(" · "),
      timelineHtml: `
        <div class="timeline-wrap">
          <div class="timeline-track" role="img" aria-label="24 小时排班时间轴">
            ${segsHtml}
            <div class="timeline-now" style="left:${Math.min(99.5, Math.max(0.5, nowPct)).toFixed(2)}%" title="当前时刻 ${formatHHMM(clock.minutes)}"></div>
          </div>
          <div class="timeline-ticks"><span>00:00</span><span>06:00</span><span>12:00</span><span>18:00</span><span>24:00</span></div>
        </div>`,
    };
  }

  // ---------- Overview ----------
  async function loadOverview(silent = false) {
    const refreshBtn = $("btn-refresh");
    if (!silent) refreshBtn.querySelector(".ico")?.classList.add("ico-spin");
    try {
      const data = await api("/api/overview");
      state.overview = data;
      // Clear finished local pending checks
      for (const gid of Array.from(state.pendingChecks)) {
        const g = data.groups.find((x) => x.id === gid);
        if (!g || !g.is_running_check) state.pendingChecks.delete(gid);
      }
      if (state.pendingChecks.size === 0 && state.fastPollTimer) {
        clearInterval(state.fastPollTimer);
        state.fastPollTimer = null;
      }
      renderOverview(data);
      updatePageStatus(data);
    } catch (err) {
      if (!silent) toast(err.message, "err");
    } finally {
      refreshBtn.querySelector(".ico")?.classList.remove("ico-spin");
    }
  }

  function groupDotClass(group, checking) {
    const mode = group.runtime_state?.mode;
    let base = "dot-green";
    if (!group.enabled) base = "dot-muted";
    else if (mode === "circuit_breaker" || mode === "circuit_breaker_pending") base = "dot-red";
    else if (mode === "failover" || mode === "manual") base = "dot-amber";
    return checking ? `${base} dot-pulse` : base;
  }

  function groupAlertTag(group, checking) {
    const mode = group.runtime_state?.mode;
    if (checking) return `<span class="group-state-tag">巡检中</span>`;
    if (mode === "failover") return `<span class="group-state-tag">故障转移</span>`;
    if (mode === "circuit_breaker" || mode === "circuit_breaker_pending") {
      return `<span class="group-state-tag danger">已熔断</span>`;
    }
    if (!group.enabled) return `<span class="group-meta">已暂停</span>`;
    return "";
  }

  function renderOverview(data) {
    const s = data.stats;
    $("kpi-running").textContent = `${s.running_instances} / ${s.account_count}`;
    $("kpi-traffic").textContent = `${Number(s.total_traffic_gb || 0).toFixed(2)} GiB`;

    const maxLog = (data.log_stats?.max_bytes_per_file || 0) * ((data.log_stats?.backup_count || 0) + 1);
    $("log-disk-badge").textContent = `${formatBytes(data.log_stats?.total_bytes || 0)} / ${formatBytes(maxLog)}`;

    const upd = data.updater || {};
    $("nav-update-dot").classList.toggle("hidden", !upd.has_update);
    if (upd.has_update) $("nav-update-text").textContent = upd.latest_version;

    const container = $("groups-container");
    container.removeAttribute("aria-busy");
    if (!data.groups.length) {
      container.innerHTML = `<div class="empty-block">暂无轮换组</div>`;
      return;
    }

    container.innerHTML = data.groups
      .map((g) => {
        const rs = g.runtime_state || {};
        const checking = Boolean(g.is_running_check || state.pendingChecks.has(g.id));
        const activeId = rs.active_account_id;
        const pinned = g.accounts.find((a) => a.id === g.manual_active_account_id);
        const { dutyHtml, timelineHtml } = computeDutySummary(g);

        const metaParts = [];
        if (g.cloudflare_enabled && g.cloudflare_record_name) {
          metaParts.push(`<span class="mono">${esc(g.cloudflare_record_name)}</span>`);
        }
        if (rs.last_run_at) {
          metaParts.push(`<span title="上次巡检 ${esc(rs.last_run_at)}">${esc(formatRelativeTime(rs.last_run_at))}</span>`);
        }

        const rowsHtml = g.accounts.length
          ? `<div class="account-rows">${g.accounts
              .map((a) => {
                const th = a.traffic_threshold_gb ?? g.default_traffic_threshold_gb;
                const used = a.last_traffic_gb ?? 0;
                const pct = th > 0 ? Math.min(100, (used / th) * 100) : 0;
                const barCls = pct >= 95 ? "danger" : pct >= 75 ? "warn" : "ok";
                const isRunning = a.last_status === "Running";
                const isDuty = activeId === a.id;

                let dotCls = "dot-muted";
                let statusHint = "节省停机";
                if (a.last_error) {
                  dotCls = "dot-red";
                  statusHint = `异常: ${a.last_error}`;
                } else if (isRunning) {
                  dotCls = "dot-green";
                  statusHint = "运行中";
                } else if (!a.last_status) {
                  statusHint = "未检测";
                }

                const instTitle = `${a.instance_id} · ${a.region_id}`;
                return `
                <div class="account-row ${!a.enabled ? "is-disabled" : ""}" data-testid="account-row-${a.id}">
                  <div class="acc-primary" title="${esc(instTitle)}">
                    <span class="dot ${dotCls}" title="${esc(statusHint)}"></span>
                    <div class="acc-name-wrap">
                      <span class="acc-label">${esc(a.label)}</span>
                      <span class="acc-prio">#${a.priority}</span>
                      ${a.last_error ? `<span class="acc-error-tag" title="${esc(a.last_error)}">异常</span>` : ""}
                    </div>
                  </div>
                  <div class="acc-ip ${isRunning ? "" : "is-stale"}" title="${isRunning ? "当前公网 IP" : "上次停机前 IP"}">
                    ${esc(a.last_public_ip || "—")}
                  </div>
                  <div class="acc-traffic">
                    <div class="traffic-line">
                      <span>${a.last_traffic_gb != null ? Number(a.last_traffic_gb).toFixed(1) : "—"} / ${th} GiB</span>
                      <span class="traffic-pct">${a.last_traffic_gb != null ? `${Math.round(pct)}%` : ""}</span>
                    </div>
                    <div class="traffic-bar"><div class="traffic-fill ${barCls}" style="width:${pct}%"></div></div>
                  </div>
                  <div class="row-actions">
                    ${
                      isDuty
                        ? `<span class="duty-pill">值班中</span>`
                        : `<button class="btn btn-ghost btn-xs" data-act="pin" data-gid="${g.id}" data-aid="${a.id}">设为值班</button>`
                    }
                    <button class="btn btn-ghost btn-xs" data-act="edit-acc" data-gid="${g.id}" data-aid="${a.id}">编辑</button>
                    <details class="menu">
                      <summary class="btn btn-ghost btn-icon" aria-label="更多操作">${ICONS.more}</summary>
                      <div class="menu-list">
                        <button class="menu-item" data-act="test-acc" data-aid="${a.id}">测试连接</button>
                        <div class="menu-sep"></div>
                        <button class="menu-item text-danger" data-act="del-acc" data-aid="${a.id}">删除账号</button>
                      </div>
                    </details>
                  </div>
                </div>`;
              })
              .join("")}</div>`
          : `<div class="empty-block" style="border:none;">暂无账号</div>`;

        return `
        <article class="group-block" data-testid="group-${g.id}">
          <header class="group-head">
            <div class="group-identity">
              <span class="dot ${groupDotClass(g, checking)}"></span>
              <h2 class="group-name">${esc(g.name)}</h2>
              ${groupAlertTag(g, checking)}
              ${dutyHtml ? `<span class="group-duty">${dutyHtml}</span>` : ""}
              ${metaParts.length ? `<span class="group-meta">${metaParts.join(" · ")}</span>` : ""}
            </div>
            <div class="actions">
              <button class="btn btn-ghost btn-sm" data-act="run-group" data-gid="${g.id}" ${checking ? "disabled" : ""}>${checking ? "巡检中…" : "巡检"}</button>
              <button class="btn btn-secondary btn-sm" data-act="add-acc" data-gid="${g.id}">添加账号</button>
              <details class="menu">
                <summary class="btn btn-ghost btn-icon" aria-label="轮换组操作">${ICONS.more}</summary>
                <div class="menu-list">
                  <button class="menu-item" data-act="edit-group" data-gid="${g.id}">编辑轮换组</button>
                  <button class="menu-item" data-act="auto-split" data-gid="${g.id}">均分 24 小时</button>
                  ${g.cloudflare_enabled ? `<button class="menu-item" data-act="test-cf" data-gid="${g.id}">测试 Cloudflare</button>` : ""}
                  <button class="menu-item" data-act="test-tg" data-gid="${g.id}">测试 Telegram</button>
                  <div class="menu-sep"></div>
                  <button class="menu-item text-danger" data-act="del-group" data-gid="${g.id}">删除轮换组</button>
                </div>
              </details>
            </div>
          </header>
          ${timelineHtml}
          ${
            pinned
              ? `<div class="pin-bar">
                  <span>已手动锁定：<strong>${esc(pinned.label)}</strong></span>
                  <button class="btn btn-ghost btn-xs" data-act="unpin" data-gid="${g.id}">恢复自动</button>
                </div>`
              : ""
          }
          ${rowsHtml}
        </article>`;
      })
      .join("");
  }

  function startFastPoll(gid) {
    state.pendingChecks.add(gid);
    if (state.overview) renderOverview(state.overview);
    if (!state.fastPollTimer) {
      state.fastPollTimer = setInterval(() => loadOverview(true), 1500);
    }
  }

  $("groups-container").addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-act]");
    if (!btn) return;
    closeAllMenus(null);
    const act = btn.dataset.act;
    const gid = Number(btn.dataset.gid);
    const aid = Number(btn.dataset.aid);
    const group = state.overview?.groups.find((x) => x.id === gid);
    const account = group?.accounts.find((x) => x.id === aid);

    try {
      if (act === "run-group") {
        startFastPoll(gid);
        const res = await api(`/api/groups/${gid}/run`, { method: "POST" });
        toast(res.message || "已开始巡检", res.ok ? "ok" : "info");
      } else if (act === "add-acc") {
        openAccountModal(gid, null);
      } else if (act === "edit-acc") {
        if (account) openAccountModal(gid, account);
      } else if (act === "del-acc") {
        const ok = await confirmDialog({
          title: "删除账号",
          body: "删除后将不再参与该轮换组调度，已保存的密钥会被移除。",
          okText: "删除",
          danger: true,
        });
        if (!ok) return;
        await api(`/api/accounts/${aid}`, { method: "DELETE" });
        toast("已删除", "ok");
        loadOverview();
      } else if (act === "test-acc") {
        toast("正在测试连接…", "info");
        const res = await api(`/api/accounts/${aid}/test`, { method: "POST" });
        toast(res.detail, res.ok ? "ok" : "err");
        loadOverview(true);
      } else if (act === "pin") {
        const ok = await confirmDialog({
          title: `将 ${account?.label || "该账号"} 设为值班？`,
          body: "会立即启动该实例、同步 DNS 记录，并在缓冲期后停机当前运行的旧实例。",
          okText: "设为值班",
        });
        if (!ok) return;
        await api(`/api/groups/${gid}/pin`, {
          method: "POST",
          body: JSON.stringify({ account_id: aid, run_immediately: true }),
        });
        toast("已切换并锁定", "ok");
        startFastPoll(gid);
      } else if (act === "unpin") {
        await api(`/api/groups/${gid}/pin`, {
          method: "POST",
          body: JSON.stringify({ account_id: null, run_immediately: true }),
        });
        toast("已恢复自动轮换", "ok");
        startFastPoll(gid);
      } else if (act === "auto-split") {
        const ok = await confirmDialog({
          title: "均分 24 小时时段？",
          body: "将覆盖组内所有启用账号的现有时间规则，按优先级均匀拆分全天 24 小时。",
          okText: "均分",
        });
        if (!ok) return;
        await api(`/api/groups/${gid}/auto-split`, { method: "POST" });
        toast("已均分 24 小时", "ok");
        loadOverview();
      } else if (act === "edit-group") {
        if (group) openGroupModal(group);
      } else if (act === "del-group") {
        const ok = await confirmDialog({
          title: `删除「${group?.name || "轮换组"}」？`,
          body: "组内所有账号及排班配置会一并删除，此操作不可撤销。",
          okText: "删除",
          danger: true,
        });
        if (!ok) return;
        await api(`/api/groups/${gid}`, { method: "DELETE" });
        toast("已删除", "ok");
        loadOverview();
      } else if (act === "test-cf") {
        const res = await api(`/api/groups/${gid}/test-cloudflare`, { method: "POST" });
        toast(res.detail, res.ok ? "ok" : "err");
      } else if (act === "test-tg") {
        const res = await api(`/api/groups/${gid}/test-telegram`, { method: "POST" });
        toast(res.detail, res.ok ? "ok" : "err");
      }
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // ---------- Modals ----------
  function openModal(id) { $(id).classList.remove("hidden"); }
  function closeModal(id) { $(id).classList.add("hidden"); }

  function syncRRFields() {
    $("grp-rr-row").classList.toggle("hidden", $("grp-schedule-mode").value !== "round_robin_days");
  }
  $("grp-schedule-mode").addEventListener("change", syncRRFields);

  function openGroupModal(group) {
    $("modal-group-title").textContent = group ? group.name : "新建轮换组";
    $("grp-id").value = group ? group.id : "";
    $("grp-name").value = group ? group.name : "";
    $("grp-timezone").value = group ? group.timezone : "Asia/Shanghai";
    $("grp-enabled").checked = group ? group.enabled : true;
    $("grp-schedule-mode").value = group ? group.schedule_mode : "time_rules";
    $("grp-rr-days").value = group ? group.round_robin_days : 1;
    $("grp-rr-anchor").value = group ? group.round_robin_anchor : "2026-01-01";
    $("grp-threshold").value = group ? group.default_traffic_threshold_gb : 188;
    $("grp-interval").value = group ? group.check_interval_seconds : 60;
    $("grp-summary-time").value = group ? group.daily_summary_time : "23:58";
    $("grp-dns-grace").value = group ? group.dns_grace_seconds : 180;
    $("grp-verify-timeout").value = group ? group.verify_timeout_seconds : 600;
    $("grp-hc-port").value = group ? group.healthcheck_port : 0;

    $("grp-cf-enabled").checked = group ? group.cloudflare_enabled : false;
    $("grp-cf-disclosure").open = !!(group && group.cloudflare_enabled);
    $("grp-cf-token").value = "";
    $("grp-cf-token-hint").textContent = group?.has_cloudflare_api_token ? group.cloudflare_api_token_masked : "";
    $("grp-cf-zone").value = group ? group.cloudflare_zone_id : "";
    $("grp-cf-record").value = group ? group.cloudflare_record_id : "";
    $("grp-cf-name").value = group ? group.cloudflare_record_name : "";

    $("grp-tg-token").value = "";
    $("grp-tg-token-hint").textContent = group?.has_telegram_bot_token ? group.telegram_bot_token_masked : "";
    $("grp-tg-chat").value = group ? group.telegram_chat_id : "";

    syncRRFields();
    openModal("modal-group");
  }

  $("btn-new-group").addEventListener("click", () => openGroupModal(null));
  $("btn-refresh").addEventListener("click", () => loadOverview());
  $("btn-import-env").addEventListener("click", () => {
    $("imp-env-text").value = "";
    openModal("modal-import");
  });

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
      daily_summary_time: $("grp-summary-time").value.trim() || "23:58",
      dns_grace_seconds: Number($("grp-dns-grace").value) || 0,
      verify_timeout_seconds: Number($("grp-verify-timeout").value) || 600,
      healthcheck_port: Number($("grp-hc-port").value) || 0,
      cloudflare_enabled: $("grp-cf-enabled").checked,
      cloudflare_zone_id: $("grp-cf-zone").value.trim(),
      cloudflare_record_id: $("grp-cf-record").value.trim(),
      cloudflare_record_name: $("grp-cf-name").value.trim(),
      telegram_chat_id: $("grp-tg-chat").value.trim(),
    };
    const cfToken = $("grp-cf-token").value.trim();
    if (cfToken || !id) payload.cloudflare_api_token = cfToken;
    const tgToken = $("grp-tg-token").value.trim();
    if (tgToken || !id) payload.telegram_bot_token = tgToken;

    try {
      await api(id ? `/api/groups/${id}` : "/api/groups", {
        method: id ? "PUT" : "POST",
        body: JSON.stringify(payload),
      });
      toast("已保存", "ok");
      closeModal("modal-group");
      loadOverview();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // Account Modal
  function addScheduleRow(rule = {}) {
    const row = document.createElement("div");
    row.className = "sched-row";
    const selected = new Set(String(rule.weekdays || "1,2,3,4,5,6,7").split(",").map((x) => x.trim()));
    const days = [["1","一"],["2","二"],["3","三"],["4","四"],["5","五"],["6","六"],["7","日"]];
    row.innerHTML = `
      <div class="sched-grid">
        <div class="field"><label>名称</label><input type="text" class="sc-name" value="${esc(rule.name || "")}" /></div>
        <div class="field"><label>开始</label><input type="text" class="sc-start mono" value="${esc(rule.start_time || "00:00")}" /></div>
        <div class="field"><label>结束</label><input type="text" class="sc-end mono" value="${esc(rule.end_time || "12:00")}" /></div>
        <div class="field"><label>日期</label><input type="text" class="sc-dom mono" value="${esc(rule.days_of_month || "*")}" /></div>
        <button type="button" class="btn btn-ghost btn-icon sc-remove" aria-label="删除时段">${ICONS.x}</button>
      </div>
      <div class="weekday-strip">
        ${days.map(([v, t]) => `<label class="day-btn"><input type="checkbox" class="sc-wd" value="${v}" ${selected.has(v) ? "checked" : ""}/><span>周${t}</span></label>`).join("")}
      </div>`;
    row.querySelector(".sc-remove").addEventListener("click", () => row.remove());
    $("schedule-rows").appendChild(row);
  }

  $("btn-add-schedule-row").addEventListener("click", () => addScheduleRow());

  function openAccountModal(groupId, account) {
    $("modal-account-title").textContent = account ? account.label : "添加账号";
    $("acc-id").value = account ? account.id : "";
    $("acc-group-id").value = groupId;
    $("acc-label").value = account ? account.label : "";
    const g = state.overview?.groups.find((x) => x.id === groupId);
    $("acc-priority").value = account ? account.priority : (g?.accounts.length || 0) + 1;
    $("acc-enabled").checked = account ? account.enabled : true;
    $("acc-ak").value = account ? account.access_key_id : "";
    $("acc-sk").value = "";
    $("acc-sk").required = !account;
    $("acc-sk-hint").textContent = account?.has_access_key_secret ? account.access_key_secret_masked : "";
    $("acc-region").value = account ? account.region_id : "cn-hongkong";
    $("acc-instance").value = account ? account.instance_id : "";
    $("acc-threshold").value = account?.traffic_threshold_gb ?? "";

    $("schedule-rows").innerHTML = "";
    const rules = account?.schedules?.length
      ? account.schedules
      : [{ start_time: "00:00", end_time: "12:00", weekdays: "1,2,3,4,5,6,7", days_of_month: "*" }];
    rules.forEach((r) => addScheduleRow(r));
    openModal("modal-account");
  }

  $("account-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = $("acc-id").value;
    const gid = $("acc-group-id").value;
    const schedules = [];
    document.querySelectorAll("#schedule-rows .sched-row").forEach((row, idx) => {
      const wds = Array.from(row.querySelectorAll(".sc-wd:checked")).map((c) => c.value);
      schedules.push({
        name: row.querySelector(".sc-name").value.trim(),
        start_time: row.querySelector(".sc-start").value.trim() || "00:00",
        end_time: row.querySelector(".sc-end").value.trim() || "24:00",
        weekdays: wds.length ? wds.join(",") : "1,2,3,4,5,6,7",
        days_of_month: row.querySelector(".sc-dom").value.trim() || "*",
        priority: idx + 1,
      });
    });

    const thRaw = $("acc-threshold").value.trim();
    const payload = {
      label: $("acc-label").value.trim(),
      priority: Number($("acc-priority").value) || 1,
      enabled: $("acc-enabled").checked,
      access_key_id: $("acc-ak").value.trim(),
      region_id: $("acc-region").value.trim(),
      instance_id: $("acc-instance").value.trim(),
      traffic_threshold_gb: thRaw ? Number(thRaw) : null,
      schedules,
    };
    const sk = $("acc-sk").value.trim();
    if (sk) payload.access_key_secret = sk;

    try {
      await api(id ? `/api/accounts/${id}` : `/api/groups/${gid}/accounts`, {
        method: id ? "PUT" : "POST",
        body: JSON.stringify(payload),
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
    try {
      await api("/api/groups/import-env", {
        method: "POST",
        body: JSON.stringify({
          group_name: $("imp-group-name").value.trim(),
          env_text: $("imp-env-text").value,
        }),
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
    $("log-search-input").classList.toggle("hidden", !isRaw);
    $("btn-download-log").classList.toggle("hidden", !isRaw);
    loadLogsView();
  }

  $("subtab-events-btn").addEventListener("click", () => setLogMode("events"));
  $("subtab-rawlogs-btn").addEventListener("click", () => setLogMode("raw"));
  $("log-level-select").addEventListener("change", loadLogsView);
  $("btn-refresh-logs-view").addEventListener("click", loadLogsView);
  $("log-search-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") loadLogsView();
  });

  async function loadLogsView() {
    const level = $("log-level-select").value;
    try {
      if (state.logMode === "events") {
        const events = await api(`/api/events?level=${encodeURIComponent(level)}&limit=100`);
        const box = $("events-list");
        if (!events.length) {
          box.innerHTML = `<div class="empty-block" style="border:none;">暂无事件</div>`;
          return;
        }
        box.innerHTML = events
          .map((ev) => {
            const dot = ev.level === "ERROR" ? "dot-red" : ev.level === "WARNING" ? "dot-amber" : "dot-green";
            return `
            <div class="event-row">
              <div class="event-top">
                <span class="dot ${dot}"></span>
                <span class="event-summary">${esc(ev.summary)}</span>
                <span class="event-group">${esc(ev.group_name || "")}</span>
                <span class="event-time" title="${esc(ev.created_at)}">${esc(formatRelativeTime(ev.created_at))}</span>
              </div>
              ${ev.detail ? `<div class="event-detail">${esc(ev.detail)}</div>` : ""}
            </div>`;
          })
          .join("");
      } else {
        const q = $("log-search-input").value.trim();
        const data = await api(
          `/api/logs?level=${encodeURIComponent(level)}&search=${encodeURIComponent(q)}&limit=400`
        );
        const maxLog = (data.stats?.max_bytes_per_file || 0) * ((data.stats?.backup_count || 0) + 1);
        $("log-disk-badge").textContent = `${formatBytes(data.stats?.total_bytes || 0)} / ${formatBytes(maxLog)}`;
        const lines = (data.entries || []).map((r) => `${r.ts} [${r.level}] ${r.logger}: ${r.message}`);
        $("rawlogs-box").textContent = lines.length ? lines.join("\n") : "暂无日志";
        $("rawlogs-box").scrollTop = $("rawlogs-box").scrollHeight;
      }
    } catch (err) {
      toast(err.message, "err");
    }
  }

  $("btn-clear-logs-view").addEventListener("click", async () => {
    if (state.logMode === "events") {
      const ok = await confirmDialog({ title: "清空事件记录？", body: "所有历史调度事件将被清除。", okText: "清空", danger: true });
      if (!ok) return;
      await api("/api/events", { method: "DELETE" });
      toast("已清空", "ok");
    } else {
      const ok = await confirmDialog({ title: "清空运行日志？", body: "当前日志文件与历史滚动备份都会被清空。", okText: "清空", danger: true });
      if (!ok) return;
      const res = await api("/api/logs", { method: "DELETE" });
      toast(`已释放 ${formatBytes(res.freed_bytes)}`, "ok");
    }
    loadLogsView();
  });

  // ---------- Settings ----------
  async function loadSettings() {
    try {
      const [settings, upd] = await Promise.all([api("/api/settings"), api("/api/updater/status")]);
      $("set-tg-token").value = "";
      $("set-tg-token-hint").textContent = settings.has_global_telegram_bot_token
        ? settings.global_telegram_bot_token_masked
        : "";
      $("set-tg-chat-id").value = settings.global_telegram_chat_id || "";
      $("set-event-retention").value = settings.event_retention_count || 2000;
      $("pwd-new-user").value = settings.admin_username || "admin";

      $("set-github-repo").value = settings.github_repo || "showcode1024/cdt-panel";
      $("set-update-channel").value = settings.update_channel || "release";
      $("set-update-hours").value = settings.auto_update_check_hours || 6;
      $("set-auto-update").checked = !!settings.auto_update_enabled;
      renderUpdater(upd);
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function renderUpdater(upd) {
    $("upd-mode-badge").textContent = upd.install_mode || "—";
    $("upd-current").textContent = `v${upd.current_version}`;
    $("upd-latest").textContent = upd.latest_version || "—";
    $("upd-checked").textContent = formatRelativeTime(upd.checked_at) || "—";
    const box = $("upd-notes-box");
    if (upd.release_notes || upd.last_error) {
      box.classList.remove("hidden");
      box.textContent = upd.last_error || upd.release_notes;
    } else {
      box.classList.add("hidden");
    }
  }

  $("btn-check-update").addEventListener("click", async () => {
    const btn = $("btn-check-update");
    btn.disabled = true;
    try {
      const upd = await api("/api/updater/check", { method: "POST" });
      renderUpdater(upd);
      if (upd.last_error) toast(upd.last_error, "err");
      else if (upd.has_update) toast(`发现 ${upd.latest_version}`, "ok");
      else toast("已是最新", "ok");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  $("btn-apply-update").addEventListener("click", async () => {
    const ok = await confirmDialog({
      title: "立即更新 CDT Panel？",
      body: "将从 GitHub 拉取最新版本并自动重启服务，期间面板会短暂断开数秒。",
      okText: "更新并重启",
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

  $("updater-settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/settings", {
        method: "PUT",
        body: JSON.stringify({
          github_repo: $("set-github-repo").value.trim(),
          update_channel: $("set-update-channel").value,
          auto_update_check_hours: Number($("set-update-hours").value) || 6,
          auto_update_enabled: $("set-auto-update").checked,
        }),
      });
      toast("已保存", "ok");
      loadSettings();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("tg-settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      global_telegram_chat_id: $("set-tg-chat-id").value.trim(),
      event_retention_count: Number($("set-event-retention").value) || 2000,
    };
    const tok = $("set-tg-token").value.trim();
    if (tok) payload.global_telegram_bot_token = tok;
    try {
      await api("/api/settings", { method: "PUT", body: JSON.stringify(payload) });
      toast("已保存", "ok");
      loadSettings();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btn-test-global-tg").addEventListener("click", async () => {
    try {
      const res = await api("/api/settings/test-telegram", { method: "POST" });
      toast(res.detail, res.ok ? "ok" : "err");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("password-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/auth/change-password", {
        method: "POST",
        body: JSON.stringify({
          current_password: $("pwd-current").value,
          new_username: $("pwd-new-user").value.trim() || null,
          new_password: $("pwd-new-pass").value,
        }),
      });
      $("pwd-current").value = "";
      $("pwd-new-pass").value = "";
      toast("密码已更新", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  boot();
})();
