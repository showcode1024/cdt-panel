"""API integration tests for CDT Panel."""

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import RuntimeConfig
from app.main import create_app
from app.updater import _is_newer_version
from app.version import __version__


def _make_client(tmp_path: Path) -> TestClient:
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
        log_backup_count=3,
        github_repo="showcode1024/cdt-panel",
        admin_username_env="",
        admin_password_env="",
    )
    app = create_app(runtime=cfg, start_scheduler=False)
    return TestClient(app)


def test_auth_groups_accounts_import_and_logs(tmp_path: Path):
    client = _make_client(tmp_path)

    # 1. Health & setup
    assert client.get("/api/health").json()["ok"] is True
    status = client.get("/api/auth/status").json()
    assert status["needs_setup"] is True
    assert client.get("/api/overview").status_code == 401

    resp = client.post("/api/auth/setup", json={"username": "admin", "password": "secret-password"})
    assert resp.status_code == 200
    assert client.get("/api/auth/status").json()["authenticated"] is True

    # 2. Create multiple rotation groups and multiple accounts
    g1 = client.post("/api/groups", json={"name": "香港主线", "default_traffic_threshold_gb": 188}).json()
    g2 = client.post(
        "/api/groups",
        json={"name": "日本备线", "schedule_mode": "round_robin_days", "round_robin_days": 3},
    ).json()
    assert g1["id"] != g2["id"]

    for idx in range(1, 4):
        acc = client.post(
            f"/api/groups/{g1['id']}/accounts",
            json={
                "label": f"hk{idx}",
                "priority": idx,
                "access_key_id": f"LTAI_TEST_{idx}",
                "access_key_secret": f"SUPER_SECRET_{idx}",
                "region_id": "cn-hongkong",
                "instance_id": f"i-hk{idx}",
                "schedules": [
                    {
                        "name": f"shift-{idx}",
                        "start_time": "00:00",
                        "end_time": "08:00",
                        "weekdays": "1,2,3,4,5,6,7",
                        "days_of_month": "*",
                    }
                ],
            },
        ).json()
        # Secret must NEVER leak back in API responses
        assert "access_key_secret" not in acc
        assert acc["has_access_key_secret"] is True

    # 3. Auto-split 24h across 3 accounts -> 00:00-08:00, 08:00-16:00, 16:00-24:00
    splitted = client.post(f"/api/groups/{g1['id']}/auto-split").json()
    windows = [(a["schedules"][0]["start_time"], a["schedules"][0]["end_time"]) for a in splitted["accounts"]]
    assert windows == [("00:00", "08:00"), ("08:00", "16:00"), ("16:00", "24:00")]

    # 4. Import legacy .env
    sample_env = """
    SCHEDULE_TIMEZONE=Asia/Shanghai
    TRAFFIC_THRESHOLD_GB=188
    ALIYUN_A_LABEL=old_a
    ALIYUN_A_ACCESS_KEY_ID=LTAI_A
    ALIYUN_A_ACCESS_KEY_SECRET=SECRET_A
    ALIYUN_A_REGION_ID=cn-hongkong
    ALIYUN_A_ECS_INSTANCE_ID=i-old-a
    ALIYUN_B_LABEL=old_b
    ALIYUN_B_ACCESS_KEY_ID=LTAI_B
    ALIYUN_B_ACCESS_KEY_SECRET=SECRET_B
    ALIYUN_B_REGION_ID=cn-hongkong
    ALIYUN_B_ECS_INSTANCE_ID=i-old-b
    """
    imported = client.post(
        "/api/groups/import-env",
        json={"group_name": "迁移组", "env_text": sample_env},
    )
    assert imported.status_code == 200
    assert len(imported.json()["accounts"]) == 2

    # 5. Overview, Logs, Settings, Updater status
    ov = client.get("/api/overview").json()
    assert ov["stats"]["group_count"] == 3
    assert ov["stats"]["account_count"] == 5

    logs = client.get("/api/logs").json()
    assert "entries" in logs and "stats" in logs

    upd = client.get("/api/updater/status").json()
    assert upd["current_version"] == __version__

    assert _is_newer_version("1.0.0", "v1.0.1") is True
    assert _is_newer_version("1.0.0", "v1.0.0") is False
    assert _is_newer_version("1.2.0", "v1.1.9") is False

    # 6. Telegram message templates: list, customize, preview, reset
    tpls = client.get("/api/templates").json()
    assert len(tpls) >= 8
    handover_tpl = next(t for t in tpls if t["key"] == "handover")
    assert handover_tpl["customized"] is False

    updated_tpls = client.put(
        "/api/templates",
        json={"templates": {"handover": "自定义换班：{group} -> {active} ({unknown_ok})"}},
    ).json()
    handover_after = next(t for t in updated_tpls if t["key"] == "handover")
    assert handover_after["customized"] is True
    assert "自定义换班" in handover_after["content"]

    prev = client.post(
        "/api/templates/preview",
        json={"content": handover_after["content"], "send": False},
    ).json()
    assert prev["ok"] is True
    assert "港新联合保活 -> 香港-主力 ({unknown_ok})" in prev["rendered"]

    # Default handover preview includes structured HTML account blocks
    default_prev = client.post(
        "/api/templates/preview",
        json={"content": handover_tpl["default_content"], "send": False},
    ).json()
    assert "🟢 <b>运行账号</b>" in default_prev["rendered"]
    assert "⚪ <b>停止账号</b>" in default_prev["rendered"]
    assert "<code>i-demo00000000000001</code>" in default_prev["rendered"]
    assert "┃ ☁️ DDNS：✅ 已同步" in default_prev["rendered"]

    reset_tpls = client.post("/api/templates/reset", json={"key": "handover"}).json()
    assert next(t for t in reset_tpls if t["key"] == "handover")["customized"] is False


def test_strategy_endpoints_and_empty_region_default(tmp_path: Path):
    client = _make_client(tmp_path)
    assert client.post("/api/auth/setup", json={"username": "admin", "password": "secret-password"}).status_code == 200

    # UI defaults: acc-region must be empty (not cn-hongkong) and monthly_split option must exist
    html = client.get("/").text
    assert 'value="cn-hongkong"' not in html
    assert '<option value="monthly_split">按月均分</option>' in html
    app_js = client.get("/static/app.js").text
    assert 'account.region_id : ""' in app_js and 'account.region_id : "cn-hongkong"' not in app_js
    assert 'data-act="monthly-split"' in app_js
    assert 'data-act="daily-rotate"' in app_js

    g = client.post("/api/groups", json={"name": "策略测试组", "schedule_mode": "monthly_split"}).json()
    assert g["schedule_mode"] == "monthly_split"

    for idx in range(1, 3):
        resp = client.post(
            f"/api/groups/{g['id']}/accounts",
            json={
                "label": f"acc{idx}",
                "priority": idx,
                "access_key_id": f"LTAI_{idx}",
                "access_key_secret": f"SEC_{idx}",
                "region_id": "ap-northeast-1",
                "instance_id": f"i-jp{idx}",
            },
        )
        assert resp.status_code == 200

    # Switch to round_robin_days via strategy API
    r_rr = client.post(f"/api/groups/{g['id']}/strategy", json={"strategy": "round_robin_days"})
    assert r_rr.status_code == 200
    assert r_rr.json()["schedule_mode"] == "round_robin_days"
    assert r_rr.json()["round_robin_days"] == 1

    # Switch to monthly_split via strategy API
    r_ms = client.post(f"/api/groups/{g['id']}/strategy", json={"strategy": "monthly_split"})
    assert r_ms.status_code == 200
    assert r_ms.json()["schedule_mode"] == "monthly_split"

    # Switch to daily_split via strategy API
    r_ds = client.post(f"/api/groups/{g['id']}/strategy", json={"strategy": "daily_split"})
    assert r_ds.status_code == 200
    assert r_ds.json()["schedule_mode"] == "time_rules"
    windows = [(a["schedules"][0]["start_time"], a["schedules"][0]["end_time"]) for a in r_ds.json()["accounts"]]
    assert windows == [("00:00", "12:00"), ("12:00", "24:00")]

    # Empty region_id must still be rejected by API
    bad = client.post(
        f"/api/groups/{g['id']}/accounts",
        json={
            "label": "bad",
            "access_key_id": "LTAI_BAD",
            "access_key_secret": "SEC_BAD",
            "region_id": "   ",
            "instance_id": "i-bad",
        },
    )
    assert bad.status_code == 400
