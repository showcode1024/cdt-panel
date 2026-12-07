/* CDT Panel Frontend Application */
(() => {
  const state = {
    auth: null,
    overview: null,
    activeTab: "groups",
    activeLogSubtab: "events",
    pollTimer: null,
  };

  const $ = (id) => document.getElementById(id);

  function toast(msg, type = "info") {
    const box = $("toast-container");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = msg;
    box.appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function formatBytes(bytes) {
    if (!bytes || bytes <= 0) return "0 B";
    const units = ["B", "KB", "MB", "GB"];
    let idx = 0;
    let val = bytes;
    while (val >= 1024 && idx < units.length - 1) {
      val /= 1024;
      idx++;
    }
    return `${val.toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
  }

  async function api(url, opts = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
    const res = await fetch(url, { ...opts, headers, credentials: "same-origin" });
    if (res.status === 401 && !url.startsWith("/api/auth/")) {
      showAuthScreen(false);
      throw new Error("会话已过期，请重新登录");
    }
    const text = await res.text();
    let data = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { detail: text };
    }
    if (!res.ok) {
      throw new Error(data.detail || data.message || `请求失败 (${res.status})`);
    }
    return data;
  }

  // ---------- Auth ----------
  function showAuthScreen(needsSetup) {
    if (state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
    $("app-shell").classList.add("hidden");
    $("auth-screen").classList.remove("hidden");
    $("auth-confirm-wrap").classList.toggle("hidden", !needsSetup);
    $("auth-submit-btn").textContent = needsSetup ? "创建管理员并进入面板" : "登录面板";
    $("auth-subtitle").textContent = needsSetup
      ? "首次使用，请设置 CDT Panel 管理员账号密码"
      : "阿里云 CDT 多账号轮换与无感切换面板";
    $("auth-form").dataset.mode = needsSetup ? "setup" : "login";
  }

  async function boot() {
    try {
      const auth = await api("/api/auth/status");
      state.auth = auth;
      $("auth-version").textContent = `v${auth.version}`;
      $("nav-version").textContent = `v${auth.version}`;
      if (auth.needs_setup) {
        showAuthScreen(true);
      } else if (!auth.authenticated) {
        showAuthScreen(false);
      } else {
        enterApp(auth.username);
      }
    } catch (e) {
      toast(`初始化失败: ${e.message}`, "err");
    }
  }

  function enterApp(username) {
    $("auth-screen").classList.add("hidden");
    $("app-shell").classList.remove("hidden");
    $("nav-user").textContent = username || "admin";
    loadOverview();
    loadSettings();
    if (!state.pollTimer) {
      state.pollTimer = setInterval(() => {
        if (state.activeTab === "groups") loadOverview(true);
        else if (state.activeTab === "logs") {
          if (state.activeLogSubtab === "events") loadEvents();
          else loadRawLogs();
        }
      }, 15000);
    }
  }

  $("auth-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const mode = e.target.dataset.mode;
    const username = $("auth-username").value.trim();
    const password = $("auth-password").value;
    if (mode === "setup") {
      const confirm = $("auth-password-confirm").value;
      if (password !== confirm) {
        toast("两次输入的密码不一致", "err");
        return;
      }
    }
    try {
      const res = await api(mode === "setup" ? "/api/auth/setup" : "/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ username, password }),
      });
      $("auth-password").value = "";
      $("auth-password-confirm").value = "";
      toast(mode === "setup" ? "管理员创建成功" : "登录成功", "ok");
      enterApp(res.username);
    } catch (err) {
      toast(err.message, "err");
    }
  });

  $("btn-logout").addEventListener("click", async () => {
    await api("/api/auth/logout", { method: "POST" });
    showAuthScreen(false);
  });

  // ---------- Navigation ----------
  function switchTab(tab) {
    state.activeTab = tab;
    document.querySelectorAll(".nav-tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tab);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("hidden", p.id !== `tab-${tab}`);
    });
    if (tab === "groups") loadOverview();
    if (tab === "logs") {
      if (state.activeLogSubtab === "events") loadEvents();
      else loadRawLogs();
    }
    if (tab === "settings") loadSettings();
  }

  $("nav-tabs").addEventListener("click", (e) => {
    const btn = e.target.closest(".nav-tab");
    if (btn) switchTab(btn.dataset.tab);
  });

  $("nav-update-pill").addEventListener("click", () => switchTab("settings"));

  // ---------- Overview & Groups ----------
  async function loadOverview(silent = false) {
    try {
      const data = await api("/api/overview");
      state.overview = data;
      renderOverview(data);
    } catch (err) {
      if (!silent) toast(err.message, "err");
    }
  }

  function renderScheduleSummary(acc, group) {
    if (group.schedule_mode === "round_robin_days") {
      return `<span class="rule-pill">顺位 #${acc.priority} · 每 ${group.round_robin_days} 天轮换</span>`;
    }
    const rules = acc.schedules || [];
    if (!rules.length) {
      return `<span class="rule-pill">未设时段（作为故障转移备用）</span>`;
    }
    const dayMap = { 1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六", 7: "日" };
    return rules
      .map((r) => {
        const w = (r.weekdays || "1,2,3,4,5,6,7").split(",").map((x) => x.trim()).filter(Boolean);
        let wLabel = "每天";
        if (w.length < 7 && w.length > 0) {
          wLabel = "周" + w.map((x) => dayMap[x] || x).join("");
        }
        const dom = r.days_of_month && r.days_of_month !== "*" ? ` · 日期:${r.days_of_month}` : "";
        return `<span class="rule-pill">${esc(r.start_time)}-${esc(r.end_time)} (${esc(wLabel)}${esc(dom)})</span>`;
      })
      .join("");
  }

  function renderModeBadge(mode) {
    const map = {
      normal: ["正常运行", "badge-green"],
      manual: ["手动锁定", "badge-warn"],
      failover: ["故障转移中", "badge-warn"],
      circuit_breaker: ["全组熔断停机", "badge-red"],
      circuit_breaker_pending: ["熔断停机中", "badge-red"],
    };
    const [text, cls] = map[mode] || ["待巡检", "badge-neutral"];
    return `<span class="badge ${cls}">${text}</span>`;
  }

  function renderOverview(data) {
    const s = data.stats;
    $("kpi-groups").textContent = s.group_count;
    $("kpi-groups-sub").textContent = `启用 ${s.enabled_group_count} 个`;
    $("kpi-accounts").textContent = s.account_count;
    $("kpi-running").textContent = s.running_instances;
    $("kpi-traffic").textContent = `${Number(s.total_traffic_gb || 0).toFixed(2)} GiB`;
    $("kpi-log-size").textContent = `日志占用 ${formatBytes(data.log_stats?.total_bytes || 0)}`;
    $("log-disk-badge").textContent = `日志占用：${formatBytes(data.log_stats?.total_bytes || 0)} / 上限 ${formatBytes(
      (data.log_stats?.max_bytes_per_file || 0) * ((data.log_stats?.backup_count || 0) + 1)
    )}`;

    const upd = data.updater || {};
    $("nav-update-pill").classList.toggle("hidden", !upd.has_update);
    if (upd.has_update) {
      $("nav-update-pill").textContent = `新版本 ${upd.latest_version}`;
    }

    const container = $("groups-container");
    if (!data.groups.length) {
      container.innerHTML = `
        <div class="empty-state">
          <h3>还没有轮换组</h3>
          <p>点击右上角「+ 新建轮换组」，或「导入旧版 .env」快速迁移现有配置。</p>
        </div>`;
      return;
    }

    container.innerHTML = data.groups
      .map((g) => {
        const rs = g.runtime_state || {};
        const activeId = rs.active_account_id;
        const pinnedAcc = g.accounts.find((a) => a.id === g.manual_active_account_id);
        const schedBadge =
          g.schedule_mode === "round_robin_days"
            ? `每 ${g.round_robin_days} 天轮换`
            : "自定义时段排班";

        const accountsHtml = g.accounts.length
          ? `<div class="table-wrap"><table class="acc-table">
              <thead>
                <tr>
                  <th>优先级 / 账号</th>
                  <th>ECS 实例</th>
                  <th>状态 & 公网 IP</th>
                  <th>当月 CDT 流量</th>
                  <th>值班时间规则</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                ${g.accounts
                  .map((a) => {
                    const th = a.traffic_threshold_gb ?? g.default_traffic_threshold_gb;
                    const used = a.last_traffic_gb ?? 0;
                    const pct = th > 0 ? Math.min(100, (used / th) * 100) : 0;
                    const fillCls = pct >= 95 ? "progress-danger" : pct >= 75 ? "progress-warn" : "progress-ok";
                    const isActive = activeId === a.id;
                    let statusBadge = `<span class="badge badge-neutral">${esc(a.last_status || "未检测")}</span>`;
                    if (a.last_status === "Running") {
                      statusBadge = `<span class="badge badge-green">Running</span>`;
                    } else if (a.last_status === "Stopped" && a.last_stopped_mode === "StopCharging") {
                      statusBadge = `<span class="badge badge-blue">节省停机</span>`;
                    } else if (a.last_error) {
                      statusBadge = `<span class="badge badge-red" title="${esc(a.last_error)}">异常</span>`;
                    }
                    return `
                    <tr class="${isActive ? "is-active-row" : ""}">
                      <td>
                        <div><strong>#${a.priority} ${esc(a.label)}</strong> ${
                          isActive ? '<span class="badge badge-green">当前活动</span>' : ""
                        } ${!a.enabled ? '<span class="badge badge-neutral">已禁用</span>' : ""}</div>
                        <div class="muted">AK: ${esc(a.access_key_id)}</div>
                      </td>
                      <td>
                        <div><code>${esc(a.instance_id)}</code></div>
                        <div class="muted">${esc(a.region_id)}</div>
                      </td>
                      <td>
                        <div>${statusBadge}</div>
                        <div class="muted">${esc(a.last_public_ip || "-")}</div>
                      </td>
                      <td>
                        <div><strong>${a.last_traffic_gb != null ? Number(a.last_traffic_gb).toFixed(2) : "-"}</strong> / ${th} GiB</div>
                        <div class="progress-bar"><div class="progress-fill ${fillCls}" style="width:${pct}%"></div></div>
                      </td>
                      <td><div class="rule-pills">${renderScheduleSummary(a, g)}</div></td>
                      <td>
                        <div class="btn-group">
                          <button class="btn btn-secondary btn-xs" data-act="pin" data-gid="${g.id}" data-aid="${a.id}">切到此号</button>
                          <button class="btn btn-secondary btn-xs" data-act="test-acc" data-aid="${a.id}">测试</button>
                          <button class="btn btn-secondary btn-xs" data-act="edit-acc" data-gid="${g.id}" data-aid="${a.id}">编辑</button>
                          <button class="btn btn-danger-outline btn-xs" data-act="del-acc" data-aid="${a.id}">删</button>
                        </div>
                      </td>
                    </tr>`;
                  })
                  .join("")}
              </tbody>
            </table></div>`
          : `<div style="padding:18px;" class="muted">该轮换组暂无账号，点击右上角「+ 添加账号」开始配置。</div>`;

        return `
        <div class="group-card">
          <div class="group-header">
            <div>
              <div class="group-title-row">
                <h3 class="group-title">${esc(g.name)}</h3>
                <span class="badge ${g.enabled ? "badge-blue" : "badge-neutral"}">${g.enabled ? "已启用" : "已暂停"}</span>
                ${renderModeBadge(rs.mode)}
                <span class="badge badge-neutral">${schedBadge}</span>
                ${g.is_running_check ? '<span class="badge badge-warn">巡检执行中...</span>' : ""}
              </div>
              <div class="group-meta">
                <span>时区: ${esc(g.timezone)}</span>
                <span>默认阈值: ${g.default_traffic_threshold_gb} GiB</span>
                <span>DDNS: ${g.cloudflare_enabled ? esc(g.cloudflare_record_name) : "未启用"}</span>
                <span>活动 IP: ${esc(rs.active_ip || "-")}</span>
                <span>上次巡检: ${esc(rs.last_run_at || "尚未运行")}</span>
              </div>
            </div>
            <div class="btn-group">
              <button class="btn btn-primary btn-xs" data-act="run-group" data-gid="${g.id}">立即巡检</button>
              <button class="btn btn-secondary btn-xs" data-act="add-acc" data-gid="${g.id}">+ 添加账号</button>
              <button class="btn btn-secondary btn-xs" data-act="auto-split" data-gid="${g.id}">均分 24h</button>
              <button class="btn btn-secondary btn-xs" data-act="edit-group" data-gid="${g.id}">编辑组</button>
              ${g.cloudflare_enabled ? `<button class="btn btn-secondary btn-xs" data-act="test-cf" data-gid="${g.id}">测 CF</button>` : ""}
              <button class="btn btn-secondary btn-xs" data-act="test-tg" data-gid="${g.id}">测 TG</button>
              <button class="btn btn-danger-outline btn-xs" data-act="del-group" data-gid="${g.id}">删除</button>
            </div>
          </div>
          ${
            pinnedAcc
              ? `<div class="manual-banner">
                  <span>当前已手动锁定活动账号为：<strong>${esc(pinnedAcc.label)}</strong>（不受自动排班切换，但超限仍会自动故障转移）</span>
                  <button class="btn btn-secondary btn-xs" data-act="unpin" data-gid="${g.id}">恢复自动轮换</button>
                </div>`
              : ""
          }
          ${accountsHtml}
        </div>`;
      })
      .join("");
  }

  // Group card delegated actions
  $("groups-container").addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-act]");
    if (!btn) return;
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
        if (!confirm("确定删除该账号吗？")) return;
        await api(`/api/accounts/${aid}`, { method: "DELETE" });
        toast("账号已删除", "ok");
        loadOverview();
      } else if (act === "test-acc") {
        btn.disabled = true;
        toast("正在连接阿里云查询 CDT 与 ECS 状态...", "info");
        const res = await api(`/api/accounts/${aid}/test`, { method: "POST" });
        toast(res.detail, res.ok ? "ok" : "err");
        loadOverview(true);
      } else if (act === "pin") {
        await api(`/api/groups/${gid}/pin`, {
          method: "POST",
          body: JSON.stringify({ account_id: aid, run_immediately: true }),
        });
        toast("已手动锁定该账号并触发切换", "ok");
        loadOverview();
      } else if (act === "unpin") {
        await api(`/api/groups/${gid}/pin`, {
          method: "POST",
          body: JSON.stringify({ account_id: null, run_immediately: true }),
        });
        toast("已恢复自动轮换", "ok");
        loadOverview();
      } else if (act === "auto-split") {
        if (!confirm("将把组内所有启用账号按 24 小时均匀分配每日时段，确定继续？")) return;
        await api(`/api/groups/${gid}/auto-split`, { method: "POST" });
        toast("已按 24 小时均分所有启用账号的时段", "ok");
        loadOverview();
      } else if (act === "edit-group") {
        const g = state.overview.groups.find((x) => x.id === gid);
        if (g) openGroupModal(g);
      } else if (act === "del-group") {
        if (!confirm("确定删除整个轮换组及其下所有账号？此操作不可撤销。")) return;
        await api(`/api/groups/${gid}`, { method: "DELETE" });
        toast("轮换组已删除", "ok");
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
    } finally {
      btn.disabled = false;
    }
  });

  // ---------- Modals Helper ----------
  function openModal(id) { $(id).classList.remove("hidden"); }
  function closeModal(id) { $(id).classList.add("hidden"); }

  document.addEventListener("click", (e) => {
    const closeId = e.target.dataset?.close;
    if (closeId) closeModal(closeId);
  });

  // Group Modal
  function syncGroupModeFields() {
    const isRR = $("grp-schedule-mode").value === "round_robin_days";
    document.querySelectorAll(".grp-rr-only").forEach((el) => el.classList.toggle("hidden", !isRR));
  }
  $("grp-schedule-mode").addEventListener("change", syncGroupModeFields);

  function openGroupModal(group) {
    $("modal-group-title").textContent = group ? `编辑轮换组：${group.name}` : "新建轮换组";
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
    $("grp-cf-token").value = "";
    $("grp-cf-token-hint").textContent = group?.has_cloudflare_api_token
      ? `(已配置: ${group.cloudflare_api_token_masked})`
      : "";
    $("grp-cf-zone").value = group ? group.cloudflare_zone_id : "";
    $("grp-cf-record").value = group ? group.cloudflare_record_id : "";
    $("grp-cf-name").value = group ? group.cloudflare_record_name : "";

    $("grp-tg-token").value = "";
    $("grp-tg-token-hint").textContent = group?.has_telegram_bot_token
      ? `(已配置: ${group.telegram_bot_token_masked})`
      : "";
    $("grp-tg-chat").value = group ? group.telegram_chat_id : "";

    syncGroupModeFields();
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
      toast(id ? "轮换组已更新" : "轮换组创建成功", "ok");
      closeModal("modal-group");
      loadOverview();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // Account Modal & Dynamic Schedule Rows
  function addScheduleRow(rule = {}) {
    const wrap = $("schedule-rows");
    const row = document.createElement("div");
    row.className = "sched-row";
    const selectedDays = new Set(
      String(rule.weekdays || "1,2,3,4,5,6,7")
        .split(",")
        .map((x) => x.trim())
    );
    const dayLabels = [
      ["1", "周一"], ["2", "周二"], ["3", "周三"], ["4", "周四"],
      ["5", "周五"], ["6", "周六"], ["7", "周日"],
    ];
    row.innerHTML = `
      <div class="form-row">
        <div class="field">
          <label>规则名称</label>
          <input type="text" class="sc-name" value="${esc(rule.name || "")}" placeholder="如：白班 / 夜班" />
        </div>
        <div class="field">
          <label>开始 (HH:MM)</label>
          <input type="text" class="sc-start" value="${esc(rule.start_time || "00:00")}" placeholder="00:00" />
        </div>
        <div class="field">
          <label>结束 (HH:MM / 24:00)</label>
          <input type="text" class="sc-end" value="${esc(rule.end_time || "12:00")}" placeholder="12:00" />
        </div>
        <div class="field">
          <label>每月日期 (* / odd / even / 1-15)</label>
          <input type="text" class="sc-dom" value="${esc(rule.days_of_month || "*")}" placeholder="*" />
        </div>
        <div style="display:flex;align-items:flex-end;">
          <button type="button" class="btn btn-danger-outline btn-xs sc-remove">移除</button>
        </div>
      </div>
      <div class="weekday-picker">
        ${dayLabels
          .map(
            ([val, text]) => `
          <label class="weekday-chip">
            <input type="checkbox" class="sc-wd" value="${val}" ${selectedDays.has(val) ? "checked" : ""} />
            <span>${text}</span>
          </label>`
          )
          .join("")}
      </div>`;
    row.querySelector(".sc-remove").addEventListener("click", () => row.remove());
    wrap.appendChild(row);
  }

  $("btn-add-schedule-row").addEventListener("click", () => addScheduleRow());

  function openAccountModal(groupId, account) {
    $("modal-account-title").textContent = account ? `编辑账号：${account.label}` : "添加账号";
    $("acc-id").value = account ? account.id : "";
    $("acc-group-id").value = groupId;
    $("acc-label").value = account ? account.label : "";
    const g = state.overview?.groups.find((x) => x.id === groupId);
    $("acc-priority").value = account ? account.priority : (g?.accounts.length || 0) + 1;
    $("acc-enabled").checked = account ? account.enabled : true;
    $("acc-ak").value = account ? account.access_key_id : "";
    $("acc-sk").value = "";
    $("acc-sk").required = !account;
    $("acc-sk-hint").textContent = account?.has_access_key_secret
      ? `(已加密保存: ${account.access_key_secret_masked})`
      : "*";
    $("acc-region").value = account ? account.region_id : "cn-hongkong";
    $("acc-instance").value = account ? account.instance_id : "";
    $("acc-threshold").value = account?.traffic_threshold_gb ?? "";

    $("schedule-rows").innerHTML = "";
    const rules = account?.schedules?.length ? account.schedules : [{ start_time: "00:00", end_time: "12:00", weekdays: "1,2,3,4,5,6,7", days_of_month: "*" }];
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
      toast(id ? "账号已更新" : "账号添加成功", "ok");
      closeModal("modal-account");
      loadOverview();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // Import Legacy .env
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
      toast("旧版 .env 导入成功！", "ok");
      closeModal("modal-import");
      loadOverview();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  // ---------- Logs & Events ----------
  function switchLogSubtab(which) {
    state.activeLogSubtab = which;
    $("events-view").classList.toggle("hidden", which !== "events");
    $("rawlogs-view").classList.toggle("hidden", which !== "rawlogs");
    $("subtab-events-btn").className = `btn btn-sm ${which === "events" ? "btn-primary" : "btn-secondary"}`;
    $("subtab-rawlogs-btn").className = `btn btn-sm ${which === "rawlogs" ? "btn-primary" : "btn-secondary"}`;
    if (which === "events") loadEvents();
    else loadRawLogs();
  }

  $("subtab-events-btn").addEventListener("click", () => switchLogSubtab("events"));
  $("subtab-rawlogs-btn").addEventListener("click", () => switchLogSubtab("rawlogs"));

  async function loadEvents() {
    try {
      const level = $("event-level-filter").value;
      const events = await api(`/api/events?level=${encodeURIComponent(level)}&limit=100`);
      const list = $("events-list");
      if (!events.length) {
        list.innerHTML = `<div class="muted" style="padding:18px;text-align:center;">暂无事件记录</div>`;
        return;
      }
      list.innerHTML = events
        .map((ev) => {
          const cls =
            ev.level === "ERROR" ? "badge-red" : ev.level === "WARNING" ? "badge-warn" : "badge-blue";
          return `
          <div class="event-item">
            <div class="event-head">
              <span class="badge ${cls}">${esc(ev.level)}</span>
              <span class="badge badge-neutral">${esc(ev.group_name || "系统")}</span>
              <strong>${esc(ev.summary)}</strong>
              <span class="muted" style="margin-left:auto;">${esc(ev.created_at)}</span>
            </div>
            ${ev.detail ? `<div class="event-detail">${esc(ev.detail)}</div>` : ""}
          </div>`;
        })
        .join("");
    } catch (err) {
      toast(err.message, "err");
    }
  }

  async function loadRawLogs() {
    try {
      const level = $("log-level-filter").value;
      const search = $("log-search-input").value.trim();
      const data = await api(
        `/api/logs?level=${encodeURIComponent(level)}&search=${encodeURIComponent(search)}&limit=400`
      );
      $("log-disk-badge").textContent = `日志占用：${formatBytes(data.stats?.total_bytes || 0)} / 上限 ${formatBytes(
        (data.stats?.max_bytes_per_file || 0) * ((data.stats?.backup_count || 0) + 1)
      )}`;
      const lines = (data.entries || []).map((r) => `${r.ts} [${r.level}] ${r.logger}: ${r.message}`);
      $("rawlogs-box").textContent = lines.length ? lines.join("\n") : "（暂无匹配日志）";
      $("rawlogs-box").scrollTop = $("rawlogs-box").scrollHeight;
    } catch (err) {
      toast(err.message, "err");
    }
  }

  $("event-level-filter").addEventListener("change", loadEvents);
  $("btn-refresh-events").addEventListener("click", loadEvents);
  $("btn-clear-events").addEventListener("click", async () => {
    if (!confirm("确定清空所有事件历史记录？")) return;
    await api("/api/events", { method: "DELETE" });
    toast("事件历史已清空", "ok");
    loadEvents();
  });

  $("log-level-filter").addEventListener("change", loadRawLogs);
  $("btn-refresh-logs").addEventListener("click", loadRawLogs);
  $("btn-clear-logs").addEventListener("click", async () => {
    if (!confirm("确定清空磁盘日志文件与轮转备份？")) return;
    const res = await api("/api/logs", { method: "DELETE" });
    toast(`日志已清空，释放 ${formatBytes(res.freed_bytes)}`, "ok");
    loadRawLogs();
  });

  // ---------- Settings & Auto-Updater ----------
  async function loadSettings() {
    try {
      const [settings, upd] = await Promise.all([api("/api/settings"), api("/api/updater/status")]);
      $("set-tg-token").value = "";
      $("set-tg-token-hint").textContent = settings.has_global_telegram_bot_token
        ? `(已配置: ${settings.global_telegram_bot_token_masked})`
        : "";
      $("set-tg-chat-id").value = settings.global_telegram_chat_id || "";
      $("set-event-retention").value = settings.event_retention_count || 2000;

      $("set-github-repo").value = settings.github_repo || "showcode1024/cdt-panel";
      $("set-update-channel").value = settings.update_channel || "release";
      $("set-update-hours").value = settings.auto_update_check_hours || 6;
      $("set-auto-update").checked = !!settings.auto_update_enabled;

      renderUpdaterStatus(upd);
    } catch (err) {
      toast(err.message, "err");
    }
  }

  function renderUpdaterStatus(upd) {
    $("upd-mode-badge").textContent = `模式: ${upd.install_mode}`;
    $("upd-current").textContent = `v${upd.current_version}`;
    $("upd-latest").textContent = upd.latest_version || "点击下方按钮检查";
    $("upd-checked").textContent = upd.checked_at || "-";
    const notesBox = $("upd-notes-box");
    if (upd.release_notes || upd.last_error) {
      notesBox.classList.remove("hidden");
      notesBox.textContent = upd.last_error
        ? `检查异常: ${upd.last_error}`
        : `${upd.release_name ? upd.release_name + "\n\n" : ""}${upd.release_notes}`;
    } else {
      notesBox.classList.add("hidden");
    }
  }

  $("btn-check-update").addEventListener("click", async () => {
    const btn = $("btn-check-update");
    btn.disabled = true;
    try {
      const upd = await api("/api/updater/check", { method: "POST" });
      renderUpdaterStatus(upd);
      if (upd.last_error) toast(`检查失败: ${upd.last_error}`, "err");
      else if (upd.has_update) toast(`发现新版本 ${upd.latest_version}！`, "ok");
      else toast("当前已是最新版本", "ok");
    } catch (err) {
      toast(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  $("btn-apply-update").addEventListener("click", async () => {
    if (!confirm("确定从 GitHub 拉取最新版本并自动重启 CDT Panel？")) return;
    const btn = $("btn-apply-update");
    btn.disabled = true;
    try {
      const res = await api("/api/updater/apply", { method: "POST" });
      toast(res.message, res.ok ? "ok" : "err");
      if (res.ok && res.restarting) {
        setTimeout(() => location.reload(), 4500);
      }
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
      toast("更新策略已保存", "ok");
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
      toast("全局通知配置已保存", "ok");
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
      const res = await api("/api/auth/change-password", {
        method: "POST",
        body: JSON.stringify({
          current_password: $("pwd-current").value,
          new_username: $("pwd-new-user").value.trim() || null,
          new_password: $("pwd-new-pass").value,
        }),
      });
      $("pwd-current").value = "";
      $("pwd-new-pass").value = "";
      $("nav-user").textContent = res.username;
      toast("管理员账号密码已更新", "ok");
    } catch (err) {
      toast(err.message, "err");
    }
  });

  boot();
})();
