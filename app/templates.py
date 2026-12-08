"""Editable Telegram HTML notification templates with structured account cards."""

from __future__ import annotations

import html
import json
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from .aliyun_client import MonthlyBill, cdt_traffic_pool_label
from .db import Database

TEMPLATE_SETTING_KEY = "telegram_templates_json"
DIVIDER = "━━━━━━━━━━━━━━"

REGION_LABELS: Dict[str, str] = {
    "cn-hongkong": "中国香港",
    "ap-southeast-1": "新加坡",
    "ap-southeast-3": "马来西亚（吉隆坡）",
    "ap-southeast-5": "印度尼西亚（雅加达）",
    "ap-southeast-6": "菲律宾（马尼拉）",
    "ap-southeast-7": "泰国（曼谷）",
    "ap-northeast-1": "日本（东京）",
    "ap-northeast-2": "韩国（首尔）",
    "us-west-1": "美国（硅谷）",
    "us-east-1": "美国（弗吉尼亚）",
    "eu-central-1": "德国（法兰克福）",
    "eu-west-1": "英国（伦敦）",
    "cn-hangzhou": "华东1（杭州）",
    "cn-shanghai": "华东2（上海）",
    "cn-beijing": "华北2（北京）",
    "cn-shenzhen": "华南1（深圳）",
    "cn-guangzhou": "华南3（广州）",
}


def region_display_name(region_id: str) -> str:
    return REGION_LABELS.get((region_id or "").strip(), region_id or "-")


def currency_symbol(currency: str) -> str:
    code = (currency or "CNY").strip().upper()
    if code == "CNY":
        return "¥"
    if code == "USD":
        return "$"
    return f"{code} "


def format_bill_summary(bill: Any) -> str:
    err = getattr(bill, "error", None)
    if err:
        return str(err)
    sym = currency_symbol(str(getattr(bill, "currency", "CNY") or "CNY"))
    pretax = float(getattr(bill, "pretax_amount", 0.0) or 0.0)
    balance = getattr(bill, "available_balance", None)
    if balance is not None:
        return f"{sym}{pretax:.2f}（余额 {sym}{float(balance):.2f}）"
    return f"{sym}{pretax:.2f}"


def format_bills_summary(accounts: List[Dict[str, Any]], bills: Optional[Dict[int, Any]]) -> str:
    if not bills:
        return "未查询"
    lines: List[str] = []
    for acc in accounts:
        aid = acc["id"]
        if aid not in bills or bills[aid] is None:
            continue
        lines.append(f"• {html.escape(str(acc.get('label') or '-'))}：{html.escape(format_bill_summary(bills[aid]))}")
    return "\n".join(lines) if lines else "未查询"


def format_account_blocks(
    accounts: List[Dict[str, Any]],
    traffic: Dict[int, float],
    states: Dict[int, Any],
    *,
    active_account_id: Optional[int] = None,
    ddns_short: Optional[str] = None,
    bills: Optional[Dict[int, Any]] = None,
) -> str:
    """Format account details into Telegram HTML blocks matching the structured card layout."""
    # Running / active accounts first, then stopped accounts in priority order
    ordered = sorted(
        accounts,
        key=lambda a: (
            0 if (a["id"] == active_account_id or getattr(states.get(a["id"]), "running", False)) else 1,
            int(a.get("priority", 1)),
            int(a["id"]),
        ),
    )

    blocks: List[str] = []
    for acc in ordered:
        aid = acc["id"]
        st = states.get(aid)
        tr = float(traffic.get(aid, 0.0) or 0.0)
        is_running = bool(st and getattr(st, "running", False))
        err = getattr(st, "error", None) if st else None
        status = getattr(st, "status", None) if st else None
        stopped_mode = getattr(st, "stopped_mode", None) if st else None
        ip = getattr(st, "public_ip", None) if st else None

        if err:
            header = "🔴 <b>异常账号</b>"
            status_line = f"┃ 🔴 状态：查询失败 ({html.escape(str(err)[:60])})"
        elif is_running:
            header = "🟢 <b>运行账号</b>"
            status_line = f"┃ 🟢 状态：{html.escape(status or 'Running')}"
        else:
            header = "⚪ <b>停止账号</b>"
            mode_suffix = f" ({html.escape(stopped_mode)})" if stopped_mode and stopped_mode != "Not-applicable" else ""
            status_line = f"┃ ⚪ 状态：{html.escape(status or 'Stopped')}{mode_suffix}"

        region_id = str(acc.get("region_id") or "")
        pool_label = cdt_traffic_pool_label(region_id)

        lines = [
            header,
            f"┃ 🏷 别名：{html.escape(str(acc.get('label') or '-'))}",
            f"┃ 📦 实例：<code>{html.escape(str(acc.get('instance_id') or '-'))}</code>",
            f"┃ 🌐 IP：{html.escape(ip or '无公网IP')}",
        ]
        if (is_running or aid == active_account_id) and ddns_short:
            lines.append(f"┃ ☁️ DDNS：{ddns_short}")
        lines.extend(
            [
                f"┃ 📍 地域：{html.escape(region_display_name(region_id))}",
                f"┃ 📈 流量：{tr:.2f} GB（{html.escape(pool_label)}）",
            ]
        )
        if bills and aid in bills and bills[aid] is not None:
            lines.append(f"┃ 💰 当月账单：{html.escape(format_bill_summary(bills[aid]))}")
        lines.append(status_line)
        blocks.append("\n".join(lines))

    return f"\n\n{DIVIDER}\n\n".join(blocks)


TEMPLATE_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "key": "handover",
        "label": "换班完成",
        "variables": ["group", "shift", "active", "handover_note", "ddns", "ddns_short", "bills", "context", "time"],
        "default": (
            "✅ <b>CDT 换班完成报告（换班组：{group}）</b>\n\n"
            "🕒 <b>当前班次：</b>{shift}\n"
            f"{DIVIDER}\n\n"
            "{context}"
        ),
    },
    {
        "key": "handover_failed",
        "label": "换班异常",
        "variables": ["group", "shift", "active", "ddns", "ddns_short", "context", "time"],
        "default": (
            "⚠️ <b>CDT 换班异常告警（换班组：{group}）</b>\n\n"
            "🕒 <b>目标班次：</b>{shift}\n"
            "☁️ <b>DDNS：</b>{ddns}\n"
            f"{DIVIDER}\n\n"
            "{context}"
        ),
    },
    {
        "key": "failover",
        "label": "故障转移",
        "variables": ["group", "shift", "active", "reason", "handover_note", "ddns", "ddns_short", "bills", "context", "time"],
        "default": (
            "⚠️ <b>CDT 故障转移报告（换班组：{group}）</b>\n\n"
            "📌 <b>触发原因：</b>{reason}\n"
            f"{DIVIDER}\n\n"
            "{context}"
        ),
    },
    {
        "key": "manual_switch",
        "label": "手动切换",
        "variables": ["group", "shift", "active", "reason", "handover_note", "ddns", "ddns_short", "bills", "context", "time"],
        "default": (
            "🔁 <b>CDT 手动切换报告（换班组：{group}）</b>\n\n"
            "🕒 <b>当前班次：</b>{shift}\n"
            f"{DIVIDER}\n\n"
            "{context}"
        ),
    },
    {
        "key": "recovery",
        "label": "抢占恢复",
        "variables": ["group", "shift", "active", "ddns", "ddns_short", "context", "time"],
        "default": (
            "🟢 <b>CDT 抢占恢复报告（换班组：{group}）</b>\n\n"
            "⚡ 活动实例 <b>{active}</b> 离线后已自动拉起并确认运行\n"
            f"{DIVIDER}\n\n"
            "{context}"
        ),
    },
    {
        "key": "recovery_failed",
        "label": "抢占恢复异常",
        "variables": ["group", "shift", "active", "ddns", "ddns_short", "context", "time"],
        "default": (
            "⚠️ <b>CDT 抢占恢复异常（换班组：{group}）</b>\n\n"
            "⚡ 活动实例 <b>{active}</b> 拉起或 DDNS 同步未完成\n"
            "☁️ <b>DDNS：</b>{ddns}\n"
            f"{DIVIDER}\n\n"
            "{context}"
        ),
    },
    {
        "key": "circuit_breaker",
        "label": "全局熔断",
        "variables": ["group", "shift", "bills", "context", "time"],
        "default": (
            "🚨 <b>CDT 全局熔断报告（换班组：{group}）</b>\n\n"
            "⛔ 组内所有账号均已达到流量阈值，全员已停止计费\n"
            f"{DIVIDER}\n\n"
            "{context}"
        ),
    },
    {
        "key": "ddns_failed",
        "label": "DDNS 失败",
        "variables": ["group", "active", "ddns", "ddns_short", "context", "time"],
        "default": (
            "⚠️ <b>CDT DDNS 同步失败（换班组：{group}）</b>\n\n"
            "☁️ <b>详情：</b>{ddns}\n"
            f"{DIVIDER}\n\n"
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
    ctx.setdefault("time", datetime.now().astimezone().strftime("%Y-%m-%d %H:%M"))
    return safe_render(tpl, ctx)


def sample_variables() -> Dict[str, str]:
    from types import SimpleNamespace

    sample_accounts = [
        {"id": 1, "label": "香港-主力", "priority": 1, "instance_id": "i-demo00000000000001", "region_id": "cn-hongkong"},
        {"id": 2, "label": "香港-备用", "priority": 2, "instance_id": "i-demo00000000000002", "region_id": "cn-hongkong"},
        {"id": 3, "label": "新加坡-二线", "priority": 3, "instance_id": "i-demo00000000000003", "region_id": "ap-southeast-1"},
    ]
    sample_traffic = {1: 148.62, 2: 121.35, 3: 96.08}
    sample_states = {
        1: SimpleNamespace(running=True, status="Running", stopped_mode="Not-applicable", public_ip="47.243.12.32", error=None),
        2: SimpleNamespace(running=False, status="Stopped", stopped_mode="StopCharging", public_ip="47.243.13.33", error=None),
        3: SimpleNamespace(running=False, status="Stopped", stopped_mode="StopCharging", public_ip="47.243.14.34", error=None),
    }
    cycle = datetime.now().astimezone().strftime("%Y-%m")
    sample_bills = {
        1: MonthlyBill(billing_cycle=cycle, pretax_amount=12.48, currency="CNY", available_balance=168.50),
        2: MonthlyBill(billing_cycle=cycle, pretax_amount=8.90, currency="CNY", available_balance=95.20),
        3: MonthlyBill(billing_cycle=cycle, pretax_amount=5.15, currency="CNY", available_balance=120.00),
    }
    blocks = format_account_blocks(
        sample_accounts,
        sample_traffic,
        sample_states,
        active_account_id=1,
        ddns_short="✅ 已同步",
        bills=sample_bills,
    )
    return {
        "group": "港新联合保活",
        "shift": "第 2 班（12:00–24:00）",
        "active": "香港-主力",
        "reason": "当班账号 香港-备用 流量已达阈值(188.40/188 GiB)，故障转移至 香港-主力",
        "handover_note": "切换缓冲期保留旧实例 [香港-备用] 300 秒。",
        "ddns": "成功（updated，IP=47.243.12.32，TTL=300s）",
        "ddns_short": "✅ 已同步",
        "bills": format_bills_summary(sample_accounts, sample_bills),
        "context": blocks,
        "time": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M"),
    }
