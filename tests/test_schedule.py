"""Unit tests for multi-account flexible scheduling and failover logic."""

from datetime import datetime
from zoneinfo import ZoneInfo

from app.schedule import choose_rotation_decision, monthly_split_day_ranges, schedule_rule_matches

TZ = ZoneInfo("Asia/Shanghai")


def _make_group(**overrides):
    base = {
        "id": 1,
        "name": "test-group",
        "schedule_mode": "time_rules",
        "round_robin_days": 1,
        "round_robin_anchor": "2026-01-01",
        "default_traffic_threshold_gb": 188.0,
        "manual_active_account_id": None,
    }
    base.update(overrides)
    return base


def _make_account(acc_id: int, label: str, priority: int, schedules=None, threshold=None):
    return {
        "id": acc_id,
        "label": label,
        "enabled": True,
        "priority": priority,
        "traffic_threshold_gb": threshold,
        "schedules": schedules or [],
    }


def test_three_account_daily_split():
    group = _make_group()
    accounts = [
        _make_account(1, "hk1", 1, [{"id": 1, "start_time": "00:00", "end_time": "08:00", "weekdays": "1,2,3,4,5,6,7", "days_of_month": "*"}]),
        _make_account(2, "hk2", 2, [{"id": 2, "start_time": "08:00", "end_time": "16:00", "weekdays": "1,2,3,4,5,6,7", "days_of_month": "*"}]),
        _make_account(3, "hk3", 3, [{"id": 3, "start_time": "16:00", "end_time": "24:00", "weekdays": "1,2,3,4,5,6,7", "days_of_month": "*"}]),
    ]
    traffic = {1: 10.0, 2: 20.0, 3: 30.0}

    d1 = choose_rotation_decision(group, accounts, traffic, datetime(2026, 12, 8, 3, 0, tzinfo=TZ))
    assert d1.mode == "normal" and d1.active_account_id == 1

    d2 = choose_rotation_decision(group, accounts, traffic, datetime(2026, 12, 8, 10, 30, tzinfo=TZ))
    assert d2.mode == "normal" and d2.active_account_id == 2

    d3 = choose_rotation_decision(group, accounts, traffic, datetime(2026, 12, 8, 22, 15, tzinfo=TZ))
    assert d3.mode == "normal" and d3.active_account_id == 3


def test_overnight_window_and_weekdays():
    rule = {
        "start_time": "22:00",
        "end_time": "06:00",
        "weekdays": "5",  # Friday night -> Saturday early morning
        "days_of_month": "*",
    }
    # 2026-12-04 is Friday
    assert schedule_rule_matches(rule, datetime(2026, 12, 4, 23, 30, tzinfo=TZ)) is True
    # Saturday 03:00 belongs to Friday's overnight shift
    assert schedule_rule_matches(rule, datetime(2026, 12, 5, 3, 0, tzinfo=TZ)) is True
    # Saturday 23:00 does NOT match Friday-only rule
    assert schedule_rule_matches(rule, datetime(2026, 12, 5, 23, 0, tzinfo=TZ)) is False


def test_odd_even_days_of_month():
    odd_rule = {"start_time": "00:00", "end_time": "24:00", "weekdays": "*", "days_of_month": "odd"}
    even_rule = {"start_time": "00:00", "end_time": "24:00", "weekdays": "*", "days_of_month": "even"}
    assert schedule_rule_matches(odd_rule, datetime(2026, 12, 7, 12, 0, tzinfo=TZ)) is True
    assert schedule_rule_matches(even_rule, datetime(2026, 12, 7, 12, 0, tzinfo=TZ)) is False
    assert schedule_rule_matches(even_rule, datetime(2026, 12, 8, 12, 0, tzinfo=TZ)) is True


def test_round_robin_days_rotation():
    group = _make_group(schedule_mode="round_robin_days", round_robin_days=2, round_robin_anchor="2026-12-01")
    accounts = [_make_account(1, "a", 1), _make_account(2, "b", 2), _make_account(3, "c", 3)]
    traffic = {1: 5.0, 2: 5.0, 3: 5.0}

    assert choose_rotation_decision(group, accounts, traffic, datetime(2026, 12, 1, 9, 0, tzinfo=TZ)).active_account_id == 1
    assert choose_rotation_decision(group, accounts, traffic, datetime(2026, 12, 2, 9, 0, tzinfo=TZ)).active_account_id == 1
    assert choose_rotation_decision(group, accounts, traffic, datetime(2026, 12, 3, 9, 0, tzinfo=TZ)).active_account_id == 2
    assert choose_rotation_decision(group, accounts, traffic, datetime(2026, 12, 5, 9, 0, tzinfo=TZ)).active_account_id == 3
    assert choose_rotation_decision(group, accounts, traffic, datetime(2026, 12, 7, 9, 0, tzinfo=TZ)).active_account_id == 1


def test_failover_and_circuit_breaker():
    group = _make_group(default_traffic_threshold_gb=188.0)
    accounts = [
        _make_account(1, "hk1", 1, [{"id": 1, "start_time": "00:00", "end_time": "24:00", "weekdays": "*", "days_of_month": "*"}]),
        _make_account(2, "hk2", 2, [], threshold=150.0),
        _make_account(3, "hk3", 3, []),
    ]
    now = datetime(2026, 12, 8, 10, 0, tzinfo=TZ)

    # Account 1 over 188 -> fails over to Account 2
    d1 = choose_rotation_decision(group, accounts, {1: 190.0, 2: 100.0, 3: 10.0}, now)
    assert d1.mode == "failover" and d1.active_account_id == 2

    # Account 1 over 188 and Account 2 over its own 150 threshold -> fails over to Account 3
    d2 = choose_rotation_decision(group, accounts, {1: 190.0, 2: 155.0, 3: 10.0}, now)
    assert d2.mode == "failover" and d2.active_account_id == 3

    # All over threshold -> circuit breaker
    d3 = choose_rotation_decision(group, accounts, {1: 190.0, 2: 155.0, 3: 200.0}, now)
    assert d3.mode == "circuit_breaker" and d3.active_account_id is None


def test_monthly_split_day_ranges():
    assert monthly_split_day_ranges(31, 2) == [(1, 16), (17, 31)]
    assert monthly_split_day_ranges(30, 2) == [(1, 15), (16, 30)]
    assert monthly_split_day_ranges(28, 2) == [(1, 14), (15, 28)]
    assert monthly_split_day_ranges(29, 2) == [(1, 15), (16, 29)]
    assert monthly_split_day_ranges(31, 3) == [(1, 11), (12, 21), (22, 31)]
    assert monthly_split_day_ranges(31, 4) == [(1, 8), (9, 16), (17, 24), (25, 31)]
    assert monthly_split_day_ranges(28, 4) == [(1, 7), (8, 14), (15, 21), (22, 28)]


def test_monthly_split_rotation_and_failover():
    group = _make_group(schedule_mode="monthly_split", default_traffic_threshold_gb=188.0)
    accounts = [_make_account(1, "a", 1), _make_account(2, "b", 2), _make_account(3, "c", 3)]
    traffic = {1: 5.0, 2: 5.0, 3: 5.0}

    # December has 31 days -> 1-11, 12-21, 22-31
    d1 = choose_rotation_decision(group, accounts, traffic, datetime(2026, 12, 1, 9, 0, tzinfo=TZ))
    d2 = choose_rotation_decision(group, accounts, traffic, datetime(2026, 12, 11, 23, 59, tzinfo=TZ))
    d3 = choose_rotation_decision(group, accounts, traffic, datetime(2026, 12, 12, 0, 1, tzinfo=TZ))
    d4 = choose_rotation_decision(group, accounts, traffic, datetime(2026, 12, 22, 12, 0, tzinfo=TZ))
    assert d1.active_account_id == 1 and d2.active_account_id == 1 and d1.shift_key == d2.shift_key
    assert d3.active_account_id == 2 and d3.shift_key != d2.shift_key
    assert d4.active_account_id == 3

    # Non-leap Feb 2026 has 28 days -> 1-10, 11-19, 20-28
    assert choose_rotation_decision(group, accounts, traffic, datetime(2026, 2, 10, 12, 0, tzinfo=TZ)).active_account_id == 1
    assert choose_rotation_decision(group, accounts, traffic, datetime(2026, 2, 11, 12, 0, tzinfo=TZ)).active_account_id == 2
    assert choose_rotation_decision(group, accounts, traffic, datetime(2026, 2, 20, 12, 0, tzinfo=TZ)).active_account_id == 3

    # Failover still works in monthly_split mode
    df = choose_rotation_decision(group, accounts, {1: 190.0, 2: 10.0, 3: 10.0}, datetime(2026, 12, 5, 10, 0, tzinfo=TZ))
    assert df.mode == "failover" and df.active_account_id == 2
