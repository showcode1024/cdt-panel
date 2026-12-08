"""Runtime configuration and directory paths for CDT Panel."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .version import DEFAULT_GITHUB_REPO

ROOT_DIR = Path(__file__).resolve().parent.parent


def load_dotenv_file(path: Path) -> None:
    """Load simple KEY=VALUE lines from .env without overriding existing env vars."""
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name, str(default)).strip()
    try:
        val = int(raw)
    except ValueError:
        return default
    return max(minimum, val)


@dataclass(frozen=True)
class RuntimeConfig:
    root_dir: Path
    data_dir: Path
    db_path: Path
    secret_key_path: Path
    log_dir: Path
    log_file: Path
    host: str
    port: int
    log_level: str
    log_max_bytes: int
    log_backup_count: int
    github_repo: str
    admin_username_env: str
    admin_password_env: str


def get_runtime_config() -> RuntimeConfig:
    load_dotenv_file(ROOT_DIR / ".env")
    data_dir_raw = os.getenv("CDT_DATA_DIR", str(ROOT_DIR / "data")).strip()
    data_dir = Path(data_dir_raw)
    if not data_dir.is_absolute():
        data_dir = (ROOT_DIR / data_dir).resolve()
    log_dir = data_dir / "logs"
    data_dir.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)

    return RuntimeConfig(
        root_dir=ROOT_DIR,
        data_dir=data_dir,
        db_path=data_dir / "cdt_panel.db",
        secret_key_path=data_dir / ".secret.key",
        log_dir=log_dir,
        log_file=log_dir / "cdt_panel.log",
        host=os.getenv("CDT_HOST", "0.0.0.0").strip() or "0.0.0.0",
        port=_env_int("CDT_PORT", 8787, minimum=1),
        log_level=(os.getenv("CDT_LOG_LEVEL", "INFO").strip() or "INFO").upper(),
        log_max_bytes=_env_int("CDT_LOG_MAX_BYTES", 10 * 1024 * 1024, minimum=64 * 1024),
        log_backup_count=_env_int("CDT_LOG_BACKUP_COUNT", 5, minimum=1),
        github_repo=os.getenv("CDT_GITHUB_REPO", DEFAULT_GITHUB_REPO).strip() or DEFAULT_GITHUB_REPO,
        admin_username_env=os.getenv("CDT_ADMIN_USERNAME", "").strip(),
        admin_password_env=os.getenv("CDT_ADMIN_PASSWORD", "").strip(),
    )
