"""Tests for CDT Panel v1.2.0: group enable/disable toggle, cancellation, and server power buttons."""

from __future__ import annotations

import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import app.main as main_mod
from app.aliyun_client import InstanceState
from app.config import RuntimeConfig
from app.ddns import DdnsResult
from app.engine import GroupRunner
from app.scheduler import PanelScheduler
from app.version import __version__


def _make_runtime(tmp_path: Path) -> RuntimeConfig:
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
        log_max_bytes=1024 * 1024,
        log_backup_count=3,
        github_repo="showcode1024/cdt-panel",
        admin_username_env="",
        admin_password_env="",
    )


def _make_authed_client(tmp_path: Path) -> TestClient:
    cfg = _make_runtime(tmp_path)
    app = main_mod.create_app(runtime=cfg, start_scheduler=False)
    client = TestClient(app)
    resp = client.post("/api/auth/setup", json={"username": "admin", "password": "secret-password"})
    assert resp.status_code == 200
    return client


def _create_sample_group_and_account(
    client: TestClient,
    *,
    group_name: str = "测试组",
    group_enabled: bool = True,
    account_enabled: bool = True,
) -> tuple[Dict[str, Any], Dict[str, Any]]:
    g = client.post(
        "/api/groups",
        json={"name": group_name, "enabled": group_enabled},
    ).json()
    acc = client.post(
        f"/api/groups/{g['id']}/accounts",
        json={
            "label": "hk-node-1",
            "enabled": account_enabled,
            "priority": 1,
            "access_key_id": "LTAI_TEST",
            "access_key_secret": "SECRET_TEST",
            "region_id": "cn-hongkong",
            "instance_id": "i-hk-node-1",
            "schedules": [
                {
                    "name": "all-day",
                    "start_time": "00:00",
                    "end_time": "24:00",
                    "weekdays": "1,2,3,4,5,6,7",
                    "days_of_month": "*",
                }
            ],
        },
    ).json()
    return g, acc


class _FakePowerClient:
    def __init__(self, acc: Dict[str, Any], state_map: Dict[int, Dict[str, Any]]) -> None:
        self.acc_id = acc["id"]
        self.label = acc["label"]
        self.state_map = state_map
        self.last_error: Optional[str] = None

    def get_cdt_traffic_gb(self) -> float:
        entry = self.state_map[self.acc_id]
        entry["traffic_calls"] = entry.get("traffic_calls", 0) + 1
        return float(entry.get("traffic", 10.0))

    def describe_instance(self) -> InstanceState:
        entry = self.state_map[self.acc_id]
        entry["describe_calls"] = entry.get("describe_calls", 0) + 1
        if entry.get("describe_error"):
            return InstanceState(error=entry["describe_error"])
        return InstanceState(
            status=entry.get("status"),
            stopped_mode=entry.get("stopped_mode"),
            public_ip=entry.get("ip"),
            spot_strategy="SpotAsPriceGo",
        )

    def start_instance(self, current: InstanceState) -> bool:
        entry = self.state_map[self.acc_id]
        entry["start_calls"] = entry.get("start_calls", 0) + 1
        if entry.get("fail_start"):
            self.last_error = entry["fail_start"]
            return False
        if entry.get("async_start"):
            entry["status"] = "Starting"
            entry["stopped_mode"] = "Not-applicable"
        else:
            entry["status"] = "Running"
            entry["stopped_mode"] = "Not-applicable"
            entry["ip"] = entry.get("next_ip", "47.243.1.100")
        return True

    def stop_instance_saving(self, current: InstanceState) -> bool:
        entry = self.state_map[self.acc_id]
        entry["stop_calls"] = entry.get("stop_calls", 0) + 1
        if entry.get("fail_stop"):
            self.last_error = entry["fail_stop"]
            return False
        if entry.get("async_stop"):
            entry["status"] = "Stopping"
        else:
            entry["status"] = "Stopped"
            entry["stopped_mode"] = "StopCharging"
            entry["ip"] = None
        return True


def test_version_is_1_2_1(tmp_path: Path):
    assert __version__ == "1.2.1"
    client = _make_authed_client(tmp_path)
    assert client.get("/api/health").json()["version"] == "1.2.1"
    assert client.get("/api/auth/status").json()["version"] == "1.2.1"

    static_index = (Path(__file__).resolve().parent.parent / "app" / "static" / "index.html").read_text(
        encoding="utf-8"
    )
    assert "v1.2.1" in static_index
    assert "v1.2.0" not in static_index


def test_group_enabled_toggle_api_stops_and_resumes_checks(tmp_path: Path):
    client = _make_authed_client(tmp_path)
    g, acc = _create_sample_group_and_account(client, group_enabled=True)
    gid = g["id"]

    runner = client.app.state.runner  # type: ignore[attr-defined]
    scheduler = client.app.state.scheduler  # type: ignore[attr-defined]
    calls = {"factory": 0}

    def counting_factory(account: Dict[str, Any]):
        calls["factory"] += 1
        return _FakePowerClient(account, {acc["id"]: {"status": "Running", "ip": "1.2.3.4", "traffic": 5.0}})

    runner.client_factory = counting_factory

    # Disable the group via POST /api/groups/{gid}/enabled
    res_off = client.post(f"/api/groups/{gid}/enabled", json={"enabled": False})
    assert res_off.status_code == 200
    body_off = res_off.json()
    assert body_off["ok"] is True
    assert body_off["enabled"] is False
    assert body_off["group"]["enabled"] is False
    assert "停止检查" in body_off["message"]

    # Manual run API and scheduler/runner must refuse to check a disabled group
    run_res = client.post(f"/api/groups/{gid}/run").json()
    assert run_res["ok"] is False
    assert "已关闭" in run_res["message"]
    assert scheduler.trigger_group_now(gid, trigger="manual") is False
    assert runner.run_group(gid, trigger="manual")["skipped"] is True
    assert runner.run_group(gid, trigger="schedule")["skipped"] is True
    assert calls["factory"] == 0

    # Pinning while disabled saves state without triggering a check
    pin_res = client.post(
        f"/api/groups/{gid}/pin",
        json={"account_id": acc["id"], "run_immediately": True},
    ).json()
    assert pin_res["ok"] is True
    assert pin_res["triggered"] is False
    assert "已关闭" in pin_res["message"]
    assert calls["factory"] == 0

    # Re-enable without triggering immediately (start_scheduler=False)
    res_on = client.post(f"/api/groups/{gid}/enabled", json={"enabled": True, "run_immediately": False})
    assert res_on.status_code == 200
    assert res_on.json()["enabled"] is True
    assert res_on.json()["group"]["enabled"] is True

    # Now runner executes checks normally again
    run_ok = runner.run_group(gid, trigger="schedule")
    assert run_ok["ok"] is True
    assert not run_ok.get("skipped")
    assert calls["factory"] == 1

    # Verify events were recorded for disable/enable transitions
    events = client.get(f"/api/events?group_id={gid}").json()
    event_types = [e["event_type"] for e in events]
    assert "group_disabled" in event_types
    assert "group_enabled" in event_types

    # Unknown group -> 404
    assert client.post("/api/groups/99999/enabled", json={"enabled": False}).status_code == 404


def test_disabling_group_cancels_in_flight_check_immediately(tmp_path: Path):
    client = _make_authed_client(tmp_path)
    db = client.app.state.db  # type: ignore[attr-defined]

    g = client.post(
        "/api/groups",
        json={
            "name": "即时停止测试组",
            "enabled": True,
            "cloudflare_enabled": False,
            "dns_grace_seconds": 180,
            "verify_timeout_seconds": 120,
            "poll_seconds": 15,
        },
    ).json()
    gid = g["id"]

    a1 = client.post(
        f"/api/groups/{gid}/accounts",
        json={
            "label": "node-1",
            "priority": 1,
            "access_key_id": "ak1",
            "access_key_secret": "sk1",
            "region_id": "cn-hongkong",
            "instance_id": "i-1",
            "schedules": [{"name": "s1", "start_time": "00:00", "end_time": "12:00"}],
        },
    ).json()
    a2 = client.post(
        f"/api/groups/{gid}/accounts",
        json={
            "label": "node-2",
            "priority": 2,
            "access_key_id": "ak2",
            "access_key_secret": "sk2",
            "region_id": "cn-hongkong",
            "instance_id": "i-2",
            "schedules": [{"name": "s2", "start_time": "12:00", "end_time": "24:00"}],
        },
    ).json()

    # Case A: Cancel during Stage 1 polling wait (15s poll interval, 120s timeout)
    stage1_started = threading.Event()
    state_map_a = {
        a1["id"]: {"status": "Stopped", "stopped_mode": "StopCharging", "ip": None, "traffic": 5.0, "async_start": True},
        a2["id"]: {"status": "Running", "stopped_mode": "Not-applicable", "ip": "9.9.9.9", "traffic": 5.0},
    }

    class _Stage1HookClient(_FakePowerClient):
        def start_instance(self, current: InstanceState) -> bool:
            ok = super().start_instance(current)
            stage1_started.set()
            return ok

    runner_a = GroupRunner(
        db,
        client_factory=lambda acc: _Stage1HookClient(acc, state_map_a),
        ddns_fn=lambda **_kw: DdnsResult(True, "skipped", None, "test"),
        notify_fn=lambda *_a: True,
        now_fn=lambda tz: datetime(2026, 12, 10, 9, 0, tzinfo=tz),
    )
    sched_a = PanelScheduler(db, runner_a)
    res_a: Dict[str, Any] = {}
    t_a = threading.Thread(
        target=lambda: res_a.__setitem__("res", runner_a.run_group(gid, trigger="schedule")),
        daemon=True,
    )
    t_a_start = time.monotonic()
    t_a.start()
    assert stage1_started.wait(timeout=3.0), "Engine did not reach Stage 1 start"
    time.sleep(0.05)
    db.set_group_enabled(gid, False)
    sched_a.stop_group(gid)
    t_a.join(timeout=2.0)
    assert not t_a.is_alive()
    assert time.monotonic() - t_a_start < 2.0
    assert res_a["res"].get("cancelled") is True
    assert state_map_a[a2["id"]].get("stop_calls", 0) == 0

    # Re-enable before Case B
    db.set_group_enabled(gid, True)
    sched_a.resume_group(gid, trigger_now=False)

    # Case B: Cancel during Stage 2 DNS grace sleep (180s) when both nodes are running
    state_map = {
        a1["id"]: {"status": "Running", "stopped_mode": "Not-applicable", "ip": "1.1.1.1", "traffic": 5.0},
        a2["id"]: {"status": "Running", "stopped_mode": "Not-applicable", "ip": "9.9.9.9", "traffic": 5.0},
    }
    in_grace_event = threading.Event()

    class _GraceHookClient(_FakePowerClient):
        def describe_instance(self) -> InstanceState:
            res = super().describe_instance()
            if self.acc_id == a2["id"] and state_map[a2["id"]]["describe_calls"] >= 2:
                # Stage 1 verified node-1 and queried node-2 right before entering 180s grace sleep
                in_grace_event.set()
            return res

    runner = GroupRunner(
        db,
        client_factory=lambda acc: _GraceHookClient(acc, state_map),
        ddns_fn=lambda **_kw: DdnsResult(True, "skipped", None, "test"),
        notify_fn=lambda *_a: True,
        now_fn=lambda tz: datetime(2026, 12, 10, 9, 0, tzinfo=tz),
    )
    scheduler = PanelScheduler(db, runner)

    run_result: Dict[str, Any] = {}

    def _worker():
        run_result["res"] = runner.run_group(gid, trigger="schedule")

    t = threading.Thread(target=_worker, daemon=True)
    started_at = time.monotonic()
    t.start()
    assert in_grace_event.wait(timeout=3.0), "Engine did not reach grace phase in time"
    # Give worker a brief moment to enter the 180s interruptible wait
    time.sleep(0.05)

    # Disable group -> must wake up the 180s grace sleep immediately without stopping node-2
    db.set_group_enabled(gid, False)
    scheduler.stop_group(gid)

    t.join(timeout=2.0)
    elapsed = time.monotonic() - started_at
    assert not t.is_alive(), "run_group did not stop promptly after group disable"
    assert elapsed < 2.0, f"Expected immediate cancellation (<2s), took {elapsed:.2f}s"
    assert run_result["res"].get("cancelled") is True
    assert state_map[a2["id"]].get("stop_calls", 0) == 0
    assert state_map[a2["id"]]["status"] == "Running"

    # Re-enable group -> subsequent run executes cleanly
    db.set_group_enabled(gid, True)
    scheduler.resume_group(gid, trigger_now=False)
    runner_fast = GroupRunner(
        db,
        client_factory=lambda acc: _FakePowerClient(acc, state_map),
        ddns_fn=lambda **_kw: DdnsResult(True, "skipped", None, "test"),
        notify_fn=lambda *_a: True,
        sleep_fn=lambda _s: None,
        now_fn=lambda tz: datetime(2026, 12, 10, 9, 0, tzinfo=tz),
    )
    res2 = runner_fast.run_group(gid, trigger="schedule")
    assert res2["ok"] is True
    assert res2["active_account_id"] == a1["id"]
    assert state_map[a2["id"]]["status"] == "Stopped"


def test_account_power_start_and_stop_api(tmp_path: Path):
    client = _make_authed_client(tmp_path)
    db = client.app.state.db  # type: ignore[attr-defined]
    runner = client.app.state.runner  # type: ignore[attr-defined]

    # Create a disabled group + disabled account to prove manual power buttons work independently
    g, acc = _create_sample_group_and_account(client, group_enabled=False, account_enabled=False)
    aid = acc["id"]

    # Seed existing CDT traffic telemetry (must be preserved by power actions)
    db.update_account_telemetry(
        aid,
        traffic_gb=42.5,
        status="Stopped",
        stopped_mode="StopCharging",
        public_ip=None,
    )

    state_map: Dict[int, Dict[str, Any]] = {
        aid: {
            "status": "Stopped",
            "stopped_mode": "StopCharging",
            "ip": None,
            "next_ip": "47.243.88.99",
            "async_start": True,
            "async_stop": True,
        }
    }
    runner.client_factory = lambda account: _FakePowerClient(account, state_map)

    # 1. Start stopped instance -> transitions to Starting & preserves traffic_gb
    r_start = client.post(f"/api/accounts/{aid}/power", json={"action": "start"})
    assert r_start.status_code == 200
    b_start = r_start.json()
    assert b_start["ok"] is True
    assert b_start["already"] is False
    assert b_start["status"] == "Starting"
    assert state_map[aid]["start_calls"] == 1

    acc_after_start = db.get_account(aid)
    assert acc_after_start is not None
    assert acc_after_start["last_status"] == "Starting"
    assert acc_after_start["last_traffic_gb"] == pytest.approx(42.5)

    # 2. Starting while already Starting -> returns ok/already without calling start_instance again
    r_starting = client.post(f"/api/accounts/{aid}/power", json={"action": "start"})
    assert r_starting.status_code == 200
    assert r_starting.json()["already"] is True
    assert state_map[aid]["start_calls"] == 1

    # 3. Stop while Starting -> refused cleanly
    r_stop_starting = client.post(f"/api/accounts/{aid}/power", json={"action": "stop"})
    assert r_stop_starting.status_code == 200
    assert r_stop_starting.json()["ok"] is False
    assert "Starting" in r_stop_starting.json()["detail"]

    # 4. Simulate instance now Running -> start returns already=True, stop sends StopCharging
    state_map[aid]["status"] = "Running"
    state_map[aid]["ip"] = "47.243.88.99"
    r_already_running = client.post(f"/api/accounts/{aid}/power", json={"action": "start"})
    assert r_already_running.json()["ok"] is True
    assert r_already_running.json()["already"] is True
    assert "47.243.88.99" in r_already_running.json()["detail"]

    r_stop = client.post(f"/api/accounts/{aid}/power", json={"action": "stop"})
    assert r_stop.status_code == 200
    b_stop = r_stop.json()
    assert b_stop["ok"] is True
    assert b_stop["already"] is False
    assert b_stop["status"] == "Stopping"
    assert state_map[aid]["stop_calls"] == 1

    # 5. Simulate Stopped (StopCharging) -> stop returns already=True and clears stale IP
    state_map[aid]["status"] = "Stopped"
    state_map[aid]["stopped_mode"] = "StopCharging"
    state_map[aid]["ip"] = None
    r_already_stopped = client.post(f"/api/accounts/{aid}/power", json={"action": "stop"})
    assert r_already_stopped.json()["ok"] is True
    assert r_already_stopped.json()["already"] is True
    assert state_map[aid]["stop_calls"] == 1
    acc_stopped = db.get_account(aid)
    assert acc_stopped is not None
    assert acc_stopped["last_public_ip"] is None
    assert acc_stopped["last_traffic_gb"] == pytest.approx(42.5)

    # 6. Aliyun API failure surfaces clear error detail
    state_map[aid]["status"] = "Running"
    state_map[aid]["fail_stop"] = "StopInstances(StopCharging): InvalidOperation.NotSupported"
    r_fail_stop = client.post(f"/api/accounts/{aid}/power", json={"action": "stop"})
    assert r_fail_stop.status_code == 200
    assert r_fail_stop.json()["ok"] is False
    assert "InvalidOperation.NotSupported" in r_fail_stop.json()["detail"]
    assert db.get_account(aid)["last_traffic_gb"] == pytest.approx(42.5)  # type: ignore[index]

    # 7. Validation & auth checks
    assert client.post(f"/api/accounts/{aid}/power", json={"action": "reboot"}).status_code == 400
    assert client.post("/api/accounts/99999/power", json={"action": "start"}).status_code == 404
    unauth = TestClient(client.app)
    assert unauth.post(f"/api/accounts/{aid}/power", json={"action": "start"}).status_code == 401

    events = client.get(f"/api/events?group_id={g['id']}").json()
    ev_types = [e["event_type"] for e in events]
    assert "manual_power_on" in ev_types
    assert "manual_power_off" in ev_types


def test_scheduler_watch_account_state_updates_transitional_telemetry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    client = _make_authed_client(tmp_path)
    db = client.app.state.db  # type: ignore[attr-defined]
    runner = client.app.state.runner  # type: ignore[attr-defined]
    scheduler = client.app.state.scheduler  # type: ignore[attr-defined]

    _, acc = _create_sample_group_and_account(client, group_enabled=False)
    aid = acc["id"]
    db.update_account_telemetry(aid, traffic_gb=12.3, status="Starting", public_ip=None)

    poll_count = {"n": 0}
    state_map: Dict[int, Dict[str, Any]] = {
        aid: {"status": "Starting", "stopped_mode": "Not-applicable", "ip": None}
    }

    class _TransitionalClient(_FakePowerClient):
        def describe_instance(self) -> InstanceState:
            poll_count["n"] += 1
            if poll_count["n"] >= 2:
                state_map[aid]["status"] = "Running"
                state_map[aid]["ip"] = "47.243.9.9"
            return super().describe_instance()

    runner.client_factory = lambda account: _TransitionalClient(account, state_map)
    monkeypatch.setattr(scheduler._stop_event, "wait", lambda _secs=None: False)

    scheduler._watch_account_loop(aid, "Running")
    updated = db.get_account(aid)
    assert updated is not None
    assert updated["last_status"] == "Running"
    assert updated["last_public_ip"] == "47.243.9.9"
    assert updated["last_traffic_gb"] == pytest.approx(12.3)
    assert poll_count["n"] == 2


def test_frontend_v1_2_buttons_and_no_inspect_button():
    static_dir = Path(__file__).resolve().parent.parent / "app" / "static"
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    styles_css = (static_dir / "styles.css").read_text(encoding="utf-8")

    assert 'data-act="run-group"' not in app_js
    assert ">巡检<" not in app_js

    assert 'data-act="enable-group"' in app_js
    assert 'data-act="disable-group"' in app_js
    assert ">开启<" in app_js
    assert ">关闭<" in app_js

    assert '"power-on"' in app_js
    assert '"power-off"' in app_js
    assert "ICONS.play" in app_js
    assert "ICONS.stop" in app_js
    assert "acc-power-btn" in app_js

    assert ".group-power-seg" in styles_css
    assert ".acc-power-btn" in styles_css
    assert ".acc-power-btn.is-play" in styles_css
    assert ".acc-power-btn.is-stop" in styles_css
    assert styles_css.index(".modal-foot {") < styles_css.index(".modal-foot.modal-foot-static {")

    node_bin = shutil.which("node")
    if node_bin:
        res = subprocess.run(
            [node_bin, "--check", str(static_dir / "app.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr
