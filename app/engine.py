"""N-account rotation execution engine with 3-stage zero-downtime handover."""

from __future__ import annotations

import logging
import socket
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from .aliyun_client import AliyunAccountClient, InstanceState
from .db import Database
from .ddns import DdnsResult, sync_cloudflare_a_record
from .notifier import send_telegram_message
from .schedule import account_threshold_gb, choose_rotation_decision
from .templates import format_account_blocks, render_notification

LOG = logging.getLogger("cdt_panel.engine")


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

    def _resolve_telegram(self, group: Dict[str, Any]) -> Tuple[str, str]:
        token = (group.get("telegram_bot_token") or "").strip()
        chat_id = (group.get("telegram_chat_id") or "").strip()
        if token and chat_id:
            return token, chat_id
        return (
            self.db.get_setting("global_telegram_bot_token", "").strip(),
            self.db.get_setting("global_telegram_chat_id", "").strip(),
        )

    def _notify(self, group: Dict[str, Any], text: str) -> bool:
        token, chat_id = self._resolve_telegram(group)
        if not token or not chat_id:
            return False
        return self.notify_fn(token, chat_id, text)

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
    ) -> Tuple[InstanceState, bool]:
        deadline = time.monotonic() + max(1, timeout_seconds)
        last_attempt = 0.0
        latest = InstanceState(error="尚未查询")
        while True:
            latest = client.describe_instance()
            ready = (
                self._active_ready(group, latest)
                if expected == "Running"
                else _state_matches(latest, expected)
            )
            if ready:
                return latest, True

            now_m = time.monotonic()
            if now_m - last_attempt >= 60 or last_attempt == 0.0:
                if expected == "Running":
                    client.start_instance(latest)
                else:
                    client.stop_instance_saving(latest)
                last_attempt = now_m

            if now_m >= deadline:
                return latest, False
            self.sleep_fn(min(poll_seconds, max(0.0, deadline - time.monotonic())))

    def _converge_all(
        self,
        clients: Dict[int, Any],
        expected: Dict[int, str],
        timeout_seconds: int,
        poll_seconds: int,
    ) -> Tuple[Dict[int, InstanceState], bool]:
        deadline = time.monotonic() + max(1, timeout_seconds)
        last_attempt: Dict[int, float] = {acc_id: 0.0 for acc_id in clients}
        final: Dict[int, InstanceState] = {}

        while True:
            final = {acc_id: client.describe_instance() for acc_id, client in clients.items()}
            pending = [
                acc_id for acc_id in clients if not _state_matches(final[acc_id], expected[acc_id])
            ]
            if not pending:
                return final, True

            now_m = time.monotonic()
            for acc_id in pending:
                if now_m - last_attempt[acc_id] >= 60 or last_attempt[acc_id] == 0.0:
                    if expected[acc_id] == "Running":
                        clients[acc_id].start_instance(final[acc_id])
                    else:
                        clients[acc_id].stop_instance_saving(final[acc_id])
                    last_attempt[acc_id] = now_m

            if now_m >= deadline:
                return final, False
            self.sleep_fn(min(poll_seconds, max(0.0, deadline - time.monotonic())))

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
            tr = traffic.get(aid, 0.0)
            st = states.get(aid, InstanceState())
            if st.error:
                st_str = f"查询失败({st.error[:80]})"
            else:
                st_str = f"{st.status or '-'} / {st.stopped_mode or '-'}"
                if st.public_ip:
                    st_str += f" ({st.public_ip})"
            lines.append(f"• {acc['label']}: {tr:.2f}/{th:.0f} GiB | {st_str}")
        return "\n".join(lines)

    @staticmethod
    def _format_ddns(result: DdnsResult) -> str:
        symbol = "成功" if result.ok else "失败"
        ttl = f"，TTL={result.dns_ttl_seconds}s" if result.dns_ttl_seconds else ""
        return f"DDNS：{symbol}（{result.action}，IP={result.ip or '-'}{ttl}；{result.detail}）"

    def run_group(self, group_id: int, *, trigger: str = "schedule") -> Dict[str, Any]:
        lock = self._get_group_lock(group_id)
        if not lock.acquire(blocking=False):
            return {"ok": True, "skipped": True, "reason": "该轮换组正在执行上一轮巡检"}

        self._running_groups[group_id] = trigger
        try:
            group = self.db.get_group(group_id, include_secrets=True)
            if not group:
                return {"ok": False, "error": "轮换组不存在"}
            if not group["enabled"] and trigger == "schedule":
                return {"ok": True, "skipped": True, "reason": "轮换组已禁用"}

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

            # 1. Query CDT traffic & initial ECS states for all enabled accounts
            traffic: Dict[int, float] = {}
            before: Dict[int, InstanceState] = {}
            for acc in enabled_accounts:
                aid = acc["id"]
                try:
                    traffic[aid] = clients[aid].get_cdt_traffic_gb()
                except Exception as exc:
                    LOG.error("[%s/%s] 查询 CDT 流量失败: %s", group["name"], acc["label"], exc)
                    self.db.update_account_telemetry(aid, error=str(exc))
                    self.db.record_event(
                        group_id=group_id,
                        group_name=group["name"],
                        level="ERROR",
                        event_type="api_error",
                        summary=f"{acc['label']} 查询 CDT 流量失败",
                        detail=str(exc),
                    )
                    return {"ok": False, "error": f"{acc['label']} 查询 CDT 流量失败: {exc}"}
                before[aid] = clients[aid].describe_instance()

            decision = choose_rotation_decision(group, enabled_accounts, traffic, now)
            wanted: Dict[int, str] = {
                aid: ("Running" if aid == decision.active_account_id else "StoppedSaving")
                for aid in clients
            }

            previous_active = state.get("active_account_id")
            previous_expected = state.get("expected") or {}
            previous_status = state.get("last_status") or {}

            scheduled_handover = not bootstrap and (
                state.get("pending_shift_key") == decision.shift_key
                or state.get("last_shift_key") != decision.shift_key
            )

            recovery_detected = (
                not bootstrap
                and decision.active_account_id is not None
                and previous_active == decision.active_account_id
                and previous_expected.get(str(decision.active_account_id)) == "Running"
                and previous_status.get(str(decision.active_account_id), {}).get("status") == "Running"
                and not before[decision.active_account_id].running
            )

            # Compact single-line summary log (instead of dumping huge JSON!)
            active_label = acc_by_id[decision.active_account_id]["label"] if decision.active_account_id else "NONE"
            traffic_brief = ", ".join(
                f"{acc['label']}={traffic[acc['id']]:.2f}G" for acc in enabled_accounts
            )
            LOG.info(
                "[%s] mode=%s active=%s trigger=%s traffic=[%s]",
                group["name"],
                decision.mode,
                active_label,
                trigger,
                traffic_brief,
            )

            verify_timeout = int(group.get("verify_timeout_seconds", 600) or 600)
            poll_seconds = int(group.get("poll_seconds", 15) or 15)
            cf_enabled = bool(group.get("cloudflare_enabled"))

            ddns_result = DdnsResult(True, "skipped", None, "未启用 Cloudflare DDNS")
            ddns_needed = False
            old_running_ids: List[int] = []
            handover_grace = 0
            final: Dict[int, InstanceState] = dict(before)
            converged = False

            if decision.mode == "circuit_breaker":
                final, converged = self._converge_all(clients, wanted, verify_timeout, poll_seconds)
            else:
                assert decision.active_account_id is not None
                active_id = decision.active_account_id
                old_running_ids = [
                    aid for aid in clients if aid != active_id and before[aid].running
                ]

                # Stage 1: bring new active instance up without touching old running instances
                active_state, active_ready = self._wait_for_instance(
                    group, clients[active_id], "Running", verify_timeout, poll_seconds
                )
                final = {
                    aid: (active_state if aid == active_id else clients[aid].describe_instance())
                    for aid in clients
                }

                if active_ready:
                    active_ip = active_state.public_ip
                    if cf_enabled:
                        ddns_needed = (
                            bootstrap
                            or scheduled_handover
                            or bool(old_running_ids)
                            or previous_active != active_id
                            or recovery_detected
                            or state.get("active_ip") != active_ip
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
                        if cf_enabled:
                            handover_grace = max(
                                int(group.get("dns_grace_seconds", 180) or 0),
                                ddns_result.dns_ttl_seconds or 0,
                            )
                        else:
                            handover_grace = int(group.get("dns_grace_seconds", 0) or 0)

                        if handover_grace > 0:
                            old_names = ", ".join(acc_by_id[i]["label"] for i in old_running_ids)
                            LOG.info(
                                "[%s] DDNS 完成，旧实例 [%s] 保留 %ss 后停机",
                                group["name"],
                                old_names,
                                handover_grace,
                            )
                            self.sleep_fn(handover_grace)

                        active_after_grace = clients[active_id].describe_instance()
                        ip_stable = (not cf_enabled) or (active_after_grace.public_ip == ddns_result.ip)
                        if self._active_ready(group, active_after_grace) and ip_stable:
                            final, converged = self._converge_all(
                                clients, wanted, verify_timeout, poll_seconds
                            )
                        else:
                            LOG.error(
                                "[%s] DNS 缓冲期后新实例不稳定或 IP 变化，保留旧实例不执行停机",
                                group["name"],
                            )
                            final = {
                                aid: (
                                    active_after_grace
                                    if aid == active_id
                                    else clients[aid].describe_instance()
                                )
                                for aid in clients
                            }
                    elif not old_running_ids and ddns_result.ok:
                        final, converged = self._converge_all(
                            clients, wanted, verify_timeout, poll_seconds
                        )
                    elif old_running_ids:
                        LOG.error("[%s] DDNS 失败，保留旧实例不执行 StopCharging", group["name"])
                else:
                    LOG.error(
                        "[%s] 新活动实例 %s 未在超时窗口内就绪，保留旧实例",
                        group["name"],
                        acc_by_id[active_id]["label"],
                    )

            # Persist per-account telemetry to SQLite for live dashboard
            for acc in enabled_accounts:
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

            context = self._format_context(group, enabled_accounts, traffic, final)
            old_names = ", ".join(acc_by_id[i]["label"] for i in old_running_ids)
            handover_note = (
                f"切换缓冲期保留旧实例 [{old_names}] {handover_grace} 秒。"
                if old_running_ids
                else "本轮无运行中的旧实例，无需缓冲。"
            )

            # Notifications & structured event log (rendered via editable Telegram HTML templates)
            import html as _html

            if ddns_result.action in {"updated", "unchanged"} and ddns_result.ok:
                ddns_short = "✅ 已同步"
            elif ddns_result.action == "skipped":
                ddns_short = "⏭ 未启用"
            else:
                ddns_short = "❌ 同步失败"

            tg_blocks = format_account_blocks(
                enabled_accounts,
                traffic,
                final,
                active_account_id=decision.active_account_id,
                ddns_short=ddns_short if cf_enabled else None,
            )
            tpl_vars = {
                "group": _html.escape(group["name"]),
                "shift": _html.escape(decision.shift_label or decision.shift_key),
                "active": _html.escape(active_label),
                "reason": _html.escape(decision.reason),
                "handover_note": _html.escape(handover_note),
                "ddns": _html.escape(self._format_ddns(ddns_result)),
                "ddns_short": ddns_short,
                "context": tg_blocks,
                "time": now.strftime("%Y-%m-%d %H:%M"),
            }
            if decision.mode == "circuit_breaker":
                if converged and state.get("mode") != "circuit_breaker":
                    msg = render_notification(self.db, "circuit_breaker", **tpl_vars)
                    self._notify(group, msg)
                    self.db.record_event(
                        group_id=group_id,
                        group_name=group["name"],
                        level="WARNING",
                        event_type="circuit_breaker",
                        summary="触发全组流量熔断，全员已节省停机",
                        detail=context,
                    )
                elif not converged and state.get("mode") != "circuit_breaker_pending":
                    msg = f"⚠️ [{group['name']}] 熔断停机未在窗口内完全确认\n{context}"
                    self._notify(group, msg)
                    self.db.record_event(
                        group_id=group_id,
                        group_name=group["name"],
                        level="ERROR",
                        event_type="circuit_breaker_failed",
                        summary="熔断停机超时未确认",
                        detail=context,
                    )
            elif scheduled_handover:
                if converged and ddns_result.ok:
                    msg = render_notification(self.db, "handover", **tpl_vars)
                    self._notify(group, msg)
                    self.db.record_event(
                        group_id=group_id,
                        group_name=group["name"],
                        level="INFO",
                        event_type="handover",
                        summary=f"换班完成 -> {active_label}",
                        detail=f"{self._format_ddns(ddns_result)}\n{context}",
                    )
                elif state.get("shift_exception_sent_for") != decision.shift_key:
                    msg = render_notification(self.db, "handover_failed", **tpl_vars)
                    self._notify(group, msg)
                    self.db.record_event(
                        group_id=group_id,
                        group_name=group["name"],
                        level="ERROR",
                        event_type="handover_failed",
                        summary=f"换班异常（目标 {active_label}）",
                        detail=f"{self._format_ddns(ddns_result)}\n{context}",
                    )
            elif recovery_detected:
                if converged and ddns_result.ok:
                    msg = render_notification(self.db, "recovery", **tpl_vars)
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
                    msg = render_notification(self.db, "recovery_failed", **tpl_vars)
                    self._notify(group, msg)
                    self.db.record_event(
                        group_id=group_id,
                        group_name=group["name"],
                        level="ERROR",
                        event_type="recovery_failed",
                        summary=f"抢占恢复失败 ({active_label})",
                        detail=f"{self._format_ddns(ddns_result)}\n{context}",
                    )
            elif previous_active is not None and previous_active != decision.active_account_id:
                label_event = "手动切换" if decision.mode == "manual" else "临时换班/故障转移"
                tpl_key = "manual_switch" if decision.mode == "manual" else "failover"
                if converged and ddns_result.ok:
                    msg = render_notification(self.db, tpl_key, **tpl_vars)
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
                    msg = "\n".join(
                        [
                            f"⚠️ [{group['name']}] {label_event}异常",
                            decision.reason,
                            self._format_ddns(ddns_result),
                            context,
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
            elif ddns_needed and not ddns_result.ok:
                msg = render_notification(self.db, "ddns_failed", **tpl_vars)
                self._notify(group, msg)
                self.db.record_event(
                    group_id=group_id,
                    group_name=group["name"],
                    level="ERROR",
                    event_type="ddns_failed",
                    summary="Cloudflare DDNS 同步失败",
                    detail=f"{self._format_ddns(ddns_result)}\n{context}",
                )
            elif bootstrap and converged:
                self.db.record_event(
                    group_id=group_id,
                    group_name=group["name"],
                    level="INFO",
                    event_type="bootstrap",
                    summary=f"首次巡检完成，当前活动账号：{active_label}",
                    detail=f"{self._format_ddns(ddns_result)}\n{context}",
                )

            # Daily summary notification (e.g. 23:58)
            summary_hm = (group.get("daily_summary_time") or "23:58").strip()
            today_str = now.date().isoformat()
            if now.strftime("%H:%M") == summary_hm and state.get("last_summary_date") != today_str:
                over_any = any(
                    traffic[a["id"]] >= account_threshold_gb(group, a) for a in enabled_accounts
                )
                warn = "⚠️ 已有账号达到或超过阈值" if over_any else "✅ 所有账号均未达到阈值"
                summary_msg = render_notification(
                    self.db, "daily_summary", summary_status=warn, **tpl_vars
                )
                self._notify(group, summary_msg)
                self.db.record_event(
                    group_id=group_id,
                    group_name=group["name"],
                    level="INFO",
                    event_type="daily_summary",
                    summary=f"已发送每日流量汇总 ({today_str})",
                    detail=context,
                )
                state["last_summary_date"] = today_str

            # Persist group runtime state
            state["initialized"] = True
            if bootstrap:
                state["last_shift_key"] = decision.shift_key
                state["pending_shift_key"] = None
                state["shift_exception_sent_for"] = None
            elif decision.mode == "circuit_breaker" and converged:
                state["last_shift_key"] = decision.shift_key
                state["pending_shift_key"] = None
                state["shift_exception_sent_for"] = None
            elif scheduled_handover and converged and ddns_result.ok:
                state["last_shift_key"] = decision.shift_key
                state["pending_shift_key"] = None
                state["shift_exception_sent_for"] = None
            elif scheduled_handover:
                state["pending_shift_key"] = decision.shift_key
                state["shift_exception_sent_for"] = decision.shift_key

            state["active_account_id"] = decision.active_account_id if converged else previous_active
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
            state["mode"] = (
                "circuit_breaker"
                if decision.mode == "circuit_breaker" and converged
                else "circuit_breaker_pending"
                if decision.mode == "circuit_breaker"
                else decision.mode
            )
            state["reason"] = decision.reason
            state["expected"] = {str(k): v for k, v in wanted.items()}
            state["last_status"] = {
                str(aid): {
                    "status": st.status,
                    "stopped_mode": st.stopped_mode,
                    "public_ip": st.public_ip,
                }
                for aid, st in final.items()
            }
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
