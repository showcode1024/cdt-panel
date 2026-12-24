"""FastAPI web application and REST APIs for CDT Panel."""

from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .aliyun_client import AliyunAccountClient, cdt_traffic_pool_label
from .config import RuntimeConfig, get_runtime_config
from .db import Database
from .ddns import check_cloudflare_record
from .engine import GroupRunner
from .logging_setup import (
    clear_logs,
    get_active_log_file,
    get_log_stats,
    setup_logging,
    tail_log_file,
)
from .notifier import send_telegram_message
from .schedule import validate_schedule_rule
from .scheduler import PanelScheduler
from .security import SecretBox
from .templates import (
    format_bill_summary,
    list_templates,
    reset_templates,
    safe_render,
    sample_variables,
    save_custom_templates,
)
from .updater import PanelUpdater
from .version import APP_NAME, __version__

LOG = logging.getLogger("cdt_panel.api")
SESSION_COOKIE = "cdt_panel_session"
STATIC_DIR = Path(__file__).resolve().parent / "static"


# ---------- Pydantic Schemas ----------


class AuthPayload(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=6, max_length=128)


class LoginPayload(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class ChangePasswordPayload(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_username: Optional[str] = Field(default=None, max_length=64)
    new_password: str = Field(min_length=6, max_length=128)


class ScheduleRulePayload(BaseModel):
    name: str = ""
    start_time: str = "00:00"
    end_time: str = "24:00"
    weekdays: str = "1,2,3,4,5,6,7"
    days_of_month: str = "*"
    priority: int = 1


class GroupPayload(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    enabled: bool = True
    timezone: str = "Asia/Shanghai"
    schedule_mode: str = "time_rules"  # time_rules | monthly_split | round_robin_days
    round_robin_days: int = Field(default=1, ge=1, le=365)
    round_robin_anchor: str = "2026-01-01"
    check_interval_seconds: int = Field(default=60, ge=15, le=3600)
    verify_timeout_seconds: int = Field(default=600, ge=30, le=3600)
    poll_seconds: Optional[int] = Field(default=None, ge=5, le=120)
    default_traffic_threshold_gb: float = Field(default=188.0, ge=1.0)
    dns_grace_seconds: int = Field(default=180, ge=0, le=3600)
    healthcheck_port: int = Field(default=0, ge=0, le=65535)
    healthcheck_timeout_seconds: Optional[int] = Field(default=None, ge=1, le=60)
    cloudflare_enabled: bool = False
    cloudflare_api_token: Optional[str] = None
    cloudflare_zone_id: str = ""
    cloudflare_record_id: str = ""
    cloudflare_record_name: str = ""
    telegram_bot_token: Optional[str] = None
    telegram_chat_id: str = ""


class AccountPayload(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    enabled: bool = True
    priority: int = Field(default=1, ge=1, le=999)
    access_key_id: str = Field(min_length=1, max_length=128)
    access_key_secret: Optional[str] = None
    region_id: str = Field(min_length=1, max_length=64)
    instance_id: str = Field(min_length=1, max_length=128)
    traffic_threshold_gb: Optional[float] = Field(default=None, ge=1.0)
    schedules: List[ScheduleRulePayload] = Field(default_factory=list)


class PinAccountPayload(BaseModel):
    account_id: Optional[int] = None
    run_immediately: bool = True


class GroupEnabledPayload(BaseModel):
    enabled: bool
    run_immediately: Optional[bool] = None


class AccountPowerPayload(BaseModel):
    action: str  # start | stop


class ReorderGroupsPayload(BaseModel):
    group_ids: List[int] = Field(min_length=1)


class ScheduleStrategyPayload(BaseModel):
    strategy: str  # daily_split | monthly_split | round_robin_days
    round_robin_days: Optional[int] = Field(default=None, ge=1, le=365)
    round_robin_anchor: Optional[str] = None


class ImportEnvPayload(BaseModel):
    group_name: str = Field(min_length=1, max_length=100)
    env_text: str = Field(min_length=10)


class SettingsPayload(BaseModel):
    global_telegram_bot_token: Optional[str] = None
    global_telegram_chat_id: Optional[str] = None
    auto_update_enabled: Optional[bool] = None
    auto_update_check_hours: Optional[int] = Field(default=None, ge=1, le=168)
    update_channel: Optional[str] = None
    github_repo: Optional[str] = None
    event_retention_count: Optional[int] = Field(default=None, ge=100, le=20000)


class TemplatesUpdatePayload(BaseModel):
    templates: Dict[str, str]


class TemplateResetPayload(BaseModel):
    key: Optional[str] = None


class TemplatePreviewPayload(BaseModel):
    content: str
    send: bool = False
    group_id: Optional[int] = None
    fetch_bills: Optional[bool] = None


def _validate_group_payload(payload: GroupPayload) -> None:
    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="轮换组名称不能为空")
    if payload.schedule_mode not in {"time_rules", "monthly_split", "round_robin_days"}:
        raise HTTPException(status_code=400, detail="排班模式无效")
    tz_text = payload.timezone.strip()
    if not tz_text:
        raise HTTPException(
            status_code=400,
            detail=f"无效的时区：{payload.timezone}（示例：Asia/Shanghai）",
        )
    try:
        ZoneInfo(tz_text)
    except Exception:
        raise HTTPException(
            status_code=400,
            detail=f"无效的时区：{payload.timezone}（示例：Asia/Shanghai）",
        )
    try:
        date.fromisoformat(payload.round_robin_anchor.strip())
    except ValueError:
        raise HTTPException(status_code=400, detail="起始日期格式无效，应为 YYYY-MM-DD")


def _validate_account_payload(payload: AccountPayload) -> None:
    if not payload.label.strip():
        raise HTTPException(status_code=400, detail="账号名称不能为空")
    if not payload.access_key_id.strip():
        raise HTTPException(status_code=400, detail="AccessKey ID 不能为空")
    if not payload.region_id.strip():
        raise HTTPException(status_code=400, detail="地域 Region ID 不能为空")
    if not payload.instance_id.strip():
        raise HTTPException(status_code=400, detail="ECS 实例 ID 不能为空")
    for rule in payload.schedules:
        try:
            validate_schedule_rule(rule.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))


def _static_asset_version(static_dir: Path) -> str:
    """Return version + short content hash so Cloudflare/browser caches bust on static edits."""
    h = hashlib.sha256()
    found = False
    for name in ("app.js", "styles.css", "logo.svg"):
        p = static_dir / name
        if p.exists():
            h.update(p.read_bytes())
            found = True
    return f"{__version__}-{h.hexdigest()[:8]}" if found else __version__


# ---------- App Factory ----------


def create_app(
    *,
    runtime: Optional[RuntimeConfig] = None,
    start_scheduler: bool = True,
) -> FastAPI:
    cfg = runtime or get_runtime_config()
    setup_logging(cfg)
    secret_box = SecretBox(cfg.secret_key_path)
    db = Database(cfg.db_path, secret_box)

    if cfg.github_repo and not db.get_setting("github_repo"):
        db.set_setting("github_repo", cfg.github_repo)

    # Seed admin from env vars if configured and no admin exists yet
    if not db.has_admin() and cfg.admin_password_env:
        if len(cfg.admin_password_env) < 6:
            LOG.warning(
                "环境变量 CDT_ADMIN_PASSWORD 长度不足 6 位，建议尽快在面板中修改为至少 6 位密码"
            )
        db.set_admin_credentials(cfg.admin_username_env or "admin", cfg.admin_password_env)
        LOG.info("已根据环境变量初始化管理员账号: %s", cfg.admin_username_env or "admin")

    runner = GroupRunner(db)
    updater = PanelUpdater(cfg.root_dir, db)
    scheduler = PanelScheduler(db, runner, updater)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if start_scheduler:
            scheduler.start()
        yield
        if start_scheduler:
            scheduler.stop()

    app = FastAPI(title=APP_NAME, version=__version__, lifespan=lifespan)
    app.state.runtime = cfg
    app.state.db = db
    app.state.secret_box = secret_box
    app.state.runner = runner
    app.state.scheduler = scheduler
    app.state.updater = updater

    def require_auth(request: Request) -> Dict[str, Any]:
        if not db.has_admin():
            raise HTTPException(status_code=401, detail="请先完成初始化管理员账号设置")
        token = request.cookies.get(SESSION_COOKIE, "")
        session = secret_box.verify_session(token)
        if not session:
            raise HTTPException(status_code=401, detail="未登录或会话已过期")
        return session

    # ---------- Auth Endpoints ----------

    @app.get("/api/health")
    def health() -> Dict[str, Any]:
        return {"ok": True, "app": APP_NAME, "version": __version__}

    @app.get("/api/auth/status")
    def auth_status(request: Request) -> Dict[str, Any]:
        needs_setup = not db.has_admin()
        token = request.cookies.get(SESSION_COOKIE, "")
        session = secret_box.verify_session(token) if not needs_setup else None
        return {
            "needs_setup": needs_setup,
            "authenticated": session is not None,
            "username": session.get("username") if session else None,
            "version": __version__,
        }

    @app.post("/api/auth/setup")
    def auth_setup(payload: AuthPayload, response: Response) -> Dict[str, Any]:
        if db.has_admin():
            raise HTTPException(status_code=400, detail="管理员已初始化，请直接登录")
        username = payload.username.strip()
        if not username:
            raise HTTPException(status_code=400, detail="用户名不能为空")
        db.set_admin_credentials(username, payload.password)
        token = secret_box.sign_session({"username": username})
        response.set_cookie(
            SESSION_COOKIE,
            token,
            httponly=True,
            samesite="lax",
            max_age=86400 * 7,
        )
        LOG.info("已完成面板管理员初始化: %s", username)
        return {"ok": True, "username": username}

    @app.post("/api/auth/login")
    def auth_login(payload: LoginPayload, response: Response) -> Dict[str, Any]:
        if not db.verify_admin(payload.username, payload.password):
            raise HTTPException(status_code=401, detail="用户名或密码错误")
        username = payload.username.strip()
        token = secret_box.sign_session({"username": username})
        response.set_cookie(
            SESSION_COOKIE,
            token,
            httponly=True,
            samesite="lax",
            max_age=86400 * 7,
        )
        return {"ok": True, "username": username}

    @app.post("/api/auth/logout")
    def auth_logout(response: Response) -> Dict[str, Any]:
        response.delete_cookie(SESSION_COOKIE)
        return {"ok": True}

    @app.post("/api/auth/change-password")
    def change_password(
        payload: ChangePasswordPayload,
        response: Response,
        session: Dict[str, Any] = Depends(require_auth),
    ) -> Dict[str, Any]:
        current_user = session["username"]
        if not db.verify_admin(current_user, payload.current_password):
            raise HTTPException(status_code=400, detail="当前密码不正确")
        new_user = (payload.new_username or current_user).strip() or current_user
        db.set_admin_credentials(new_user, payload.new_password)
        token = secret_box.sign_session({"username": new_user})
        response.set_cookie(
            SESSION_COOKIE,
            token,
            httponly=True,
            samesite="lax",
            max_age=86400 * 7,
        )
        return {"ok": True, "username": new_user}

    # ---------- Dashboard Overview ----------

    @app.get("/api/overview")
    def overview(_: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        groups = db.list_groups(include_secrets=False)
        running_groups = runner.get_running_groups()
        total_accounts = 0
        running_instances = 0
        total_traffic_gb = 0.0
        for g in groups:
            g["is_running_check"] = g["id"] in running_groups
            for acc in g["accounts"]:
                total_accounts += 1
                if acc.get("last_status") == "Running":
                    running_instances += 1
                if acc.get("last_traffic_gb") is not None:
                    total_traffic_gb += float(acc["last_traffic_gb"])
        return {
            "version": __version__,
            "stats": {
                "group_count": len(groups),
                "enabled_group_count": sum(1 for g in groups if g["enabled"]),
                "account_count": total_accounts,
                "running_instances": running_instances,
                "total_traffic_gb": round(total_traffic_gb, 2),
            },
            "groups": groups,
            "recent_events": db.list_events(limit=20),
            "log_stats": get_log_stats(),
            "updater": updater.get_status(),
        }

    # ---------- Rotation Groups CRUD ----------

    @app.get("/api/groups")
    def list_groups(_: Dict[str, Any] = Depends(require_auth)) -> List[Dict[str, Any]]:
        groups = db.list_groups(include_secrets=False)
        running_groups = runner.get_running_groups()
        for g in groups:
            g["is_running_check"] = g["id"] in running_groups
        return groups

    @app.post("/api/groups")
    def create_group(payload: GroupPayload, _: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        _validate_group_payload(payload)
        try:
            group = db.create_group(payload.model_dump())
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=400, detail="已存在同名轮换组")
        db.record_event(
            group_id=group["id"],
            group_name=group["name"],
            level="INFO",
            event_type="group_created",
            summary=f"新建轮换组：{group['name']}",
        )
        return group

    @app.put("/api/groups/reorder")
    def reorder_groups(
        payload: ReorderGroupsPayload,
        _: Dict[str, Any] = Depends(require_auth),
    ) -> Dict[str, Any]:
        try:
            groups = db.reorder_groups(payload.group_ids)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        running_groups = runner.get_running_groups()
        for g in groups:
            g["is_running_check"] = g["id"] in running_groups
        return {"ok": True, "groups": groups}

    @app.get("/api/groups/{group_id}")
    def get_group(group_id: int, _: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        group = db.get_group(group_id, include_secrets=False)
        if not group:
            raise HTTPException(status_code=404, detail="轮换组不存在")
        group["is_running_check"] = runner.is_group_running(group_id)
        return group

    @app.get("/api/groups/{group_id}/secrets")
    def get_group_secrets(group_id: int, _: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        group = db.get_group(group_id, include_secrets=True)
        if not group:
            raise HTTPException(status_code=404, detail="轮换组不存在")
        return {
            "cloudflare_api_token": group["cloudflare_api_token"],
            "telegram_bot_token": group["telegram_bot_token"],
        }

    @app.put("/api/groups/{group_id}")
    def update_group(
        group_id: int,
        payload: GroupPayload,
        _: Dict[str, Any] = Depends(require_auth),
    ) -> Dict[str, Any]:
        _validate_group_payload(payload)
        existing = db.get_group(group_id, include_secrets=False)
        if not existing:
            raise HTTPException(status_code=404, detail="轮换组不存在")
        was_enabled = bool(existing["enabled"])
        try:
            group = db.update_group(group_id, payload.model_dump())
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=400, detail="已存在同名轮换组")
        if not group:
            raise HTTPException(status_code=404, detail="轮换组不存在")
        if not group["enabled"]:
            scheduler.stop_group(group_id)
        elif not was_enabled and group["enabled"]:
            scheduler.resume_group(group_id)
        group["is_running_check"] = runner.is_group_running(group_id)
        return group

    @app.delete("/api/groups/{group_id}")
    def delete_group(group_id: int, _: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        scheduler.stop_group(group_id)
        if not db.delete_group(group_id):
            raise HTTPException(status_code=404, detail="轮换组不存在")
        return {"ok": True}

    @app.post("/api/groups/{group_id}/enabled")
    def set_group_enabled(
        group_id: int,
        payload: GroupEnabledPayload,
        _: Dict[str, Any] = Depends(require_auth),
    ) -> Dict[str, Any]:
        existing = db.get_group(group_id, include_secrets=False)
        if not existing:
            raise HTTPException(status_code=404, detail="轮换组不存在")
        updated = db.set_group_enabled(group_id, payload.enabled)
        if not updated:
            raise HTTPException(status_code=404, detail="轮换组不存在")
        changed = bool(existing["enabled"]) != bool(updated["enabled"])
        triggered = False
        if updated["enabled"]:
            triggered = scheduler.resume_group(group_id, trigger_now=payload.run_immediately)
            if changed:
                LOG.info("轮换组「%s」已开启检查", updated["name"])
                db.record_event(
                    group_id=group_id,
                    group_name=updated["name"],
                    level="INFO",
                    event_type="group_enabled",
                    summary=f"已开启轮换组检查：{updated['name']}",
                )
            message = "已开启该轮换组，正在开始检查" if triggered else "已开启该轮换组"
        else:
            scheduler.stop_group(group_id)
            if changed:
                LOG.info("轮换组「%s」已关闭，已停止检查", updated["name"])
                db.record_event(
                    group_id=group_id,
                    group_name=updated["name"],
                    level="INFO",
                    event_type="group_disabled",
                    summary=f"已关闭轮换组检查：{updated['name']}",
                )
            message = "已关闭该轮换组，已停止检查"
        updated["is_running_check"] = runner.is_group_running(group_id)
        return {
            "ok": True,
            "enabled": bool(updated["enabled"]),
            "triggered": triggered,
            "group": updated,
            "message": message,
        }

    @app.post("/api/groups/{group_id}/run")
    def run_group_now(group_id: int, _: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        group = db.get_group(group_id)
        if not group:
            raise HTTPException(status_code=404, detail="轮换组不存在")
        if not group["enabled"]:
            return {"ok": False, "message": "该轮换组已关闭，请先开启后再执行检查"}
        started = scheduler.trigger_group_now(group_id, trigger="manual")
        if not started:
            return {"ok": False, "message": "该轮换组正在执行巡检中，请稍候"}
        return {"ok": True, "message": "已触发后台立即检查"}

    @app.post("/api/groups/{group_id}/pin")
    def pin_group_account(
        group_id: int,
        payload: PinAccountPayload,
        _: Dict[str, Any] = Depends(require_auth),
    ) -> Dict[str, Any]:
        group = db.get_group(group_id)
        if not group:
            raise HTTPException(status_code=404, detail="轮换组不存在")
        if payload.account_id is not None:
            target_acc = next((a for a in group["accounts"] if a["id"] == payload.account_id), None)
            if not target_acc:
                raise HTTPException(status_code=400, detail="指定账号不属于该轮换组")
            if not target_acc["enabled"]:
                raise HTTPException(status_code=400, detail="无法锁定已禁用的账号，请先启用该账号")
        updated = db.set_group_manual_active(group_id, payload.account_id)
        triggered = False
        if payload.run_immediately:
            if not updated or not updated["enabled"]:
                message = (
                    "已保存锁定状态，当前轮换组已关闭，开启后生效"
                    if payload.account_id is not None
                    else "已恢复自动轮换，当前轮换组已关闭，开启后生效"
                )
            else:
                triggered = scheduler.trigger_group_now(group_id, trigger="manual")
                if payload.account_id is not None:
                    message = (
                        "已切换并锁定"
                        if triggered
                        else "已保存锁定状态，该轮换组当前正在巡检中，将在本轮结束后生效"
                    )
                else:
                    message = (
                        "已恢复自动轮换"
                        if triggered
                        else "已恢复自动轮换，该轮换组当前正在巡检中，将在本轮结束后生效"
                    )
        else:
            message = "已保存锁定状态" if payload.account_id is not None else "已恢复自动轮换"
        return {"ok": True, "group": updated, "triggered": triggered, "message": message}

    @app.post("/api/groups/{group_id}/auto-split")
    def auto_split_schedules(group_id: int, _: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        existing = db.get_group(group_id)
        if not existing:
            raise HTTPException(status_code=404, detail="轮换组不存在")
        if not any(a["enabled"] for a in existing["accounts"]):
            raise HTTPException(status_code=400, detail="组内没有启用的账号，无法均分时段")
        group = db.auto_split_group_schedules(group_id)
        if not group:
            raise HTTPException(status_code=404, detail="轮换组不存在")
        group["is_running_check"] = runner.is_group_running(group_id)
        return group

    @app.post("/api/groups/{group_id}/strategy")
    def apply_group_strategy(
        group_id: int,
        payload: ScheduleStrategyPayload,
        _: Dict[str, Any] = Depends(require_auth),
    ) -> Dict[str, Any]:
        existing = db.get_group(group_id)
        if not existing:
            raise HTTPException(status_code=404, detail="轮换组不存在")
        if not any(a["enabled"] for a in existing["accounts"]):
            raise HTTPException(status_code=400, detail="组内没有启用的账号，无法应用轮换策略")
        strategy = (payload.strategy or "").strip()
        if strategy == "daily_split":
            group = db.auto_split_group_schedules(group_id)
        elif strategy == "monthly_split":
            group = db.apply_monthly_split_strategy(group_id)
        elif strategy == "round_robin_days":
            anchor = payload.round_robin_anchor.strip() if payload.round_robin_anchor else None
            if anchor:
                try:
                    date.fromisoformat(anchor)
                except ValueError:
                    raise HTTPException(status_code=400, detail="起始日期格式无效，应为 YYYY-MM-DD")
            group = db.apply_daily_rotation_strategy(
                group_id,
                days=payload.round_robin_days,
                anchor=anchor,
            )
        else:
            raise HTTPException(status_code=400, detail="无效的轮换策略")
        if not group:
            raise HTTPException(status_code=404, detail="轮换组不存在")
        group["is_running_check"] = runner.is_group_running(group_id)
        return group

    @app.post("/api/groups/{group_id}/test-cloudflare")
    def test_group_cloudflare(group_id: int, _: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        group = db.get_group(group_id, include_secrets=True)
        if not group:
            raise HTTPException(status_code=404, detail="轮换组不存在")
        return check_cloudflare_record(
            api_token=group["cloudflare_api_token"],
            zone_id=group["cloudflare_zone_id"],
            record_id=group["cloudflare_record_id"],
            record_name=group["cloudflare_record_name"],
        )

    @app.post("/api/groups/{group_id}/test-telegram")
    def test_group_telegram(group_id: int, _: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        group = db.get_group(group_id, include_secrets=True)
        if not group:
            raise HTTPException(status_code=404, detail="轮换组不存在")
        token = group["telegram_bot_token"] or db.get_setting("global_telegram_bot_token", "")
        chat_id = group["telegram_chat_id"] or db.get_setting("global_telegram_chat_id", "")
        ok = send_telegram_message(
            token,
            chat_id,
            f"✅ [CDT Panel] 轮换组「{group['name']}」Telegram 通知测试成功！",
        )
        return {"ok": ok, "detail": "已发送测试消息" if ok else "发送失败，请检查 Bot Token 与 Chat ID"}

    @app.post("/api/groups/import-env")
    def import_legacy_env(
        payload: ImportEnvPayload,
        _: Dict[str, Any] = Depends(require_auth),
    ) -> Dict[str, Any]:
        try:
            group = db.import_legacy_env(payload.group_name, payload.env_text)
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=400, detail="已存在同名轮换组")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        db.record_event(
            group_id=group["id"],
            group_name=group["name"],
            level="INFO",
            event_type="import_env",
            summary=f"从旧版 .env 导入轮换组：{group['name']}",
        )
        return group

    # ---------- Accounts CRUD ----------

    @app.post("/api/groups/{group_id}/accounts")
    def create_account(
        group_id: int,
        payload: AccountPayload,
        _: Dict[str, Any] = Depends(require_auth),
    ) -> Dict[str, Any]:
        if not db.get_group(group_id):
            raise HTTPException(status_code=404, detail="轮换组不存在")
        _validate_account_payload(payload)
        if not (payload.access_key_secret or "").strip():
            raise HTTPException(status_code=400, detail="新建账号必须填写 AccessKey Secret")
        return db.create_account(group_id, payload.model_dump())

    @app.put("/api/accounts/{account_id}")
    def update_account(
        account_id: int,
        payload: AccountPayload,
        _: Dict[str, Any] = Depends(require_auth),
    ) -> Dict[str, Any]:
        _validate_account_payload(payload)
        updated = db.update_account(account_id, payload.model_dump())
        if not updated:
            raise HTTPException(status_code=404, detail="账号不存在")
        return updated

    @app.delete("/api/accounts/{account_id}")
    def delete_account(account_id: int, _: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        if not db.delete_account(account_id):
            raise HTTPException(status_code=404, detail="账号不存在")
        return {"ok": True}

    @app.get("/api/accounts/{account_id}/secrets")
    def get_account_secrets(account_id: int, _: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        acc = db.get_account(account_id, include_secrets=True)
        if not acc:
            raise HTTPException(status_code=404, detail="账号不存在")
        return {"access_key_secret": acc["access_key_secret"]}

    def _save_power_telemetry(account_id: int, state: Any, *, override_status: Optional[str] = None) -> None:
        db.update_account_telemetry(
            account_id,
            status=override_status or state.status,
            stopped_mode=state.stopped_mode,
            public_ip=state.public_ip,
            spot_strategy=state.spot_strategy,
            error=None,
            preserve_existing=False,
        )

    @app.post("/api/accounts/{account_id}/power")
    def power_account(
        account_id: int,
        payload: AccountPowerPayload,
        _: Dict[str, Any] = Depends(require_auth),
    ) -> Dict[str, Any]:
        raw_action = (payload.action or "").strip().lower()
        if raw_action in {"start", "on"}:
            action = "start"
        elif raw_action in {"stop", "off"}:
            action = "stop"
        else:
            raise HTTPException(status_code=400, detail="无效的电源操作，仅支持 start 或 stop")

        acc = db.get_account(account_id, include_secrets=True)
        if not acc:
            raise HTTPException(status_code=404, detail="账号不存在")
        group = db.get_group(acc["group_id"], include_secrets=False)
        client = runner.client_factory(acc)
        label = acc["label"]

        state = client.describe_instance()
        if state.error:
            db.update_account_telemetry(account_id, error=state.error, preserve_existing=True)
            return {"ok": False, "status": state.status, "detail": f"查询实例状态失败: {state.error}"}

        def _ok_reply(detail: str, st: Any, *, already: bool = False, status_override: Optional[str] = None) -> Dict[str, Any]:
            resolved_status = status_override or st.status
            _save_power_telemetry(account_id, st, override_status=resolved_status)
            return {
                "ok": True,
                "already": already,
                "status": resolved_status,
                "stopped_mode": st.stopped_mode,
                "public_ip": st.public_ip,
                "detail": detail,
            }

        if action == "start":
            if state.running:
                ip_note = f" ({state.public_ip})" if state.public_ip else ""
                return _ok_reply(f"「{label}」当前已在运行中{ip_note}", state, already=True)
            if state.status == "Starting":
                if scheduler.is_running:
                    scheduler.watch_account_state(account_id, "Running")
                return _ok_reply(f"「{label}」正在开机中，请稍候", state, already=True)
            if state.status != "Stopped":
                _save_power_telemetry(account_id, state)
                return {"ok": False, "status": state.status, "detail": f"「{label}」当前状态为 {state.status or '未知'}，暂无法开机"}
            if not client.start_instance(state):
                err_detail = getattr(client, "last_error", None) or "下发开机请求失败，请检查账号权限或实例状态"
                db.update_account_telemetry(account_id, error=err_detail, preserve_existing=True)
                return {"ok": False, "status": state.status, "detail": f"「{label}」开机失败: {err_detail}"}
            target_state, fallback_status = "Running", "Starting"
            event_type, event_word = "manual_power_on", "开机"
            hint = ""
        else:
            if state.stopped_saving:
                return _ok_reply(f"「{label}」已处于节省停机状态", state, already=True)
            if state.status == "Stopped":
                return _ok_reply(f"「{label}」当前已关机（{state.stopped_mode or 'Stopped'}）", state, already=True)
            if state.status == "Stopping":
                if scheduler.is_running:
                    scheduler.watch_account_state(account_id, "Stopped")
                return _ok_reply(f"「{label}」正在关机中，请稍候", state, already=True)
            if state.status != "Running":
                _save_power_telemetry(account_id, state)
                return {"ok": False, "status": state.status, "detail": f"「{label}」当前状态为 {state.status or '未知'}，暂无法关机"}
            if not client.stop_instance_saving(state):
                err_detail = getattr(client, "last_error", None) or "下发节省停机请求失败，请检查账号权限或实例配置"
                db.update_account_telemetry(account_id, error=err_detail, preserve_existing=True)
                return {"ok": False, "status": state.status, "detail": f"「{label}」关机失败: {err_detail}"}
            target_state, fallback_status = "Stopped", "Stopping"
            event_type, event_word = "manual_power_off", "节省停机"
            hint = (
                "（所属轮换组已开启，下次检查可能按规则重新调整）"
                if (group and group["enabled"] and acc["enabled"])
                else ""
            )

        after = client.describe_instance()
        ref_state = state if after.error else after
        final_status = (after.status if not after.error and after.status else None) or fallback_status
        db.record_event(
            group_id=acc["group_id"],
            group_name=group["name"] if group else "",
            level="INFO",
            event_type=event_type,
            summary=f"手动{'开机' if action == 'start' else '关机'} -> {label}",
            detail=f"实例 {acc['instance_id']} 已下发{event_word}指令（当前状态：{final_status}）",
        )
        if scheduler.is_running and final_status != target_state:
            scheduler.watch_account_state(account_id, target_state)
        return _ok_reply(f"已向「{label}」下发{event_word}指令{hint}", ref_state, status_override=final_status)

    @app.post("/api/accounts/{account_id}/test")
    def test_account(account_id: int, _: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        acc = db.get_account(account_id, include_secrets=True)
        if not acc:
            raise HTTPException(status_code=404, detail="账号不存在")
        client = AliyunAccountClient(
            label=acc["label"],
            access_key_id=acc["access_key_id"],
            access_key_secret=acc["access_key_secret"],
            region_id=acc["region_id"],
            instance_id=acc["instance_id"],
        )
        try:
            traffic_gb = client.get_cdt_traffic_gb()
            state = client.describe_instance()
            db.update_account_telemetry(
                account_id,
                traffic_gb=traffic_gb,
                status=state.status,
                stopped_mode=state.stopped_mode,
                public_ip=state.public_ip,
                spot_strategy=state.spot_strategy,
                error=state.error,
            )
            pool_label = cdt_traffic_pool_label(acc["region_id"])
            if state.error:
                return {
                    "ok": False,
                    "detail": f"CDT({pool_label})={traffic_gb:.2f} GiB，但 ECS 查询失败: {state.error}",
                }
            bill = client.get_monthly_bill()
            bill_text = format_bill_summary(bill)
            return {
                "ok": True,
                "traffic_gb": round(traffic_gb, 2),
                "traffic_pool": client.traffic_pool,
                "status": state.status,
                "stopped_mode": state.stopped_mode,
                "public_ip": state.public_ip,
                "bill": {
                    "billing_cycle": bill.billing_cycle,
                    "pretax_amount": bill.pretax_amount,
                    "currency": bill.currency,
                    "available_balance": bill.available_balance,
                    "error": bill.error,
                },
                "detail": (
                    f"连接成功：CDT({pool_label}) {traffic_gb:.2f} GiB | "
                    f"ECS {state.status} ({state.public_ip or '无公网IP'}) | "
                    f"当月账单 {bill_text}"
                ),
            }
        except Exception as exc:
            return {"ok": False, "detail": f"测试失败: {exc}"}

    # ---------- Logs & Events ----------

    @app.get("/api/logs")
    def get_logs(
        level: Optional[str] = Query(default="ALL"),
        search: Optional[str] = Query(default=""),
        limit: int = Query(default=200, ge=1, le=1000),
        _: Dict[str, Any] = Depends(require_auth),
    ) -> Dict[str, Any]:
        return {
            "entries": tail_log_file(level=level, search=search, limit=limit),
            "stats": get_log_stats(),
        }

    @app.delete("/api/logs")
    def wipe_logs(_: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        freed = clear_logs()
        return {"ok": True, "freed_bytes": freed}

    @app.get("/api/logs/download")
    def download_log(_: Dict[str, Any] = Depends(require_auth)):
        path = get_active_log_file()
        if not path or not path.exists():
            raise HTTPException(status_code=404, detail="日志文件不存在")
        return FileResponse(path=str(path), filename="cdt_panel.log", media_type="text/plain")

    @app.get("/api/events")
    def get_events(
        group_id: Optional[int] = Query(default=None),
        level: Optional[str] = Query(default="ALL"),
        limit: int = Query(default=100, ge=1, le=500),
        _: Dict[str, Any] = Depends(require_auth),
    ) -> List[Dict[str, Any]]:
        return db.list_events(group_id=group_id, level=level, limit=limit)

    @app.delete("/api/events")
    def wipe_events(_: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        removed = db.clear_events()
        return {"ok": True, "removed": removed}

    # ---------- Global Settings ----------

    @app.get("/api/settings")
    def get_settings(_: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        return db.get_public_settings()

    @app.get("/api/settings/secrets")
    def get_settings_secrets(_: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        return {
            "global_telegram_bot_token": db.get_setting("global_telegram_bot_token", ""),
        }

    @app.put("/api/settings")
    def update_settings(
        payload: SettingsPayload,
        _: Dict[str, Any] = Depends(require_auth),
    ) -> Dict[str, Any]:
        if payload.global_telegram_bot_token is not None:
            db.set_setting("global_telegram_bot_token", payload.global_telegram_bot_token.strip())
        if payload.global_telegram_chat_id is not None:
            db.set_setting("global_telegram_chat_id", payload.global_telegram_chat_id.strip())
        if payload.auto_update_enabled is not None:
            db.set_setting("auto_update_enabled", "true" if payload.auto_update_enabled else "false")
        if payload.auto_update_check_hours is not None:
            db.set_setting("auto_update_check_hours", str(payload.auto_update_check_hours))
        if payload.update_channel in {"release", "main"}:
            db.set_setting("update_channel", payload.update_channel)
        if payload.github_repo is not None and payload.github_repo.strip():
            db.set_setting("github_repo", payload.github_repo.strip())
        if payload.event_retention_count is not None:
            db.set_setting("event_retention_count", str(payload.event_retention_count))
        return db.get_public_settings()

    @app.post("/api/settings/test-telegram")
    def test_global_telegram(_: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        token = db.get_setting("global_telegram_bot_token", "")
        chat_id = db.get_setting("global_telegram_chat_id", "")
        ok = send_telegram_message(token, chat_id, "✅ [CDT Panel] 全局 Telegram 通知测试成功！")
        return {"ok": ok, "detail": "测试消息已发送" if ok else "发送失败，请检查全局 Bot Token 与 Chat ID"}

    # ---------- Telegram Templates ----------

    @app.get("/api/templates")
    def get_templates(_: Dict[str, Any] = Depends(require_auth)) -> List[Dict[str, Any]]:
        return list_templates(db)

    @app.put("/api/templates")
    def put_templates(
        payload: TemplatesUpdatePayload,
        _: Dict[str, Any] = Depends(require_auth),
    ) -> List[Dict[str, Any]]:
        return save_custom_templates(db, payload.templates)

    @app.post("/api/templates/reset")
    def post_reset_templates(
        payload: TemplateResetPayload,
        _: Dict[str, Any] = Depends(require_auth),
    ) -> List[Dict[str, Any]]:
        return reset_templates(db, payload.key)

    @app.post("/api/templates/preview")
    def post_preview_template(
        payload: TemplatePreviewPayload,
        _: Dict[str, Any] = Depends(require_auth),
    ) -> Dict[str, Any]:
        if payload.group_id is not None:
            should_fetch_bills = bool(payload.send) if payload.fetch_bills is None else bool(payload.fetch_bills)
            try:
                group, tpl_vars = runner.build_preview_variables(
                    payload.group_id,
                    fetch_bills=should_fetch_bills,
                    force_refresh_bills=bool(payload.send and should_fetch_bills),
                )
            except KeyError:
                raise HTTPException(status_code=404, detail="轮换组不存在")
            rendered = safe_render(payload.content, tpl_vars)
            if payload.send:
                token, chat_id = runner._resolve_telegram(group)
                ok = send_telegram_message(token, chat_id, rendered)
                return {
                    "ok": ok,
                    "rendered": rendered,
                    "source": "group",
                    "group_id": group["id"],
                    "group_name": group["name"],
                    "detail": (
                        f"已使用「{group['name']}」当前真实状态发送到 Telegram"
                        if ok
                        else "发送失败，请检查该轮换组或全局 Telegram Bot Token 与 Chat ID"
                    ),
                }
            return {
                "ok": True,
                "rendered": rendered,
                "source": "group",
                "group_id": group["id"],
                "group_name": group["name"],
            }

        rendered = safe_render(payload.content, sample_variables())
        if payload.send:
            token = db.get_setting("global_telegram_bot_token", "")
            chat_id = db.get_setting("global_telegram_chat_id", "")
            ok = send_telegram_message(token, chat_id, rendered)
            return {
                "ok": ok,
                "rendered": rendered,
                "source": "sample",
                "detail": "预览消息已发送到 Telegram" if ok else "发送失败，请先配置全局 Telegram Bot Token 与 Chat ID",
            }
        return {"ok": True, "rendered": rendered, "source": "sample"}

    # ---------- Auto-Updater ----------

    @app.get("/api/updater/status")
    def updater_status(_: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        return updater.get_status()

    @app.post("/api/updater/check")
    def updater_check(_: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        return updater.check_for_updates()

    @app.post("/api/updater/apply")
    def updater_apply(_: Dict[str, Any] = Depends(require_auth)) -> Dict[str, Any]:
        return updater.apply_update(restart=True)

    # ---------- Static SPA ----------

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/")
    def index():
        index_html = STATIC_DIR / "index.html"
        if index_html.exists():
            asset_ver = _static_asset_version(STATIC_DIR)
            html_text = index_html.read_text(encoding="utf-8")
            html_text = re.sub(r'\?v=[^"\']+', lambda _: f"?v={asset_ver}", html_text)
            return HTMLResponse(content=html_text, headers={"Cache-Control": "no-cache"})
        return JSONResponse({"app": APP_NAME, "version": __version__})

    return app


app = create_app()
