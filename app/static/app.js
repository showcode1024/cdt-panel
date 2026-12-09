/* CDT Panel — Apple iOS Native Frontend Controller */
(() => {
  const state = {
    overview: null,
    templates: [],
    tplGroups: [],
    activeTab: "groups",
    logMode: "events",
    pollTimer: null,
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
    setTimeout(() => el.remove(), 3800);
  }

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

    const resetClear = () => {
      delete input.dataset.clear;
      hint.textContent = input.dataset.savedHint || "";
      hint.classList.remove("text-danger");
      btn.textContent = "清空";
      btn.classList.remove("is-undo");
    };

    btn.addEventListener("click", (e) => {
      e.preventDefault();
      if (input.dataset.clear === "1") {
        resetClear();
      } else {
        input.dataset.clear = "1";
        input.value = "";
        hint.textContent = "保存后将清空";
        hint.classList.add("text-danger");
        btn.textContent = "撤销";
        btn.classList.add("is-undo");
      }
    });

    input.addEventListener("input", () => {
      if (input.dataset.clear === "1") resetClear();
    });
  }

  function setTokenFieldState(inputId, hintId, btnId, hasToken, masked) {
    const input = $(inputId);
    const hint = $(hintId);
    const btn = $(btnId);
    if (!input || !hint) return;
    input.value = "";
    delete input.dataset.clear;
    const savedHint = hasToken ? masked || "已配置" : "";
    input.dataset.savedHint = savedHint;
    hint.textContent = savedHint;
    hint.classList.remove("text-danger");
    if (btn) {
      btn.textContent = "清空";
      btn.classList.remove("is-undo");
      btn.classList.toggle("hidden", !hasToken);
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
      document.querySelectorAll(".modal:not(.hidden)").forEach((m) => m.classList.add("hidden"));
      closeAllMenus(null);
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
          if (!document.querySelector("#groups-container details.menu[open], .modal:not(.hidden)")) {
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

  // ---------- Groups Overview ----------
  async function loadOverview(silent = false) {
    try {
      const data = await api("/api/overview");
      state.overview = data;
      renderOverview(data);
    } catch (err) {
      if (!silent) toast(err.message, "err");
    }
  }

  function formatSchedule(acc, group) {
    if (group.schedule_mode === "round_robin_days") {
      return `每 ${group.round_robin_days} 天 · #${acc.priority}`;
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
    if (group.is_running_check) return `<span class="status-pill pill-blue">巡检中</span>`;
    if (mode === "failover") return `<span class="status-pill pill-orange">故障转移</span>`;
    if (mode === "circuit_breaker" || mode === "circuit_breaker_pending") {
      return `<span class="status-pill pill-red">已熔断</span>`;
    }
    if (!group.enabled) return `<span class="status-pill pill-muted">已暂停</span>`;
    return "";
  }

  function renderOverview(data) {
    const s = data.stats;
    const totalUsed = Number(s.total_traffic_gb || 0);
    $("kpi-groups").textContent = s.group_count;
    $("kpi-accounts").textContent = s.account_count;
    $("kpi-running").textContent = s.running_instances;
    $("kpi-traffic").textContent = `${totalUsed.toFixed(2)} GiB`;

    // Activity ring for monthly traffic ratio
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
    const ring = $("kpi-traffic-ring");
    if (ring) {
      const circ = 106.81;
      ring.style.strokeDashoffset = String(circ * (1 - trafficPct / 100));
      ring.classList.toggle("danger", hasCircuitBreaker || trafficPct >= 100);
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

    container.innerHTML = data.groups
      .map((g) => {
        const rs = g.runtime_state || {};
        const pinned = g.accounts.find((a) => a.id === g.manual_active_account_id);
        const badge = groupBadgeInfo(g);
        const metaPills = [];
        if (g.cloudflare_enabled && g.cloudflare_record_name) {
          metaPills.push(`<span class="meta-pill mono">${esc(g.cloudflare_record_name)}</span>`);
        }
        if (rs.active_ip) {
          metaPills.push(`<span class="meta-pill mono">${esc(rs.active_ip)}</span>`);
        }
        if (rs.last_run_at) {
          metaPills.push(`<span class="meta-pill mono">${esc(formatTimeShort(rs.last_run_at))}</span>`);
        }

        const rowsHtml = g.accounts.length
          ? `<div class="account-rows">${g.accounts
              .map((a) => {
                const th = a.traffic_threshold_gb ?? g.default_traffic_threshold_gb;
                const used = a.last_traffic_gb ?? 0;
                const pct = th > 0 ? Math.min(100, (used / th) * 100) : 0;
                const hasIssue = Boolean(a.last_error) || (th > 0 && used >= th);
                const barCls = hasIssue ? "danger" : "ok";

                let rowIconCls = "badge-slate";
                let rowIconSvg = ICONS.moon;
                let pillCls = "pill-muted";
                let pillDot = "";
                let statusText = a.last_status || "—";

                if (a.last_error) {
                  rowIconCls = "badge-red";
                  rowIconSvg = ICONS.alert;
                  pillCls = "pill-red";
                  pillDot = `<span class="dot dot-red"></span>`;
                  statusText = "异常";
                } else if (a.last_status === "Running") {
                  rowIconCls = "badge-green";
                  rowIconSvg = ICONS.server;
                  pillCls = "pill-green";
                  pillDot = `<span class="dot dot-green dot-live"></span>`;
                  statusText = "运行中";
                } else if (a.last_status === "Stopped" && a.last_stopped_mode === "StopCharging") {
                  rowIconCls = "badge-slate";
                  rowIconSvg = ICONS.moon;
                  pillCls = "pill-muted";
                  statusText = "节省停机";
                }

                const trafficTextCls = hasIssue ? "danger" : "ok";

                return `
                <div class="account-row ${!a.enabled ? "is-disabled" : ""}" data-testid="account-row-${a.id}">
                  <div class="acc-primary">
                    <span class="squircle-badge ${rowIconCls}" aria-hidden="true">${rowIconSvg}</span>
                    <div class="acc-id-stack">
                      <div class="acc-name-line">
                        <span class="acc-label">${esc(a.label)}</span>
                        <span class="acc-prio">#${a.priority}</span>
                      </div>
                      <span class="acc-sub-mono mono">${esc(a.instance_id)} · ${esc(a.region_id)}</span>
                      ${a.last_error ? `<span class="acc-error-text" title="${esc(a.last_error)}">${esc(a.last_error)}</span>` : ""}
                    </div>
                  </div>
                  <div class="acc-net">
                    <span class="acc-ip mono">${esc(a.last_public_ip || "—")}</span>
                    <span class="status-pill ${pillCls}" title="${a.last_error ? esc(a.last_error) : ""}">${pillDot}${esc(statusText)}</span>
                  </div>
                  <div class="acc-traffic">
                    <div class="traffic-line">
                      <span class="traffic-val mono ${trafficTextCls}">${a.last_traffic_gb != null ? Number(a.last_traffic_gb).toFixed(1) : "—"} / ${th} GiB</span>
                      <span class="sched-pill mono" title="${esc(formatSchedule(a, g))}">${esc(formatSchedule(a, g))}</span>
                    </div>
                    <div class="traffic-bar"><div class="traffic-fill ${barCls}" style="width:${pct}%"></div></div>
                  </div>
                  <div class="row-actions">
                    <button class="btn btn-tint-blue btn-pill btn-xs" data-act="pin" data-gid="${g.id}" data-aid="${a.id}" ${!a.enabled ? 'disabled title="请先启用该账号"' : ""}>切换</button>
                    <button class="btn btn-soft btn-pill btn-xs" data-act="edit-acc" data-gid="${g.id}" data-aid="${a.id}">编辑</button>
                    <details class="menu">
                      <summary class="icon-pill icon-pill-xs" aria-label="更多操作">${ICONS.dots}</summary>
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
          : `<div class="empty-block">暂无账号</div>`;

        return `
        <article class="group-block" data-testid="group-${g.id}">
          <header class="group-head">
            <div class="group-identity">
              <span class="squircle-badge ${badge.cls}" aria-hidden="true">${badge.icon}</span>
              <div class="group-info">
                <div class="group-title-row">
                  <h2 class="group-name">${esc(g.name)}</h2>
                  ${groupAlertTag(g)}
                </div>
                ${metaPills.length ? `<div class="group-meta-row">${metaPills.join("")}</div>` : ""}
              </div>
            </div>
            <div class="actions">
              <button class="btn btn-soft btn-pill btn-sm" data-act="run-group" data-gid="${g.id}">巡检</button>
              <button class="btn btn-soft btn-pill btn-sm" data-act="edit-group" data-gid="${g.id}">编辑</button>
              <button class="btn btn-tint-blue btn-pill btn-sm" data-act="add-acc" data-gid="${g.id}">+ 账号</button>
              <details class="menu">
                <summary class="icon-pill" aria-label="轮换组操作">${ICONS.dots}</summary>
                <div class="menu-list">
                  <button class="menu-item" data-act="auto-split" data-gid="${g.id}">均分 24 小时</button>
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

  $("groups-container").addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-act]");
    if (!btn) return;
    closeAllMenus(null);
    const act = btn.dataset.act;
    const gid = Number(btn.dataset.gid);
    const aid = Number(btn.dataset.aid);

    try {
      if (act === "run-group") {
        const res = await api(`/api/groups/${gid}/run`, { method: "POST" });
        toast(res.message || "已触发巡检", res.ok ? "ok" : "info");
        setTimeout(() => loadOverview(true), 1200);
      } else if (act === "add-acc") {
        openAccountModal(gid, null);
      } else if (act === "edit-acc") {
        const g = state.overview.groups.find((x) => x.id === gid);
        const a = g?.accounts.find((x) => x.id === aid);
        if (a) openAccountModal(gid, a);
      } else if (act === "del-acc") {
        if (!confirm("删除该账号？")) return;
        await api(`/api/accounts/${aid}`, { method: "DELETE" });
        toast("已删除", "ok");
        loadOverview();
      } else if (act === "test-acc") {
        toast("正在测试连接...", "info");
        const res = await api(`/api/accounts/${aid}/test`, { method: "POST" });
        toast(res.detail, res.ok ? "ok" : "err");
        loadOverview(true);
      } else if (act === "pin") {
        const res = await api(`/api/groups/${gid}/pin`, {
          method: "POST",
          body: JSON.stringify({ account_id: aid, run_immediately: true }),
        });
        toast(res.message || "已切换并锁定", res.triggered === false ? "info" : "ok");
        loadOverview();
      } else if (act === "unpin") {
        const res = await api(`/api/groups/${gid}/pin`, {
          method: "POST",
          body: JSON.stringify({ account_id: null, run_immediately: true }),
        });
        toast(res.message || "已恢复自动轮换", res.triggered === false ? "info" : "ok");
        loadOverview();
      } else if (act === "auto-split") {
        await api(`/api/groups/${gid}/auto-split`, { method: "POST" });
        toast("已均分 24 小时时段", "ok");
        loadOverview();
      } else if (act === "edit-group") {
        const g = state.overview.groups.find((x) => x.id === gid);
        if (g) openGroupModal(g);
      } else if (act === "del-group") {
        if (!confirm("删除该轮换组及下属账号？")) return;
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
  function openModal(id) {
    const modal = $(id);
    modal.classList.remove("hidden");
    const body = modal.querySelector(".modal-body");
    if (body) body.scrollTop = 0;
  }
  function closeModal(id) { $(id).classList.add("hidden"); }

  function syncRRFields() {
    $("grp-rr-row").classList.toggle("hidden", $("grp-schedule-mode").value !== "round_robin_days");
  }
  $("grp-schedule-mode").addEventListener("change", syncRRFields);

  function openGroupModal(group) {
    $("modal-group-title").textContent = group ? `编辑轮换组 · ${group.name}` : "新建轮换组";
    $("grp-id").value = group ? group.id : "";
    $("grp-name").value = group ? group.name : "";
    $("grp-timezone").value = group ? group.timezone : "Asia/Shanghai";
    $("grp-enabled").checked = group ? group.enabled : true;
    $("grp-schedule-mode").value = group ? group.schedule_mode : "time_rules";
    $("grp-rr-days").value = group ? group.round_robin_days : 1;
    $("grp-rr-anchor").value = group ? group.round_robin_anchor : "2026-01-01";
    $("grp-threshold").value = group ? group.default_traffic_threshold_gb : 188;
    $("grp-interval").value = group ? group.check_interval_seconds : 60;
    $("grp-dns-grace").value = group ? group.dns_grace_seconds : 180;
    $("grp-verify-timeout").value = group ? group.verify_timeout_seconds : 600;
    $("grp-hc-port").value = group ? group.healthcheck_port : 0;

    $("grp-cf-enabled").checked = group ? group.cloudflare_enabled : false;
    $("grp-cf-disclosure").open = !!(group && group.cloudflare_enabled);
    if ($("grp-adv-disclosure")) $("grp-adv-disclosure").open = false;
    setTokenFieldState(
      "grp-cf-token",
      "grp-cf-token-hint",
      "btn-clear-cf-token",
      Boolean(group?.has_cloudflare_api_token),
      group?.cloudflare_api_token_masked
    );
    $("grp-cf-zone").value = group ? group.cloudflare_zone_id : "";
    $("grp-cf-record").value = group ? group.cloudflare_record_id : "";
    $("grp-cf-name").value = group ? group.cloudflare_record_name : "";

    setTokenFieldState(
      "grp-tg-token",
      "grp-tg-token-hint",
      "btn-clear-tg-token",
      Boolean(group?.has_telegram_bot_token),
      group?.telegram_bot_token_masked
    );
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
    else if (cfToken || !id) payload.cloudflare_api_token = cfToken;

    const tgInput = $("grp-tg-token");
    const tgToken = tgInput.value.trim();
    if (tgInput.dataset.clear === "1") payload.telegram_bot_token = "";
    else if (tgToken || !id) payload.telegram_bot_token = tgToken;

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
    const rules = account
      ? (account.schedules || [])
      : [{ start_time: "00:00", end_time: "12:00", weekdays: "1,2,3,4,5,6,7", days_of_month: "*" }];
    rules.forEach((r) => addScheduleRow(r));
    openModal("modal-account");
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
            const badgeCls = isErr ? "badge-red" : isWarn ? "badge-orange" : "badge-blue";
            const iconSvg = isErr ? ICONS.alert : isWarn ? ICONS.gauge : ICONS.swap;
            const detailCls = isErr ? "error" : isWarn ? "warn" : "";
            return `
            <div class="event-row">
              <span class="squircle-icon ${badgeCls}" aria-hidden="true">${iconSvg}</span>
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
    }
  }

  $("btn-clear-logs-view").addEventListener("click", async () => {
    try {
      if (state.logMode === "events") {
        if (!confirm("清空事件记录？")) return;
        await api("/api/events", { method: "DELETE" });
        toast("已清空", "ok");
      } else {
        if (!confirm("清空磁盘日志？")) return;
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
      const [settings, upd, templates, groups] = await Promise.all([
        api("/api/settings"),
        api("/api/updater/status"),
        api("/api/templates"),
        api("/api/groups"),
      ]);
      setTokenFieldState(
        "set-tg-token",
        "set-tg-token-hint",
        "btn-clear-global-tg-token",
        Boolean(settings.has_global_telegram_bot_token),
        settings.global_telegram_bot_token_masked
      );
      $("set-tg-chat-id").value = settings.global_telegram_chat_id || "";
      $("set-event-retention").value = settings.event_retention_count || 2000;
      $("pwd-new-user").value = settings.admin_username || "admin";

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
    if (!confirm("拉取最新版本并重启？")) return;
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
    const payload = {
      global_telegram_chat_id: $("set-tg-chat-id").value.trim(),
    };
    const tokInput = $("set-tg-token");
    const tok = tokInput.value.trim();
    if (tokInput.dataset.clear === "1") payload.global_telegram_bot_token = "";
    else if (tok) payload.global_telegram_bot_token = tok;
    try {
      await api("/api/settings", { method: "PUT", body: JSON.stringify(payload) });
      toast("已保存", "ok");
      loadSettings();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("retention-settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const count = Number($("set-event-retention").value) || 2000;
    try {
      await api("/api/settings", {
        method: "PUT",
        body: JSON.stringify({ event_retention_count: count }),
      });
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
