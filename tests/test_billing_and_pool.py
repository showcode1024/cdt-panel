"""Tests for regional CDT traffic pool matching and Telegram monthly billing."""

from __future__ import annotations

import json
import sys
import types
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

import pytest
from fastapi.testclient import TestClient

from app.aliyun_client import (
    AliyunAccountClient,
    InstanceState,
    MonthlyBill,
    cdt_traffic_pool,
    cdt_traffic_pool_label,
)
from app.config import RuntimeConfig
from app.db import Database
from app.engine import GroupRunner
from app.main import create_app
from app.security import SecretBox


def _install_fake_common_request(monkeypatch, handler):
    """Inject fake aliyunsdkcore.client.AcsClient and CommonRequest into sys.modules."""
    calls: List[Dict[str, Any]] = []

    class FakeCommonRequest:
        def __init__(self):
            self.domain = ""
            self.version = ""
            self.action = ""
            self.method = ""
            self.accept_format = ""
            self.query_params: Dict[str, Any] = {}

        def set_domain(self, d):
            self.domain = d

        def set_version(self, v):
            self.version = v

        def set_action_name(self, a):
            self.action = a

        def set_method(self, m):
            self.method = m

        def set_accept_format(self, f):
            self.accept_format = f

        def add_query_param(self, k, v):
            self.query_params[k] = v

    class FakeAcsClient:
        def __init__(self, ak, sk, region, timeout=20):
            self.ak = ak
            self.sk = sk
            self.region = region

        def do_action_with_exception(self, req):
            calls.append(
                {
                    "domain": req.domain,
                    "version": req.version,
                    "action": req.action,
                    "params": dict(req.query_params),
                }
            )
            result = handler(req)
            if isinstance(result, Exception):
                raise result
            return json.dumps(result).encode("utf-8")

    core_mod = types.ModuleType("aliyunsdkcore")
    client_mod = types.ModuleType("aliyunsdkcore.client")
    req_mod = types.ModuleType("aliyunsdkcore.request")
    client_mod.AcsClient = FakeAcsClient  # type: ignore[attr-defined]
    req_mod.CommonRequest = FakeCommonRequest  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "aliyunsdkcore", core_mod)
    monkeypatch.setitem(sys.modules, "aliyunsdkcore.client", client_mod)
    monkeypatch.setitem(sys.modules, "aliyunsdkcore.request", req_mod)
    return calls


@pytest.mark.parametrize(
    "region,expected_pool,expected_label",
    [
        ("cn-hangzhou", "mainland", "中国内地"),
        ("cn-beijing", "mainland", "中国内地"),
        ("cn-shanghai", "mainland", "中国内地"),
        ("cn-shenzhen", "mainland", "中国内地"),
        ("chinese-mainland", "mainland", "中国内地"),
        ("cn-hongkong", "overseas", "非中国内地"),
        ("cn-macau", "overseas", "非中国内地"),
        ("ap-southeast-1", "overseas", "非中国内地"),
        ("ap-northeast-1", "overseas", "非中国内地"),
        ("us-west-1", "overseas", "非中国内地"),
        ("eu-central-1", "overseas", "非中国内地"),
        ("non-chinese-mainland", "overseas", "非中国内地"),
    ],
)
def test_cdt_traffic_pool_classification(region, expected_pool, expected_label):
    assert cdt_traffic_pool(region) == expected_pool
    assert cdt_traffic_pool_label(region) == expected_label


def test_get_cdt_traffic_gb_filters_by_region_pool(monkeypatch):
    gib = 1024 ** 3
    mixed_response = {
        "RequestId": "req-1",
        "TrafficDetails": [
            {"BusinessRegionId": "cn-hangzhou", "Traffic": 12 * gib},
            {"BusinessRegionId": "cn-beijing", "Traffic": 3 * gib},
            {"BusinessRegionId": "cn-hongkong", "Traffic": 80 * gib},
            {"BusinessRegionId": "ap-southeast-1", "Traffic": 25 * gib},
        ],
    }
    _install_fake_common_request(monkeypatch, lambda _req: mixed_response)

    # Overseas / HK instance only sums cn-hongkong + ap-southeast-1 = 105 GiB
    hk_client = AliyunAccountClient(
        label="hk",
        access_key_id="ak",
        access_key_secret="sk",
        region_id="cn-hongkong",
        instance_id="i-hk",
    )
    assert hk_client.get_cdt_traffic_gb() == pytest.approx(105.0)

    # Mainland instance only sums cn-hangzhou + cn-beijing = 15 GiB
    hz_client = AliyunAccountClient(
        label="hz",
        access_key_id="ak",
        access_key_secret="sk",
        region_id="cn-hangzhou",
        instance_id="i-hz",
    )
    assert hz_client.get_cdt_traffic_gb() == pytest.approx(15.0)


def test_get_cdt_traffic_gb_includes_items_without_business_region(monkeypatch):
    gib = 1024 ** 3
    _install_fake_common_request(
        monkeypatch,
        lambda _req: {"TrafficDetails": [{"Traffic": 42 * gib}]},
    )
    client = AliyunAccountClient(
        label="hk",
        access_key_id="ak",
        access_key_secret="sk",
        region_id="cn-hongkong",
        instance_id="i-hk",
    )
    assert client.get_cdt_traffic_gb() == pytest.approx(42.0)


def test_get_monthly_bill_parses_overview_and_comma_balance(monkeypatch):
    def handler(req):
        if req.action == "QueryBillOverview":
            assert req.query_params["BillingCycle"] == "2026-12"
            return {
                "Success": True,
                "Data": {
                    "BillingCycle": "2026-12",
                    "Items": {
                        "Item": [
                            {"PretaxAmount": 10.25, "PaymentAmount": 10.25, "OutstandingAmount": 0, "Currency": "CNY"},
                            {"PretaxAmount": 2.50, "PaymentAmount": 2.00, "OutstandingAmount": 0.5, "Currency": "CNY"},
                        ]
                    },
                },
            }
        if req.action == "QueryAccountBalance":
            return {
                "Success": True,
                "Data": {
                    "AvailableAmount": "1,234.56",
                    "Currency": "CNY",
                },
            }
        raise AssertionError(f"Unexpected action: {req.action}")

    calls = _install_fake_common_request(monkeypatch, handler)
    client = AliyunAccountClient(
        label="hk1",
        access_key_id="ak",
        access_key_secret="sk",
        region_id="cn-hongkong",
        instance_id="i-1",
    )
    bill = client.get_monthly_bill("2026-12")
    assert bill.ok is True
    assert bill.billing_cycle == "2026-12"
    assert bill.pretax_amount == 12.75
    assert bill.payment_amount == 12.25
    assert bill.outstanding_amount == 0.5
    assert bill.currency == "CNY"
    assert bill.available_balance == 1234.56
    assert [c["action"] for c in calls] == ["QueryBillOverview", "QueryAccountBalance"]


def test_get_monthly_bill_international_endpoint_fallback_and_nopermission(monkeypatch):
    # Case 1: China endpoint fails with site error -> falls back to ap-southeast-1
    def intl_handler(req):
        if req.domain == "business.aliyuncs.com":
            return {"Success": False, "Code": "InvalidAccount", "Message": "Account not in CN site"}
        if req.action == "QueryBillOverview":
            return {
                "Success": True,
                "Data": {
                    "BillingCycle": "2026-12",
                    "Items": {"Item": [{"PretaxAmount": 3.45, "Currency": "USD"}]},
                },
            }
        if req.action == "QueryAccountBalance":
            return {"Success": True, "Data": {"AvailableAmount": "50.00", "Currency": "USD"}}
        raise AssertionError(req.action)

    calls = _install_fake_common_request(monkeypatch, intl_handler)
    client = AliyunAccountClient(
        label="sg1",
        access_key_id="ak",
        access_key_secret="sk",
        region_id="ap-southeast-1",
        instance_id="i-sg",
    )
    bill = client.get_monthly_bill("2026-12")
    assert bill.ok is True
    assert bill.currency == "USD"
    assert bill.pretax_amount == 3.45
    assert bill.available_balance == 50.0
    assert calls[0]["domain"] == "business.aliyuncs.com"
    assert calls[1]["domain"] == "business.ap-southeast-1.aliyuncs.com"
    assert calls[2]["domain"] == "business.ap-southeast-1.aliyuncs.com"

    # Case 2: RAM NoPermission -> fails fast without second endpoint retry
    calls2 = _install_fake_common_request(
        monkeypatch,
        lambda _req: RuntimeError("HTTP Status: 403 Error:NoPermission RAM user not authorized"),
    )
    client2 = AliyunAccountClient(
        label="hk2",
        access_key_id="ak2",
        access_key_secret="sk2",
        region_id="cn-hongkong",
        instance_id="i-hk2",
    )
    bill2 = client2.get_monthly_bill("2026-12")
    assert bill2.ok is False
    assert bill2.error == "未授权账单权限"
    assert len(calls2) == 1


def test_engine_fetches_monthly_bill_only_on_notification_and_includes_in_telegram(tmp_path: Path):
    box = SecretBox(tmp_path / ".secret.key")
    db = Database(tmp_path / "test.db", box)
    db.set_setting("global_telegram_bot_token", "fake-token")
    db.set_setting("global_telegram_chat_id", "12345")

    group = db.create_group({"name": "HK Group", "dns_grace_seconds": 0})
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
            "label": "hz2",
            "priority": 2,
            "access_key_id": "ak2",
            "access_key_secret": "sk2",
            "region_id": "cn-hangzhou",
            "instance_id": "i-2",
            "schedules": [{"start_time": "12:00", "end_time": "24:00", "weekdays": "*", "days_of_month": "*"}],
        },
    )

    store = {
        a1["id"]: {"traffic": 20.0, "status": "Running", "stopped_mode": "Not-applicable", "ip": "1.1.1.1"},
        a2["id"]: {"traffic": 5.0, "status": "Stopped", "stopped_mode": "StopCharging", "ip": "2.2.2.2"},
    }
    bill_calls: List[tuple[int, str]] = []
    notifications: List[str] = []

    class BillingFakeClient:
        def __init__(self, acc: Dict[str, Any]) -> None:
            self.acc_id = acc["id"]
            self.label = acc["label"]

        def get_cdt_traffic_gb(self) -> float:
            return float(store[self.acc_id]["traffic"])

        def describe_instance(self) -> InstanceState:
            st = store[self.acc_id]
            return InstanceState(status=st["status"], stopped_mode=st["stopped_mode"], public_ip=st["ip"])

        def start_instance(self, current: InstanceState) -> bool:
            store[self.acc_id]["status"] = "Running"
            store[self.acc_id]["stopped_mode"] = "Not-applicable"
            return True

        def stop_instance_saving(self, current: InstanceState) -> bool:
            store[self.acc_id]["status"] = "Stopped"
            store[self.acc_id]["stopped_mode"] = "StopCharging"
            return True

        def get_monthly_bill(self, billing_cycle: str) -> MonthlyBill:
            bill_calls.append((self.acc_id, billing_cycle))
            if self.acc_id == a1["id"]:
                return MonthlyBill(
                    billing_cycle=billing_cycle,
                    pretax_amount=18.60,
                    currency="CNY",
                    available_balance=200.00,
                )
            return MonthlyBill(billing_cycle=billing_cycle, error="未授权账单权限")

    current_time = {"dt": datetime(2026, 12, 8, 11, 58)}
    runner = GroupRunner(
        db,
        client_factory=BillingFakeClient,
        notify_fn=lambda _t, _c, text: notifications.append(text) or True,
        sleep_fn=lambda _s: None,
        now_fn=lambda tz: current_time["dt"].replace(tzinfo=tz),
    )

    # Bootstrap & steady-state tick -> no Telegram notification, ZERO bill queries!
    runner.run_group(group["id"])
    current_time["dt"] = datetime(2026, 12, 8, 11, 59)
    runner.run_group(group["id"])
    assert notifications == []
    assert bill_calls == []

    # Shift handover at 12:00 -> queries bills once per account and renders them in Telegram!
    current_time["dt"] = datetime(2026, 12, 8, 12, 0)
    res = runner.run_group(group["id"])
    assert res["ok"] and res["converged"]
    assert bill_calls == [(a1["id"], "2026-12"), (a2["id"], "2026-12")]
    assert len(notifications) == 1
    msg = notifications[0]
    assert "换班完成" in msg
    assert "┃ 📈 流量：20.00 GB（非中国内地）" in msg
    assert "┃ 📈 流量：5.00 GB（中国内地）" in msg
    assert "┃ 💰 当月账单：¥18.60（余额 ¥200.00）" in msg
    assert "┃ 💰 当月账单：未授权账单权限" in msg


def test_template_preview_includes_bill_and_pool_labels(tmp_path: Path):
    cfg = RuntimeConfig(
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
        log_backup_count=2,
        github_repo="showcode1024/cdt-panel",
        admin_username_env="",
        admin_password_env="",
    )
    client = TestClient(create_app(runtime=cfg, start_scheduler=False))
    client.post("/api/auth/setup", json={"username": "admin", "password": "secret-password"})
    tpls = client.get("/api/templates").json()
    handover = next(t for t in tpls if t["key"] == "handover")
    assert "bills" in handover["variables"]
    prev = client.post(
        "/api/templates/preview",
        json={"content": handover["default_content"], "send": False},
    ).json()
    assert "非中国内地" in prev["rendered"]
    assert "┃ 💰 当月账单：¥12.48（余额 ¥168.50）" in prev["rendered"]


def test_template_preview_and_send_with_real_group_state(tmp_path: Path, monkeypatch):
    cfg = RuntimeConfig(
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
        log_backup_count=2,
        github_repo="showcode1024/cdt-panel",
        admin_username_env="",
        admin_password_env="",
    )
    app = create_app(runtime=cfg, start_scheduler=False)
    client = TestClient(app)
    client.post("/api/auth/setup", json={"username": "admin", "password": "secret-password"})

    # Global Telegram fallback credentials
    client.put(
        "/api/settings",
        json={"global_telegram_bot_token": "global-bot-tok", "global_telegram_chat_id": "999000"},
    )

    g1 = client.post(
        "/api/groups",
        json={
            "name": "香港真实组",
            "cloudflare_enabled": True,
            "cloudflare_api_token": "cf-tok",
            "cloudflare_zone_id": "zone-1",
            "cloudflare_record_id": "rec-1",
            "cloudflare_record_name": "hk.example.com",
            "telegram_bot_token": "group-bot-tok",
            "telegram_chat_id": "111222",
        },
    ).json()
    g2 = client.post(
        "/api/groups",
        json={"name": "日本回退组", "cloudflare_enabled": False},
    ).json()

    a1 = client.post(
        f"/api/groups/{g1['id']}/accounts",
        json={
            "label": "hk1",
            "priority": 1,
            "access_key_id": "AK_1",
            "access_key_secret": "SK_1",
            "region_id": "cn-hongkong",
            "instance_id": "i-real-hk1",
            "schedules": [{"name": "AM", "start_time": "00:00", "end_time": "12:00"}],
        },
    ).json()
    a2 = client.post(
        f"/api/groups/{g1['id']}/accounts",
        json={
            "label": "hk2",
            "priority": 2,
            "access_key_id": "AK_2",
            "access_key_secret": "SK_2",
            "region_id": "cn-hongkong",
            "instance_id": "i-real-hk2",
            "schedules": [{"name": "PM", "start_time": "12:00", "end_time": "24:00"}],
        },
    ).json()

    db: Database = app.state.db
    db.update_account_telemetry(
        a1["id"],
        traffic_gb=12.34,
        status="Running",
        stopped_mode="Not-applicable",
        public_ip="8.218.191.32",
    )
    db.update_account_telemetry(
        a2["id"],
        traffic_gb=45.67,
        status="Stopped",
        stopped_mode="StopCharging",
        public_ip="8.218.201.9",
    )
    db.save_group_runtime_state(
        g1["id"],
        {
            "initialized": True,
            "active_account_id": a1["id"],
            "active_account_label": "hk1",
            "active_ip": "8.218.191.32",
            "reason": "当前班次命中 hk1",
            "last_ddns": {
                "ok": True,
                "action": "unchanged",
                "ip": "8.218.191.32",
                "detail": "A 记录已是当前 IP",
            },
        },
    )

    bill_queries: List[str] = []

    class _FakePreviewClient:
        def __init__(self, acc: Dict[str, Any]) -> None:
            self.acc = acc

        def get_monthly_bill(self, billing_cycle: str) -> MonthlyBill:
            bill_queries.append(f"{self.acc['label']}:{billing_cycle}")
            amt = 9.88 if self.acc["label"] == "hk1" else 3.21
            return MonthlyBill(
                billing_cycle=billing_cycle,
                pretax_amount=amt,
                currency="CNY",
                available_balance=100.0,
            )

    app.state.runner.client_factory = lambda acc: _FakePreviewClient(acc)
    sent_messages: List[tuple[str, str, str]] = []
    monkeypatch.setattr(
        "app.main.send_telegram_message",
        lambda token, chat_id, text: sent_messages.append((token, chat_id, text)) or True,
    )

    tpls = client.get("/api/templates").json()
    handover = next(t for t in tpls if t["key"] == "handover")

    # Preview with real group_id & fetch_bills=True
    prev = client.post(
        "/api/templates/preview",
        json={
            "content": handover["default_content"],
            "send": False,
            "group_id": g1["id"],
            "fetch_bills": True,
        },
    )
    assert prev.status_code == 200
    data = prev.json()
    assert data["source"] == "group"
    assert data["group_id"] == g1["id"]
    rendered = data["rendered"]
    assert "香港真实组" in rendered
    assert "<code>i-real-hk1</code>" in rendered
    assert "<code>i-real-hk2</code>" in rendered
    assert "┃ 🌐 IP：8.218.191.32" in rendered
    assert "┃ 📈 流量：12.34 GB（非中国内地）" in rendered
    assert "┃ 📈 流量：45.67 GB（非中国内地）" in rendered
    assert "┃ 💰 当月账单：¥9.88（余额 ¥100.00）" in rendered
    assert "┃ 💰 当月账单：¥3.21（余额 ¥100.00）" in rendered
    assert "香港-主力" not in rendered
    assert len(bill_queries) == 2

    # Second preview within TTL reuses cached bills (no extra bill queries)
    prev_cached = client.post(
        "/api/templates/preview",
        json={
            "content": handover["default_content"],
            "send": False,
            "group_id": g1["id"],
            "fetch_bills": True,
        },
    ).json()
    assert prev_cached["ok"] is True
    assert len(bill_queries) == 2

    # Test send with group_id forces bill refresh and uses group Telegram credentials
    send_res = client.post(
        "/api/templates/preview",
        json={
            "content": handover["default_content"],
            "send": True,
            "group_id": g1["id"],
            "fetch_bills": True,
        },
    )
    assert send_res.status_code == 200
    sdata = send_res.json()
    assert sdata["ok"] is True
    assert sdata["source"] == "group"
    assert "香港真实组" in sdata["detail"]
    assert len(bill_queries) == 4
    assert len(sent_messages) == 1
    assert sent_messages[0][0] == "group-bot-tok"
    assert sent_messages[0][1] == "111222"
    assert "<code>i-real-hk1</code>" in sent_messages[0][2]

    # Group without its own Telegram falls back to global Telegram settings
    fallback_res = client.post(
        "/api/templates/preview",
        json={
            "content": "组：{group} | {context}",
            "send": True,
            "group_id": g2["id"],
        },
    )
    assert fallback_res.status_code == 200
    assert len(sent_messages) == 2
    assert sent_messages[1][0] == "global-bot-tok"
    assert sent_messages[1][1] == "999000"
    assert "日本回退组" in sent_messages[1][2]

    # Nonexistent group returns 404
    missing = client.post(
        "/api/templates/preview",
        json={"content": "hello", "send": False, "group_id": 99999},
    )
    assert missing.status_code == 404

    # index.html emits content-hashed ?v= query and static app.js serves tpl-group-select
    import re
    from app.version import __version__

    index_resp = client.get("/")
    assert index_resp.status_code == 200
    assert "tpl-group-select" in index_resp.text
    assert re.search(rf"/static/app\.js\?v={re.escape(__version__)}-[0-9a-f]{{8}}", index_resp.text)
    js_resp = client.get("/static/app.js")
    assert js_resp.status_code == 200
    assert "tpl-group-select" in js_resp.text
