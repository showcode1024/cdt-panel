"""Comprehensive automated regression tests for fixed CDT Panel bugs."""

from __future__ import annotations

import http.client
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import types
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest
from fastapi.testclient import TestClient

import app.ddns as ddns_mod
import app.engine as engine_mod
import app.main as main_mod
from app.aliyun_client import AliyunAccountClient, InstanceState
from app.config import RuntimeConfig, load_dotenv_file
from app.db import Database
from app.ddns import DdnsResult, check_cloudflare_record, sync_cloudflare_a_record
from app.engine import GroupRunner
from app.logging_setup import get_ring_handler, setup_logging, tail_log_file
from app.schedule import validate_schedule_rule
from app.security import SecretBox
from app.updater import PanelUpdater
from app.version import __version__


# ---------------------------------------------------------------------------
# Shared test helpers
# ---------------------------------------------------------------------------


def _make_runtime(
    tmp_path: Path,
    *,
    admin_username_env: str = "",
    admin_password_env: str = "",
    log_max_bytes: int = 1024 * 1024,
) -> RuntimeConfig:
    return RuntimeConfig(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "cdt_panel.db",
        secret_key_path=tmp_path / "data" / ".secret.key",
        log_dir=tmp_path / "data" / "logs",
        log_file=tmp_path / "data" / "logs" / "cdt_panel.log",
        host="127.0.0.1",
        port=8787,
        log_level="INFO",
        log_max_bytes=log_max_bytes,
        log_backup_count=3,
        github_repo="showcode1024/cdt-panel",
        admin_username_env=admin_username_env,
        admin_password_env=admin_password_env,
    )


def _make_authed_client(tmp_path: Path) -> TestClient:
    cfg = _make_runtime(tmp_path)
    app = main_mod.create_app(runtime=cfg, start_scheduler=False)
    client = TestClient(app)
    resp = client.post("/api/auth/setup", json={"username": "admin", "password": "secret-password"})
    assert resp.status_code == 200
    return client


def _make_db(tmp_path: Path) -> Database:
    box = SecretBox(tmp_path / ".secret.key")
    db = Database(tmp_path / "test.db", box)
    db.set_setting("global_telegram_bot_token", "fake-global-token")
    db.set_setting("global_telegram_chat_id", "12345")
    return db


class FakeAliyunClient:
    """Configurable fake Aliyun client for deterministic engine tests."""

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
        entry = self.store[self.acc_id]
        err = entry.get("traffic_error")
        if err is not None:
            raise RuntimeError(err)
        return float(entry["traffic"])

    def describe_instance(self) -> InstanceState:
        st = self.store[self.acc_id]
        st["describe_calls"] = st.get("describe_calls", 0) + 1
        if st.get("describe_error"):
            return InstanceState(error=st["describe_error"])
        return InstanceState(
            status=st["status"],
            stopped_mode=st["stopped_mode"],
            public_ip=st["ip"],
            spot_strategy="SpotAsPriceGo",
        )

    def start_instance(self, current: InstanceState) -> bool:
        self.timeline.append(f"start:{self.label}")
        st = self.store[self.acc_id]
        if st.get("fail_start"):
            return False
        st["status"] = "Running"
        st["stopped_mode"] = "Not-applicable"
        return True

    def stop_instance_saving(self, current: InstanceState) -> bool:
        self.timeline.append(f"stop:{self.label}")
        st = self.store[self.acc_id]
        if st.get("fail_stop"):
            return False
        if current.status == "Stopped" and current.stopped_mode != "StopCharging":
            return False
        st["status"] = "Stopped"
        st["stopped_mode"] = "StopCharging"
        return True


def _install_fake_monotonic(monkeypatch: pytest.MonkeyPatch):
    """Install a deterministic monotonic clock that advances on fake sleep calls."""
    clock = {"t": 1000.0}
    monkeypatch.setattr(engine_mod.time, "monotonic", lambda: clock["t"])

    def advance_sleep(seconds: float) -> None:
        clock["t"] += max(float(seconds), 1.0)

    return clock, advance_sleep


def _make_tar_gz(entries: List[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in entries:
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class _FakeUrlResponse:
    def __init__(self, payload: bytes, status: int = 200) -> None:
        self._payload = payload
        self.status = status

    def read(self) -> bytes:
        return self._payload

    def __enter__(self) -> "_FakeUrlResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


class _InputTagCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.inputs_by_id: Dict[str, Dict[str, Optional[str]]] = {}

    def handle_starttag(self, tag: str, attrs: List[tuple[str, Optional[str]]]) -> None:
        if tag.lower() == "input":
            attr_map = {k.lower(): v for k, v in attrs}
            if attr_map.get("id"):
                self.inputs_by_id[attr_map["id"]] = attr_map


# ---------------------------------------------------------------------------
# 1. Bug #1 (aliyun_client.py): DescribeInstancesRequest JSON string arg
# ---------------------------------------------------------------------------


def test_bug01_describe_instance_passes_json_string_instance_ids(monkeypatch: pytest.MonkeyPatch):
    captured: Dict[str, Any] = {}

    class FakeDescribeInstancesRequest:
        def __init__(self) -> None:
            self.instance_ids: Any = None
            self.accept_format: Any = None
            captured["req"] = self

        def set_InstanceIds(self, value: Any) -> None:
            self.instance_ids = value

        def set_accept_format(self, fmt: str) -> None:
            self.accept_format = fmt

    class FakeAcsClient:
        def __init__(self, ak: str, sk: str, region: str, timeout: int = 20) -> None:
            captured["acs_init"] = (ak, sk, region, timeout)

        def do_action_with_exception(self, req: Any) -> bytes:
            captured["sent_req"] = req
            return json.dumps(
                {
                    "RequestId": "REQ-001",
                    "Instances": {
                        "Instance": [
                            {
                                "Status": "Running",
                                "StoppedMode": "Not-applicable",
                                "EipAddress": {"IpAddress": "47.243.10.20"},
                                "PublicIpAddress": {"IpAddress": ["47.243.99.99"]},
                                "SpotStrategy": "SpotAsPriceGo",
                            }
                        ]
                    },
                }
            ).encode("utf-8")

    # Stub aliyunsdkcore & aliyunsdkecs modules cleanly via sys.modules
    core_pkg = types.ModuleType("aliyunsdkcore")
    core_client_mod = types.ModuleType("aliyunsdkcore.client")
    core_client_mod.AcsClient = FakeAcsClient  # type: ignore[attr-defined]
    core_pkg.client = core_client_mod  # type: ignore[attr-defined]

    ecs_pkg = types.ModuleType("aliyunsdkecs")
    ecs_req_pkg = types.ModuleType("aliyunsdkecs.request")
    ecs_v_pkg = types.ModuleType("aliyunsdkecs.request.v20140526")
    desc_mod = types.ModuleType("aliyunsdkecs.request.v20140526.DescribeInstancesRequest")
    desc_mod.DescribeInstancesRequest = FakeDescribeInstancesRequest  # type: ignore[attr-defined]
    ecs_v_pkg.DescribeInstancesRequest = desc_mod  # type: ignore[attr-defined]
    ecs_req_pkg.v20140526 = ecs_v_pkg  # type: ignore[attr-defined]
    ecs_pkg.request = ecs_req_pkg  # type: ignore[attr-defined]

    for mod_name, mod_obj in {
        "aliyunsdkcore": core_pkg,
        "aliyunsdkcore.client": core_client_mod,
        "aliyunsdkecs": ecs_pkg,
        "aliyunsdkecs.request": ecs_req_pkg,
        "aliyunsdkecs.request.v20140526": ecs_v_pkg,
        "aliyunsdkecs.request.v20140526.DescribeInstancesRequest": desc_mod,
    }.items():
        monkeypatch.setitem(sys.modules, mod_name, mod_obj)

    client = AliyunAccountClient(
        label="hk1",
        access_key_id="ak-test",
        access_key_secret="sk-test",
        region_id="cn-hongkong",
        instance_id="i-test-123",
    )
    state = client.describe_instance()

    req = captured["req"]
    assert captured["sent_req"] is req
    assert isinstance(req.instance_ids, str)
    assert req.instance_ids == '["i-test-123"]'
    assert json.loads(req.instance_ids) == ["i-test-123"]
    assert req.accept_format == "json"
    assert state.error is None
    assert state.status == "Running"
    assert state.stopped_mode == "Not-applicable"
    assert state.public_ip == "47.243.10.20"
    assert state.spot_strategy == "SpotAsPriceGo"


# ---------------------------------------------------------------------------
# 2. Bug #2 (engine.py + db.py): CDT fault isolation, telemetry preservation,
#    error event dedup, and split-brain guard
# ---------------------------------------------------------------------------


def test_bug02_standby_cdt_error_isolation_preservation_and_dedup(tmp_path: Path):
    db = _make_db(tmp_path)
    group = db.create_group({"name": "Isolation Group", "default_traffic_threshold_gb": 100.0})
    a1 = db.create_account(
        group["id"],
        {
            "label": "hk1",
            "priority": 1,
            "access_key_id": "ak1",
            "access_key_secret": "sk1",
            "region_id": "cn-hongkong",
            "instance_id": "i-1",
            "schedules": [{"start_time": "00:00", "end_time": "24:00", "weekdays": "*", "days_of_month": "*"}],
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
            "schedules": [],
        },
    )
    a3 = db.create_account(
        group["id"],
        {
            "label": "hk3",
            "priority": 3,
            "access_key_id": "ak3",
            "access_key_secret": "sk3",
            "region_id": "cn-hongkong",
            "instance_id": "i-3",
            "schedules": [],
        },
    )

    store: Dict[int, Dict[str, Any]] = {
        a1["id"]: {"traffic": 20.0, "status": "Running", "stopped_mode": "Not-applicable", "ip": "1.1.1.1"},
        a2["id"]: {"traffic": 10.0, "status": "Stopped", "stopped_mode": "StopCharging", "ip": "2.2.2.2"},
        a3["id"]: {"traffic": 5.0, "status": "Stopped", "stopped_mode": "StopCharging", "ip": "3.3.3.3"},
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

    # Tick 1: healthy baseline populates telemetry for all accounts
    r1 = runner.run_group(group["id"])
    assert r1["ok"] and r1["active_account_id"] == a1["id"]

    # Tick 2: standby a3 fails CDT query -> a1 still checked normally, a3 preserves status & IP
    store[a3["id"]]["traffic_error"] = "CDT ReadTimeout"
    store[a1["id"]]["traffic"] = 35.0
    r2 = runner.run_group(group["id"])
    assert r2["ok"] and r2["converged"] and r2["active_account_id"] == a1["id"]

    a3_after = db.get_account(a3["id"])
    assert a3_after is not None
    assert a3_after["last_status"] == "Stopped"
    assert a3_after["last_public_ip"] == "3.3.3.3"
    assert a3_after["last_stopped_mode"] == "StopCharging"
    assert a3_after["last_error"] == "CDT ReadTimeout"

    api_errors = [e for e in db.list_events(group_id=group["id"]) if e["event_type"] == "api_error"]
    assert len(api_errors) == 1

    # Tick 3: a1 exceeds threshold while a3 still has the SAME CDT error -> fails over to a2, no duplicate api_error!
    store[a1["id"]]["traffic"] = 120.0
    r3 = runner.run_group(group["id"])
    assert r3["ok"] and r3["converged"]
    assert r3["mode"] == "failover"
    assert r3["active_account_id"] == a2["id"]
    assert store[a2["id"]]["status"] == "Running"
    assert store[a1["id"]]["status"] == "Stopped"

    api_errors_after = [e for e in db.list_events(group_id=group["id"]) if e["event_type"] == "api_error"]
    assert len(api_errors_after) == 1

    # Tick 4: a2 also exceeds threshold while a3 still fails -> circuit breaker still triggers cleanly!
    store[a2["id"]]["traffic"] = 130.0
    r4 = runner.run_group(group["id"])
    assert r4["ok"] and r4["converged"]
    assert r4["mode"] == "circuit_breaker"
    assert r4["active_account_id"] is None
    assert store[a2["id"]]["status"] == "Stopped"
    assert store[a2["id"]]["stopped_mode"] == "StopCharging"

    api_errors_final = [e for e in db.list_events(group_id=group["id"]) if e["event_type"] == "api_error"]
    assert len(api_errors_final) == 1


def test_bug02_split_brain_guard_when_previous_active_cdt_fails(tmp_path: Path):
    db = _make_db(tmp_path)
    group = db.create_group({"name": "SplitBrain Group"})
    a1 = db.create_account(
        group["id"],
        {
            "label": "hk1",
            "priority": 1,
            "access_key_id": "ak1",
            "access_key_secret": "sk1",
            "region_id": "cn-hongkong",
            "instance_id": "i-1",
            "schedules": [{"start_time": "00:00", "end_time": "24:00", "weekdays": "*", "days_of_month": "*"}],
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
            "schedules": [],
        },
    )

    store: Dict[int, Dict[str, Any]] = {
        a1["id"]: {"traffic": 10.0, "status": "Running", "stopped_mode": "Not-applicable", "ip": "1.1.1.1"},
        a2["id"]: {"traffic": 10.0, "status": "Stopped", "stopped_mode": "StopCharging", "ip": "2.2.2.2"},
    }
    timeline: List[str] = []
    runner = GroupRunner(
        db,
        client_factory=lambda acc: FakeAliyunClient(acc["id"], acc["label"], store, timeline),
        notify_fn=lambda _t, _c, _text: True,
        sleep_fn=lambda _s: None,
        now_fn=lambda tz: datetime(2026, 12, 8, 10, 0, tzinfo=tz),
    )

    # Tick 1: establish a1 as active
    r1 = runner.run_group(group["id"])
    assert r1["ok"] and r1["active_account_id"] == a1["id"]

    # Tick 2: a1 fails CDT query while ECS is still Running -> must NOT start a2 or stop a1
    timeline.clear()
    store[a1["id"]]["traffic_error"] = "CDT Throttling"
    r2 = runner.run_group(group["id"])
    assert r2["ok"] is False
    assert r2["active_account_id"] == a1["id"]
    assert "防双活" in r2["error"]
    assert store[a1["id"]]["status"] == "Running"
    assert store[a2["id"]]["status"] == "Stopped"
    assert "start:hk2" not in timeline
    assert "stop:hk1" not in timeline


# ---------------------------------------------------------------------------
# 3. Bug #3 (engine.py + aliyun_client.py): non-saving stopped standby
# ---------------------------------------------------------------------------


def test_bug03_non_saving_stopped_standby_converges_without_waiting(tmp_path: Path):
    db = _make_db(tmp_path)
    group = db.create_group({"name": "NonSaving Group", "verify_timeout_seconds": 600, "poll_seconds": 15})
    a1 = db.create_account(
        group["id"],
        {
            "label": "hk1",
            "priority": 1,
            "access_key_id": "ak1",
            "access_key_secret": "sk1",
            "region_id": "cn-hongkong",
            "instance_id": "i-1",
            "schedules": [{"start_time": "00:00", "end_time": "24:00", "weekdays": "*", "days_of_month": "*"}],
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
            "schedules": [],
        },
    )

    store: Dict[int, Dict[str, Any]] = {
        a1["id"]: {"traffic": 10.0, "status": "Running", "stopped_mode": "Not-applicable", "ip": "1.1.1.1"},
        a2["id"]: {"traffic": 5.0, "status": "Stopped", "stopped_mode": "KeepCharging", "ip": "2.2.2.2"},
    }
    timeline: List[str] = []
    sleep_calls: List[float] = []

    runner = GroupRunner(
        db,
        client_factory=lambda acc: FakeAliyunClient(acc["id"], acc["label"], store, timeline),
        notify_fn=lambda _t, _c, _text: True,
        sleep_fn=lambda s: sleep_calls.append(s),
        now_fn=lambda tz: datetime(2026, 12, 8, 10, 0, tzinfo=tz),
    )

    # Tick 1: KeepCharging -> finishes immediately without sleeping, converges, records WARNING once
    r1 = runner.run_group(group["id"])
    assert r1["ok"] is True
    assert r1["converged"] is True
    assert r1["active_account_id"] == a1["id"]
    assert sleep_calls == []
    assert "stop:hk2" not in timeline

    warnings = [e for e in db.list_events(group_id=group["id"]) if e["event_type"] == "non_saving_stopped"]
    assert len(warnings) == 1
    assert warnings[0]["level"] == "WARNING"
    assert "KeepCharging" in warnings[0]["summary"]

    # Tick 2: same KeepCharging state -> still no sleep and deduplicated event
    r2 = runner.run_group(group["id"])
    assert r2["ok"] is True and r2["converged"] is True
    assert sleep_calls == []
    warnings_2 = [e for e in db.list_events(group_id=group["id"]) if e["event_type"] == "non_saving_stopped"]
    assert len(warnings_2) == 1

    # Tick 3: Not-applicable stopped_mode -> also finishes immediately and updates warning once
    store[a2["id"]]["stopped_mode"] = "Not-applicable"
    r3 = runner.run_group(group["id"])
    assert r3["ok"] is True and r3["converged"] is True
    assert sleep_calls == []
    warnings_3 = [e for e in db.list_events(group_id=group["id"]) if e["event_type"] == "non_saving_stopped"]
    assert len(warnings_3) == 2
    assert "Not-applicable" in warnings_3[0]["summary"]

    # Tick 4: deduplicated again for Not-applicable
    r4 = runner.run_group(group["id"])
    assert r4["ok"] is True and r4["converged"] is True
    assert len([e for e in db.list_events(group_id=group["id"]) if e["event_type"] == "non_saving_stopped"]) == 2


# ---------------------------------------------------------------------------
# 4. Bug #4 (engine.py + ddns.py): DNS grace cap, zero grace, proxied TTL
# ---------------------------------------------------------------------------


def test_bug04_handover_grace_capped_at_600_and_zero_grace_skips_sleep(tmp_path: Path):
    def _run_handover(
        sub_dir: Path,
        *,
        dns_grace_seconds: int,
        ttl_seconds: int,
        cloudflare_enabled: bool = True,
    ) -> List[str]:
        db = _make_db(sub_dir)
        group = db.create_group(
            {
                "name": f"Grace-{dns_grace_seconds}-{cloudflare_enabled}",
                "dns_grace_seconds": dns_grace_seconds,
                "cloudflare_enabled": cloudflare_enabled,
                "cloudflare_api_token": "cf-tok" if cloudflare_enabled else "",
                "cloudflare_zone_id": "zone-1" if cloudflare_enabled else "",
                "cloudflare_record_id": "rec-1" if cloudflare_enabled else "",
                "cloudflare_record_name": "ecs.example.com" if cloudflare_enabled else "",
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
            a1["id"]: {"traffic": 10.0, "status": "Running", "stopped_mode": "Not-applicable", "ip": "1.1.1.1"},
            a2["id"]: {"traffic": 10.0, "status": "Stopped", "stopped_mode": "StopCharging", "ip": "2.2.2.2"},
        }
        timeline: List[str] = []
        cur_time = {"dt": datetime(2026, 12, 8, 11, 59)}

        def fake_ddns(**kw):
            timeline.append(f"ddns:{kw['public_ip']}")
            return DdnsResult(
                True, "updated", kw["public_ip"], "ok", dns_ttl_seconds=ttl_seconds, proxied=False
            )

        runner = GroupRunner(
            db,
            client_factory=lambda acc: FakeAliyunClient(acc["id"], acc["label"], store, timeline),
            ddns_fn=fake_ddns,
            notify_fn=lambda _t, _c, _text: True,
            sleep_fn=lambda s: timeline.append(f"sleep:{int(s)}"),
            now_fn=lambda tz: cur_time["dt"].replace(tzinfo=tz),
        )
        r1 = runner.run_group(group["id"])
        assert r1["ok"] and r1["active_account_id"] == a1["id"]

        timeline.clear()
        cur_time["dt"] = datetime(2026, 12, 8, 12, 0)
        r2 = runner.run_group(group["id"])
        assert r2["ok"] and r2["converged"] and r2["active_account_id"] == a2["id"]
        return timeline

    # Case A: ttl=86400, configured dns_grace_seconds=180 -> handover grace capped at 600s (not 86400s)
    tl_capped = _run_handover(tmp_path / "capped", dns_grace_seconds=180, ttl_seconds=86400)
    ddns_idx = tl_capped.index("ddns:2.2.2.2")
    stop_idx = tl_capped.index("stop:hk1")
    assert tl_capped[ddns_idx + 1 : stop_idx] == ["sleep:600"]

    # Case B: dns_grace_seconds=0 -> handover_grace == 0 (zero grace sleep between DDNS and stop)
    tl_zero_cf = _run_handover(tmp_path / "zero_cf", dns_grace_seconds=0, ttl_seconds=300)
    ddns_idx_z = tl_zero_cf.index("ddns:2.2.2.2")
    stop_idx_z = tl_zero_cf.index("stop:hk1")
    assert tl_zero_cf[ddns_idx_z + 1 : stop_idx_z] == []

    # Case C: dns_grace_seconds=0 without Cloudflare -> also zero grace sleep
    tl_zero_nocf = _run_handover(
        tmp_path / "zero_nocf", dns_grace_seconds=0, ttl_seconds=0, cloudflare_enabled=False
    )
    assert tl_zero_nocf == ["start:hk2", "sleep:15", "stop:hk1", "sleep:15"]


def test_bug04_ddns_proxied_ttl_is_zero(monkeypatch: pytest.MonkeyPatch):
    def fake_http_json(method: str, url: str, *, headers: Dict[str, str], body: Any = None):
        if method == "GET":
            return 200, {
                "success": True,
                "result": {
                    "type": "A",
                    "name": "ecs.example.com",
                    "content": "1.1.1.1",
                    "ttl": 1,
                    "proxied": True,
                },
            }
        return 200, {"success": True, "result": {"content": body["content"]}}

    monkeypatch.setattr(ddns_mod, "_http_json", fake_http_json)

    res_updated = sync_cloudflare_a_record(
        api_token="tok",
        zone_id="zone",
        record_id="rec",
        record_name="ecs.example.com",
        public_ip="2.2.2.2",
    )
    assert res_updated.ok is True
    assert res_updated.action == "updated"
    assert res_updated.dns_ttl_seconds == 0
    assert res_updated.proxied is True

    res_unchanged = sync_cloudflare_a_record(
        api_token="tok",
        zone_id="zone",
        record_id="rec",
        record_name="ecs.example.com",
        public_ip="1.1.1.1",
    )
    assert res_unchanged.ok is True
    assert res_unchanged.action == "unchanged"
    assert res_unchanged.dns_ttl_seconds == 0
    assert res_unchanged.proxied is True


# ---------------------------------------------------------------------------
# 5. Bug #5 (engine.py + main.py + db.py): manual pin templates, failover on
#    shift boundary, disabled account rejection, auto-unpin, running-group pin
# ---------------------------------------------------------------------------


def test_bug05_manual_pin_and_shift_boundary_failover_notifications(tmp_path: Path):
    db = _make_db(tmp_path)
    group = db.create_group({"name": "Pin & Failover Group", "default_traffic_threshold_gb": 100.0})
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
    a3 = db.create_account(
        group["id"],
        {
            "label": "hk3",
            "priority": 3,
            "access_key_id": "ak3",
            "access_key_secret": "sk3",
            "region_id": "cn-hongkong",
            "instance_id": "i-3",
            "schedules": [],
        },
    )

    store = {
        a1["id"]: {"traffic": 10.0, "status": "Running", "stopped_mode": "Not-applicable", "ip": "1.1.1.1"},
        a2["id"]: {"traffic": 10.0, "status": "Stopped", "stopped_mode": "StopCharging", "ip": "2.2.2.2"},
        a3["id"]: {"traffic": 10.0, "status": "Stopped", "stopped_mode": "StopCharging", "ip": "3.3.3.3"},
    }
    timeline: List[str] = []
    notifications: List[str] = []
    cur_time = {"dt": datetime(2026, 12, 8, 10, 0)}

    runner = GroupRunner(
        db,
        client_factory=lambda acc: FakeAliyunClient(acc["id"], acc["label"], store, timeline),
        notify_fn=lambda _t, _c, text: notifications.append(text) or True,
        sleep_fn=lambda _s: None,
        now_fn=lambda tz: cur_time["dt"].replace(tzinfo=tz),
    )

    # Bootstrap with a1 active
    assert runner.run_group(group["id"])["active_account_id"] == a1["id"]

    # 1. Manual pin A -> A (lock already running account) -> NO bogus handover notification!
    notifications.clear()
    db.set_group_manual_active(group["id"], a1["id"])
    r_same = runner.run_group(group["id"], trigger="manual")
    assert r_same["ok"] and r_same["active_account_id"] == a1["id"]
    assert notifications == []
    assert all(e["event_type"] != "handover" for e in db.list_events(group_id=group["id"]))

    # 2. Manual pin A -> B -> manual_switch template & event (NOT handover!)
    notifications.clear()
    db.set_group_manual_active(group["id"], a2["id"])
    r_pin = runner.run_group(group["id"], trigger="manual")
    assert r_pin["ok"] and r_pin["active_account_id"] == a2["id"]
    assert len(notifications) == 1
    assert "手动切换" in notifications[0]
    assert "换班完成" not in notifications[0]
    latest_ev = db.list_events(group_id=group["id"], limit=1)[0]
    assert latest_ev["event_type"] == "manual_switch"

    # Reset back to auto on AM shift with a1 active
    db.set_group_manual_active(group["id"], None)
    notifications.clear()
    cur_time["dt"] = datetime(2026, 12, 8, 11, 59)
    assert runner.run_group(group["id"])["active_account_id"] == a1["id"]

    # 3a. Shift boundary (12:00 -> preferred a2) + a2 over threshold -> failover keeping a1!
    notifications.clear()
    store[a2["id"]]["traffic"] = 120.0
    cur_time["dt"] = datetime(2026, 12, 8, 12, 0)
    r_fo_same = runner.run_group(group["id"])
    assert r_fo_same["ok"] and r_fo_same["mode"] == "failover" and r_fo_same["active_account_id"] == a1["id"]
    assert len(notifications) == 1
    assert "故障转移" in notifications[0]
    assert "流量已达阈值" in notifications[0]
    assert "换班完成" not in notifications[0]
    assert db.list_events(group_id=group["id"], limit=1)[0]["event_type"] == "failover"

    # 3b. Shift boundary (next day 12:00 -> preferred a2) where both a1 & a2 are over threshold -> failover to a3!
    # First get back to normal AM shift on next day with a1 healthy
    store[a1["id"]]["traffic"] = 10.0
    store[a2["id"]]["traffic"] = 10.0
    cur_time["dt"] = datetime(2026, 12, 9, 11, 59)
    assert runner.run_group(group["id"])["mode"] == "normal"

    notifications.clear()
    store[a1["id"]]["traffic"] = 120.0
    store[a2["id"]]["traffic"] = 125.0
    cur_time["dt"] = datetime(2026, 12, 9, 12, 0)
    r_fo_other = runner.run_group(group["id"])
    assert r_fo_other["ok"] and r_fo_other["mode"] == "failover" and r_fo_other["active_account_id"] == a3["id"]
    assert len(notifications) == 1
    assert "故障转移" in notifications[0]
    assert "hk2" in notifications[0] and "hk3" in notifications[0]
    assert "换班完成" not in notifications[0]
    assert db.list_events(group_id=group["id"], limit=1)[0]["event_type"] == "failover"


def test_bug05_api_pin_validation_auto_unpin_and_running_group_feedback(tmp_path: Path):
    client = _make_authed_client(tmp_path)
    g = client.post("/api/groups", json={"name": "Pin API Group"}).json()
    gid = g["id"]

    acc_enabled = client.post(
        f"/api/groups/{gid}/accounts",
        json={
            "label": "acc-on",
            "enabled": True,
            "priority": 1,
            "access_key_id": "ak1",
            "access_key_secret": "sk1",
            "region_id": "cn-hongkong",
            "instance_id": "i-on",
        },
    ).json()
    acc_disabled = client.post(
        f"/api/groups/{gid}/accounts",
        json={
            "label": "acc-off",
            "enabled": False,
            "priority": 2,
            "access_key_id": "ak2",
            "access_key_secret": "sk2",
            "region_id": "cn-hongkong",
            "instance_id": "i-off",
        },
    ).json()

    # Reject pinning a disabled account with HTTP 400
    bad_pin = client.post(
        f"/api/groups/{gid}/pin",
        json={"account_id": acc_disabled["id"], "run_immediately": False},
    )
    assert bad_pin.status_code == 400

    # Pin enabled account, then disable it via PUT /api/accounts/{id} -> clears manual_active_account_id
    ok_pin = client.post(
        f"/api/groups/{gid}/pin",
        json={"account_id": acc_enabled["id"], "run_immediately": False},
    )
    assert ok_pin.status_code == 200
    assert ok_pin.json()["group"]["manual_active_account_id"] == acc_enabled["id"]

    upd = client.put(
        f"/api/accounts/{acc_enabled['id']}",
        json={
            "label": "acc-on",
            "enabled": False,
            "priority": 1,
            "access_key_id": "ak1",
            "region_id": "cn-hongkong",
            "instance_id": "i-on",
        },
    )
    assert upd.status_code == 200
    assert client.get(f"/api/groups/{gid}").json()["manual_active_account_id"] is None

    # Re-enable account and simulate group already running a check
    client.put(
        f"/api/accounts/{acc_enabled['id']}",
        json={
            "label": "acc-on",
            "enabled": True,
            "priority": 1,
            "access_key_id": "ak1",
            "region_id": "cn-hongkong",
            "instance_id": "i-on",
        },
    )
    runner = client.app.state.runner  # type: ignore[attr-defined]
    runner._running_groups[gid] = "schedule"
    try:
        pin_busy = client.post(
            f"/api/groups/{gid}/pin",
            json={"account_id": acc_enabled["id"], "run_immediately": True},
        )
        assert pin_busy.status_code == 200
        body = pin_busy.json()
        assert body["ok"] is True
        assert body["triggered"] is False
        assert "正在巡检" in body["message"]
        assert body["group"]["manual_active_account_id"] == acc_enabled["id"]
    finally:
        runner._running_groups.pop(gid, None)


# ---------------------------------------------------------------------------
# 6. Bug #6 (engine.py + main.py): Telegram global token + group chat_id
# ---------------------------------------------------------------------------


def test_bug06_telegram_fallback_merges_global_token_with_group_chat_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    client = _make_authed_client(tmp_path)
    db: Database = client.app.state.db  # type: ignore[attr-defined]

    db.set_setting("global_telegram_bot_token", "GLOBAL-BOT-TOKEN")
    db.set_setting("global_telegram_chat_id", "GLOBAL-CHAT-ID")

    g = client.post(
        "/api/groups",
        json={
            "name": "TG Hybrid Group",
            "telegram_bot_token": "",
            "telegram_chat_id": "-100888999",
        },
    ).json()
    gid = g["id"]

    # Engine _resolve_telegram resolves (global_token, group_chat_id)
    group_with_secrets = db.get_group(gid, include_secrets=True)
    assert group_with_secrets is not None
    runner = GroupRunner(db)
    resolved = runner._resolve_telegram(group_with_secrets)
    assert resolved == ("GLOBAL-BOT-TOKEN", "-100888999")

    # API test_group_telegram resolves the exact same pair
    sent: List[tuple[str, str, str]] = []

    def fake_send(token: str, chat_id: str, text: str) -> bool:
        sent.append((token, chat_id, text))
        return True

    monkeypatch.setattr(main_mod, "send_telegram_message", fake_send)
    resp = client.post(f"/api/groups/{gid}/test-telegram")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    assert len(sent) == 1
    assert (sent[0][0], sent[0][1]) == resolved


# ---------------------------------------------------------------------------
# 7. Bug #8 (schedule.py + main.py): schedule rule & group validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_rule",
    [
        {"start_time": "08：00", "end_time": "12:00", "weekdays": "*", "days_of_month": "*"},
        {"start_time": "00:00", "end_time": "25:00", "weekdays": "*", "days_of_month": "*"},
        {"start_time": "00:00", "end_time": "24:00", "weekdays": "5-1", "days_of_month": "*"},
        {"start_time": "00:00", "end_time": "24:00", "weekdays": "*", "days_of_month": "单日"},
        {"start_time": "00:00", "end_time": "24:00", "weekdays": "*", "days_of_month": "1-15日"},
        {"start_time": "00:00", "end_time": "24:00", "weekdays": "*", "days_of_month": "32"},
    ],
)
def test_bug08_validate_schedule_rule_rejects_invalid(bad_rule: Dict[str, Any]):
    with pytest.raises(ValueError):
        validate_schedule_rule(bad_rule)


@pytest.mark.parametrize(
    "good_rule",
    [
        {"start_time": "8:00", "end_time": "24:00", "weekdays": "*", "days_of_month": "*"},
        {"start_time": "08:00", "end_time": "24:00", "weekdays": "1-5", "days_of_month": "odd"},
        {"start_time": "00:00", "end_time": "24:00", "weekdays": "1-5", "days_of_month": "even"},
        {"start_time": "08:00", "end_time": "18:00", "weekdays": "*", "days_of_month": "1-15"},
    ],
)
def test_bug08_validate_schedule_rule_accepts_valid(good_rule: Dict[str, Any]):
    validate_schedule_rule(good_rule)


def test_bug08_api_rejects_invalid_schedule_timezone_and_whitespace_name(tmp_path: Path):
    client = _make_authed_client(tmp_path)

    # Reject invalid timezones
    for bad_tz in ("Asia/Beijing", "UTC+8"):
        r = client.post("/api/groups", json={"name": f"BadTZ-{bad_tz}", "timezone": bad_tz})
        assert r.status_code == 400

    # Reject whitespace-only group name
    r_ws = client.post("/api/groups", json={"name": "   \t  "})
    assert r_ws.status_code == 400

    # Valid group, then reject invalid schedule rule when creating account
    g = client.post("/api/groups", json={"name": "Valid Group", "timezone": "Asia/Shanghai"}).json()
    r_acc = client.post(
        f"/api/groups/{g['id']}/accounts",
        json={
            "label": "hk1",
            "access_key_id": "ak1",
            "access_key_secret": "sk1",
            "region_id": "cn-hongkong",
            "instance_id": "i-1",
            "schedules": [
                {
                    "name": "bad",
                    "start_time": "08：00",
                    "end_time": "12:00",
                    "weekdays": "*",
                    "days_of_month": "*",
                }
            ],
        },
    )
    assert r_acc.status_code == 400


# ---------------------------------------------------------------------------
# 8. Bug #10 (db.py + config.py): BOM, empty fields, inline comments in .env
# ---------------------------------------------------------------------------


def test_bug10_import_legacy_env_bom_empty_fields_comments_and_validation(tmp_path: Path):
    client = _make_authed_client(tmp_path)
    db: Database = client.app.state.db  # type: ignore[attr-defined]

    # Case 1: BOM prefix + empty optional numeric fields -> defaults apply cleanly
    env_empty_opts = (
        "\ufeffALIYUN_A_ACCESS_KEY_ID=LTAI_A1\n"
        "ALIYUN_A_ACCESS_KEY_SECRET=SEC_A1\n"
        "ALIYUN_A_REGION_ID=cn-hongkong\n"
        "ALIYUN_A_ECS_INSTANCE_ID=i-a1\n"
        "ALIYUN_B_ACCESS_KEY_ID=LTAI_B1\n"
        "ALIYUN_B_ACCESS_KEY_SECRET=SEC_B1\n"
        "ALIYUN_B_REGION_ID=cn-hongkong\n"
        "ALIYUN_B_ECS_INSTANCE_ID=i-b1\n"
        "HEALTHCHECK_PORT=\n"
        "TRAFFIC_THRESHOLD_GB=\n"
        "DNS_GRACE_SECONDS=\n"
    )
    g1 = db.import_legacy_env("BOM空字段组", env_empty_opts)
    assert g1["healthcheck_port"] == 0
    assert g1["default_traffic_threshold_gb"] == 188.0
    assert g1["dns_grace_seconds"] == 180
    assert len(g1["accounts"]) == 2

    # Case 2: inline '#' comments stripped, quoted '#' preserved
    env_comments = (
        "\ufeffTRAFFIC_THRESHOLD_GB=190 # GB\n"
        "HEALTHCHECK_PORT=443 # https\n"
        'TELEGRAM_BOT_TOKEN="tok#123" # keep hash inside quotes\n'
        "ALIYUN_A_ACCESS_KEY_ID=LTAI_A2\n"
        "ALIYUN_A_ACCESS_KEY_SECRET=SEC_A2\n"
        "ALIYUN_A_REGION_ID=cn-hongkong\n"
        "ALIYUN_A_ECS_INSTANCE_ID=i-a2\n"
        "ALIYUN_B_ACCESS_KEY_ID=LTAI_B2\n"
        "ALIYUN_B_ACCESS_KEY_SECRET=SEC_B2\n"
        "ALIYUN_B_REGION_ID=cn-hongkong\n"
        "ALIYUN_B_ECS_INSTANCE_ID=i-b2\n"
    )
    g2 = db.import_legacy_env("注释解析组", env_comments)
    assert g2["default_traffic_threshold_gb"] == 190.0
    assert g2["healthcheck_port"] == 443
    g2_secrets = db.get_group(g2["id"], include_secrets=True)
    assert g2_secrets is not None
    assert g2_secrets["telegram_bot_token"] == "tok#123"

    # Case 3: non-numeric garbage raises ValueError in DB and HTTP 400 in API
    env_garbage = (
        "TRAFFIC_THRESHOLD_GB=not_a_number\n"
        "ALIYUN_A_ACCESS_KEY_ID=LTAI_A3\n"
        "ALIYUN_A_ACCESS_KEY_SECRET=SEC_A3\n"
        "ALIYUN_A_REGION_ID=cn-hongkong\n"
        "ALIYUN_A_ECS_INSTANCE_ID=i-a3\n"
        "ALIYUN_B_ACCESS_KEY_ID=LTAI_B3\n"
        "ALIYUN_B_ACCESS_KEY_SECRET=SEC_B3\n"
        "ALIYUN_B_REGION_ID=cn-hongkong\n"
        "ALIYUN_B_ECS_INSTANCE_ID=i-b3\n"
    )
    with pytest.raises(ValueError):
        db.import_legacy_env("无效数值组", env_garbage)

    resp = client.post(
        "/api/groups/import-env",
        json={"group_name": "无效数值API组", "env_text": env_garbage},
    )
    assert resp.status_code == 400


def test_bug10_load_dotenv_file_handles_utf8_bom(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    key = "CDT_TEST_BOM_KEY"
    monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("\ufeff" + key, raising=False)

    dotenv = tmp_path / ".env"
    dotenv.write_bytes(b"\xef\xbb\xbfCDT_TEST_BOM_KEY=clean_value\n")

    load_dotenv_file(dotenv)
    assert os.environ.get(key) == "clean_value"
    assert ("\ufeff" + key) not in os.environ


# ---------------------------------------------------------------------------
# 9. Bug #11 (engine.py): multi-attempt preemption recovery & alert dedup/reset
# ---------------------------------------------------------------------------


def test_bug11_preemption_recovery_retry_notifies_and_dedup_resets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _, advance_sleep = _install_fake_monotonic(monkeypatch)
    db = _make_db(tmp_path)
    group = db.create_group(
        {"name": "Recovery Group", "verify_timeout_seconds": 30, "poll_seconds": 10}
    )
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

    store: Dict[int, Dict[str, Any]] = {
        a1["id"]: {"traffic": 10.0, "status": "Running", "stopped_mode": "Not-applicable", "ip": "3.3.3.3"},
    }
    timeline: List[str] = []
    notifications: List[str] = []

    runner = GroupRunner(
        db,
        client_factory=lambda acc: FakeAliyunClient(acc["id"], acc["label"], store, timeline),
        notify_fn=lambda _t, _c, text: notifications.append(text) or True,
        sleep_fn=advance_sleep,
        now_fn=lambda tz: datetime(2026, 12, 8, 10, 0, tzinfo=tz),
    )

    # Bootstrap running
    assert runner.run_group(group["id"])["converged"] is True

    # Spot reclaim occurs, attempt 1 fails to start -> 1 recovery_failed alert
    store[a1["id"]]["status"] = "Stopped"
    store[a1["id"]]["stopped_mode"] = "StopCharging"
    store[a1["id"]]["fail_start"] = True
    notifications.clear()

    r_fail1 = runner.run_group(group["id"])
    assert r_fail1["converged"] is False
    assert len(notifications) == 1
    assert "抢占恢复异常" in notifications[0]

    # Attempt 2 also fails -> deduplicated (no spam!)
    r_fail2 = runner.run_group(group["id"])
    assert r_fail2["converged"] is False
    assert len(notifications) == 1

    # Attempt 3 succeeds -> MUST send "抢占恢复" notification!
    store[a1["id"]]["fail_start"] = False
    r_ok = runner.run_group(group["id"])
    assert r_ok["converged"] is True
    assert store[a1["id"]]["status"] == "Running"
    assert len(notifications) == 2
    assert "抢占恢复" in notifications[1] and "异常" not in notifications[1]

    # Alert dedup was reset on recovery -> subsequent reclaim failure notifies again once
    store[a1["id"]]["status"] = "Stopped"
    store[a1["id"]]["stopped_mode"] = "StopCharging"
    store[a1["id"]]["fail_start"] = True
    notifications.clear()
    assert runner.run_group(group["id"])["converged"] is False
    assert len(notifications) == 1
    assert "抢占恢复异常" in notifications[0]


def test_bug11_failover_failed_and_ddns_failed_dedup_and_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _, advance_sleep = _install_fake_monotonic(monkeypatch)

    # Part A: failover_failed dedup & reset after recovery
    db_fo = _make_db(tmp_path / "fo")
    g_fo = db_fo.create_group(
        {
            "name": "Failover Dedup",
            "default_traffic_threshold_gb": 100.0,
            "verify_timeout_seconds": 30,
            "poll_seconds": 10,
        }
    )
    a1 = db_fo.create_account(
        g_fo["id"],
        {
            "label": "hk1",
            "priority": 1,
            "access_key_id": "ak1",
            "access_key_secret": "sk1",
            "region_id": "cn-hongkong",
            "instance_id": "i-1",
            "schedules": [{"start_time": "00:00", "end_time": "24:00", "weekdays": "*", "days_of_month": "*"}],
        },
    )
    a2 = db_fo.create_account(
        g_fo["id"],
        {
            "label": "hk2",
            "priority": 2,
            "access_key_id": "ak2",
            "access_key_secret": "sk2",
            "region_id": "cn-hongkong",
            "instance_id": "i-2",
            "schedules": [],
        },
    )
    store_fo: Dict[int, Dict[str, Any]] = {
        a1["id"]: {"traffic": 10.0, "status": "Running", "stopped_mode": "Not-applicable", "ip": "1.1.1.1"},
        a2["id"]: {"traffic": 10.0, "status": "Stopped", "stopped_mode": "StopCharging", "ip": "2.2.2.2"},
    }
    notifs_fo: List[str] = []
    runner_fo = GroupRunner(
        db_fo,
        client_factory=lambda acc: FakeAliyunClient(acc["id"], acc["label"], store_fo, []),
        notify_fn=lambda _t, _c, text: notifs_fo.append(text) or True,
        sleep_fn=advance_sleep,
        now_fn=lambda tz: datetime(2026, 12, 8, 10, 0, tzinfo=tz),
    )
    assert runner_fo.run_group(g_fo["id"])["active_account_id"] == a1["id"]

    # Trigger failover to a2, but a2 fails to start across 2 ticks -> only 1 alert
    notifs_fo.clear()
    store_fo[a1["id"]]["traffic"] = 120.0
    store_fo[a2["id"]]["fail_start"] = True
    assert runner_fo.run_group(g_fo["id"])["converged"] is False
    assert len(notifs_fo) == 1
    assert runner_fo.run_group(g_fo["id"])["converged"] is False
    assert len(notifs_fo) == 1
    assert len([e for e in db_fo.list_events(group_id=g_fo["id"]) if e["event_type"] == "failover_failed"]) == 1

    # Recovery succeeds -> sends failover success and resets last_alert_key
    store_fo[a2["id"]]["fail_start"] = False
    res_rec = runner_fo.run_group(g_fo["id"])
    assert res_rec["converged"] is True and res_rec["active_account_id"] == a2["id"]
    assert len(notifs_fo) == 2
    assert "故障转移" in notifs_fo[1]
    assert db_fo.get_group(g_fo["id"])["runtime_state"]["last_alert_key"] is None

    # Part B: ddns_failed dedup & reset after recovery
    db_ddns = _make_db(tmp_path / "ddns")
    g_ddns = db_ddns.create_group(
        {
            "name": "DDNS Dedup",
            "cloudflare_enabled": True,
            "cloudflare_api_token": "cf-tok",
            "cloudflare_zone_id": "zone-1",
            "cloudflare_record_id": "rec-1",
            "cloudflare_record_name": "ecs.example.com",
        }
    )
    b1 = db_ddns.create_account(
        g_ddns["id"],
        {
            "label": "jp1",
            "priority": 1,
            "access_key_id": "ak1",
            "access_key_secret": "sk1",
            "region_id": "ap-northeast-1",
            "instance_id": "i-jp1",
            "schedules": [{"start_time": "00:00", "end_time": "24:00", "weekdays": "*", "days_of_month": "*"}],
        },
    )
    store_ddns: Dict[int, Dict[str, Any]] = {
        b1["id"]: {"traffic": 10.0, "status": "Running", "stopped_mode": "Not-applicable", "ip": "5.5.5.5"},
    }
    ddns_ok = {"ok": True}
    notifs_ddns: List[str] = []

    def fake_ddns(**kw):
        if ddns_ok["ok"]:
            return DdnsResult(True, "updated", kw["public_ip"], "ok", dns_ttl_seconds=60)
        return DdnsResult(False, "failed", kw["public_ip"], "CF 500")

    runner_ddns = GroupRunner(
        db_ddns,
        client_factory=lambda acc: FakeAliyunClient(acc["id"], acc["label"], store_ddns, []),
        ddns_fn=fake_ddns,
        notify_fn=lambda _t, _c, text: notifs_ddns.append(text) or True,
        sleep_fn=advance_sleep,
        now_fn=lambda tz: datetime(2026, 12, 8, 10, 0, tzinfo=tz),
    )
    assert runner_ddns.run_group(g_ddns["id"])["ddns"]["ok"] is True

    # IP changes and DDNS fails for 2 ticks -> only 1 ddns_failed notification
    notifs_ddns.clear()
    store_ddns[b1["id"]]["ip"] = "6.6.6.6"
    ddns_ok["ok"] = False
    assert runner_ddns.run_group(g_ddns["id"])["ddns"]["ok"] is False
    assert len(notifs_ddns) == 1
    assert "DDNS" in notifs_ddns[0]
    assert runner_ddns.run_group(g_ddns["id"])["ddns"]["ok"] is False
    assert len(notifs_ddns) == 1
    assert len([e for e in db_ddns.list_events(group_id=g_ddns["id"]) if e["event_type"] == "ddns_failed"]) == 1

    # DDNS recovers -> resets last_alert_key
    ddns_ok["ok"] = True
    assert runner_ddns.run_group(g_ddns["id"])["ddns"]["ok"] is True
    assert db_ddns.get_group(g_ddns["id"])["runtime_state"]["last_alert_key"] is None

    # Subsequent failure notifies again
    ddns_ok["ok"] = False
    assert runner_ddns.run_group(g_ddns["id"], trigger="manual")["ddns"]["ok"] is False
    assert len(notifs_ddns) == 2


# ---------------------------------------------------------------------------
# 10. Bug #12 (main.py): Short CDT_ADMIN_PASSWORD login vs setup validation
# ---------------------------------------------------------------------------


def test_bug12_short_env_admin_password_can_login_while_setup_requires_6_chars(tmp_path: Path):
    # Case 1: Seeded via env var with < 6 chars -> login succeeds
    cfg_seeded = _make_runtime(
        tmp_path / "seeded",
        admin_username_env="admin",
        admin_password_env="12345",
    )
    client_seeded = TestClient(main_mod.create_app(runtime=cfg_seeded, start_scheduler=False))
    assert client_seeded.get("/api/auth/status").json()["needs_setup"] is False

    login_resp = client_seeded.post("/api/auth/login", json={"username": "admin", "password": "12345"})
    assert login_resp.status_code == 200
    assert client_seeded.get("/api/auth/status").json()["authenticated"] is True

    # Case 2: Fresh setup endpoint still enforces >= 6 chars
    cfg_fresh = _make_runtime(tmp_path / "fresh")
    client_fresh = TestClient(main_mod.create_app(runtime=cfg_fresh, start_scheduler=False))
    setup_short = client_fresh.post("/api/auth/setup", json={"username": "admin", "password": "12345"})
    assert setup_short.status_code == 422

    setup_ok = client_fresh.post("/api/auth/setup", json={"username": "admin", "password": "123456"})
    assert setup_ok.status_code == 200


# ---------------------------------------------------------------------------
# 11. Bug #13 (logging_setup.py): file fallback parsing, traceback, >256KB UTF-8
# ---------------------------------------------------------------------------


def test_bug13_tail_log_file_fallback_parses_cleanly_with_tracebacks_and_large_utf8(tmp_path: Path):
    cfg = _make_runtime(tmp_path, log_max_bytes=2 * 1024 * 1024)
    cfg.log_dir.mkdir(parents=True, exist_ok=True)

    # Pre-populate > 256KB log file with multibyte Chinese text so 256KB tail seek lands mid-line
    filler_line = "2026-12-08 09:00:00 [INFO] cdt_panel.engine: 香港主线巡检正常，流量统计稳定，中文边界测试内容一二三四五六七八九十\n"
    filler_bytes = filler_line.encode("utf-8")
    repeat_count = (300 * 1024) // len(filler_bytes) + 10

    tail_lines = (
        "2026-12-08 10:00:00 [INFO] cdt_panel.engine: 巡检正常完成\n"
        "2026-12-08 10:00:01 [ERROR] cdt_panel.engine: 轮换执行失败\n"
        "Traceback (most recent call last):\n"
        '  File "/app/engine.py", line 42, in run_group\n'
        '    raise RuntimeError("boom 中文异常")\n'
        "RuntimeError: boom 中文异常\n"
        "2026-12-08 10:00:02 [INFO] cdt_panel.engine: 下一轮巡检开始\n"
    ).encode("utf-8")

    cfg.log_file.write_bytes(filler_bytes * repeat_count + tail_lines)
    assert cfg.log_file.stat().st_size > 256 * 1024

    # Configure logging (ring buffer starts empty -> forces file fallback)
    setup_logging(cfg)
    ring = get_ring_handler()
    assert ring is not None
    ring.clear()

    entries = tail_log_file(limit=20)
    assert len(entries) >= 3

    # Ensure zero UTF-8 replacement characters from mid-character slicing
    for entry in entries:
        assert "\ufffd" not in entry["message"]
        assert "\ufffd" not in entry["logger"]

    last_three = entries[-3:]
    info1, err_entry, info2 = last_three

    # Clean parsed fields without duplicated timestamp/level/logger prefix
    assert info1 == {
        "ts": "2026-12-08 10:00:00",
        "level": "INFO",
        "logger": "cdt_panel.engine",
        "message": "巡检正常完成",
    }
    assert err_entry["ts"] == "2026-12-08 10:00:01"
    assert err_entry["level"] == "ERROR"
    assert err_entry["logger"] == "cdt_panel.engine"
    assert err_entry["message"].startswith("轮换执行失败\nTraceback (most recent call last):")
    assert "RuntimeError: boom 中文异常" in err_entry["message"]

    assert info2 == {
        "ts": "2026-12-08 10:00:02",
        "level": "INFO",
        "logger": "cdt_panel.engine",
        "message": "下一轮巡检开始",
    }

    # Level filtering confirms traceback stayed on ERROR and was NOT turned into INFO records
    err_only = tail_log_file(level="ERROR", limit=20)
    assert len(err_only) == 1
    assert "Traceback" in err_only[0]["message"]

    info_only = tail_log_file(level="INFO", limit=20)
    assert all("Traceback" not in item["message"] for item in info_only)


# ---------------------------------------------------------------------------
# 12. Bug #15 (main.py + db.py): preserve omitted fields & explicit "" clears secrets
# ---------------------------------------------------------------------------


def test_bug15_group_update_preserves_omitted_fields_and_empty_string_clears_secrets(tmp_path: Path):
    client = _make_authed_client(tmp_path)
    db: Database = client.app.state.db  # type: ignore[attr-defined]

    created = client.post(
        "/api/groups",
        json={
            "name": "Preserve Group",
            "poll_seconds": 30,
            "healthcheck_timeout_seconds": 12,
            "cloudflare_api_token": "cf-secret-token",
            "telegram_bot_token": "tg-secret-token",
        },
    )
    assert created.status_code == 200
    gid = created.json()["id"]
    assert created.json()["poll_seconds"] == 30
    assert created.json()["healthcheck_timeout_seconds"] == 12
    assert created.json()["has_cloudflare_api_token"] is True
    assert created.json()["has_telegram_bot_token"] is True

    # PUT without poll_seconds, healthcheck_timeout_seconds, or tokens -> preserves all stored values
    preserved = client.put(
        f"/api/groups/{gid}",
        json={"name": "Preserve Group Updated"},
    )
    assert preserved.status_code == 200
    body = preserved.json()
    assert body["poll_seconds"] == 30
    assert body["healthcheck_timeout_seconds"] == 12
    assert body["has_cloudflare_api_token"] is True
    assert body["has_telegram_bot_token"] is True

    # Explicitly pass "" for secrets -> clears them
    cleared = client.put(
        f"/api/groups/{gid}",
        json={
            "name": "Preserve Group Updated",
            "cloudflare_api_token": "",
            "telegram_bot_token": "",
        },
    )
    assert cleared.status_code == 200
    body2 = cleared.json()
    assert body2["has_cloudflare_api_token"] is False
    assert body2["has_telegram_bot_token"] is False
    raw_group = db.get_group(gid, include_secrets=True)
    assert raw_group is not None
    assert raw_group["cloudflare_api_token"] == ""
    assert raw_group["telegram_bot_token"] == ""

    # Global Telegram bot token: set, preserve when omitted, clear when explicitly ""
    s1 = client.put("/api/settings", json={"global_telegram_bot_token": "global-secret"}).json()
    assert s1["has_global_telegram_bot_token"] is True

    s2 = client.put("/api/settings", json={"global_telegram_chat_id": "777888"}).json()
    assert s2["has_global_telegram_bot_token"] is True

    s3 = client.put("/api/settings", json={"global_telegram_bot_token": ""}).json()
    assert s3["has_global_telegram_bot_token"] is False
    assert db.get_setting("global_telegram_bot_token") == ""


# ---------------------------------------------------------------------------
# 13. Bug #16 (ddns.py): case-insensitive domain match & transport errors
# ---------------------------------------------------------------------------


def test_bug16_ddns_case_insensitive_domain_matching(monkeypatch: pytest.MonkeyPatch):
    def fake_http_json(method: str, url: str, *, headers: Dict[str, str], body: Any = None):
        if method == "GET":
            return 200, {
                "success": True,
                "result": {
                    "type": "A",
                    "name": "ecs.example.com",
                    "content": "1.1.1.1",
                    "ttl": 120,
                    "proxied": False,
                },
            }
        return 200, {"success": True, "result": {"content": body["content"]}}

    monkeypatch.setattr(ddns_mod, "_http_json", fake_http_json)

    sync_res = sync_cloudflare_a_record(
        api_token="tok",
        zone_id="zone",
        record_id="rec",
        record_name="ECS.Example.COM",
        public_ip="2.2.2.2",
    )
    assert sync_res.ok is True
    assert sync_res.action == "updated"

    check_res = check_cloudflare_record(
        api_token="tok",
        zone_id="zone",
        record_id="rec",
        record_name="ECS.Example.COM.",
    )
    assert check_res["ok"] is True
    assert check_res["content"] == "1.1.1.1"


@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda: http.client.RemoteDisconnected("Remote end closed connection without response"),
        lambda: OSError("Connection reset by peer"),
    ],
)
def test_bug16_ddns_http_transport_errors_return_failed_result(
    monkeypatch: pytest.MonkeyPatch, exc_factory
):
    def failing_urlopen(*_args, **_kwargs):
        raise exc_factory()

    monkeypatch.setattr(ddns_mod.urllib.request, "urlopen", failing_urlopen)

    res = sync_cloudflare_a_record(
        api_token="tok",
        zone_id="zone",
        record_id="rec",
        record_name="ecs.example.com",
        public_ip="1.2.3.4",
    )
    assert res.ok is False
    assert res.action == "failed"
    assert res.ip == "1.2.3.4"
    assert "网络错误" in res.detail

    chk = check_cloudflare_record(
        api_token="tok",
        zone_id="zone",
        record_id="rec",
        record_name="ecs.example.com",
    )
    assert chk["ok"] is False
    assert "网络错误" in chk["detail"]


# ---------------------------------------------------------------------------
# 14. Bug #17 (updater.py + main.py): abort on check error, traversal & rollback,
#     no-cache index with ?v=__version__
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("install_mode", ["git", "tarball"])
def test_bug17_apply_update_aborts_on_check_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, install_mode: str
):
    db = _make_db(tmp_path)
    updater = PanelUpdater(tmp_path, db)
    monkeypatch.setattr(updater, "detect_install_mode", lambda: install_mode)
    monkeypatch.setattr(
        updater,
        "check_for_updates",
        lambda: {
            "github_repo": "showcode1024/cdt-panel",
            "update_channel": "release",
            "latest_version": None,
            "last_error": "HTTP Error 403: rate limit exceeded",
        },
    )

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("Update implementation must NOT be called when check_for_updates failed")

    monkeypatch.setattr(updater, "_update_via_git", fail_if_called)
    monkeypatch.setattr(updater, "_update_via_tarball", fail_if_called)

    res = updater.apply_update(restart=False)
    assert res["ok"] is False
    assert "中止" in res["message"]
    assert "rate limit exceeded" in res["message"]
    assert updater.get_status()["updating"] is False
    events = db.list_events(limit=5)
    assert any(e["event_type"] == "self_update_failed" for e in events)


def test_bug17_tarball_rejects_path_traversal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root_dir = tmp_path / "root"
    root_dir.mkdir()
    db = _make_db(tmp_path / "db")
    updater = PanelUpdater(root_dir, db)

    bad_tar = _make_tar_gz([("../evil.txt", b"pwned")])
    monkeypatch.setattr(
        "app.updater.urllib.request.urlopen",
        lambda *_a, **_kw: _FakeUrlResponse(bad_tar),
    )

    with pytest.raises(RuntimeError, match="越界路径"):
        updater._update_via_tarball("https://example.com/evil.tar.gz")

    assert not (tmp_path / "evil.txt").exists()


def test_bug17_tarball_rolls_back_existing_files_on_midway_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    root_dir = tmp_path / "app_root"
    (root_dir / "pkg").mkdir(parents=True)
    (root_dir / "data").mkdir(parents=True)
    (root_dir / "pkg" / "mod.py").write_text("v1-mod", encoding="utf-8")
    (root_dir / "file_a.txt").write_text("v1-a", encoding="utf-8")
    (root_dir / "file_b.txt").write_text("v1-b", encoding="utf-8")
    (root_dir / "data" / "keep.db").write_text("user-db", encoding="utf-8")

    tar_bytes = _make_tar_gz(
        [
            ("repo-v2/pkg/mod.py", b"v2-mod"),
            ("repo-v2/file_a.txt", b"v2-a"),
            ("repo-v2/file_b.txt", b"v2-b"),
            ("repo-v2/brand_new.txt", b"v2-new"),
            ("repo-v2/data/keep.db", b"should-never-overwrite"),
        ]
    )
    monkeypatch.setattr(
        "app.updater.urllib.request.urlopen",
        lambda *_a, **_kw: _FakeUrlResponse(tar_bytes),
    )

    # Let the first 2 copy operations succeed, then fail on the 3rd to verify complete rollback
    real_copy2 = shutil.copy2
    real_copytree = shutil.copytree
    copy_calls = {"n": 0}

    def flaky_copy2(src, dst, *args, **kwargs):
        copy_calls["n"] += 1
        if copy_calls["n"] >= 3:
            raise OSError("simulated disk full")
        return real_copy2(src, dst, *args, **kwargs)

    def flaky_copytree(src, dst, *args, **kwargs):
        copy_calls["n"] += 1
        if copy_calls["n"] >= 3:
            raise OSError("simulated disk full")
        return real_copytree(src, dst, *args, **kwargs)

    monkeypatch.setattr("app.updater.shutil.copy2", flaky_copy2)
    monkeypatch.setattr("app.updater.shutil.copytree", flaky_copytree)

    db = _make_db(tmp_path / "db")
    updater = PanelUpdater(root_dir, db)

    with pytest.raises(OSError, match="simulated disk full"):
        updater._update_via_tarball("https://example.com/v2.tar.gz")

    # Every pre-existing file/dir must be rolled back, brand new file removed, data/ untouched, backups cleaned up
    assert (root_dir / "pkg" / "mod.py").read_text(encoding="utf-8") == "v1-mod"
    assert (root_dir / "file_a.txt").read_text(encoding="utf-8") == "v1-a"
    assert (root_dir / "file_b.txt").read_text(encoding="utf-8") == "v1-b"
    assert not (root_dir / "brand_new.txt").exists()
    assert (root_dir / "data" / "keep.db").read_text(encoding="utf-8") == "user-db"
    assert not list(root_dir.glob(".cdt-update-backup-*"))


# ---------------------------------------------------------------------------
# 14 & 15. Index HTML cache headers, versioned assets & frontend sanity checks
# ---------------------------------------------------------------------------


def test_bug17_and_frontend_index_html_headers_version_and_inputs(tmp_path: Path):
    client = _make_authed_client(tmp_path)
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-cache"

    html_text = resp.text
    assert f"/static/styles.css?v={__version__}" in html_text
    assert f"/static/app.js?v={__version__}" in html_text
    assert f"/static/logo.svg?v={__version__}" in html_text

    collector = _InputTagCollector()
    collector.feed(html_text)

    # Threshold inputs accept fractional GiB via step="any"
    assert collector.inputs_by_id["grp-threshold"].get("step") == "any"
    assert collector.inputs_by_id["acc-threshold"].get("step") == "any"

    # Static minlength="6" must be removed from #auth-password (login supports <6-char env password)
    assert "minlength" not in collector.inputs_by_id["auth-password"]


def test_frontend_app_js_syntax_check():
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node not installed")
    app_js = Path(__file__).resolve().parent.parent / "app" / "static" / "app.js"
    res = subprocess.run([node_bin, "--check", str(app_js)], capture_output=True, text=True, check=False)
    assert res.returncode == 0, f"app.js syntax error: {res.stderr}"


def test_secret_reveal_endpoints_and_frontend_plaintext_token_inputs(tmp_path: Path):
    cfg = _make_runtime(tmp_path)
    app = main_mod.create_app(runtime=cfg, start_scheduler=False)
    client = TestClient(app)
    assert client.post("/api/auth/setup", json={"username": "admin", "password": "secret-password"}).status_code == 200

    # Seed global telegram token, group secrets, and account access key secret
    assert client.put("/api/settings", json={"global_telegram_bot_token": "123456:GLOBAL-BOT-SECRET"}).status_code == 200
    g = client.post(
        "/api/groups",
        json={
            "name": "Secret Group",
            "cloudflare_enabled": True,
            "cloudflare_api_token": "cf-plain-token-abc",
            "telegram_bot_token": "tg-group-plain-xyz",
        },
    ).json()
    acc = client.post(
        f"/api/groups/{g['id']}/accounts",
        json={
            "label": "hk1",
            "priority": 1,
            "access_key_id": "LTAI_PLAIN",
            "access_key_secret": "SK_PLAIN_999",
            "region_id": "cn-hongkong",
            "instance_id": "i-plain",
        },
    ).json()

    # Standard endpoints continue masking/omitting raw secrets
    assert "access_key_secret" not in acc
    assert "cloudflare_api_token" not in g
    assert "telegram_bot_token" not in g
    pub_settings = client.get("/api/settings").json()
    assert "global_telegram_bot_token" not in pub_settings

    # Authenticated reveal endpoints return exact plaintext values
    assert client.get("/api/settings/secrets").json() == {
        "global_telegram_bot_token": "123456:GLOBAL-BOT-SECRET"
    }
    assert client.get(f"/api/groups/{g['id']}/secrets").json() == {
        "cloudflare_api_token": "cf-plain-token-abc",
        "telegram_bot_token": "tg-group-plain-xyz",
    }
    assert client.get(f"/api/accounts/{acc['id']}/secrets").json() == {
        "access_key_secret": "SK_PLAIN_999"
    }

    # Unknown IDs return 404
    assert client.get("/api/groups/99999/secrets").status_code == 404
    assert client.get("/api/accounts/99999/secrets").status_code == 404

    # Unauthenticated requests are rejected with 401
    unauth = TestClient(app)
    assert unauth.get("/api/settings/secrets").status_code == 401
    assert unauth.get(f"/api/groups/{g['id']}/secrets").status_code == 401
    assert unauth.get(f"/api/accounts/{acc['id']}/secrets").status_code == 401

    # Verify frontend HTML token inputs are plaintext and password-manager-isolated
    html_text = client.get("/").text

    class _FormAndInputCollector(HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.inputs_by_id: Dict[str, Dict[str, Optional[str]]] = {}
            self.forms_by_id: Dict[str, Dict[str, Optional[str]]] = {}
            self.password_input_ids: set[str] = set()

        def handle_starttag(self, tag: str, attrs: List[tuple[str, Optional[str]]]) -> None:
            attr_map = {k.lower(): v for k, v in attrs}
            if tag.lower() == "input":
                if attr_map.get("id"):
                    self.inputs_by_id[attr_map["id"]] = attr_map
                    if attr_map.get("type") == "password":
                        self.password_input_ids.add(attr_map["id"])
            elif tag.lower() == "form" and attr_map.get("id"):
                self.forms_by_id[attr_map["id"]] = attr_map

    parsed = _FormAndInputCollector()
    parsed.feed(html_text)

    for token_id in ("set-tg-token", "grp-cf-token", "grp-tg-token", "acc-sk"):
        attrs = parsed.inputs_by_id[token_id]
        assert attrs.get("type") == "text"
        assert attrs.get("autocomplete") == "off"
        assert attrs.get("data-lpignore") == "true"

    assert parsed.password_input_ids == {
        "auth-password",
        "auth-password-confirm",
        "pwd-current",
        "pwd-new-pass",
    }
    assert parsed.inputs_by_id["pwd-current"].get("autocomplete") == "current-password"
    assert parsed.inputs_by_id["pwd-new-user"].get("autocomplete") == "username"
    assert parsed.inputs_by_id["pwd-new-pass"].get("autocomplete") == "new-password"

    for non_auth_form in (
        "tg-settings-form",
        "tpl-form",
        "retention-settings-form",
        "group-form",
        "account-form",
        "import-form",
    ):
        assert parsed.forms_by_id[non_auth_form].get("autocomplete") == "off"


def test_group_reorder_api_and_legacy_sort_order_migration(tmp_path: Path):
    client = _make_authed_client(tmp_path)

    g1 = client.post("/api/groups", json={"name": "Group-1"}).json()
    g2 = client.post("/api/groups", json={"name": "Group-2"}).json()
    g3 = client.post("/api/groups", json={"name": "Group-3"}).json()
    assert [g["id"] for g in client.get("/api/groups").json()] == [g1["id"], g2["id"], g3["id"]]

    # Reorder to [g3, g1, g2]
    res = client.put("/api/groups/reorder", json={"group_ids": [g3["id"], g1["id"], g2["id"]]})
    assert res.status_code == 200
    assert [g["id"] for g in res.json()["groups"]] == [g3["id"], g1["id"], g2["id"]]
    assert [g["id"] for g in client.get("/api/groups").json()] == [g3["id"], g1["id"], g2["id"]]
    assert [g["id"] for g in client.get("/api/overview").json()["groups"]] == [g3["id"], g1["id"], g2["id"]]

    # Newly created group appends at the end
    g4 = client.post("/api/groups", json={"name": "Group-4"}).json()
    assert [g["id"] for g in client.get("/api/groups").json()] == [g3["id"], g1["id"], g2["id"], g4["id"]]

    # Validation errors on duplicate / unknown group IDs
    assert client.put("/api/groups/reorder", json={"group_ids": [g1["id"], g1["id"]]}).status_code == 400
    assert client.put("/api/groups/reorder", json={"group_ids": [g1["id"], 99999]}).status_code == 400

    # Legacy DB without sort_order column migrates cleanly and preserves insertion order
    import sqlite3

    legacy_db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(legacy_db_path))
    conn.executescript(
        """
        CREATE TABLE rotation_groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            enabled INTEGER NOT NULL DEFAULT 1,
            timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
            schedule_mode TEXT NOT NULL DEFAULT 'time_rules',
            round_robin_days INTEGER NOT NULL DEFAULT 1,
            round_robin_anchor TEXT NOT NULL DEFAULT '2026-01-01',
            check_interval_seconds INTEGER NOT NULL DEFAULT 60,
            verify_timeout_seconds INTEGER NOT NULL DEFAULT 600,
            poll_seconds INTEGER NOT NULL DEFAULT 15,
            default_traffic_threshold_gb REAL NOT NULL DEFAULT 188.0,
            dns_grace_seconds INTEGER NOT NULL DEFAULT 180,
            healthcheck_port INTEGER NOT NULL DEFAULT 0,
            healthcheck_timeout_seconds INTEGER NOT NULL DEFAULT 5,
            cloudflare_enabled INTEGER NOT NULL DEFAULT 0,
            cloudflare_api_token TEXT NOT NULL DEFAULT '',
            cloudflare_zone_id TEXT NOT NULL DEFAULT '',
            cloudflare_record_id TEXT NOT NULL DEFAULT '',
            cloudflare_record_name TEXT NOT NULL DEFAULT '',
            telegram_bot_token TEXT NOT NULL DEFAULT '',
            telegram_chat_id TEXT NOT NULL DEFAULT '',
            manual_active_account_id INTEGER,
            runtime_state_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO rotation_groups (name, created_at, updated_at) VALUES ('Legacy-A', '2026-01-01', '2026-01-01');
        INSERT INTO rotation_groups (name, created_at, updated_at) VALUES ('Legacy-B', '2026-01-01', '2026-01-01');
        """
    )
    conn.commit()
    conn.close()

    migrated_db = Database(legacy_db_path, SecretBox(tmp_path / "legacy.key"))
    groups = migrated_db.list_groups()
    assert [(g["name"], g["sort_order"]) for g in groups] == [("Legacy-A", 1), ("Legacy-B", 2)]


def test_account_region_select_values_are_pure_ids_and_include_cn_and_intl():
    import re

    static_dir = Path(__file__).resolve().parent.parent / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    js = (static_dir / "app.js").read_text(encoding="utf-8")

    assert 'id="acc-region"' in html and 'role="combobox"' in html
    assert 'id="acc-region-menu"' in html

    pairs = re.findall(r'\{\s*id:\s*"([^"]+)"\s*,\s*note:\s*"([^"]+)"\s*\}', js)
    assert len(pairs) >= 30

    values: set[str] = set()
    for val, note in pairs:
        assert re.fullmatch(r"[a-z]{2}-[a-z0-9-]+", val), f"Region ID must not include annotations: {val!r}"
        assert note.strip(), f"Region {val!r} should have a Chinese note"
        assert val not in values, f"Duplicate region entry: {val!r}"
        values.add(val)

    for expected_cn in ("cn-hangzhou", "cn-shanghai", "cn-beijing", "cn-shenzhen", "cn-guangzhou", "cn-chengdu"):
        assert expected_cn in values

    for expected_intl in ("cn-hongkong", "ap-southeast-1", "ap-northeast-1", "us-west-1", "eu-central-1", "me-east-1"):
        assert expected_intl in values


def test_flag_font_black_logo_and_monochrome_combobox_selection():
    import re

    static_dir = Path(__file__).resolve().parent.parent / "app" / "static"
    font_path = static_dir / "fonts" / "TwemojiCountryFlags.woff2"
    assert font_path.exists(), "Missing self-hosted TwemojiCountryFlags.woff2"
    assert font_path.read_bytes()[:4] == b"wOF2"

    styles = (static_dir / "styles.css").read_text(encoding="utf-8")
    assert '"Twemoji Country Flags"' in styles
    assert "/static/fonts/TwemojiCountryFlags.woff2" in styles

    logo = (static_dir / "logo.svg").read_text(encoding="utf-8")
    assert "#1D1D1F" in logo
    assert "#007AFF" not in logo

    selected_block = re.search(r"\.combobox-option\.is-selected\s*\{([^}]*)\}", styles)
    assert selected_block is not None
    assert "--accent" not in selected_block.group(1)


@pytest.mark.parametrize("install_mode", ["git", "tarball"])
def test_apply_update_refuses_downgrade_when_has_update_is_false(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, install_mode: str
):
    db = _make_db(tmp_path)
    updater = PanelUpdater(tmp_path, db)
    monkeypatch.setattr(updater, "detect_install_mode", lambda: install_mode)
    monkeypatch.setattr(
        updater,
        "check_for_updates",
        lambda: {
            "github_repo": "showcode1024/cdt-panel",
            "update_channel": "release",
            "latest_version": "v1.0.0",
            "has_update": False,
            "last_error": None,
        },
    )

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("Update implementation must NOT downgrade or overwrite when has_update=False")

    monkeypatch.setattr(updater, "_update_via_git", fail_if_called)
    monkeypatch.setattr(updater, "_update_via_tarball", fail_if_called)

    res = updater.apply_update(restart=True)
    assert res["ok"] is True
    assert res["restarting"] is False
    assert res.get("up_to_date") is True
    assert "无需更新" in res["message"]


def test_check_for_updates_detects_newer_semver_tag_over_stale_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    db = _make_db(tmp_path)
    updater = PanelUpdater(tmp_path, db)

    def fake_get_json(url: str):
        if url.endswith("/releases/latest"):
            return {
                "tag_name": "v1.0.0",
                "name": "v1.0.0",
                "body": "Initial release",
                "html_url": "https://github.com/showcode1024/cdt-panel/releases/tag/v1.0.0",
                "tarball_url": "https://api.github.com/repos/showcode1024/cdt-panel/tarball/v1.0.0",
            }
        if "/tags" in url:
            return [
                {"name": "v9.9.9", "tarball_url": "https://api.github.com/repos/showcode1024/cdt-panel/tarball/refs/tags/v9.9.9"},
                {"name": "v1.0.0", "tarball_url": "https://api.github.com/repos/showcode1024/cdt-panel/tarball/refs/tags/v1.0.0"},
            ]
        raise AssertionError(f"Unexpected URL: {url}")

    monkeypatch.setattr("app.updater._github_get_json", fake_get_json)

    status = updater.check_for_updates()
    assert status["last_error"] is None
    assert status["latest_version"] == "v9.9.9"
    assert status["has_update"] is True
    assert status["tarball_url"].endswith("v9.9.9")

