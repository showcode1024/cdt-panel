"""Fixed, bounded, rotating logging subsystem for CDT Panel.

Fixes the legacy script issues:
  1. Never dumps multi-kilobyte raw Aliyun DescribeInstances JSON at INFO level.
  2. Uses RotatingFileHandler with strict size & backup caps (default 10MB x 5).
  3. Eliminates duplicate file + cron stdout log doubling.
  4. Provides thread-safe tailing, disk usage stats, and safe log truncation for the panel UI.
"""

from __future__ import annotations

import logging
import os
import re
import threading
from collections import deque
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional

from .config import RuntimeConfig

_LOG_LINE_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) \[(DEBUG|INFO|WARNING|ERROR|CRITICAL)\] ([^:]+): (.*)$"
)


class RingBufferHandler(logging.Handler):
    """Keeps recent formatted log entries in memory for instant UI viewing."""

    def __init__(self, maxlen: int = 1000) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self._records: Deque[Dict[str, Any]] = deque(maxlen=maxlen)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            entry = {
                "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).astimezone().isoformat(timespec="seconds"),
                "level": record.levelname,
                "logger": record.name,
                "message": record.getMessage(),
            }
            if record.exc_info:
                entry["message"] += "\n" + self.formatException(record.exc_info)
            with self._lock:
                self._records.append(entry)
        except Exception:
            self.handleError(record)

    def query(
        self,
        *,
        level: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 200,
    ) -> List[Dict[str, Any]]:
        lvl = level.upper() if level and level.upper() != "ALL" else None
        needle = search.lower().strip() if search else None
        with self._lock:
            items = list(self._records)
        if lvl:
            items = [item for item in items if item["level"] == lvl]
        if needle:
            items = [
                item
                for item in items
                if needle in item["message"].lower() or needle in item["logger"].lower()
            ]
        return items[-max(1, min(limit, 1000)) :]

    def has_entries(self) -> bool:
        with self._lock:
            return bool(self._records)

    def clear(self) -> None:
        with self._lock:
            self._records.clear()


_RING_HANDLER: Optional[RingBufferHandler] = None
_FILE_HANDLER: Optional[RotatingFileHandler] = None
_LOG_DIR: Optional[Path] = None
_LOG_FILE: Optional[Path] = None
_LOG_LOCK = threading.Lock()


def setup_logging(runtime: RuntimeConfig) -> RingBufferHandler:
    """Configure root logger with bounded rotating file + concise stdout + memory ring."""
    global _RING_HANDLER, _FILE_HANDLER, _LOG_DIR, _LOG_FILE

    with _LOG_LOCK:
        _LOG_DIR = runtime.log_dir
        _LOG_FILE = runtime.log_file
        runtime.log_dir.mkdir(parents=True, exist_ok=True)

        level = getattr(logging, runtime.log_level, logging.INFO)
        formatter = logging.Formatter(
            fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

        file_handler = RotatingFileHandler(
            filename=str(runtime.log_file),
            maxBytes=runtime.log_max_bytes,
            backupCount=runtime.log_backup_count,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        file_handler.setLevel(level)

        ring_handler = RingBufferHandler(maxlen=1500)
        ring_handler.setLevel(level)

        handlers: List[logging.Handler] = [file_handler, ring_handler]
        if os.getenv("CDT_LOG_CONSOLE", "1").strip() != "0":
            console_handler = logging.StreamHandler()
            console_handler.setFormatter(formatter)
            console_handler.setLevel(level)
            handlers.append(console_handler)

        logging.basicConfig(level=level, handlers=handlers, force=True)

        # Quiet down noisy third-party loggers so access logs don't bloat disk.
        logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
        logging.getLogger("urllib3").setLevel(logging.WARNING)
        logging.getLogger("aliyunsdkcore").setLevel(logging.WARNING)

        _FILE_HANDLER = file_handler
        _RING_HANDLER = ring_handler
        return ring_handler


def get_ring_handler() -> Optional[RingBufferHandler]:
    return _RING_HANDLER


def tail_log_file(
    *,
    level: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = 200,
) -> List[Dict[str, Any]]:
    """Return recent logs from ring buffer, falling back to file tail after restart."""
    if _RING_HANDLER is not None and _RING_HANDLER.has_entries():
        records = _RING_HANDLER.query(level=level, search=search, limit=limit)
        if records or not _LOG_FILE or not _LOG_FILE.exists():
            return records

    if not _LOG_FILE or not _LOG_FILE.exists():
        return []

    lvl = level.upper() if level and level.upper() != "ALL" else None
    needle = search.lower().strip() if search else None
    try:
        with _LOG_FILE.open("rb") as fh:
            # Read at most last 256KB for fast tailing without splitting UTF-8 or lines.
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            if size > 256 * 1024:
                fh.seek(size - 256 * 1024)
                fh.readline()
            else:
                fh.seek(0)
            lines = fh.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []

    entries: List[Dict[str, Any]] = []
    for line in lines:
        match = _LOG_LINE_RE.match(line)
        if match:
            entries.append(
                {
                    "ts": match.group(1),
                    "level": match.group(2),
                    "logger": match.group(3),
                    "message": match.group(4),
                }
            )
        elif entries:
            entries[-1]["message"] += "\n" + line

    if lvl:
        entries = [item for item in entries if item["level"] == lvl]
    if needle:
        entries = [
            item
            for item in entries
            if needle in item["message"].lower() or needle in item["logger"].lower()
        ]
    return entries[-max(1, min(limit, 1000)) :]


def get_log_stats() -> Dict[str, Any]:
    """Compute current log files and total disk usage in bytes."""
    if not _LOG_DIR or not _LOG_DIR.exists():
        return {"files": [], "total_bytes": 0, "max_bytes_per_file": 0, "backup_count": 0}

    files: List[Dict[str, Any]] = []
    total_bytes = 0
    for path in sorted(_LOG_DIR.glob("cdt_panel.log*")):
        try:
            stat = path.stat()
            files.append(
                {
                    "name": path.name,
                    "size_bytes": stat.st_size,
                    "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
                    .astimezone()
                    .isoformat(timespec="seconds"),
                }
            )
            total_bytes += stat.st_size
        except OSError:
            continue

    return {
        "files": files,
        "total_bytes": total_bytes,
        "max_bytes_per_file": _FILE_HANDLER.maxBytes if _FILE_HANDLER else 0,
        "backup_count": _FILE_HANDLER.backupCount if _FILE_HANDLER else 0,
    }


def clear_logs() -> int:
    """Safely truncate active log file, delete rotated backups, and clear memory buffer."""
    removed_bytes = 0
    with _LOG_LOCK:
        if _RING_HANDLER is not None:
            _RING_HANDLER.clear()
        if _LOG_DIR and _LOG_DIR.exists():
            for path in list(_LOG_DIR.glob("cdt_panel.log.*")):
                try:
                    removed_bytes += path.stat().st_size
                    path.unlink(missing_ok=True)
                except OSError:
                    continue
        if _FILE_HANDLER is not None and _LOG_FILE is not None:
            _FILE_HANDLER.acquire()
            try:
                if _LOG_FILE.exists():
                    removed_bytes += _LOG_FILE.stat().st_size
                if _FILE_HANDLER.stream:
                    _FILE_HANDLER.stream.close()
                    _FILE_HANDLER.stream = None
                _LOG_FILE.write_text("", encoding="utf-8")
                _FILE_HANDLER.stream = _FILE_HANDLER._open()
            finally:
                _FILE_HANDLER.release()
    logging.getLogger("cdt_panel.logs").info("Logs cleared via panel UI")
    return removed_bytes


def get_active_log_file() -> Optional[Path]:
    return _LOG_FILE
