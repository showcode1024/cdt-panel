"""Flexible multi-account scheduling and failover decision engine.

Supports:
  1. time_rules: each account can have 1..N rules with:
       - start_time / end_time (HH:MM, supports 24:00 and overnight wrap like 22:00-06:00)
       - weekdays (1=Mon .. 7=Sun, e.g. '1,2,3,4,5' or '6,7' or '1,2,3,4,5,6,7')
       - days_of_month ('*', 'odd', 'even', or ranges/lists like '1-15', '1,10,20')
  2. round_robin_days: rotate accounts in priority order every N calendar days from an anchor date.
  3. monthly_split: evenly partition each calendar month (28-31 days) across enabled accounts in priority order.
  4. manual override: pin a specific account until released.
  5. failover & circuit_breaker: if preferred account exceeds its CDT traffic threshold,
     automatically fail over to the next enabled account (ordered by priority) under threshold;
     if all enabled accounts exceed threshold, trigger circuit_breaker (stop all).
"""

from __future__ import annotations

import calendar
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Set, Tuple

LOG = logging.getLogger("cdt_panel.schedule")

_HHMM_RE = re.compile(r"^([0-9]{1,2}):([0-9]{2})$")
_INT_RE = re.compile(r"^[0-9]+$")


@dataclass(frozen=True)
class ScheduleMatch:
    account_id: int
    shift_key: str
    rule_label: str


@dataclass(frozen=True)
class RotationDecision:
    mode: str  # normal / failover / circuit_breaker / manual / idle
    active_account_id: Optional[int]
    preferred_account_id: Optional[int]
    shift_key: str
    reason: str
    shift_label: str = ""


def _parse_int_token(token: str, field_label: str, min_val: int, max_val: int) -> int:
    if not _INT_RE.match(token):
        raise ValueError(f"{field_label}包含无效项: {token!r}")
    value = int(token)
    if not (min_val <= value <= max_val):
        raise ValueError(f"{field_label}数值超出范围({min_val}-{max_val}): {token!r}")
    return value


def parse_hhmm(value: str) -> int:
    if not isinstance(value, str):
        raise ValueError(f"时间格式无效: {value!r}，应为 HH:MM")
    text = value.strip()
    match = _HHMM_RE.match(text)
    if not match:
        raise ValueError(f"时间格式无效: {value!r}，应为 HH:MM")
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour == 24 and minute == 0:
        return 24 * 60
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"时间超出范围: {value!r}")
    return hour * 60 + minute


def parse_weekdays(spec: str) -> Set[int]:
    if not isinstance(spec, str):
        raise ValueError(f"星期规则格式无效: {spec!r}")
    text = spec.strip()
    if not text:
        raise ValueError("星期规则不能为空，请填写 * 或 1-7 的数字/区间")
    if text == "*":
        return {1, 2, 3, 4, 5, 6, 7}
    days: Set[int] = set()
    for raw_part in text.split(","):
        part = raw_part.strip()
        if not part:
            raise ValueError(f"星期规则包含空项: {spec!r}")
        if "-" in part:
            bounds = part.split("-")
            if len(bounds) != 2:
                raise ValueError(f"星期区间格式无效: {part!r}")
            lo = _parse_int_token(bounds[0].strip(), "星期规则", 1, 7)
            hi = _parse_int_token(bounds[1].strip(), "星期规则", 1, 7)
            if lo > hi:
                raise ValueError(f"星期区间起始值不能大于结束值: {part!r}")
            days.update(range(lo, hi + 1))
        else:
            days.add(_parse_int_token(part, "星期规则", 1, 7))
    return days


def parse_days_of_month(spec: str) -> Set[int]:
    if not isinstance(spec, str):
        raise ValueError(f"日期规则格式无效: {spec!r}")
    text = spec.strip().lower()
    if not text:
        raise ValueError("日期规则不能为空，请填写 *、odd、even 或 1-31 的数字/区间")
    if text == "*":
        return set(range(1, 32))
    if text == "odd":
        return {d for d in range(1, 32) if d % 2 == 1}
    if text == "even":
        return {d for d in range(1, 32) if d % 2 == 0}
    days: Set[int] = set()
    for raw_part in text.split(","):
        part = raw_part.strip()
        if not part:
            raise ValueError(f"日期规则包含空项: {spec!r}")
        if "-" in part:
            bounds = part.split("-")
            if len(bounds) != 2:
                raise ValueError(f"日期区间格式无效: {part!r}")
            lo = _parse_int_token(bounds[0].strip(), "日期规则", 1, 31)
            hi = _parse_int_token(bounds[1].strip(), "日期规则", 1, 31)
            if lo > hi:
                raise ValueError(f"日期区间起始值不能大于结束值: {part!r}")
            days.update(range(lo, hi + 1))
        else:
            days.add(_parse_int_token(part, "日期规则", 1, 31))
    return days


def day_of_month_matches(spec: str, day: int) -> bool:
    return day in parse_days_of_month(spec)


def validate_schedule_rule(rule: Dict[str, Any]) -> None:
    """Validate a schedule rule dictionary, raising a clear ValueError if invalid."""
    if not isinstance(rule, dict):
        raise ValueError("班次规则格式无效")
    parse_hhmm(rule.get("start_time", ""))
    parse_hhmm(rule.get("end_time", ""))
    weekdays = rule.get("weekdays", "1,2,3,4,5,6,7")
    parse_weekdays("1,2,3,4,5,6,7" if weekdays is None else weekdays)
    dom = rule.get("days_of_month", "*")
    parse_days_of_month("*" if dom is None else dom)


def schedule_rule_matches(rule: Dict[str, Any], now: datetime) -> bool:
    """Evaluate a single schedule rule against a timezone-aware datetime."""
    start_m = parse_hhmm(rule.get("start_time", "00:00"))
    end_m = parse_hhmm(rule.get("end_time", "24:00"))
    weekdays = parse_weekdays(rule.get("weekdays", "1,2,3,4,5,6,7"))
    dom_days = parse_days_of_month(rule.get("days_of_month", "*"))

    now_m = now.hour * 60 + now.minute
    iso_weekday = now.isoweekday()  # 1=Mon..7=Sun

    if start_m == end_m:
        # Treat equal start/end (e.g. 00:00-00:00) as full 24h window.
        return iso_weekday in weekdays and now.day in dom_days

    if start_m < end_m:
        # Standard same-day window [start_m, end_m)
        if not (start_m <= now_m < end_m):
            return False
        return iso_weekday in weekdays and now.day in dom_days

    # Overnight window (e.g. 22:00 -> 06:00):
    # - From 22:00 to 23:59, check today's weekday/day.
    # - From 00:00 to 05:59, check yesterday's weekday/day because shift started yesterday.
    if now_m >= start_m:
        return iso_weekday in weekdays and now.day in dom_days
    if now_m < end_m:
        prev_dt = now.fromordinal(now.toordinal() - 1)
        prev_weekday = prev_dt.isoweekday()
        return prev_weekday in weekdays and prev_dt.day in dom_days
    return False


def monthly_split_day_ranges(days_in_month: int, count: int) -> List[Optional[Tuple[int, int]]]:
    """Evenly partition days 1..days_in_month across `count` accounts.

    Uses balanced integer division so every calendar day in a 28/29/30/31-day
    month belongs to exactly one account and slot lengths differ by at most 1 day.
    """
    if count <= 0:
        return []
    base, rem = divmod(days_in_month, count)
    ranges: List[Optional[Tuple[int, int]]] = []
    cursor = 1
    for idx in range(count):
        span = base + (1 if idx < rem else 0)
        if span <= 0:
            ranges.append(None)
        else:
            ranges.append((cursor, cursor + span - 1))
            cursor += span
    return ranges


def resolve_preferred_account(
    group: Dict[str, Any],
    enabled_accounts: List[Dict[str, Any]],
    now: datetime,
) -> Optional[ScheduleMatch]:
    if not enabled_accounts:
        return None

    ordered = sorted(enabled_accounts, key=lambda a: (int(a.get("priority", 1)), int(a["id"])))

    # 1. Manual pin override takes precedence
    manual_id = group.get("manual_active_account_id")
    if manual_id is not None:
        for acc in ordered:
            if acc["id"] == manual_id:
                return ScheduleMatch(
                    account_id=acc["id"],
                    shift_key=f"manual-{acc['id']}",
                    rule_label="手动指定",
                )

    mode = group.get("schedule_mode", "time_rules")

    # 2. Round-robin by N calendar days
    if mode == "round_robin_days":
        step_days = max(1, int(group.get("round_robin_days", 1) or 1))
        anchor_str = group.get("round_robin_anchor", "2026-01-01") or "2026-01-01"
        try:
            anchor = date.fromisoformat(anchor_str)
        except ValueError:
            anchor = date(2026, 1, 1)
        delta_days = (now.date() - anchor).days
        cycle_idx = delta_days // step_days
        acc = ordered[cycle_idx % len(ordered)]
        return ScheduleMatch(
            account_id=acc["id"],
            shift_key=f"rr-{cycle_idx}-acc-{acc['id']}",
            rule_label="按天轮换" if step_days == 1 else f"每 {step_days} 天轮换",
        )

    # 3. Monthly split: evenly divide current calendar month across enabled accounts
    if mode == "monthly_split":
        days_in_month = calendar.monthrange(now.year, now.month)[1]
        ranges = monthly_split_day_ranges(days_in_month, len(ordered))
        for acc, span in zip(ordered, ranges):
            if span is None:
                continue
            start_day, end_day = span
            if start_day <= now.day <= end_day:
                day_desc = f"{start_day}日" if start_day == end_day else f"{start_day}–{end_day}日"
                return ScheduleMatch(
                    account_id=acc["id"],
                    shift_key=f"monthly-{now.year:04d}-{now.month:02d}-acc-{acc['id']}-{start_day}-{end_day}",
                    rule_label=f"按月均分（{now.month}月 {day_desc}）",
                )

    # 4. Flexible time_rules: check matching rules across enabled accounts
    matched_candidates: List[Tuple[int, int, int, Dict[str, Any], Dict[str, Any]]] = []
    for acc in ordered:
        for rule in acc.get("schedules") or []:
            try:
                if schedule_rule_matches(rule, now):
                    matched_candidates.append(
                        (
                            int(acc.get("priority", 1)),
                            int(rule.get("priority", 1)),
                            int(acc["id"]),
                            acc,
                            rule,
                        )
                    )
                    break
            except ValueError as exc:
                LOG.warning(
                    "跳过无效班次规则 (account=%s, rule_id=%s): %s",
                    acc.get("label") or acc.get("id"),
                    rule.get("id", "-"),
                    exc,
                )
                continue

    if matched_candidates:
        matched_candidates.sort(key=lambda x: (x[0], x[1], x[2]))
        _, _, _, acc, rule = matched_candidates[0]
        rule_id = rule.get("id", 0)
        start_t = rule.get("start_time", "00:00")
        end_t = rule.get("end_time", "24:00")
        # For overnight rule past midnight, associate shift_key with start date so shift_key stays stable.
        shift_date = now.date()
        if parse_hhmm(start_t) > parse_hhmm(end_t) and (now.hour * 60 + now.minute) < parse_hhmm(end_t):
            shift_date = date.fromordinal(now.date().toordinal() - 1)
        shift_name = (rule.get("name") or "").strip()
        slot_label = f"{shift_name}（{start_t}–{end_t}）" if shift_name else f"第 {acc.get('priority', 1)} 班（{start_t}–{end_t}）"
        return ScheduleMatch(
            account_id=acc["id"],
            shift_key=f"{shift_date.isoformat()}-acc{acc['id']}-r{rule_id}-{start_t}-{end_t}",
            rule_label=slot_label,
        )

    # 4. Fallback if no schedule rule covers the current time: pick highest priority account
    fallback = ordered[0]
    return ScheduleMatch(
        account_id=fallback["id"],
        shift_key=f"{now.date().isoformat()}-fallback-acc{fallback['id']}",
        rule_label="默认顺位兜底",
    )


def account_threshold_gb(group: Dict[str, Any], account: Dict[str, Any]) -> float:
    raw = account.get("traffic_threshold_gb")
    if raw is not None:
        return float(raw)
    return float(group.get("default_traffic_threshold_gb", 188.0))


def choose_rotation_decision(
    group: Dict[str, Any],
    enabled_accounts: List[Dict[str, Any]],
    traffic_map: Dict[int, float],
    now: datetime,
) -> RotationDecision:
    if not enabled_accounts:
        return RotationDecision(
            mode="idle",
            active_account_id=None,
            preferred_account_id=None,
            shift_key=f"{now.date().isoformat()}-idle",
            reason="轮换组内没有启用的账号",
            shift_label="无班次",
        )

    match = resolve_preferred_account(group, enabled_accounts, now)
    assert match is not None
    acc_by_id = {acc["id"]: acc for acc in enabled_accounts}
    preferred = acc_by_id[match.account_id]
    pref_threshold = account_threshold_gb(group, preferred)
    pref_traffic = traffic_map.get(preferred["id"], 0.0)

    is_manual = group.get("manual_active_account_id") == preferred["id"]
    if pref_traffic < pref_threshold:
        return RotationDecision(
            mode="manual" if is_manual else "normal",
            active_account_id=preferred["id"],
            preferred_account_id=preferred["id"],
            shift_key=match.shift_key,
            reason=f"手动指定账号 {preferred['label']} 流量未超限"
            if is_manual
            else f"当班账号 {preferred['label']}（{match.rule_label}）流量未超限",
            shift_label=match.rule_label,
        )

    # Preferred account exceeded threshold -> search remaining accounts in priority order
    backups = sorted(
        [a for a in enabled_accounts if a["id"] != preferred["id"]],
        key=lambda a: (int(a.get("priority", 1)), int(a["id"])),
    )
    for backup in backups:
        b_threshold = account_threshold_gb(group, backup)
        if traffic_map.get(backup["id"], 0.0) < b_threshold:
            return RotationDecision(
                mode="failover",
                active_account_id=backup["id"],
                preferred_account_id=preferred["id"],
                shift_key=match.shift_key,
                reason=f"当班账号 {preferred['label']} 流量已达阈值({pref_traffic:.2f}/{pref_threshold:.0f} GiB)，故障转移至 {backup['label']}",
                shift_label=match.rule_label,
            )

    return RotationDecision(
        mode="circuit_breaker",
        active_account_id=None,
        preferred_account_id=preferred["id"],
        shift_key=match.shift_key,
        reason="组内所有启用账号流量均已达到阈值，触发全组熔断",
        shift_label=match.rule_label,
    )
