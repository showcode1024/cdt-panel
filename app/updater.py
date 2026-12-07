"""Self-update engine backed by GitHub Releases / main branch."""

from __future__ import annotations

import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .db import Database
from .version import DEFAULT_GITHUB_REPO, __version__

LOG = logging.getLogger("cdt_panel.updater")


def _parse_semver(tag: str) -> Tuple[int, ...]:
    cleaned = (tag or "").strip().lstrip("vV")
    nums = [int(x) for x in re.findall(r"\d+", cleaned)]
    return tuple(nums) if nums else (0,)


def _is_newer_version(current: str, latest: str) -> bool:
    if not latest:
        return False
    cur = _parse_semver(current)
    lat = _parse_semver(latest)
    max_len = max(len(cur), len(lat))
    cur_padded = cur + (0,) * (max_len - len(cur))
    lat_padded = lat + (0,) * (max_len - len(lat))
    return lat_padded > cur_padded


def _github_get_json(url: str) -> Dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"CDT-Panel/{__version__}",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


class PanelUpdater:
    """Checks GitHub for new releases/commits and applies self-updates safely."""

    def __init__(self, root_dir: Path, db: Database) -> None:
        self.root_dir = root_dir
        self.db = db
        self._lock = threading.Lock()
        self._state: Dict[str, Any] = {
            "current_version": __version__,
            "latest_version": None,
            "has_update": False,
            "release_name": "",
            "release_notes": "",
            "release_url": "",
            "tarball_url": "",
            "published_at": None,
            "checked_at": None,
            "updating": False,
            "last_error": None,
            "last_update_message": "",
            "install_mode": self.detect_install_mode(),
            "can_self_update": self.detect_install_mode() in {"git", "tarball"},
        }

    def detect_install_mode(self) -> str:
        if Path("/.dockerenv").exists() or os.getenv("CDT_DOCKER") == "1":
            return "docker"
        if (self.root_dir / ".git").exists():
            return "git"
        return "tarball"

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            status = dict(self._state)
        status["github_repo"] = self.db.get_setting("github_repo", DEFAULT_GITHUB_REPO)
        status["update_channel"] = self.db.get_setting("update_channel", "release")
        status["auto_update_enabled"] = (
            self.db.get_setting("auto_update_enabled", "false").lower() == "true"
        )
        status["auto_update_check_hours"] = int(
            self.db.get_setting("auto_update_check_hours", "6") or 6
        )
        return status

    def _current_git_sha(self) -> str:
        if not (self.root_dir / ".git").exists():
            return ""
        try:
            res = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=str(self.root_dir),
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            return res.stdout.strip() if res.returncode == 0 else ""
        except Exception:
            return ""

    def check_for_updates(self) -> Dict[str, Any]:
        repo = self.db.get_setting("github_repo", DEFAULT_GITHUB_REPO).strip() or DEFAULT_GITHUB_REPO
        channel = self.db.get_setting("update_channel", "release").strip() or "release"
        now_iso = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

        latest_version: Optional[str] = None
        has_update = False
        release_name = ""
        release_notes = ""
        release_url = f"https://github.com/{repo}"
        tarball_url = ""
        published_at: Optional[str] = None
        error_msg: Optional[str] = None

        try:
            if channel == "main":
                data = _github_get_json(f"https://api.github.com/repos/{repo}/commits/main")
                remote_sha = str(data.get("sha", ""))[:7]
                local_sha = self._current_git_sha()
                latest_version = f"main@{remote_sha}" if remote_sha else None
                has_update = bool(remote_sha and local_sha and remote_sha != local_sha)
                commit_info = data.get("commit") or {}
                release_name = (commit_info.get("message") or "").splitlines()[0]
                release_notes = commit_info.get("message") or ""
                release_url = data.get("html_url") or release_url
                tarball_url = f"https://api.github.com/repos/{repo}/tarball/main"
                published_at = (commit_info.get("committer") or {}).get("date")
            else:
                try:
                    data = _github_get_json(f"https://api.github.com/repos/{repo}/releases/latest")
                    tag = str(data.get("tag_name") or "").strip()
                    latest_version = tag
                    has_update = _is_newer_version(__version__, tag)
                    release_name = str(data.get("name") or tag)
                    release_notes = str(data.get("body") or "")
                    release_url = str(data.get("html_url") or release_url)
                    tarball_url = str(data.get("tarball_url") or "")
                    published_at = data.get("published_at")
                except urllib.error.HTTPError as exc:
                    if exc.code == 404:
                        # No GitHub release published yet -> check latest commit gracefully
                        data = _github_get_json(f"https://api.github.com/repos/{repo}/commits/main")
                        remote_sha = str(data.get("sha", ""))[:7]
                        latest_version = f"v{__version__} (main@{remote_sha})"
                        has_update = False
                        release_name = "暂无正式 Release"
                        release_notes = "仓库尚未发布更高版本的 GitHub Release。"
                    else:
                        raise
        except Exception as exc:
            error_msg = str(exc)
            LOG.warning("检查 GitHub 更新失败 (%s): %s", repo, exc)

        with self._lock:
            self._state.update(
                {
                    "latest_version": latest_version,
                    "has_update": has_update,
                    "release_name": release_name,
                    "release_notes": release_notes,
                    "release_url": release_url,
                    "tarball_url": tarball_url,
                    "published_at": published_at,
                    "checked_at": now_iso,
                    "last_error": error_msg,
                }
            )
        return self.get_status()

    def apply_update(self, *, restart: bool = True) -> Dict[str, Any]:
        install_mode = self.detect_install_mode()
        if install_mode == "docker":
            return {
                "ok": False,
                "message": "当前运行在 Docker 容器内，请执行 docker compose pull && docker compose up -d 完成更新。",
            }

        with self._lock:
            if self._state["updating"]:
                return {"ok": False, "message": "已有更新任务正在执行，请稍候"}
            self._state["updating"] = True
            self._state["last_error"] = None

        try:
            info = self.check_for_updates()
            repo = info["github_repo"]
            channel = info["update_channel"]
            target_tag = info.get("latest_version") or ""
            req_before = self._read_requirements_hash()

            if install_mode == "git":
                self._update_via_git(channel=channel, target_tag=target_tag)
            else:
                tarball_url = info.get("tarball_url") or f"https://api.github.com/repos/{repo}/tarball/main"
                self._update_via_tarball(tarball_url)

            req_after = self._read_requirements_hash()
            if req_before != req_after:
                LOG.info("检测到 requirements.txt 变化，正在同步 Python 依赖...")
                subprocess.run(
                    [sys.executable, "-m", "pip", "install", "-r", str(self.root_dir / "requirements.txt")],
                    cwd=str(self.root_dir),
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=300,
                )

            msg = f"更新完成（目标版本：{target_tag or channel}），服务即将自动重启..."
            LOG.info(msg)
            self.db.record_event(
                group_id=None,
                group_name="系统更新",
                level="INFO",
                event_type="self_update",
                summary=f"CDT Panel 已更新至 {target_tag or channel}",
                detail=msg,
            )
            with self._lock:
                self._state["last_update_message"] = msg
                self._state["has_update"] = False

            if restart:
                self._schedule_restart()
            return {"ok": True, "message": msg, "restarting": restart}
        except Exception as exc:
            err = f"自动更新失败: {exc}"
            LOG.error(err)
            self.db.record_event(
                group_id=None,
                group_name="系统更新",
                level="ERROR",
                event_type="self_update_failed",
                summary="CDT Panel 自动更新失败",
                detail=str(exc),
            )
            with self._lock:
                self._state["last_error"] = str(exc)
            return {"ok": False, "message": err}
        finally:
            with self._lock:
                self._state["updating"] = False

    def _read_requirements_hash(self) -> str:
        req = self.root_dir / "requirements.txt"
        return req.read_text(encoding="utf-8") if req.exists() else ""

    def _update_via_git(self, *, channel: str, target_tag: str) -> None:
        subprocess.run(
            ["git", "fetch", "--tags", "origin"],
            cwd=str(self.root_dir),
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if channel == "release" and target_tag and not target_tag.startswith("main@") and "(" not in target_tag:
            ref = target_tag
        else:
            ref = "origin/main"
        subprocess.run(
            ["git", "reset", "--hard", ref],
            cwd=str(self.root_dir),
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def _update_via_tarball(self, tarball_url: str) -> None:
        req = urllib.request.Request(
            tarball_url,
            headers={"User-Agent": f"CDT-Panel/{__version__}"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read()

        with tempfile.TemporaryDirectory(prefix="cdt-panel-upd-") as tmp:
            tmp_path = Path(tmp)
            with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
                tar.extractall(path=tmp_path)
            extracted_dirs = [p for p in tmp_path.iterdir() if p.is_dir()]
            if not extracted_dirs:
                raise RuntimeError("更新包解压目录为空")
            src_root = extracted_dirs[0]

            # Overwrite code files only; preserve data/ and .env
            preserve = {"data", ".env", ".venv", "venv"}
            for item in src_root.iterdir():
                if item.name in preserve:
                    continue
                dest = self.root_dir / item.name
                if item.is_dir():
                    if dest.exists():
                        shutil.rmtree(dest)
                    shutil.copytree(item, dest)
                else:
                    shutil.copy2(item, dest)

    @staticmethod
    def _schedule_restart() -> None:
        def _restart() -> None:
            time.sleep(1.5)
            # Under systemd (INVOCATION_ID present), exiting cleanly lets systemd Restart=always
            # bring up the fresh process cleanly. Otherwise re-exec in place.
            if os.getenv("INVOCATION_ID"):
                os._exit(0)
            os.execv(sys.executable, [sys.executable, *sys.argv])

        threading.Thread(target=_restart, name="cdt-restart", daemon=True).start()
