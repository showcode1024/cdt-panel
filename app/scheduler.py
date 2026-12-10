"""Background daemon scheduler for multiple rotation groups and auto-update checks."""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Optional, Set

from .db import Database
from .engine import GroupRunner

LOG = logging.getLogger("cdt_panel.scheduler")


class PanelScheduler:
    """Periodically dispatches enabled rotation groups and auto-update checks."""

    def __init__(
        self,
        db: Database,
        runner: GroupRunner,
        updater: Optional[object] = None,
    ) -> None:
        self.db = db
        self.runner = runner
        self.updater = updater
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="cdt-group")
        self._dispatch_lock = threading.Lock()
        self._last_dispatch: Dict[int, float] = {}
        self._last_update_check: float = 0.0
        self._watch_lock = threading.Lock()
        self._watching_accounts: Set[int] = set()

    @property
    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and not self._stop_event.is_set())

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="cdt-scheduler", daemon=True)
        self._thread.start()
        LOG.info("CDT Panel 后台调度器已启动")

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=5)
        self._executor.shutdown(wait=False)
        LOG.info("CDT Panel 后台调度器已停止")

    def stop_group(self, group_id: int) -> None:
        """Stop any active/pending checks for a disabled rotation group."""
        self.runner.cancel_group(group_id)
        with self._dispatch_lock:
            self._last_dispatch.pop(group_id, None)

    def resume_group(self, group_id: int, *, trigger_now: Optional[bool] = None) -> bool:
        """Re-enable checks for a rotation group and optionally trigger immediately."""
        self.runner.resume_group(group_id)
        with self._dispatch_lock:
            self._last_dispatch.pop(group_id, None)
        should_trigger = self.is_running if trigger_now is None else bool(trigger_now)
        if should_trigger:
            return self.trigger_group_now(group_id, trigger="manual")
        return False

    def trigger_group_now(self, group_id: int, *, trigger: str = "manual") -> bool:
        group = self.db.get_group(group_id, include_secrets=False)
        if not group or not group["enabled"]:
            return False
        with self._dispatch_lock:
            if self.runner.is_group_running(group_id):
                return False
            self._last_dispatch[group_id] = time.monotonic()
        self._executor.submit(self.runner.run_group, group_id, trigger=trigger)
        return True

    def watch_account_state(self, account_id: int, target: str) -> None:
        """Briefly poll an account's ECS state after a manual start/stop action."""
        if self._stop_event.is_set():
            return
        with self._watch_lock:
            if account_id in self._watching_accounts:
                return
            self._watching_accounts.add(account_id)
        threading.Thread(
            target=self._watch_account_loop,
            args=(account_id, target),
            name=f"cdt-watch-{account_id}",
            daemon=True,
        ).start()

    def _watch_account_loop(self, account_id: int, target: str) -> None:
        try:
            for idx in range(20):
                if self._stop_event.wait(3.0):
                    break
                acc = self.db.get_account(account_id, include_secrets=True)
                if not acc:
                    break
                client = self.runner.client_factory(acc)
                st = client.describe_instance()
                if st.error:
                    LOG.debug("[%s] 状态轮询查询失败: %s", acc["label"], st.error)
                    continue
                self.db.update_account_telemetry(
                    account_id,
                    status=st.status,
                    stopped_mode=st.stopped_mode,
                    public_ip=st.public_ip,
                    spot_strategy=st.spot_strategy,
                    error=None,
                    preserve_existing=False,
                )
                if target == "Running" and st.status == "Running":
                    break
                if target == "Stopped" and st.status == "Stopped":
                    break
                if idx >= 2 and target == "Running" and st.status == "Stopped":
                    break
                if idx >= 2 and target == "Stopped" and st.status == "Running":
                    break
        except Exception as exc:
            LOG.debug("实例 #%s 状态轮询异常: %s", account_id, exc)
        finally:
            with self._watch_lock:
                self._watching_accounts.discard(account_id)

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            now_m = time.monotonic()
            try:
                groups = self.db.list_groups(include_secrets=False)
                for group in groups:
                    if not group["enabled"]:
                        continue
                    gid = group["id"]
                    interval = max(15, int(group.get("check_interval_seconds", 60) or 60))
                    with self._dispatch_lock:
                        last = self._last_dispatch.get(gid, 0.0)
                        if now_m - last >= interval and not self.runner.is_group_running(gid):
                            self._last_dispatch[gid] = now_m
                            should_submit = True
                        else:
                            should_submit = False
                    if should_submit:
                        self._executor.submit(self.runner.run_group, gid, trigger="schedule")
            except Exception as exc:
                LOG.error("调度循环读取轮换组失败: %s", exc)

            # Only poll GitHub when auto-update is explicitly enabled (no constant background checks)
            try:
                if (
                    self.updater is not None
                    and self.db.get_setting("auto_update_enabled", "false").lower() == "true"
                ):
                    check_hours = max(1, int(self.db.get_setting("auto_update_check_hours", "6") or 6))
                    if now_m - self._last_update_check >= check_hours * 3600:
                        self._last_update_check = now_m
                        self._executor.submit(self._run_auto_update_check)
            except Exception as exc:
                LOG.error("自动更新定时检查调度异常: %s", exc)

            self._stop_event.wait(5.0)

    def _run_auto_update_check(self) -> None:
        if self.updater is None:
            return
        try:
            info = self.updater.check_for_updates()  # type: ignore[attr-defined]
            auto_enabled = self.db.get_setting("auto_update_enabled", "false").lower() == "true"
            if auto_enabled and info.get("has_update") and info.get("can_self_update"):
                LOG.info(
                    "自动更新已启用，发现新版本 %s -> %s，开始自动更新",
                    info.get("current_version"),
                    info.get("latest_version"),
                )
                self.updater.apply_update(restart=True)  # type: ignore[attr-defined]
        except Exception as exc:
            LOG.warning("后台自动更新检查失败: %s", exc)
