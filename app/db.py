"""SQLite persistence layer for CDT Panel."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from .security import SecretBox, hash_password, mask_secret, verify_password


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rotation_groups (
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
    daily_summary_time TEXT NOT NULL DEFAULT '23:58',
    manual_active_account_id INTEGER,
    runtime_state_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL,
    label TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    priority INTEGER NOT NULL DEFAULT 1,
    access_key_id TEXT NOT NULL,
    access_key_secret TEXT NOT NULL,
    region_id TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    traffic_threshold_gb REAL,
    last_traffic_gb REAL,
    last_status TEXT,
    last_stopped_mode TEXT,
    last_public_ip TEXT,
    last_spot_strategy TEXT,
    last_error TEXT,
    last_checked_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(group_id) REFERENCES rotation_groups(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS account_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    start_time TEXT NOT NULL DEFAULT '00:00',
    end_time TEXT NOT NULL DEFAULT '24:00',
    weekdays TEXT NOT NULL DEFAULT '1,2,3,4,5,6,7',
    days_of_month TEXT NOT NULL DEFAULT '*',
    priority INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY(account_id) REFERENCES accounts(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS event_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER,
    group_name TEXT NOT NULL DEFAULT '',
    level TEXT NOT NULL DEFAULT 'INFO',
    event_type TEXT NOT NULL DEFAULT 'info',
    summary TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_accounts_group ON accounts(group_id);
CREATE INDEX IF NOT EXISTS idx_schedules_account ON account_schedules(account_id);
CREATE INDEX IF NOT EXISTS idx_events_created ON event_logs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_events_group ON event_logs(group_id);
"""


DEFAULT_SETTINGS = {
    "global_telegram_bot_token": "",
    "global_telegram_chat_id": "",
    "auto_update_enabled": "false",
    "auto_update_check_hours": "6",
    "update_channel": "release",
    "github_repo": "showcode1024/cdt-panel",
    "event_retention_count": "2000",
}


class Database:
    """Thread-safe SQLite repository with transparent secret encryption."""

    SECRET_SETTING_KEYS = {"global_telegram_bot_token"}

    def __init__(self, db_path: Path, secret_box: SecretBox) -> None:
        self.db_path = db_path
        self.secret_box = secret_box
        self._lock = threading.RLock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(str(self.db_path), timeout=30, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA journal_mode = WAL;")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)
            now = utc_now_iso()
            for k, v in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings(key, value, updated_at) VALUES (?, ?, ?)",
                    (k, v, now),
                )

    # ---------- Auth & Settings ----------

    def has_admin(self) -> bool:
        return bool(self.get_setting("admin_password_hash"))

    def set_admin_credentials(self, username: str, password: str) -> None:
        self.set_setting("admin_username", username.strip() or "admin")
        self.set_setting("admin_password_hash", hash_password(password))

    def verify_admin(self, username: str, password: str) -> bool:
        stored_user = self.get_setting("admin_username", "admin")
        stored_hash = self.get_setting("admin_password_hash", "")
        if not stored_hash:
            return False
        return username.strip() == stored_user and verify_password(password, stored_hash)

    def get_setting(self, key: str, default: str = "") -> str:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        val = row["value"]
        if key in self.SECRET_SETTING_KEYS:
            return self.secret_box.decrypt(val)
        return val

    def set_setting(self, key: str, value: str) -> None:
        stored = self.secret_box.encrypt(value) if key in self.SECRET_SETTING_KEYS and value else value
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO settings(key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, stored, utc_now_iso()),
            )

    def get_public_settings(self) -> Dict[str, Any]:
        tg_token = self.get_setting("global_telegram_bot_token", "")
        return {
            "admin_username": self.get_setting("admin_username", "admin"),
            "global_telegram_bot_token_masked": mask_secret(tg_token),
            "has_global_telegram_bot_token": bool(tg_token),
            "global_telegram_chat_id": self.get_setting("global_telegram_chat_id", ""),
            "auto_update_enabled": self.get_setting("auto_update_enabled", "false").lower() == "true",
            "auto_update_check_hours": int(self.get_setting("auto_update_check_hours", "6") or 6),
            "update_channel": self.get_setting("update_channel", "release"),
            "github_repo": self.get_setting("github_repo", "showcode1024/cdt-panel"),
            "event_retention_count": int(self.get_setting("event_retention_count", "2000") or 2000),
        }

    # ---------- Rotation Groups ----------

    def _hydrate_group(self, row: sqlite3.Row, *, include_secrets: bool = False) -> Dict[str, Any]:
        cf_token = self.secret_box.decrypt(row["cloudflare_api_token"])
        tg_token = self.secret_box.decrypt(row["telegram_bot_token"])
        try:
            runtime_state = json.loads(row["runtime_state_json"] or "{}")
        except json.JSONDecodeError:
            runtime_state = {}

        item: Dict[str, Any] = {
            "id": row["id"],
            "name": row["name"],
            "enabled": bool(row["enabled"]),
            "timezone": row["timezone"],
            "schedule_mode": row["schedule_mode"],
            "round_robin_days": row["round_robin_days"],
            "round_robin_anchor": row["round_robin_anchor"],
            "check_interval_seconds": row["check_interval_seconds"],
            "verify_timeout_seconds": row["verify_timeout_seconds"],
            "poll_seconds": row["poll_seconds"],
            "default_traffic_threshold_gb": row["default_traffic_threshold_gb"],
            "dns_grace_seconds": row["dns_grace_seconds"],
            "healthcheck_port": row["healthcheck_port"],
            "healthcheck_timeout_seconds": row["healthcheck_timeout_seconds"],
            "cloudflare_enabled": bool(row["cloudflare_enabled"]),
            "cloudflare_zone_id": row["cloudflare_zone_id"],
            "cloudflare_record_id": row["cloudflare_record_id"],
            "cloudflare_record_name": row["cloudflare_record_name"],
            "has_cloudflare_api_token": bool(cf_token),
            "cloudflare_api_token_masked": mask_secret(cf_token),
            "has_telegram_bot_token": bool(tg_token),
            "telegram_bot_token_masked": mask_secret(tg_token),
            "telegram_chat_id": row["telegram_chat_id"],
            "daily_summary_time": row["daily_summary_time"],
            "manual_active_account_id": row["manual_active_account_id"],
            "runtime_state": runtime_state,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if include_secrets:
            item["cloudflare_api_token"] = cf_token
            item["telegram_bot_token"] = tg_token
        return item

    def _hydrate_account(
        self,
        row: sqlite3.Row,
        schedules: List[Dict[str, Any]],
        *,
        include_secrets: bool = False,
    ) -> Dict[str, Any]:
        sk = self.secret_box.decrypt(row["access_key_secret"])
        item: Dict[str, Any] = {
            "id": row["id"],
            "group_id": row["group_id"],
            "label": row["label"],
            "enabled": bool(row["enabled"]),
            "priority": row["priority"],
            "access_key_id": row["access_key_id"],
            "has_access_key_secret": bool(sk),
            "access_key_secret_masked": mask_secret(sk),
            "region_id": row["region_id"],
            "instance_id": row["instance_id"],
            "traffic_threshold_gb": row["traffic_threshold_gb"],
            "last_traffic_gb": row["last_traffic_gb"],
            "last_status": row["last_status"],
            "last_stopped_mode": row["last_stopped_mode"],
            "last_public_ip": row["last_public_ip"],
            "last_spot_strategy": row["last_spot_strategy"],
            "last_error": row["last_error"],
            "last_checked_at": row["last_checked_at"],
            "schedules": schedules,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if include_secrets:
            item["access_key_secret"] = sk
        return item

    def list_groups(self, *, include_secrets: bool = False) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            group_rows = conn.execute("SELECT * FROM rotation_groups ORDER BY id ASC").fetchall()
            acc_rows = conn.execute(
                "SELECT * FROM accounts ORDER BY priority ASC, id ASC"
            ).fetchall()
            sched_rows = conn.execute(
                "SELECT * FROM account_schedules ORDER BY priority ASC, id ASC"
            ).fetchall()

        sched_by_acc: Dict[int, List[Dict[str, Any]]] = {}
        for s in sched_rows:
            sched_by_acc.setdefault(s["account_id"], []).append(dict(s))

        acc_by_group: Dict[int, List[Dict[str, Any]]] = {}
        for a in acc_rows:
            acc_by_group.setdefault(a["group_id"], []).append(
                self._hydrate_account(a, sched_by_acc.get(a["id"], []), include_secrets=include_secrets)
            )

        result: List[Dict[str, Any]] = []
        for g in group_rows:
            group_dict = self._hydrate_group(g, include_secrets=include_secrets)
            group_dict["accounts"] = acc_by_group.get(g["id"], [])
            result.append(group_dict)
        return result

    def get_group(self, group_id: int, *, include_secrets: bool = False) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            g = conn.execute("SELECT * FROM rotation_groups WHERE id = ?", (group_id,)).fetchone()
            if not g:
                return None
            acc_rows = conn.execute(
                "SELECT * FROM accounts WHERE group_id = ? ORDER BY priority ASC, id ASC",
                (group_id,),
            ).fetchall()
            acc_ids = [a["id"] for a in acc_rows]
            sched_by_acc: Dict[int, List[Dict[str, Any]]] = {}
            if acc_ids:
                placeholders = ",".join("?" for _ in acc_ids)
                sched_rows = conn.execute(
                    f"SELECT * FROM account_schedules WHERE account_id IN ({placeholders}) ORDER BY priority ASC, id ASC",
                    acc_ids,
                ).fetchall()
                for s in sched_rows:
                    sched_by_acc.setdefault(s["account_id"], []).append(dict(s))

        group_dict = self._hydrate_group(g, include_secrets=include_secrets)
        group_dict["accounts"] = [
            self._hydrate_account(a, sched_by_acc.get(a["id"], []), include_secrets=include_secrets)
            for a in acc_rows
        ]
        return group_dict

    def create_group(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        now = utc_now_iso()
        cf_token = self.secret_box.encrypt((payload.get("cloudflare_api_token") or "").strip())
        tg_token = self.secret_box.encrypt((payload.get("telegram_bot_token") or "").strip())
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO rotation_groups (
                    name, enabled, timezone, schedule_mode, round_robin_days, round_robin_anchor,
                    check_interval_seconds, verify_timeout_seconds, poll_seconds,
                    default_traffic_threshold_gb, dns_grace_seconds,
                    healthcheck_port, healthcheck_timeout_seconds,
                    cloudflare_enabled, cloudflare_api_token, cloudflare_zone_id,
                    cloudflare_record_id, cloudflare_record_name,
                    telegram_bot_token, telegram_chat_id, daily_summary_time,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payload["name"].strip(),
                    1 if payload.get("enabled", True) else 0,
                    payload.get("timezone", "Asia/Shanghai"),
                    payload.get("schedule_mode", "time_rules"),
                    int(payload.get("round_robin_days", 1)),
                    payload.get("round_robin_anchor", "2026-01-01"),
                    int(payload.get("check_interval_seconds", 60)),
                    int(payload.get("verify_timeout_seconds", 600)),
                    int(payload.get("poll_seconds", 15)),
                    float(payload.get("default_traffic_threshold_gb", 188.0)),
                    int(payload.get("dns_grace_seconds", 180)),
                    int(payload.get("healthcheck_port", 0)),
                    int(payload.get("healthcheck_timeout_seconds", 5)),
                    1 if payload.get("cloudflare_enabled", False) else 0,
                    cf_token,
                    payload.get("cloudflare_zone_id", "").strip(),
                    payload.get("cloudflare_record_id", "").strip(),
                    payload.get("cloudflare_record_name", "").strip(),
                    tg_token,
                    payload.get("telegram_chat_id", "").strip(),
                    payload.get("daily_summary_time", "23:58").strip(),
                    now,
                    now,
                ),
            )
            group_id = cur.lastrowid
        assert group_id is not None
        return self.get_group(int(group_id))  # type: ignore[return-value]

    def update_group(self, group_id: int, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        existing = self.get_group(group_id, include_secrets=True)
        if not existing:
            return None

        cf_token_in = payload.get("cloudflare_api_token")
        if cf_token_in is None:
            cf_token = self.secret_box.encrypt(existing["cloudflare_api_token"])
        elif cf_token_in == "":
            cf_token = ""
        else:
            cf_token = self.secret_box.encrypt(cf_token_in.strip())

        tg_token_in = payload.get("telegram_bot_token")
        if tg_token_in is None:
            tg_token = self.secret_box.encrypt(existing["telegram_bot_token"])
        elif tg_token_in == "":
            tg_token = ""
        else:
            tg_token = self.secret_box.encrypt(tg_token_in.strip())

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE rotation_groups SET
                    name = ?, enabled = ?, timezone = ?, schedule_mode = ?,
                    round_robin_days = ?, round_robin_anchor = ?,
                    check_interval_seconds = ?, verify_timeout_seconds = ?, poll_seconds = ?,
                    default_traffic_threshold_gb = ?, dns_grace_seconds = ?,
                    healthcheck_port = ?, healthcheck_timeout_seconds = ?,
                    cloudflare_enabled = ?, cloudflare_api_token = ?, cloudflare_zone_id = ?,
                    cloudflare_record_id = ?, cloudflare_record_name = ?,
                    telegram_bot_token = ?, telegram_chat_id = ?, daily_summary_time = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    payload.get("name", existing["name"]).strip(),
                    1 if payload.get("enabled", existing["enabled"]) else 0,
                    payload.get("timezone", existing["timezone"]),
                    payload.get("schedule_mode", existing["schedule_mode"]),
                    int(payload.get("round_robin_days", existing["round_robin_days"])),
                    payload.get("round_robin_anchor", existing["round_robin_anchor"]),
                    int(payload.get("check_interval_seconds", existing["check_interval_seconds"])),
                    int(payload.get("verify_timeout_seconds", existing["verify_timeout_seconds"])),
                    int(payload.get("poll_seconds", existing["poll_seconds"])),
                    float(payload.get("default_traffic_threshold_gb", existing["default_traffic_threshold_gb"])),
                    int(payload.get("dns_grace_seconds", existing["dns_grace_seconds"])),
                    int(payload.get("healthcheck_port", existing["healthcheck_port"])),
                    int(payload.get("healthcheck_timeout_seconds", existing["healthcheck_timeout_seconds"])),
                    1 if payload.get("cloudflare_enabled", existing["cloudflare_enabled"]) else 0,
                    cf_token,
                    payload.get("cloudflare_zone_id", existing["cloudflare_zone_id"]).strip(),
                    payload.get("cloudflare_record_id", existing["cloudflare_record_id"]).strip(),
                    payload.get("cloudflare_record_name", existing["cloudflare_record_name"]).strip(),
                    tg_token,
                    payload.get("telegram_chat_id", existing["telegram_chat_id"]).strip(),
                    payload.get("daily_summary_time", existing["daily_summary_time"]).strip(),
                    utc_now_iso(),
                    group_id,
                ),
            )
        return self.get_group(group_id)

    def delete_group(self, group_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM rotation_groups WHERE id = ?", (group_id,))
            return cur.rowcount > 0

    def set_group_manual_active(self, group_id: int, account_id: Optional[int]) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            conn.execute(
                "UPDATE rotation_groups SET manual_active_account_id = ?, updated_at = ? WHERE id = ?",
                (account_id, utc_now_iso(), group_id),
            )
        return self.get_group(group_id)

    def save_group_runtime_state(self, group_id: int, state: Dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE rotation_groups SET runtime_state_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(state, ensure_ascii=False, sort_keys=True), utc_now_iso(), group_id),
            )

    # ---------- Accounts & Schedules ----------

    def create_account(self, group_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
        now = utc_now_iso()
        sk_enc = self.secret_box.encrypt(payload["access_key_secret"].strip())
        threshold = payload.get("traffic_threshold_gb")
        threshold_val = float(threshold) if threshold not in (None, "") else None
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO accounts (
                    group_id, label, enabled, priority,
                    access_key_id, access_key_secret, region_id, instance_id,
                    traffic_threshold_gb, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    group_id,
                    payload["label"].strip(),
                    1 if payload.get("enabled", True) else 0,
                    int(payload.get("priority", 1)),
                    payload["access_key_id"].strip(),
                    sk_enc,
                    payload["region_id"].strip(),
                    payload["instance_id"].strip(),
                    threshold_val,
                    now,
                    now,
                ),
            )
            acc_id = int(cur.lastrowid)  # type: ignore[arg-type]
            for idx, sched in enumerate(payload.get("schedules") or [], start=1):
                conn.execute(
                    """
                    INSERT INTO account_schedules (
                        account_id, name, start_time, end_time, weekdays, days_of_month, priority
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        acc_id,
                        sched.get("name", "").strip(),
                        sched.get("start_time", "00:00").strip(),
                        sched.get("end_time", "24:00").strip(),
                        sched.get("weekdays", "1,2,3,4,5,6,7").strip(),
                        sched.get("days_of_month", "*").strip() or "*",
                        int(sched.get("priority", idx)),
                    ),
                )
        return self.get_account(acc_id)  # type: ignore[return-value]

    def get_account(self, account_id: int, *, include_secrets: bool = False) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
            if not row:
                return None
            sched_rows = conn.execute(
                "SELECT * FROM account_schedules WHERE account_id = ? ORDER BY priority ASC, id ASC",
                (account_id,),
            ).fetchall()
        return self._hydrate_account(row, [dict(s) for s in sched_rows], include_secrets=include_secrets)

    def update_account(self, account_id: int, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        existing = self.get_account(account_id, include_secrets=True)
        if not existing:
            return None

        sk_in = payload.get("access_key_secret")
        if sk_in is None or sk_in == "":
            sk_enc = self.secret_box.encrypt(existing["access_key_secret"])
        else:
            sk_enc = self.secret_box.encrypt(sk_in.strip())

        if "traffic_threshold_gb" in payload:
            raw_t = payload["traffic_threshold_gb"]
            threshold_val = float(raw_t) if raw_t not in (None, "") else None
        else:
            threshold_val = existing["traffic_threshold_gb"]

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE accounts SET
                    label = ?, enabled = ?, priority = ?,
                    access_key_id = ?, access_key_secret = ?,
                    region_id = ?, instance_id = ?,
                    traffic_threshold_gb = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    payload.get("label", existing["label"]).strip(),
                    1 if payload.get("enabled", existing["enabled"]) else 0,
                    int(payload.get("priority", existing["priority"])),
                    payload.get("access_key_id", existing["access_key_id"]).strip(),
                    sk_enc,
                    payload.get("region_id", existing["region_id"]).strip(),
                    payload.get("instance_id", existing["instance_id"]).strip(),
                    threshold_val,
                    utc_now_iso(),
                    account_id,
                ),
            )
            if "schedules" in payload and payload["schedules"] is not None:
                conn.execute("DELETE FROM account_schedules WHERE account_id = ?", (account_id,))
                for idx, sched in enumerate(payload["schedules"], start=1):
                    conn.execute(
                        """
                        INSERT INTO account_schedules (
                            account_id, name, start_time, end_time, weekdays, days_of_month, priority
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            account_id,
                            sched.get("name", "").strip(),
                            sched.get("start_time", "00:00").strip(),
                            sched.get("end_time", "24:00").strip(),
                            sched.get("weekdays", "1,2,3,4,5,6,7").strip(),
                            sched.get("days_of_month", "*").strip() or "*",
                            int(sched.get("priority", idx)),
                        ),
                    )
        return self.get_account(account_id)

    def delete_account(self, account_id: int) -> bool:
        with self._connect() as conn:
            conn.execute(
                "UPDATE rotation_groups SET manual_active_account_id = NULL WHERE manual_active_account_id = ?",
                (account_id,),
            )
            cur = conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
            return cur.rowcount > 0

    def update_account_telemetry(
        self,
        account_id: int,
        *,
        traffic_gb: Optional[float] = None,
        status: Optional[str] = None,
        stopped_mode: Optional[str] = None,
        public_ip: Optional[str] = None,
        spot_strategy: Optional[str] = None,
        error: Optional[str] = None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE accounts SET
                    last_traffic_gb = COALESCE(?, last_traffic_gb),
                    last_status = ?,
                    last_stopped_mode = ?,
                    last_public_ip = ?,
                    last_spot_strategy = ?,
                    last_error = ?,
                    last_checked_at = ?
                WHERE id = ?
                """,
                (
                    traffic_gb,
                    status,
                    stopped_mode,
                    public_ip,
                    spot_strategy,
                    error,
                    utc_now_iso(),
                    account_id,
                ),
            )

    def auto_split_group_schedules(self, group_id: int) -> Optional[Dict[str, Any]]:
        """Evenly divide 24 hours across all enabled accounts in a group."""
        group = self.get_group(group_id)
        if not group:
            return None
        enabled_accounts = [a for a in group["accounts"] if a["enabled"]]
        if not enabled_accounts:
            return group
        total_minutes = 24 * 60
        count = len(enabled_accounts)
        with self._connect() as conn:
            for idx, acc in enumerate(enabled_accounts):
                start_min = round(idx * total_minutes / count)
                end_min = round((idx + 1) * total_minutes / count)
                start_str = f"{start_min // 60:02d}:{start_min % 60:02d}"
                end_str = "24:00" if end_min >= total_minutes else f"{end_min // 60:02d}:{end_min % 60:02d}"
                conn.execute("DELETE FROM account_schedules WHERE account_id = ?", (acc["id"],))
                conn.execute(
                    """
                    INSERT INTO account_schedules (
                        account_id, name, start_time, end_time, weekdays, days_of_month, priority
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        acc["id"],
                        f"班次 {idx + 1}",
                        start_str,
                        end_str,
                        "1,2,3,4,5,6,7",
                        "*",
                        1,
                    ),
                )
            conn.execute(
                "UPDATE rotation_groups SET schedule_mode = 'time_rules', updated_at = ? WHERE id = ?",
                (utc_now_iso(), group_id),
            )
        return self.get_group(group_id)

    # ---------- Events ----------

    def record_event(
        self,
        *,
        group_id: Optional[int],
        group_name: str,
        level: str,
        event_type: str,
        summary: str,
        detail: str = "",
    ) -> None:
        retention = int(self.get_setting("event_retention_count", "2000") or 2000)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO event_logs (group_id, group_name, level, event_type, summary, detail, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (group_id, group_name, level.upper(), event_type, summary, detail, utc_now_iso()),
            )
            conn.execute(
                """
                DELETE FROM event_logs
                WHERE id NOT IN (SELECT id FROM event_logs ORDER BY id DESC LIMIT ?)
                """,
                (max(100, retention),),
            )

    def list_events(
        self,
        *,
        group_id: Optional[int] = None,
        level: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if group_id is not None:
            clauses.append("group_id = ?")
            params.append(group_id)
        if level and level.upper() != "ALL":
            clauses.append("level = ?")
            params.append(level.upper())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 500)))
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM event_logs {where} ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def clear_events(self) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM event_logs")
            return cur.rowcount

    # ---------- Legacy .env Importer ----------

    def import_legacy_env(self, group_name: str, env_text: str) -> Dict[str, Any]:
        """Parse legacy aliyun_cdt_ha.py .env format and create a rotation group + A/B accounts."""
        parsed: Dict[str, str] = {}
        for raw_line in env_text.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].lstrip()
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in {"'", '"'}:
                v = v[1:-1]
            parsed[k] = v

        required = [
            "ALIYUN_A_ACCESS_KEY_ID",
            "ALIYUN_A_ACCESS_KEY_SECRET",
            "ALIYUN_A_REGION_ID",
            "ALIYUN_A_ECS_INSTANCE_ID",
            "ALIYUN_B_ACCESS_KEY_ID",
            "ALIYUN_B_ACCESS_KEY_SECRET",
            "ALIYUN_B_REGION_ID",
            "ALIYUN_B_ECS_INSTANCE_ID",
        ]
        missing = [k for k in required if not parsed.get(k)]
        if missing:
            raise ValueError(f"缺少必填配置项：{', '.join(missing)}")

        cf_enabled = bool(
            parsed.get("CLOUDFLARE_API_TOKEN")
            and parsed.get("CLOUDFLARE_ZONE_ID")
            and parsed.get("CLOUDFLARE_RECORD_ID")
            and parsed.get("CLOUDFLARE_RECORD_NAME")
        )
        group = self.create_group(
            {
                "name": group_name.strip() or "默认轮换组",
                "enabled": True,
                "timezone": parsed.get("SCHEDULE_TIMEZONE", "Asia/Shanghai"),
                "schedule_mode": "time_rules",
                "default_traffic_threshold_gb": float(parsed.get("TRAFFIC_THRESHOLD_GB", 188)),
                "verify_timeout_seconds": int(parsed.get("VERIFY_TIMEOUT_SECONDS", 600)),
                "poll_seconds": int(parsed.get("STATE_POLL_SECONDS", 15)),
                "dns_grace_seconds": int(parsed.get("DNS_GRACE_SECONDS", 180)),
                "healthcheck_port": int(parsed.get("HEALTHCHECK_PORT", 0)),
                "healthcheck_timeout_seconds": int(parsed.get("HEALTHCHECK_TIMEOUT_SECONDS", 5)),
                "cloudflare_enabled": cf_enabled,
                "cloudflare_api_token": parsed.get("CLOUDFLARE_API_TOKEN", ""),
                "cloudflare_zone_id": parsed.get("CLOUDFLARE_ZONE_ID", ""),
                "cloudflare_record_id": parsed.get("CLOUDFLARE_RECORD_ID", ""),
                "cloudflare_record_name": parsed.get("CLOUDFLARE_RECORD_NAME", ""),
                "telegram_bot_token": parsed.get("TELEGRAM_BOT_TOKEN", ""),
                "telegram_chat_id": parsed.get("TELEGRAM_CHAT_ID", ""),
            }
        )
        self.create_account(
            group["id"],
            {
                "label": parsed.get("ALIYUN_A_LABEL", "账号A"),
                "enabled": True,
                "priority": 1,
                "access_key_id": parsed["ALIYUN_A_ACCESS_KEY_ID"],
                "access_key_secret": parsed["ALIYUN_A_ACCESS_KEY_SECRET"],
                "region_id": parsed["ALIYUN_A_REGION_ID"],
                "instance_id": parsed["ALIYUN_A_ECS_INSTANCE_ID"],
                "schedules": [
                    {
                        "name": "上午班 (AM)",
                        "start_time": "00:00",
                        "end_time": "12:00",
                        "weekdays": "1,2,3,4,5,6,7",
                        "days_of_month": "*",
                        "priority": 1,
                    }
                ],
            },
        )
        self.create_account(
            group["id"],
            {
                "label": parsed.get("ALIYUN_B_LABEL", "账号B"),
                "enabled": True,
                "priority": 2,
                "access_key_id": parsed["ALIYUN_B_ACCESS_KEY_ID"],
                "access_key_secret": parsed["ALIYUN_B_ACCESS_KEY_SECRET"],
                "region_id": parsed["ALIYUN_B_REGION_ID"],
                "instance_id": parsed["ALIYUN_B_ECS_INSTANCE_ID"],
                "schedules": [
                    {
                        "name": "下午班 (PM)",
                        "start_time": "12:00",
                        "end_time": "24:00",
                        "weekdays": "1,2,3,4,5,6,7",
                        "days_of_month": "*",
                        "priority": 1,
                    }
                ],
            },
        )
        return self.get_group(group["id"])  # type: ignore[return-value]
