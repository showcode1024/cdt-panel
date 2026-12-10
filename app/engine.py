"""N-account rotation execution engine with 3-stage zero-downtime handover."""

from __future__ import annotations

import html as _html
import logging
import socket
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

from .aliyun_client import AliyunAccountClient, InstanceState, MonthlyBill
from .db import Database
from .ddns import DdnsResult, sync_cloudflare_a_record
from .notifier import send_telegram_message
from .schedule import account_threshold_gb, choose_rotation_decision
from .templates import format_account_blocks, format_bills_summary, render_notification

LOG = logging.getLogger("cdt_panel.engine")
MAX_AUTO_TTL_GRACE_SECONDS = 600
PREVIEW_BILL_CACHE_TTL_SECONDS = 300.0


def _tcp_health_check(status: InstanceState, port: int, timeout_seconds: int) -> bool:
    if port <= 0:
        return True
    if not status.public_ip:
        LOG.warning("TCP 健康检查需要公网 IP，但 ECS 未返回 IP/EIP")
        return False
    try:
        with socket.create_connection((status.public_ip, port), timeout=timeout_seconds):
            LOG.info("TCP 健康检查通过: %s:%s", status.public_ip, port)
            return True
    except OSError as exc:
        LOG.warning("TCP 健康检查未通过: %s:%s (%s)", status.public_ip, port, exc)
        return False


def _state_matches(actual: InstanceState, expected: str) -> bool:
    if expected == "Running":
        return actual.running
    return actual.stopped_saving


def _default_client_factory(account: Dict[str, Any]) -> AliyunAccountClient:
    return AliyunAccountClient(
        label=account["label"],
        access_key_id=account["access_key_id"],
        access_key_secret=account["access_key_secret"],
        region_id=account["region_id"],
        instance_id=account["instance_id"],
    )


class GroupRunner:
    """Runs rotation reconciliation for one group at a time with per-group locking."""

    def __init__(
        self,
        db: Database,
        *,
        client_factory: Callable[[Dict[str, Any]], Any] = _default_client_factory,
        ddns_fn: Callable[..., DdnsResult] = sync_cloudflare_a_record,
        notify_fn: Callable[[str, str, str], bool] = send_telegram_message,
        sleep_fn: Callable[[float], None] = time.sleep,
        now_fn: Optional[Callable[[ZoneInfo], datetime]] = None,
        healthcheck_fn: Callable[[InstanceState, int, int], bool] = _tcp_health_check,
    ) -> None:
        self.db = db
        self.client_factory = client_factory
        self.ddns_fn = ddns_fn
        self.notify_fn = notify_fn
        self.sleep_fn = sleep_fn
        self.now_fn = now_fn or (lambda tz: datetime.now(tz))
        self.healthcheck_fn = healthcheck_fn
        self._group_locks: Dict[int, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._running_groups: Dict[int, str] = {}
        self._cancel_guard = threading.Lock()
        self._cancel_events: Dict[int, threading.Event] = {}
        self._group_generations: Dict[int, int] = {}
        self._preview_bill_cache: Dict[Tuple[int, str], Tuple[float, Dict[int, MonthlyBill]]] = {}
        self._preview_cache_lock = threading.Lock()

    def _get_group_lock(self, group_id: int) -> threading.Lock:
        with self._locks_guard:
            lock = self._group_locks.get(group_id)
            if lock is None:
                lock = threading.Lock()
                self._group_locks[group_id] = lock
            return lock

    def is_group_running(self, group_id: int) -> bool:
        return group_id in self._running_groups

    def get_running_groups(self) -> Dict[int, str]:
        return dict(self._running_groups)

    def _get_cancel_token(self, group_id: int) -> Tuple[int, threading.Event]:
        with self._cancel_guard:
            gen = self._group_generations.get(group_id, 0)
            ev = self._cancel_events.get(group_id)
            if ev is None:
                ev = threading.Event()
                self._cancel_events[group_id] = ev
            return gen, ev

    def cancel_group(self, group_id: int) -> None:
        """Signal any running check on `group_id` to stop as soon as possible."""
        with self._cancel_guard:
            self._group_generations[group_id] = self._group_generations.get(group_id, 0) + 1
            ev = self._cancel_events.get(group_id)
            if ev is None:
                ev = threading.Event()
                self._cancel_events[group_id] = ev
            ev.set()

    def resume_group(self, group_id: int) -> None:
        """Clear cancellation state so `group_id` can run future checks."""
        with self._cancel_guard:
            self._group_generations[group_id] = self._group_generations.get(group_id, 0) + 1
            self._cancel_events[group_id] = threading.Event()

    def _is_cancelled(self, group_id: int, run_gen: int, cancel_ev: threading.Event) -> bool:
        if cancel_ev.is_set():
            return True
        with self._cancel_guard:
            return self._group_generations.get(group_id, 0) != run_gen

    def _sleep_interruptible(
        self,
        group_id: int,
        seconds: float,
        run_gen: int,
        cancel_ev: threading.Event,
    ) -> bool:
        """Sleep up to `seconds`, returning True immediately if cancelled."""
        if self._is_cancelled(group_id, run_gen, cancel_ev):
            return True
        if seconds <= 0:
            return False
        if self.sleep_fn is time.sleep:
            cancel_ev.wait(timeout=seconds)
            return self._is_cancelled(group_id, run_gen, cancel_ev)
        self.sleep_fn(seconds)
        return self._is_cancelled(group_id, run_gen, cancel_ev)

    def _resolve_telegram(self, group: Dict[str, Any]) -> Tuple[str, str]:
        token = (
            (group.get("telegram_bot_token") or "").strip()
            or self.db.get_setting("global_telegram_bot_token", "").strip()
        )
        chat_id = (
            (group.get("telegram_chat_id") or "").strip()
            or self.db.get_setting("global_telegram_chat_id", "").strip()
        )
        return token, chat_id

    def _notify(self, group: Dict[str, Any], text: str) -> bool:
        token, chat_id = self._resolve_telegram(group)
        if not token or not chat_id:
            return False
        return self.notify_fn(token, chat_id, text)

    @staticmethod
    def _fetch_monthly_bills(
        accounts: List[Dict[str, Any]],
        clients: Dict[int, Any],
        billing_cycle: str,
    ) -> Dict[int, MonthlyBill]:
        """Fetch current-month bills right before sending a Telegram notification.

        Deduplicates by AccessKey ID within the same group and never raises so billing
        permissions or transient BSS errors cannot block rotation notifications.
        """
        bills: Dict[int, MonthlyBill] = {}
        by_ak: Dict[str, MonthlyBill] = {}
        for acc in accounts:
            aid = acc["id"]
            client = clients.get(aid)
            if client is None or not hasattr(client, "get_monthly_bill"):
                continue
            ak = (acc.get("access_key_id") or "").strip()
            if ak and ak in by_ak:
                bills[aid] = by_ak[ak]
                continue
            try:
                bill = client.get_monthly_bill(billing_cycle)
            except Exception as exc:
                LOG.warning("[%s] 获取当月账单失败: %s", acc.get("label", aid), exc)
                bill = MonthlyBill(billing_cycle=billing_cycle, error="查询失败")
            if bill is not None:
                bills[aid] = bill
                if ak:
                    by_ak[ak] = bill
        return bills

    def _active_ready(self, group: Dict[str, Any], status: InstanceState) -> bool:
        return status.running and self.healthcheck_fn(
            status,
            int(group.get("healthcheck_port", 0) or 0),
            int(group.get("healthcheck_timeout_seconds", 5) or 5),
        )

    def _wait_for_instance(
        self,
        group: Dict[str, Any],
        client: Any,
        expected: str,
        timeout_seconds: int,
        poll_seconds: int,
        *,
        cancel_check: Optional[Callable[[], bool]] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
    ) -> Tuple[InstanceState, bool]:
        deadline = time.monotonic() + max(1, timeout_seconds)
        last_attempt = 0.0
        latest = InstanceState(error="尚未查询")
        wait_sleep = sleep_fn or self.sleep_fn
        while True:
            if cancel_check and cancel_check():
                return latest, False
            latest = client.describe_instance()
            ready = (
                self._active_ready(group, latest)
                if expected == "Running"
                else _state_matches(latest, expected)
            )
            if ready:
                return latest, True

            if cancel_check and cancel_check():
                return latest, False

            now_m = time.monotonic()
            if now_m - last_attempt >= 60 or last_attempt == 0.0:
                if expected == "Running":
                    client.start_instance(latest)
                else:
                    client.stop_instance_saving(latest)
                last_attempt = now_m

            if now_m >= deadline:
                return latest, False
            wait_sleep(min(poll_seconds, max(0.0, deadline - time.monotonic())))
            if cancel_check and cancel_check():
                return latest, False

    def _converge_all_detailed(
        self,
        clients: Dict[int, Any],
        expected: Dict[int, str],
        timeout_seconds: int,
        poll_seconds: int,
        *,
        cancel_check: Optional[Callable[[], bool]] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
    ) -> Tuple[Dict[int, InstanceState], bool, List[int]]:
        deadline = time.monotonic() + max(1, timeout_seconds)
        last_attempt: Dict[int, float] = {acc_id: 0.0 for acc_id in clients}
        final: Dict[int, InstanceState] = {}
        non_saving_stopped: List[int] = []
        non_saving_logged: Set[int] = set()
        wait_sleep = sleep_fn or self.sleep_fn

        while True:
            if cancel_check and cancel_check():
                return final, False, non_saving_stopped
            final = {acc_id: client.describe_instance() for acc_id, client in clients.items()}
            pending: List[int] = []
            non_saving_stopped: List[int] = []

            for acc_id in clients:
                st = final[acc_id]
                exp = expected[acc_id]
                if _state_matches(st, exp):
                    continue
                if exp == "StoppedSaving" and st.stopped_non_saving:
                    non_saving_stopped.append(acc_id)
                    if acc_id not in non_saving_logged:
                        non_saving_logged.add(acc_id)
                        label = getattr(clients[acc_id], "label", str(acc_id))
                        LOG.warning(
                            "[%s] 实例已处于 Stopped 但 StoppedMode=%s（非 StopCharging），"
                            "跳过重复停机等待，请检查阿里云控制台节省停机配置",
                            label,
                            st.stopped_mode,
                        )
                    continue
                pending.append(acc_id)

            if not pending:
                return final, True, non_saving_stopped

            if cancel_check and cancel_check():
                return final, False, non_saving_stopped

            now_m = time.monotonic()
            for acc_id in pending:
                if now_m - last_attempt[acc_id] >= 60 or last_attempt[acc_id] == 0.0:
                    if expected[acc_id] == "Running":
                        clients[acc_id].start_instance(final[acc_id])
                    else:
                        clients[acc_id].stop_instance_saving(final[acc_id])
                    last_attempt[acc_id] = now_m

            if now_m >= deadline:
                return final, False, non_saving_stopped
            wait_sleep(min(poll_seconds, max(0.0, deadline - time.monotonic())))
            if cancel_check and cancel_check():
                return final, False, non_saving_stopped

    def _converge_all(
        self,
        clients: Dict[int, Any],
        expected: Dict[int, str],
        timeout_seconds: int,
        poll_seconds: int,
    ) -> Tuple[Dict[int, InstanceState], bool]:
        final, converged, _ = self._converge_all_detailed(
            clients, expected, timeout_seconds, poll_seconds
        )
        return final, converged

    def _record_non_saving_warning(
        self,
        group: Dict[str, Any],
        state: Dict[str, Any],
        acc_by_id: Dict[int, Dict[str, Any]],
        final: Dict[int, InstanceState],
        non_saving_stopped: List[int],
        context: str,
    ) -> None:
        if not non_saving_stopped:
            state["non_saving_warned_key"] = None
            return
        non_saving_sig = ",".join(
            f"{aid}:{final[aid].stopped_mode or '-'}"
            for aid in sorted(non_saving_stopped)
        )
        if state.get("non_saving_warned_key") != non_saving_sig:
            affected_desc = "、".join(
                f"{acc_by_id[aid]['label']}(StoppedMode={final[aid].stopped_mode or '-'})"
                for aid in sorted(non_saving_stopped)
            )
            self.db.record_event(
                group_id=group["id"],
                group_name=group["name"],
                level="WARNING",
                event_type="non_saving_stopped",
                summary=f"部分待机实例未处于节省停机模式：{affected_desc}",
                detail=(
                    f"以下实例已处于 Stopped 状态但 StoppedMode 非 StopCharging，"
                    f"已跳过重复停机等待以避免阻塞轮换，请在阿里云控制台检查节省停机配置：\n"
                    f"{affected_desc}\n{context}"
                ),
            )
        state["non_saving_warned_key"] = non_saving_sig

    def _format_context(
        self,
        group: Dict[str, Any],
        accounts: List[Dict[str, Any]],
        traffic: Dict[int, float],
        states: Dict[int, InstanceState],
    ) -> str:
        lines = [f"轮换组：{group['name']}"]
        for acc in accounts:
            aid = acc["id"]
            th = account_threshold_gb(group, acc)
            tr_val = traffic.get(aid)
            if tr_val is not None:
                tr_str = f"{tr_val:.2f}"
            elif acc.get("last_traffic_gb") is not None:
                tr_str = f"{float(acc['last_traffic_gb']):.2f}*"
            else:
                tr_str = "-"
            st = states.get(aid, InstanceState())
            if st.error:
                st_str = f"查询失败({st.error[:80]})"
            else:
                st_str = f"{st.status or '-'} / {st.stopped_mode or '-'}"
                if st.public_ip:
                    st_str += f" ({st.public_ip})"
            lines.append(f"• {acc['label']}: {tr_str}/{th:.0f} GiB | {st_str}")
        return "\n".join(lines)

    @staticmethod
    def _format_ddns(result: DdnsResult) -> str:
        symbol = "成功" if result.ok else "失败"
        if getattr(result, "proxied", False):
            ttl = "，已代理(Proxied)"
        elif result.dns_ttl_seconds:
            ttl = f"，TTL={result.dns_ttl_seconds}s"
        else:
            ttl = ""
        return f"DDNS：{symbol}（{result.action}，IP={result.ip or '-'}{ttl}；{result.detail}）"

    def run_group(self, group_id: int, *, trigger: str = "schedule") -> Dict[str, Any]:
        lock = self._get_group_lock(group_id)
        if not lock.acquire(blocking=False):
            return {"ok": True, "skipped": True, "reason": "该轮换组正在执行上一轮巡检"}

        self._running_groups[group_id] = trigger
        try:
            run_gen, cancel_ev = self._get_cancel_token(group_id)
            group = self.db.get_group(group_id, include_secrets=True)
            if not group:
                return {"ok": False, "error": "轮换组不存在"}
            if not group["enabled"]:
                return {"ok": True, "skipped": True, "reason": "轮换组已关闭"}

            def is_cancelled() -> bool:
                return self._is_cancelled(group_id, run_gen, cancel_ev)

            def group_sleep(seconds: float) -> None:
                self._sleep_interruptible(group_id, seconds, run_gen, cancel_ev)

            def _cancelled_result() -> Dict[str, Any]:
                LOG.info("[%s] 轮换组已关闭，已停止本轮检查", group["name"])
                return {
                    "ok": True,
                    "skipped": True,
                    "cancelled": True,
                    "reason": "轮换组已关闭，已停止检查",
                }

            if is_cancelled():
                return _cancelled_result()

            enabled_accounts = [a for a in group["accounts"] if a["enabled"]]
            if not enabled_accounts:
                LOG.debug("[%s] 无启用账号，跳过", group["name"])
                return {"ok": True, "skipped": True, "reason": "无启用账号"}

            try:
                tz = ZoneInfo(group.get("timezone", "Asia/Shanghai"))
            except Exception:
                tz = ZoneInfo("Asia/Shanghai")
            now = self.now_fn(tz)

            state = dict(group.get("runtime_state") or {})
            bootstrap = not bool(state.get("initialized"))

            clients = {acc["id"]: self.client_factory(acc) for acc in enabled_accounts}
            acc_by_id = {acc["id"]: acc for acc in enabled_accounts}
            enabled_id_strs = {str(acc["id"]) for acc in enabled_accounts}

            previous_active = state.get("active_account_id")
            previous_expected = state.get("expected") or {}
            previous_status = state.get("last_status") or {}
            account_errors: Dict[str, str] = dict(state.get("account_errors") or {})

            # 1. Query CDT traffic & initial ECS states for all enabled accounts (fault-isolated)
            traffic: Dict[int, float] = {}
            before: Dict[int, InstanceState] = {}
            traffic_errors: Dict[int, str] = {}
            for acc in enabled_accounts:
                if is_cancelled():
                    return _cancelled_result()
                aid = acc["id"]
                try:
                    traffic[aid] = clients[aid].get_cdt_traffic_gb()
                except Exception as exc:
                    err_str = str(exc)
                    LOG.error("[%s/%s] 查询 CDT 流量失败: %s", group["name"], acc["label"], err_str)
                    traffic_errors[aid] = err_str
                    self.db.update_account_telemetry(aid, error=err_str, preserve_existing=True)
                    if account_errors.get(str(aid)) != err_str:
                        self.db.record_event(
                            group_id=group_id,
                            group_name=group["name"],
                            level="ERROR",
                            event_type="api_error",
                            summary=f"{acc['label']} 查询 CDT 流量失败",
                            detail=err_str,
                        )
                    account_errors[str(aid)] = err_str
                    continue
                account_errors.pop(str(aid), None)
                if is_cancelled():
                    return _cancelled_result()
                before[aid] = clients[aid].describe_instance()

            if is_cancelled():
                return _cancelled_result()

            account_errors = {k: v for k, v in account_errors.items() if k in enabled_id_strs}
            state["account_errors"] = account_errors

            if not traffic:
                state["last_run_at"] = now.isoformat(timespec="seconds")
                self.db.save_group_runtime_state(group_id, state)
                summary_err = "; ".join(
                    f"{acc_by_id[aid]['label']}: {err}" for aid, err in traffic_errors.items()
                )
                return {"ok": False, "error": f"全部启用账号查询 CDT 流量失败: {summary_err}"}

            healthy_accounts = [a for a in enabled_accounts if a["id"] not in traffic_errors]
            healthy_clients = {a["id"]: clients[a["id"]] for a in healthy_accounts}

            verify_timeout = int(group.get("verify_timeout_seconds", 600) or 600)
            poll_seconds = int(group.get("poll_seconds", 15) or 15)
            cf_enabled = bool(group.get("cloudflare_enabled"))

            # Split-brain safety: if previous active failed CDT query, check ECS once before starting another account
            if previous_active is not None and previous_active in traffic_errors and previous_active in clients:
                try:
                    prev_failed_state = clients[previous_active].describe_instance()
                except Exception as exc:
                    prev_failed_state = InstanceState(error=str(exc))
                if prev_failed_state.running:
                    prev_label = acc_by_id[previous_active]["label"]
                    LOG.warning(
                        "[%s] 原活动账号 %s 查询 CDT 流量失败但 ECS 仍在运行，保持其运行以防双活，仅确保其余健康备用实例停机",
                        group["name"],
                        prev_label,
                    )
                    wanted_healthy = {aid: "StoppedSaving" for aid in healthy_clients}
                    final_healthy, converged, non_saving_stopped = self._converge_all_detailed(
                        healthy_clients,
                        wanted_healthy,
                        verify_timeout,
                        poll_seconds,
                        cancel_check=is_cancelled,
                        sleep_fn=group_sleep,
                    )
                    if is_cancelled() and not converged:
                        return _cancelled_result()
                    for acc in healthy_accounts:
                        aid = acc["id"]
                        st = final_healthy.get(aid, InstanceState())
                        self.db.update_account_telemetry(
                            aid,
                            traffic_gb=traffic.get(aid),
                            status=st.status,
                            stopped_mode=st.stopped_mode,
                            public_ip=st.public_ip,
                            spot_strategy=st.spot_strategy,
                            error=st.error,
                        )

                    display_states_sb: Dict[int, InstanceState] = dict(final_healthy)
                    for aid, err_msg in traffic_errors.items():
                        display_states_sb[aid] = InstanceState(error=err_msg)
                    context_sb = self._format_context(group, enabled_accounts, traffic, display_states_sb)
                    self._record_non_saving_warning(
                        group, state, acc_by_id, final_healthy, non_saving_stopped, context_sb
                    )

                    state["initialized"] = True
                    state["active_account_id"] = previous_active
                    state["active_account_label"] = prev_label
                    if prev_failed_state.public_ip:
                        state["active_ip"] = prev_failed_state.public_ip
                    state["reason"] = (
                        f"原活动账号 {prev_label} 查询 CDT 流量失败({traffic_errors[previous_active]})，"
                        f"但实例仍在运行，暂保持现状以防双活"
                    )
                    next_expected = {k: v for k, v in previous_expected.items() if k in enabled_id_strs}
                    next_expected[str(previous_active)] = "Running"
                    for k, v in wanted_healthy.items():
                        next_expected[str(k)] = v
                    state["expected"] = next_expected

                    next_last_status = {k: v for k, v in previous_status.items() if k in enabled_id_strs}
                    next_last_status[str(previous_active)] = {
                        "status": prev_failed_state.status,
                        "stopped_mode": prev_failed_state.stopped_mode,
                        "public_ip": prev_failed_state.public_ip,
                    }
                    for aid, st in final_healthy.items():
                        next_last_status[str(aid)] = {
                            "status": st.status,
                            "stopped_mode": st.stopped_mode,
                            "public_ip": st.public_ip,
                        }
                    state["last_status"] = next_last_status
                    state["last_run_at"] = now.isoformat(timespec="seconds")
                    state["last_converged"] = converged
                    self.db.save_group_runtime_state(group_id, state)
                    return {
                        "ok": False,
                        "error": (
                            f"原活动账号 {prev_label} 查询 CDT 流量失败且 ECS 仍在运行，"
                            f"已保持原活动实例以防双活: {traffic_errors[previous_active]}"
                        ),
                        "converged": converged,
                        "mode": state.get("mode", "degraded"),
                        "active_account_id": previous_active,
                        "active_ip": state.get("active_ip"),
                        "ddns": state.get("last_ddns"),
                    }

            decision = choose_rotation_decision(group, healthy_accounts, traffic, now)
            wanted: Dict[int, str] = {
                aid: ("Running" if aid == decision.active_account_id else "StoppedSaving")
                for aid in healthy_clients
            }

            shift_changed = (
                state.get("pending_shift_key") == decision.shift_key
                or state.get("last_shift_key") != decision.shift_key
            )
            circuit_breaker_recovery = (
                not bootstrap
                and previous_active is None
                and state.get("mode") in {"circuit_breaker", "circuit_breaker_pending"}
                and decision.active_account_id is not None
            )
            scheduled_handover = (
                not bootstrap
                and not circuit_breaker_recovery
                and decision.mode == "normal"
                and shift_changed
                and (previous_active != decision.active_account_id)
            )

            recovery_detected = (
                not bootstrap
                and decision.active_account_id is not None
                and previous_active == decision.active_account_id
                and (
                    (
                        previous_expected.get(str(decision.active_account_id)) == "Running"
                        and previous_status.get(str(decision.active_account_id), {}).get("status") == "Running"
                    )
                    or state.get("recovery_pending_for") == decision.active_account_id
                )
                and not before[decision.active_account_id].running
            )

            # Compact single-line summary log (instead of dumping huge JSON!)
            active_label = acc_by_id[decision.active_account_id]["label"] if decision.active_account_id else "NONE"
            traffic_brief = ", ".join(
                f"{acc['label']}={traffic[acc['id']]:.2f}G"
                if acc["id"] in traffic
                else f"{acc['label']}=ERR"
                for acc in enabled_accounts
            )
            LOG.info(
                "[%s] mode=%s active=%s trigger=%s traffic=[%s]",
                group["name"],
                decision.mode,
                active_label,
                trigger,
                traffic_brief,
            )

            ddns_result = DdnsResult(True, "skipped", None, "未启用 Cloudflare DDNS")
            ddns_needed = False
            old_running_ids: List[int] = []
            handover_grace = 0
            final: Dict[int, InstanceState] = dict(before)
            converged = False
            non_saving_stopped: List[int] = []

            if decision.mode == "circuit_breaker":
                final, converged, non_saving_stopped = self._converge_all_detailed(
                    healthy_clients,
                    wanted,
                    verify_timeout,
                    poll_seconds,
                    cancel_check=is_cancelled,
                    sleep_fn=group_sleep,
                )
                if is_cancelled() and not converged:
                    return _cancelled_result()
            else:
                assert decision.active_account_id is not None
                active_id = decision.active_account_id
                old_running_ids = [
                    aid for aid in healthy_clients if aid != active_id and before[aid].running
                ]

                # Stage 1: bring new active instance up without touching old running instances
                active_state, active_ready = self._wait_for_instance(
                    group,
                    healthy_clients[active_id],
                    "Running",
                    verify_timeout,
                    poll_seconds,
                    cancel_check=is_cancelled,
                    sleep_fn=group_sleep,
                )
                if is_cancelled():
                    return _cancelled_result()
                final = {
                    aid: (active_state if aid == active_id else healthy_clients[aid].describe_instance())
                    for aid in healthy_clients
                }
                if is_cancelled():
                    return _cancelled_result()

                if active_ready:
                    active_ip = active_state.public_ip
                    if cf_enabled:
                        ddns_needed = (
                            bootstrap
                            or scheduled_handover
                            or circuit_breaker_recovery
                            or bool(old_running_ids)
                            or previous_active != active_id
                            or recovery_detected
                            or state.get("active_ip") != active_ip
                            or not state.get("last_ddns", {}).get("ok", True)
                            or trigger == "manual"
                        )
                        if not active_ip:
                            ddns_result = DdnsResult(False, "failed", None, "运行中的 ECS 未返回公网 IP/EIP")
                        elif ddns_needed:
                            ddns_result = self.ddns_fn(
                                api_token=group["cloudflare_api_token"],
                                zone_id=group["cloudflare_zone_id"],
                                record_id=group["cloudflare_record_id"],
                                record_name=group["cloudflare_record_name"],
                                public_ip=active_ip,
                            )
                        else:
                            ddns_result = DdnsResult(True, "unchanged", active_ip, "IP 未变化，跳过 DDNS")
                    else:
                        ddns_result = DdnsResult(True, "skipped", active_ip, "未启用 Cloudflare DDNS")

                    # Stage 2 & 3: DNS grace period -> re-verify new instance -> StopCharging old instances
                    if old_running_ids and ddns_result.ok:
                        configured_grace = int(group.get("dns_grace_seconds", 180) or 0)
                        if configured_grace <= 0:
                            handover_grace = 0
                        elif cf_enabled:
                            raw_ttl = ddns_result.dns_ttl_seconds or 0
                            ttl_grace = min(raw_ttl, MAX_AUTO_TTL_GRACE_SECONDS)
                            if raw_ttl > MAX_AUTO_TTL_GRACE_SECONDS:
                                LOG.warning(
                                    "[%s] Cloudflare 记录 TTL=%ss 超过上限，已截断缓冲期为 %ss 以免阻塞轮换组",
                                    group["name"],
                                    raw_ttl,
                                    MAX_AUTO_TTL_GRACE_SECONDS,
                                )
                            if (
                                ddns_result.action == "unchanged"
                                and state.get("last_ddns", {}).get("ok")
                                and state.get("last_ddns", {}).get("ip") == active_ip
                            ):
                                handover_grace = 0
                            else:
                                handover_grace = max(configured_grace, ttl_grace)
                        else:
                            handover_grace = configured_grace

                        if handover_grace > 0:
                            old_names = ", ".join(acc_by_id[i]["label"] for i in old_running_ids)
                            LOG.info(
                                "[%s] DDNS 完成，旧实例 [%s] 保留 %ss 后停机",
                                group["name"],
                                old_names,
                                handover_grace,
                            )
                            group_sleep(handover_grace)
                            if is_cancelled():
                                return _cancelled_result()

                        active_after_grace = healthy_clients[active_id].describe_instance()
                        if is_cancelled():
                            return _cancelled_result()
                        ip_stable = (not cf_enabled) or (active_after_grace.public_ip == ddns_result.ip)
                        if self._active_ready(group, active_after_grace) and ip_stable:
                            final, converged, non_saving_stopped = self._converge_all_detailed(
                                healthy_clients,
                                wanted,
                                verify_timeout,
                                poll_seconds,
                                cancel_check=is_cancelled,
                                sleep_fn=group_sleep,
                            )
                            if is_cancelled() and not converged:
                                return _cancelled_result()
                        else:
                            LOG.error(
                                "[%s] DNS 缓冲期后新实例不稳定或 IP 变化，保留旧实例不执行停机",
                                group["name"],
                            )
                            final = {
                                aid: (
                                    active_after_grace
                                    if aid == active_id
                                    else healthy_clients[aid].describe_instance()
                                )
                                for aid in healthy_clients
                            }
                    elif not old_running_ids and ddns_result.ok:
                        final, converged, non_saving_stopped = self._converge_all_detailed(
                            healthy_clients,
                            wanted,
                            verify_timeout,
                            poll_seconds,
                            cancel_check=is_cancelled,
                            sleep_fn=group_sleep,
                        )
                        if is_cancelled() and not converged:
                            return _cancelled_result()
                    elif old_running_ids:
                        LOG.error("[%s] DDNS 失败，保留旧实例不执行 StopCharging", group["name"])
                else:
                    LOG.error(
                        "[%s] 新活动实例 %s 未在超时窗口内就绪，保留旧实例",
                        group["name"],
                        acc_by_id[active_id]["label"],
                    )

            # Persist per-account telemetry to SQLite for healthy accounts (failed accounts preserved earlier)
            for acc in healthy_accounts:
                aid = acc["id"]
                st = final.get(aid, InstanceState())
                self.db.update_account_telemetry(
                    aid,
                    traffic_gb=traffic.get(aid),
                    status=st.status,
                    stopped_mode=st.stopped_mode,
                    public_ip=st.public_ip,
                    spot_strategy=st.spot_strategy,
                    error=st.error,
                )

            display_states: Dict[int, InstanceState] = dict(final)
            for aid, err_msg in traffic_errors.items():
                display_states[aid] = InstanceState(error=err_msg)
            display_traffic: Dict[int, float] = {
                acc["id"]: (
                    traffic[acc["id"]]
                    if acc["id"] in traffic
                    else float(acc.get("last_traffic_gb") or 0.0)
                )
                for acc in enabled_accounts
            }

            context = self._format_context(group, enabled_accounts, traffic, display_states)
            self._record_non_saving_warning(
                group, state, acc_by_id, final, non_saving_stopped, context
            )

            old_names = ", ".join(acc_by_id[i]["label"] for i in old_running_ids)
            handover_note = (
                f"切换缓冲期保留旧实例 [{old_names}] {handover_grace} 秒。"
                if old_running_ids
                else "本轮无运行中的旧实例，无需缓冲。"
            )

            # Notifications & structured event log (rendered via editable Telegram HTML templates)
            if ddns_result.action in {"updated", "unchanged"} and ddns_result.ok:
                ddns_short = "✅ 已同步"
            elif ddns_result.action == "skipped":
                ddns_short = "⏭ 未启用"
            else:
                ddns_short = "❌ 同步失败"

            billing_cycle = now.strftime("%Y-%m")
            cached_tpl_vars: Optional[Dict[str, Any]] = None

            def _get_tpl_vars() -> Dict[str, Any]:
                nonlocal cached_tpl_vars
                if cached_tpl_vars is not None:
                    return cached_tpl_vars
                bills = self._fetch_monthly_bills(enabled_accounts, clients, billing_cycle)
                tg_blocks = format_account_blocks(
                    enabled_accounts,
                    display_traffic,
                    display_states,
                    active_account_id=decision.active_account_id,
                    ddns_short=ddns_short if cf_enabled else None,
                    bills=bills or None,
                )
                cached_tpl_vars = {
                    "group": _html.escape(group["name"]),
                    "shift": _html.escape(decision.shift_label or decision.shift_key),
                    "active": _html.escape(active_label),
                    "reason": _html.escape(decision.reason),
                    "handover_note": _html.escape(handover_note),
                    "ddns": _html.escape(self._format_ddns(ddns_result)),
                    "ddns_short": ddns_short,
                    "bills": format_bills_summary(enabled_accounts, bills),
                    "context": tg_blocks,
                    "time": now.strftime("%Y-%m-%d %H:%M"),
                }
                return cached_tpl_vars

            run_succeeded = converged and ddns_result.ok

            if decision.mode == "circuit_breaker":
                if converged and state.get("mode") != "circuit_breaker":
                    msg = render_notification(self.db, "circuit_breaker", **_get_tpl_vars())
                    self._notify(group, msg)
                    self.db.record_event(
                        group_id=group_id,
                        group_name=group["name"],
                        level="WARNING",
                        event_type="circuit_breaker",
                        summary="触发全组流量熔断，全员已节省停机",
                        detail=context,
                    )
                elif not converged:
                    alert_key = f"circuit_breaker_pending:{decision.shift_key}"
                    if state.get("last_alert_key") != alert_key:
                        msg = (
                            f"⚠️ [{_html.escape(group['name'])}] 熔断停机未在窗口内完全确认\n"
                            f"{_html.escape(context)}"
                        )
                        self._notify(group, msg)
                        self.db.record_event(
                            group_id=group_id,
                            group_name=group["name"],
                            level="ERROR",
                            event_type="circuit_breaker_failed",
                            summary="熔断停机超时未确认",
                            detail=context,
                        )
                        state["last_alert_key"] = alert_key
            elif circuit_breaker_recovery:
                if run_succeeded:
                    vars_now = _get_tpl_vars()
                    msg = (
                        f"🟢 <b>CDT 熔断恢复报告（换班组：{_html.escape(group['name'])}）</b>\n\n"
                        f"🕒 <b>当前班次：</b>{_html.escape(decision.shift_label or decision.shift_key)}\n"
                        f"📌 <b>恢复说明：</b>{_html.escape(decision.reason)}\n"
                        f"━━━━━━━━━━━━━━\n\n"
                        f"{vars_now['context']}"
                    )
                    self._notify(group, msg)
                    self.db.record_event(
                        group_id=group_id,
                        group_name=group["name"],
                        level="INFO",
                        event_type="circuit_breaker_recovery",
                        summary=f"熔断恢复 -> {active_label}",
                        detail=f"{decision.reason}\n{self._format_ddns(ddns_result)}\n{context}",
                    )
                else:
                    alert_key = f"circuit_breaker_recovery_failed:{decision.shift_key}:{decision.active_account_id}"
                    if state.get("last_alert_key") != alert_key:
                        msg = "\n".join(
                            [
                                f"⚠️ [{_html.escape(group['name'])}] 熔断恢复异常",
                                _html.escape(decision.reason),
                                _html.escape(self._format_ddns(ddns_result)),
                                _html.escape(context),
                            ]
                        )
                        self._notify(group, msg)
                        self.db.record_event(
                            group_id=group_id,
                            group_name=group["name"],
                            level="ERROR",
                            event_type="circuit_breaker_recovery_failed",
                            summary=f"熔断恢复失败（目标 {active_label}）",
                            detail=f"{self._format_ddns(ddns_result)}\n{context}",
                        )
                        state["last_alert_key"] = alert_key
            elif scheduled_handover:
                if run_succeeded:
                    msg = render_notification(self.db, "handover", **_get_tpl_vars())
                    self._notify(group, msg)
                    self.db.record_event(
                        group_id=group_id,
                        group_name=group["name"],
                        level="INFO",
                        event_type="handover",
                        summary=f"换班完成 -> {active_label}",
                        detail=f"{self._format_ddns(ddns_result)}\n{context}",
                    )
                else:
                    alert_key = f"handover_failed:{decision.shift_key}:{decision.active_account_id}"
                    if (
                        state.get("last_alert_key") != alert_key
                        and state.get("shift_exception_sent_for") != decision.shift_key
                    ):
                        msg = render_notification(self.db, "handover_failed", **_get_tpl_vars())
                        self._notify(group, msg)
                        self.db.record_event(
                            group_id=group_id,
                            group_name=group["name"],
                            level="ERROR",
                            event_type="handover_failed",
                            summary=f"换班异常（目标 {active_label}）",
                            detail=f"{self._format_ddns(ddns_result)}\n{context}",
                        )
                        state["last_alert_key"] = alert_key
            elif recovery_detected:
                if run_succeeded:
                    msg = render_notification(self.db, "recovery", **_get_tpl_vars())
                    self._notify(group, msg)
                    self.db.record_event(
                        group_id=group_id,
                        group_name=group["name"],
                        level="WARNING",
                        event_type="recovery",
                        summary=f"抢占式实例 {active_label} 已自动拉起恢复",
                        detail=f"{self._format_ddns(ddns_result)}\n{context}",
                    )
                else:
                    alert_key = f"recovery_failed:{decision.active_account_id}"
                    if state.get("last_alert_key") != alert_key:
                        msg = render_notification(self.db, "recovery_failed", **_get_tpl_vars())
                        self._notify(group, msg)
                        self.db.record_event(
                            group_id=group_id,
                            group_name=group["name"],
                            level="ERROR",
                            event_type="recovery_failed",
                            summary=f"抢占恢复失败 ({active_label})",
                            detail=f"{self._format_ddns(ddns_result)}\n{context}",
                        )
                        state["last_alert_key"] = alert_key
            elif previous_active is not None and previous_active != decision.active_account_id:
                label_event = "手动切换" if decision.mode == "manual" else "临时换班/故障转移"
                tpl_key = "manual_switch" if decision.mode == "manual" else "failover"
                if run_succeeded:
                    msg = render_notification(self.db, tpl_key, **_get_tpl_vars())
                    self._notify(group, msg)
                    self.db.record_event(
                        group_id=group_id,
                        group_name=group["name"],
                        level="WARNING" if decision.mode == "failover" else "INFO",
                        event_type="failover" if decision.mode == "failover" else "manual_switch",
                        summary=f"{label_event} -> {active_label}",
                        detail=f"{decision.reason}\n{self._format_ddns(ddns_result)}\n{context}",
                    )
                else:
                    alert_key = f"failover_failed:{decision.mode}:{decision.active_account_id}:{decision.shift_key}"
                    if state.get("last_alert_key") != alert_key:
                        msg = "\n".join(
                            [
                                f"⚠️ [{_html.escape(group['name'])}] {_html.escape(label_event)}异常",
                                _html.escape(decision.reason),
                                _html.escape(self._format_ddns(ddns_result)),
                                _html.escape(context),
                            ]
                        )
                        self._notify(group, msg)
                        self.db.record_event(
                            group_id=group_id,
                            group_name=group["name"],
                            level="ERROR",
                            event_type="failover_failed",
                            summary=f"{label_event}失败（目标 {active_label}）",
                            detail=f"{self._format_ddns(ddns_result)}\n{context}",
                        )
                        state["last_alert_key"] = alert_key
            elif (
                not bootstrap
                and decision.mode == "failover"
                and previous_active == decision.active_account_id
                and state.get("mode") != "failover"
            ):
                if run_succeeded:
                    msg = render_notification(self.db, "failover", **_get_tpl_vars())
                    self._notify(group, msg)
                    self.db.record_event(
                        group_id=group_id,
                        group_name=group["name"],
                        level="WARNING",
                        event_type="failover",
                        summary=f"临时换班/故障转移 -> {active_label}",
                        detail=f"{decision.reason}\n{self._format_ddns(ddns_result)}\n{context}",
                    )
                else:
                    alert_key = f"failover_failed:failover:{decision.active_account_id}:{decision.shift_key}"
                    if state.get("last_alert_key") != alert_key:
                        msg = "\n".join(
                            [
                                f"⚠️ [{_html.escape(group['name'])}] 临时换班/故障转移异常",
                                _html.escape(decision.reason),
                                _html.escape(self._format_ddns(ddns_result)),
                                _html.escape(context),
                            ]
                        )
                        self._notify(group, msg)
                        self.db.record_event(
                            group_id=group_id,
                            group_name=group["name"],
                            level="ERROR",
                            event_type="failover_failed",
                            summary=f"临时换班/故障转移失败（目标 {active_label}）",
                            detail=f"{self._format_ddns(ddns_result)}\n{context}",
                        )
                        state["last_alert_key"] = alert_key
            elif ddns_needed and not ddns_result.ok:
                alert_key = f"ddns_failed:{decision.active_account_id}:{ddns_result.ip or ''}"
                if state.get("last_alert_key") != alert_key:
                    msg = render_notification(self.db, "ddns_failed", **_get_tpl_vars())
                    self._notify(group, msg)
                    self.db.record_event(
                        group_id=group_id,
                        group_name=group["name"],
                        level="ERROR",
                        event_type="ddns_failed",
                        summary="Cloudflare DDNS 同步失败",
                        detail=f"{self._format_ddns(ddns_result)}\n{context}",
                    )
                    state["last_alert_key"] = alert_key
            elif bootstrap and converged:
                self.db.record_event(
                    group_id=group_id,
                    group_name=group["name"],
                    level="INFO",
                    event_type="bootstrap",
                    summary=f"首次巡检完成，当前活动账号：{active_label}",
                    detail=f"{self._format_ddns(ddns_result)}\n{context}",
                )

            # Persist group runtime state
            state["initialized"] = True
            if run_succeeded:
                state["last_alert_key"] = None
                state["last_shift_key"] = decision.shift_key
                state["pending_shift_key"] = None
                state["shift_exception_sent_for"] = None
            elif bootstrap:
                state["last_shift_key"] = decision.shift_key
                state["pending_shift_key"] = None
                state["shift_exception_sent_for"] = None
            elif scheduled_handover:
                state["pending_shift_key"] = decision.shift_key
                state["shift_exception_sent_for"] = decision.shift_key

            if decision.mode == "circuit_breaker" or previous_active != decision.active_account_id:
                state["recovery_pending_for"] = None
            elif recovery_detected:
                state["recovery_pending_for"] = (
                    None if run_succeeded else decision.active_account_id
                )
            elif (
                run_succeeded
                and decision.active_account_id is not None
                and final[decision.active_account_id].running
            ):
                state["recovery_pending_for"] = None

            state["active_account_id"] = decision.active_account_id if run_succeeded else previous_active
            state["active_account_label"] = (
                acc_by_id[state["active_account_id"]]["label"]
                if state.get("active_account_id") in acc_by_id
                else None
            )
            if converged:
                if (
                    decision.active_account_id is not None
                    and final[decision.active_account_id].running
                ):
                    state["active_ip"] = final[decision.active_account_id].public_ip
                else:
                    state["active_ip"] = None
            if decision.mode == "circuit_breaker":
                state["mode"] = "circuit_breaker" if converged else "circuit_breaker_pending"
            elif run_succeeded or bootstrap:
                state["mode"] = decision.mode
            else:
                state["mode"] = state.get("mode") or decision.mode
            state["reason"] = decision.reason

            next_expected = {k: v for k, v in previous_expected.items() if k in enabled_id_strs}
            for k, v in wanted.items():
                next_expected[str(k)] = v
            state["expected"] = next_expected

            next_last_status = {k: v for k, v in previous_status.items() if k in enabled_id_strs}
            for aid, st in final.items():
                next_last_status[str(aid)] = {
                    "status": st.status,
                    "stopped_mode": st.stopped_mode,
                    "public_ip": st.public_ip,
                }
            state["last_status"] = next_last_status

            state["last_ddns"] = {
                "ok": ddns_result.ok,
                "action": ddns_result.action,
                "ip": ddns_result.ip,
                "detail": ddns_result.detail,
            }
            state["last_run_at"] = now.isoformat(timespec="seconds")
            state["last_converged"] = converged

            self.db.save_group_runtime_state(group_id, state)
            return {
                "ok": True,
                "converged": converged,
                "mode": state["mode"],
                "active_account_id": state["active_account_id"],
                "active_ip": state.get("active_ip"),
                "ddns": state["last_ddns"],
            }
        except Exception as exc:
            LOG.exception("[%s] 轮换组执行异常: %s", group_id, exc)
            self.db.record_event(
                group_id=group_id,
                group_name=f"#{group_id}",
                level="ERROR",
                event_type="exception",
                summary="轮换执行发生未捕获异常",
                detail=str(exc),
            )
            return {"ok": False, "error": str(exc)}
        finally:
            self._running_groups.pop(group_id, None)
            lock.release()

    def build_preview_variables(
        self,
        group_id: int,
        *,
        fetch_bills: bool = False,
        force_refresh_bills: bool = False,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """Build template variables from a group's live stored telemetry and optional monthly bills."""
        group = self.db.get_group(group_id, include_secrets=True)
        if not group:
            raise KeyError("轮换组不存在")

        accounts = [a for a in group["accounts"] if a["enabled"]] or list(group["accounts"])
        try:
            tz = ZoneInfo(group.get("timezone", "Asia/Shanghai"))
        except Exception:
            tz = ZoneInfo("Asia/Shanghai")
        now = self.now_fn(tz)

        traffic: Dict[int, float] = {
            acc["id"]: float(acc.get("last_traffic_gb") or 0.0)
            for acc in accounts
        }
        states: Dict[int, InstanceState] = {
            acc["id"]: InstanceState(
                status=acc.get("last_status"),
                stopped_mode=acc.get("last_stopped_mode"),
                public_ip=acc.get("last_public_ip"),
                spot_strategy=acc.get("last_spot_strategy"),
                error=acc.get("last_error"),
            )
            for acc in accounts
        }
        decision = choose_rotation_decision(group, accounts, traffic, now) if accounts else None

        state = dict(group.get("runtime_state") or {})
        acc_by_id = {acc["id"]: acc for acc in accounts}
        raw_active = state.get("active_account_id")
        if raw_active in acc_by_id:
            active_id: Optional[int] = raw_active
        else:
            active_id = decision.active_account_id if decision else None

        active_label = (
            acc_by_id[active_id]["label"]
            if active_id is not None and active_id in acc_by_id
            else (state.get("active_account_label") or "NONE")
        )
        shift_text = (
            (decision.shift_label or decision.shift_key)
            if decision
            else (state.get("last_shift_key") or "暂无排班")
        )
        reason_text = (
            (state.get("reason") or "").strip()
            or (decision.reason if decision else "")
            or "当前运行正常"
        )

        cf_enabled = bool(group.get("cloudflare_enabled"))
        last_ddns = state.get("last_ddns") or {}
        if not cf_enabled:
            ddns_short = "⏭ 未启用"
            ddns_text = self._format_ddns(
                DdnsResult(True, "skipped", state.get("active_ip"), "未启用 Cloudflare DDNS")
            )
        elif last_ddns:
            ddns_res = DdnsResult(
                bool(last_ddns.get("ok")),
                str(last_ddns.get("action") or "unchanged"),
                last_ddns.get("ip") or state.get("active_ip"),
                str(last_ddns.get("detail") or ""),
            )
            if ddns_res.action in {"updated", "unchanged"} and ddns_res.ok:
                ddns_short = "✅ 已同步"
            elif ddns_res.action == "skipped":
                ddns_short = "⏭ 未启用"
            else:
                ddns_short = "❌ 同步失败"
            ddns_text = self._format_ddns(ddns_res)
        else:
            ddns_short = "⏳ 待同步"
            ddns_text = "DDNS：尚未执行同步"

        billing_cycle = now.strftime("%Y-%m")
        cache_key = (group_id, billing_cycle)
        bills: Dict[int, MonthlyBill] = {}
        if accounts:
            cached: Optional[Dict[int, MonthlyBill]] = None
            if not force_refresh_bills:
                with self._preview_cache_lock:
                    entry = self._preview_bill_cache.get(cache_key)
                    if entry and (time.monotonic() - entry[0]) < PREVIEW_BILL_CACHE_TTL_SECONDS:
                        cached = entry[1]
            if cached is not None:
                bills = cached
            elif fetch_bills:
                clients = {acc["id"]: self.client_factory(acc) for acc in accounts}
                bills = self._fetch_monthly_bills(accounts, clients, billing_cycle)
                with self._preview_cache_lock:
                    self._preview_bill_cache[cache_key] = (time.monotonic(), bills)

        tg_blocks = (
            format_account_blocks(
                accounts,
                traffic,
                states,
                active_account_id=active_id,
                ddns_short=ddns_short if cf_enabled else None,
                bills=bills or None,
            )
            if accounts
            else "（该轮换组暂无账号）"
        )
        grace_s = int(group.get("dns_grace_seconds", 180) or 0)
        handover_note = f"当前配置的切换缓冲期为 {grace_s} 秒（实时状态预览）。"

        vars_dict: Dict[str, Any] = {
            "group": _html.escape(group["name"]),
            "shift": _html.escape(shift_text),
            "active": _html.escape(str(active_label)),
            "reason": _html.escape(reason_text),
            "handover_note": _html.escape(handover_note),
            "ddns": _html.escape(ddns_text),
            "ddns_short": ddns_short,
            "bills": format_bills_summary(accounts, bills),
            "context": tg_blocks,
            "time": now.strftime("%Y-%m-%d %H:%M"),
        }
        return group, vars_dict
