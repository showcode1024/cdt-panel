/* CDT Panel — Minimalist Frontend Controller */
(() => {
  const state = {
    overview: null,
    templates: [],
    activeTab: "groups",
    logMode: "events",
    pollTimer: null,
  };

  const $ = (id) => document.getElementById(id);

  // ---------- Theme ----------
  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("cdt_theme", theme);
  }
  applyTheme(localStorage.getItem("cdt_theme") || "dark");
  $("btn-theme").addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
    applyTheme(next);
  });

  // ---------- Helpers ----------
  function toast(msg, kind = "info") {
    const dotClass = kind === "ok" ? "dot-green" : kind === "err" ? "dot-red" : "dot-amber";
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
    const closeId = e.target.dataset?.close;
    if (closeId) closeModal(closeId);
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
    $("auth-submit-btn").textContent = needsSetup ? "创建管理员" : "登录";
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
        const w = (r.weekdays || "1,2,3,4,5,6,7").split(",").map((x) => x.trim()).filter(Boolean);
        const wStr = w.length > 0 && w.length < 7 ? ` 周${w.map((x) => dayMap[x] || x).join("")}` : "";
        const dom = r.days_of_month && r.days_of_month !== "*" ? ` ${r.days_of_month}` : "";
        return `${r.start_time}–${r.end_time}${wStr}${dom}`;
      })
      .join(" / ");
  }

  function groupDotClass(group) {
    const mode = group.runtime_state?.mode;
    if (!group.enabled) return "dot-muted";
    if (mode === "circuit_breaker" || mode === "circuit_breaker_pending") return "dot-red";
    if (mode === "failover" || mode === "manual") return "dot-amber";
    return "dot-green";
  }

  function groupAlertTag(group) {
    const mode = group.runtime_state?.mode;
    if (group.is_running_check) return `<span class="group-state-tag">巡检中</span>`;
    if (mode === "failover") return `<span class="group-state-tag">故障转移</span>`;
    if (mode === "circuit_breaker" || mode === "circuit_breaker_pending") {
      return `<span class="group-state-tag danger">已熔断</span>`;
    }
    if (!group.enabled) return `<span class="group-sub">已暂停</span>`;
    return "";
  }

  function renderOverview(data) {
    const s = data.stats;
    $("kpi-groups").textContent = s.group_count;
    $("kpi-accounts").textContent = s.account_count;
    $("kpi-running").textContent = s.running_instances;
    $("kpi-traffic").textContent = `${Number(s.total_traffic_gb || 0).toFixed(2)} GiB`;
    $("kpi-log-size").textContent = formatBytes(data.log_stats?.total_bytes || 0);

    const maxLog = (data.log_stats?.max_bytes_per_file || 0) * ((data.log_stats?.backup_count || 0) + 1);
    $("log-disk-badge").textContent = `${formatBytes(data.log_stats?.total_bytes || 0)} / ${formatBytes(maxLog)}`;

    const container = $("groups-container");
    if (!data.groups.length) {
      container.innerHTML = `<div class="empty-block">暂无轮换组</div>`;
      return;
    }

    container.innerHTML = data.groups
      .map((g) => {
        const rs = g.runtime_state || {};
        const pinned = g.accounts.find((a) => a.id === g.manual_active_account_id);
        const metaParts = [];
        if (g.cloudflare_enabled && g.cloudflare_record_name) metaParts.push(g.cloudflare_record_name);
        if (rs.active_ip) metaParts.push(rs.active_ip);
        if (rs.last_run_at) metaParts.push(formatTimeShort(rs.last_run_at));

        const rowsHtml = g.accounts.length
          ? `<div class="account-rows">${g.accounts
              .map((a) => {
                const th = a.traffic_threshold_gb ?? g.default_traffic_threshold_gb;
                const used = a.last_traffic_gb ?? 0;
                const pct = th > 0 ? Math.min(100, (used / th) * 100) : 0;
                const barCls = pct >= 95 ? "danger" : pct >= 75 ? "warn" : "ok";
                let dotCls = "dot-muted";
                let statusText = a.last_status || "—";
                if (a.last_error) {
                  dotCls = "dot-red";
                  statusText = "异常";
                } else if (a.last_status === "Running") {
                  dotCls = "dot-green";
                  statusText = "运行中";
                } else if (a.last_status === "Stopped" && a.last_stopped_mode === "StopCharging") {
                  dotCls = "dot-muted";
                  statusText = "节省停机";
                }

                return `
                <div class="account-row ${!a.enabled ? "is-disabled" : ""}" data-testid="account-row-${a.id}">
                  <div class="acc-primary">
                    <span class="dot ${dotCls}" title="${esc(statusText)}"></span>
                    <span class="acc-label">${esc(a.label)}</span>
                    <span class="acc-prio">#${a.priority}</span>
                  </div>
                  <div class="acc-cell">
                    <span class="acc-cell-main mono">${esc(a.instance_id)}</span>
                    <span class="acc-cell-sub mono">${esc(a.region_id)}</span>
                  </div>
                  <div class="acc-cell">
                    <span class="acc-cell-main mono">${esc(a.last_public_ip || "—")}</span>
                    <span class="acc-cell-sub">${esc(statusText)}</span>
                  </div>
                  <div class="acc-cell">
                    <div class="traffic-line">
                      <span>${a.last_traffic_gb != null ? Number(a.last_traffic_gb).toFixed(1) : "—"} / ${th} GiB</span>
                    </div>
                    <div class="traffic-bar"><div class="traffic-fill ${barCls}" style="width:${pct}%"></div></div>
                    <span class="acc-cell-sub mono">${esc(formatSchedule(a, g))}</span>
                  </div>
                  <div class="row-actions">
                    <button class="btn btn-ghost btn-xs" data-act="pin" data-gid="${g.id}" data-aid="${a.id}">切换</button>
                    <button class="btn btn-ghost btn-xs" data-act="edit-acc" data-gid="${g.id}" data-aid="${a.id}">编辑</button>
                    <details class="menu">
                      <summary class="btn btn-ghost btn-icon" aria-label="更多操作">···</summary>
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
              <span class="dot ${groupDotClass(g)}"></span>
              <h2 class="group-name">${esc(g.name)}</h2>
              ${groupAlertTag(g)}
              ${metaParts.length ? `<span class="group-sub">${esc(metaParts.join(" · "))}</span>` : ""}
            </div>
            <div class="actions">
              <button class="btn btn-ghost btn-sm" data-act="run-group" data-gid="${g.id}">巡检</button>
              <button class="btn btn-secondary btn-sm" data-act="add-acc" data-gid="${g.id}">+ 账号</button>
              <details class="menu">
                <summary class="btn btn-ghost btn-icon" aria-label="轮换组操作">···</summary>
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
          ${
            pinned
              ? `<div class="pin-bar">
                  <span>已锁定：<strong>${esc(pinned.label)}</strong></span>
                  <button class="btn btn-ghost btn-xs" data-act="unpin" data-gid="${g.id}">恢复自动</button>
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
        await api(`/api/groups/${gid}/pin`, {
          method: "POST",
          body: JSON.stringify({ account_id: aid, run_immediately: true }),
        });
        toast("已切换并锁定", "ok");
        loadOverview();
      } else if (act === "unpin") {
        await api(`/api/groups/${gid}/pin`, {
          method: "POST",
          body: JSON.stringify({ account_id: null, run_immediately: true }),
        });
        toast("已恢复自动轮换", "ok");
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
        <button type="button" class="btn btn-ghost btn-icon sc-remove" aria-label="删除时段">&times;</button>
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
                <span class="event-time">${esc(formatTimeShort(ev.created_at))}</span>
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
      if (!confirm("清空事件记录？")) return;
      await api("/api/events", { method: "DELETE" });
      toast("已清空", "ok");
    } else {
      if (!confirm("清空磁盘日志？")) return;
      const res = await api("/api/logs", { method: "DELETE" });
      toast(`已释放 ${formatBytes(res.freed_bytes)}`, "ok");
    }
    loadLogsView();
  });

  // ---------- Settings, Templates & One-Line Updater ----------
  async function loadSettings() {
    try {
      const [settings, upd, templates] = await Promise.all([
        api("/api/settings"),
        api("/api/updater/status"),
        api("/api/templates"),
      ]);
      $("set-tg-token").value = "";
      $("set-tg-token-hint").textContent = settings.has_global_telegram_bot_token
        ? settings.global_telegram_bot_token_masked
        : "";
      $("set-tg-chat-id").value = settings.global_telegram_chat_id || "";
      $("set-event-retention").value = settings.event_retention_count || 2000;
      $("pwd-new-user").value = settings.admin_username || "admin";

      state.templates = templates || [];
      renderTemplateSelector();
      renderUpdater(upd);
    } catch (err) {
      toast(err.message, "err");
    }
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
    $("tpl-preview-box").classList.add("hidden");
    $("tpl-vars").innerHTML = (item.variables || [])
      .map((v) => `<button type="button" class="var-chip" data-var="{${esc(v)}}">{${esc(v)}}</button>`)
      .join("");
  }

  $("tpl-select").addEventListener("change", showSelectedTemplate);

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

  $("btn-tpl-preview").addEventListener("click", async () => {
    try {
      const res = await api("/api/templates/preview", {
        method: "POST",
        body: JSON.stringify({ content: $("tpl-content").value, send: false }),
      });
      const box = $("tpl-preview-box");
      box.innerHTML = renderTelegramSafeHtml(res.rendered || "");
      box.classList.remove("hidden");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btn-tpl-send").addEventListener("click", async () => {
    try {
      const res = await api("/api/templates/preview", {
        method: "POST",
        body: JSON.stringify({ content: $("tpl-content").value, send: true }),
      });
      toast(res.detail || (res.ok ? "已发送" : "发送失败"), res.ok ? "ok" : "err");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  function renderUpdater(upd) {
    $("upd-current").textContent = `v${upd.current_version}`;
    const st = $("upd-status-text");
    if (upd.last_error) {
      st.textContent = `检查失败`;
      st.title = upd.last_error;
    } else if (upd.has_update && upd.latest_version) {
      st.textContent = `→ ${upd.latest_version}`;
      st.title = upd.release_notes || "";
    } else if (upd.checked_at) {
      st.textContent = "已是最新";
      st.title = "";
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
