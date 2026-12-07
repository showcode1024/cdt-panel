"""Tests for 3-stage zero-downtime handover, preemption recovery, and bounded logging."""

from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from app.aliyun_client import InstanceState
from app.config import RuntimeConfig
from app.db import Database
from app.ddns import DdnsResult
from app.engine import GroupRunner
from app.logging_setup import clear_logs, get_log_stats, setup_logging
from app.security import SecretBox


class FakeAliyunClient:
    def __init__(
        self,
        acc_id: int,
        label: str,
        store: Dict[int, Dict[str, Any]],
        timeline: List[str],
    ) -> None:
        self.acc_id = acc_id
        self.label = label
        self.store = store
        self.timeline = timeline

    def get_cdt_traffic_gb(self) -> float:
        return float(self.store[self.acc_id]["traffic"])

    def describe_instance(self) -> InstanceState:
        st = self.store[self.acc_id]
        return InstanceState(
            status=st["status"],
            stopped_mode=st["stopped_mode"],
            public_ip=st["ip"],
            spot_strategy="SpotAsPriceGo",
        )

    def start_instance(self, current: InstanceState) -> bool:
        self.timeline.append(f"start:{self.label}")
        self.store[self.acc_id]["status"] = "Running"
        self.store[self.acc_id]["stopped_mode"] = "Not-applicable"
        return True

    def stop_instance_saving(self, current: InstanceState) -> bool:
        self.timeline.append(f"stop:{self.label}")
        self.store[self.acc_id]["status"] = "Stopped"
        self.store[self.acc_id]["stopped_mode"] = "StopCharging"
        return True


def _setup_db(tmp_path: Path) -> Database:
    box = SecretBox(tmp_path / ".secret.key")
    db = Database(tmp_path / "test.db", box)
    db.set_setting("global_telegram_bot_token", "fake-token")
    db.set_setting("global_telegram_chat_id", "12345")
    return db


def test_three_stage_zero_downtime_handover_order(tmp_path: Path):
    db = _setup_db(tmp_path)
    group = db.create_group(
        {
            "name": "HK Group",
            "dns_grace_seconds": 180,
            "cloudflare_enabled": True,
            "cloudflare_api_token": "cf-tok",
            "cloudflare_zone_id": "zone-1",
            "cloudflare_record_id": "rec-1",
            "cloudflare_record_name": "ecs.example.com",
        }
    )
    a1 = db.create_account(
        group["id"],
        {
            "label": "hk1",
            "priority": 1,
            "access_key_id": "ak1",
            "access_key_secret": "sk1",
            "region_id": "cn-hongkong",
            "instance_id": "i-1",
            "schedules": [{"start_time": "00:00", "end_time": "12:00", "weekdays": "*", "days_of_month": "*"}],
        },
    )
    a2 = db.create_account(
        group["id"],
        {
            "label": "hk2",
            "priority": 2,
            "access_key_id": "ak2",
            "access_key_secret": "sk2",
            "region_id": "cn-hongkong",
            "instance_id": "i-2",
            "schedules": [{"start_time": "12:00", "end_time": "24:00", "weekdays": "*", "days_of_month": "*"}],
        },
    )

    store = {
        a1["id"]: {"traffic": 20.0, "status": "Running", "stopped_mode": "Not-applicable", "ip": "1.1.1.1"},
        a2["id"]: {"traffic": 10.0, "status": "Stopped", "stopped_mode": "StopCharging", "ip": "2.2.2.2"},
    }
    timeline: List[str] = []
    notifications: List[str] = []

    def fake_ddns(**kwargs):
        timeline.append(f"ddns:{kwargs['public_ip']}")
        return DdnsResult(True, "updated", kwargs["public_ip"], "ok", dns_ttl_seconds=300)

    def fake_sleep(seconds: float):
        if seconds >= 60:
            timeline.append(f"grace:{int(seconds)}")

    def fake_notify(token: str, chat_id: str, text: str) -> bool:
        timeline.append("notify")
        notifications.append(text)
        return True

    # Seed initialized state on AM shift (a1 active)
    current_time = {"dt": datetime(2026, 12, 8, 11, 59)}
    runner = GroupRunner(
        db,
        client_factory=lambda acc: FakeAliyunClient(acc["id"], acc["label"], store, timeline),
        ddns_fn=fake_ddns,
        notify_fn=fake_notify,
        sleep_fn=fake_sleep,
        now_fn=lambda tz: current_time["dt"].replace(tzinfo=tz),
    )
    r1 = runner.run_group(group["id"])
    assert r1["ok"] and r1["active_account_id"] == a1["id"]

    # Advance to PM shift (12:00) -> must start hk2, update DDNS to 2.2.2.2, wait grace=max(180,300)=300, THEN stop hk1, THEN notify!
    timeline.clear()
    notifications.clear()
    current_time["dt"] = datetime(2026, 12, 8, 12, 0)
    r2 = runner.run_group(group["id"])
    assert r2["ok"] and r2["converged"] and r2["active_account_id"] == a2["id"]
    assert timeline == ["start:hk2", "ddns:2.2.2.2", "grace:300", "stop:hk1", "notify"]
    assert "换班完成" in notifications[0]


def test_preemption_recovery_and_circuit_breaker(tmp_path: Path):
    db = _setup_db(tmp_path)
    group = db.create_group({"name": "SG Group", "default_traffic_threshold_gb": 100.0})
    a1 = db.create_account(
        group["id"],
        {
            "label": "sg1",
            "priority": 1,
            "access_key_id": "ak1",
            "access_key_secret": "sk1",
            "region_id": "ap-southeast-1",
            "instance_id": "i-sg1",
            "schedules": [{"start_time": "00:00", "end_time": "24:00", "weekdays": "*", "days_of_month": "*"}],
        },
    )

    store = {
        a1["id"]: {"traffic": 10.0, "status": "Running", "stopped_mode": "Not-applicable", "ip": "3.3.3.3"},
    }
    timeline: List[str] = []
    notifications: List[str] = []

    runner = GroupRunner(
        db,
        client_factory=lambda acc: FakeAliyunClient(acc["id"], acc["label"], store, timeline),
        notify_fn=lambda _t, _c, text: notifications.append(text) or True,
        sleep_fn=lambda _s: None,
        now_fn=lambda tz: datetime(2026, 12, 8, 10, 0, tzinfo=tz),
    )
    runner.run_group(group["id"])

    # Simulate spot reclaim (unexpectedly Stopped)
    store[a1["id"]]["status"] = "Stopped"
    store[a1["id"]]["stopped_mode"] = "StopCharging"
    notifications.clear()
    res = runner.run_group(group["id"])
    assert res["ok"] and res["converged"]
    assert store[a1["id"]]["status"] == "Running"
    assert any("抢占恢复" in m for m in notifications)

    # Simulate exceeding traffic threshold -> circuit breaker stops instance
    store[a1["id"]]["traffic"] = 120.0
    notifications.clear()
    res2 = runner.run_group(group["id"])
    assert res2["mode"] == "circuit_breaker"
    assert store[a1["id"]]["status"] == "Stopped"
    assert store[a1["id"]]["stopped_mode"] == "StopCharging"
    assert any("全局熔断" in m for m in notifications)


def test_rotating_log_bounds_and_clear(tmp_path: Path):
    cfg = RuntimeConfig(
        root_dir=tmp_path,
        data_dir=tmp_path,
        db_path=tmp_path / "db.sqlite",
        secret_key_path=tmp_path / ".secret.key",
        log_dir=tmp_path / "logs",
        log_file=tmp_path / "logs" / "cdt_panel.log",
        host="127.0.0.1",
        port=8787,
        log_level="INFO",
        log_max_bytes=64 * 1024,
        log_backup_count=2,
        github_repo="showcode1024/cdt-panel",
        admin_username_env="",
        admin_password_env="",
    )
    setup_logging(cfg)
    import logging

    logger = logging.getLogger("cdt_panel.test")
    for i in range(600):
        logger.info("compact tick line %04d status=Running traffic=12.34GiB", i)

    stats = get_log_stats()
    assert stats["total_bytes"] > 0
    # Strict cap: active + 2 backups cannot exceed ~3 * max_bytes
    assert stats["total_bytes"] <= 64 * 1024 * 3 + 4096

    freed = clear_logs()
    assert freed > 0
    stats_after = get_log_stats()
    assert stats_after["total_bytes"] < 2048
