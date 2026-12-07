"""Background daemon scheduler for multiple rotation groups and auto-update checks."""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Optional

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
        self._last_dispatch: Dict[int, float] = {}
        self._last_update_check: float = 0.0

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

    def trigger_group_now(self, group_id: int, *, trigger: str = "manual") -> bool:
        if self.runner.is_group_running(group_id):
            return False
        self._last_dispatch[group_id] = time.monotonic()
        self._executor.submit(self.runner.run_group, group_id, trigger=trigger)
        return True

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
                    last = self._last_dispatch.get(gid, 0.0)
                    if now_m - last >= interval and not self.runner.is_group_running(gid):
                        self._last_dispatch[gid] = now_m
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
