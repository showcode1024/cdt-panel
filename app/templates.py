"""Editable Telegram notification templates with safe placeholder rendering."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Dict, List

from .db import Database

TEMPLATE_SETTING_KEY = "telegram_templates_json"

TEMPLATE_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "key": "handover",
        "label": "换班完成",
        "variables": ["group", "shift", "active", "handover_note", "ddns", "context", "time"],
        "default": (
            "✅ [{group}] 换班完成\n"
            "班次：{shift} | 活动账号：{active}\n"
            "{handover_note}\n"
            "{ddns}\n"
            "{context}"
        ),
    },
    {
        "key": "handover_failed",
        "label": "换班异常",
        "variables": ["group", "shift", "active", "ddns", "context", "time"],
        "default": (
            "⚠️ [{group}] 换班异常\n"
            "班次 {shift} 未在超时窗口内完成或 DDNS 失败。\n"
            "{ddns}\n"
            "{context}"
        ),
    },
    {
        "key": "failover",
        "label": "故障转移",
        "variables": ["group", "active", "reason", "handover_note", "ddns", "context", "time"],
        "default": (
            "⚠️ [{group}] 临时换班/故障转移\n"
            "{reason}\n"
            "{handover_note}\n"
            "{ddns}\n"
            "{context}"
        ),
    },
    {
        "key": "manual_switch",
        "label": "手动切换",
        "variables": ["group", "active", "reason", "handover_note", "ddns", "context", "time"],
        "default": (
            "🔁 [{group}] 手动切换\n"
            "{reason}\n"
            "{handover_note}\n"
            "{ddns}\n"
            "{context}"
        ),
    },
    {
        "key": "recovery",
        "label": "抢占恢复",
        "variables": ["group", "active", "ddns", "context", "time"],
        "default": (
            "🟢 [{group}] 抢占恢复\n"
            "检测到活动实例 {active} 异常离线，已重新拉起并确认运行。\n"
            "{ddns}\n"
            "{context}"
        ),
    },
    {
        "key": "recovery_failed",
        "label": "抢占恢复异常",
        "variables": ["group", "active", "ddns", "context", "time"],
        "default": (
            "⚠️ [{group}] 抢占恢复异常\n"
            "活动实例 {active} 疑似被回收，但拉起或 DDNS 未完成。\n"
            "{ddns}\n"
            "{context}"
        ),
    },
    {
        "key": "circuit_breaker",
        "label": "全局熔断",
        "variables": ["group", "context", "time"],
        "default": (
            "🚨 [{group}] 全局熔断\n"
            "所有账号 CDT 流量均达阈值，已确认全员 Stopped / StopCharging。\n"
            "{context}"
        ),
    },
    {
        "key": "ddns_failed",
        "label": "DDNS 失败",
        "variables": ["group", "active", "ddns", "context", "time"],
        "default": (
            "⚠️ [{group}] DDNS 同步失败\n"
            "{ddns}\n"
            "{context}"
        ),
    },
    {
        "key": "daily_summary",
        "label": "每日流量汇总",
        "variables": ["group", "summary_status", "context", "time"],
        "default": (
            "📊 [{group}] 每日 CDT 流量汇总\n"
            "{summary_status}\n"
            "{context}"
        ),
    },
]

DEFAULT_BY_KEY: Dict[str, str] = {item["key"]: item["default"] for item in TEMPLATE_DEFINITIONS}
_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")


def load_custom_templates(db: Database) -> Dict[str, str]:
    raw = db.get_setting(TEMPLATE_SETTING_KEY, "")
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return {str(k): str(v) for k, v in parsed.items() if k in DEFAULT_BY_KEY and str(v).strip()}
    except json.JSONDecodeError:
        pass
    return {}


def save_custom_templates(db: Database, updates: Dict[str, str]) -> List[Dict[str, Any]]:
    custom = load_custom_templates(db)
    for key, content in updates.items():
        if key not in DEFAULT_BY_KEY:
            continue
        cleaned = str(content or "").strip()
        if not cleaned or cleaned == DEFAULT_BY_KEY[key].strip():
            custom.pop(key, None)
        else:
            custom[key] = cleaned
    db.set_setting(TEMPLATE_SETTING_KEY, json.dumps(custom, ensure_ascii=False, sort_keys=True))
    return list_templates(db)


def reset_templates(db: Database, key: str | None = None) -> List[Dict[str, Any]]:
    if not key:
        db.set_setting(TEMPLATE_SETTING_KEY, "{}")
        return list_templates(db)
    custom = load_custom_templates(db)
    custom.pop(key, None)
    db.set_setting(TEMPLATE_SETTING_KEY, json.dumps(custom, ensure_ascii=False, sort_keys=True))
    return list_templates(db)


def list_templates(db: Database) -> List[Dict[str, Any]]:
    custom = load_custom_templates(db)
    result: List[Dict[str, Any]] = []
    for item in TEMPLATE_DEFINITIONS:
        key = item["key"]
        is_custom = key in custom
        result.append(
            {
                "key": key,
                "label": item["label"],
                "variables": item["variables"],
                "content": custom[key] if is_custom else item["default"],
                "default_content": item["default"],
                "customized": is_custom,
            }
        )
    return result


def safe_render(template: str, variables: Dict[str, Any]) -> str:
    """Safely substitute {var} placeholders without ever raising KeyError/ValueError."""
    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name in variables:
            val = variables[name]
            return "" if val is None else str(val)
        return match.group(0)

    return _PLACEHOLDER_RE.sub(_replace, template)


def render_notification(db: Database, key: str, **variables: Any) -> str:
    custom = load_custom_templates(db)
    tpl = custom.get(key) or DEFAULT_BY_KEY.get(key, "")
    ctx = dict(variables)
    ctx.setdefault("time", datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S"))
    return safe_render(tpl, ctx)


def sample_variables() -> Dict[str, str]:
    return {
        "group": "香港 CDT 主线",
        "shift": "2026-12-08-acc1-00:00-08:00",
        "active": "hk1",
        "reason": "当班账号 hk2 流量已达阈值(189.20/188 GiB)，故障转移至 hk1",
        "handover_note": "切换缓冲期保留旧实例 [hk2] 300 秒。",
        "ddns": "DDNS：成功（updated，IP=8.218.191.32，TTL=300s；Cloudflare A 记录已更新）",
        "summary_status": "✅ 所有账号均未达到阈值",
        "context": (
            "轮换组：香港 CDT 主线\n"
            "• hk1: 64.25/188 GiB | Running / Not-applicable (8.218.191.32)\n"
            "• hk2: 148.80/188 GiB | Stopped / StopCharging (8.218.201.9)"
        ),
        "time": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S"),
    }
