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


def _github_get_json(url: str) -> Any:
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


def _latest_semver_tag(repo: str) -> Optional[Dict[str, Any]]:
    try:
        tags = _github_get_json(f"https://api.github.com/repos/{repo}/tags?per_page=20")
    except Exception:
        return None
    if not isinstance(tags, list):
        return None
    best_obj: Optional[Dict[str, Any]] = None
    best_ver: Tuple[int, ...] = ()
    for item in tags:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not re.fullmatch(r"v?\d+(?:\.\d+)+", name):
            continue
        ver = _parse_semver(name)
        if not best_obj or ver > best_ver:
            best_obj = item
            best_ver = ver
    return best_obj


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
                install_mode = self.detect_install_mode()
                local_sha = self._current_git_sha()
                if not local_sha and install_mode == "tarball":
                    local_sha = self.db.get_setting("updater_last_sha", "").strip()[:7]
                latest_version = f"main@{remote_sha}" if remote_sha else None
                if local_sha:
                    has_update = bool(remote_sha and remote_sha != local_sha)
                else:
                    has_update = bool(remote_sha and install_mode == "tarball")
                commit_info = data.get("commit") or {}
                release_name = (commit_info.get("message") or "").splitlines()[0]
                release_notes = commit_info.get("message") or ""
                release_url = data.get("html_url") or release_url
                tarball_url = f"https://api.github.com/repos/{repo}/tarball/main"
                published_at = (commit_info.get("committer") or {}).get("date")
            else:
                release_tag = ""
                try:
                    data = _github_get_json(f"https://api.github.com/repos/{repo}/releases/latest")
                    release_tag = str(data.get("tag_name") or "").strip()
                    latest_version = release_tag
                    has_update = _is_newer_version(__version__, release_tag)
                    release_name = str(data.get("name") or release_tag)
                    release_notes = str(data.get("body") or "")
                    release_url = str(data.get("html_url") or release_url)
                    tarball_url = str(data.get("tarball_url") or "")
                    published_at = data.get("published_at")
                except urllib.error.HTTPError as exc:
                    if exc.code != 404:
                        raise

                best_tag_obj = _latest_semver_tag(repo)
                best_tag = str(best_tag_obj.get("name") or "").strip() if best_tag_obj else ""
                if best_tag and (not release_tag or _is_newer_version(release_tag, best_tag)):
                    latest_version = best_tag
                    has_update = _is_newer_version(__version__, best_tag)
                    release_name = best_tag
                    release_notes = f"检测到新版本标签 {best_tag}"
                    release_url = f"https://github.com/{repo}/releases/tag/{best_tag}"
                    tarball_url = str(
                        (best_tag_obj or {}).get("tarball_url")
                        or f"https://api.github.com/repos/{repo}/tarball/refs/tags/{best_tag}"
                    )
                elif not release_tag:
                    # No GitHub release or semver tag published yet -> check latest commit gracefully
                    data = _github_get_json(f"https://api.github.com/repos/{repo}/commits/main")
                    remote_sha = str(data.get("sha", ""))[:7]
                    latest_version = f"v{__version__} (main@{remote_sha})"
                    has_update = False
                    release_name = "暂无正式 Release"
                    release_notes = "仓库尚未发布更高版本的 GitHub Release。"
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
            if info.get("last_error"):
                err_msg = f"检查更新失败，已中止更新: {info['last_error']}"
                LOG.error(err_msg)
                self.db.record_event(
                    group_id=None,
                    group_name="系统更新",
                    level="ERROR",
                    event_type="self_update_failed",
                    summary="CDT Panel 自动更新已中止",
                    detail=err_msg,
                )
                return {"ok": False, "message": err_msg}
            repo = info["github_repo"]
            channel = info["update_channel"]
            target_tag = info.get("latest_version") or ""
            if not info.get("has_update"):
                cur_label = f"v{__version__}"
                lat_label = target_tag or cur_label
                msg = (
                    f"当前已是最新版本（当前 {cur_label}，远端 {lat_label}），无需更新"
                    if channel == "release"
                    else f"当前已是最新提交（{lat_label}），无需更新"
                )
                LOG.info(msg)
                with self._lock:
                    self._state["last_update_message"] = msg
                    self._state["has_update"] = False
                return {"ok": True, "message": msg, "restarting": False, "up_to_date": True}
            req_before = self._read_requirements_hash()

            if install_mode == "git":
                self._update_via_git(channel=channel, target_tag=target_tag)
            else:
                tarball_url = info.get("tarball_url") or f"https://api.github.com/repos/{repo}/tarball/main"
                self._update_via_tarball(tarball_url)
                if channel == "main" and target_tag.startswith("main@"):
                    target_sha = target_tag.split("@", 1)[1].strip()
                    if target_sha:
                        self.db.set_setting("updater_last_sha", target_sha)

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
            if not _is_newer_version(__version__, target_tag):
                raise RuntimeError(f"拒绝降级或重复覆盖到 {target_tag}（当前版本 v{__version__}）")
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
            tmp_resolved = Path(tmp).resolve()
            with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
                members = tar.getmembers()
                for member in members:
                    if member.isdev() or member.isfifo():
                        raise RuntimeError(f"更新包包含不支持的特殊文件: {member.name}")
                    if member.name.startswith(("/", "\\")) or Path(member.name).is_absolute():
                        raise RuntimeError(f"更新包包含非法绝对路径: {member.name}")
                    dest_path = (tmp_resolved / member.name).resolve()
                    if not dest_path.is_relative_to(tmp_resolved):
                        raise RuntimeError(f"更新包包含越界路径: {member.name}")
                    if member.issym():
                        if member.linkname.startswith(("/", "\\")) or Path(member.linkname).is_absolute():
                            raise RuntimeError(f"更新包包含非法符号链接: {member.name} -> {member.linkname}")
                        link_target = (dest_path.parent / member.linkname).resolve()
                        if not link_target.is_relative_to(tmp_resolved):
                            raise RuntimeError(f"更新包包含越界符号链接: {member.name} -> {member.linkname}")
                    elif member.islnk():
                        if member.linkname.startswith(("/", "\\")) or Path(member.linkname).is_absolute():
                            raise RuntimeError(f"更新包包含非法硬链接: {member.name} -> {member.linkname}")
                        link_target = (tmp_resolved / member.linkname).resolve()
                        if not link_target.is_relative_to(tmp_resolved):
                            raise RuntimeError(f"更新包包含越界硬链接: {member.name} -> {member.linkname}")
                if hasattr(tarfile, "tar_filter"):
                    tar.extractall(path=tmp_resolved, members=members, filter="tar")
                else:
                    tar.extractall(path=tmp_resolved, members=members)

            extracted_dirs = [p for p in tmp_resolved.iterdir() if p.is_dir()]
            if not extracted_dirs:
                raise RuntimeError("更新包解压目录为空")
            src_root = extracted_dirs[0]

            # Overwrite code files only; preserve data/ and .env, with rollback on failure
            preserve = {"data", ".env", ".venv", "venv"}
            backup_dir = self.root_dir / f".cdt-update-backup-{os.getpid()}-{int(time.time() * 1000)}"
            backup_dir.mkdir(parents=True, exist_ok=True)
            replaced: list[Tuple[Path, Optional[Path]]] = []
            try:
                for item in src_root.iterdir():
                    if item.name in preserve or item.name.startswith(".cdt-update-backup-"):
                        continue
                    dest = self.root_dir / item.name
                    backup_path: Optional[Path] = None
                    if dest.exists() or dest.is_symlink():
                        backup_path = backup_dir / item.name
                        shutil.move(str(dest), str(backup_path))
                    replaced.append((dest, backup_path))
                    if item.is_dir() and not item.is_symlink():
                        shutil.copytree(item, dest, symlinks=True)
                    else:
                        shutil.copy2(item, dest, follow_symlinks=False)
            except Exception:
                for dest, backup_path in reversed(replaced):
                    try:
                        if dest.is_symlink() or dest.is_file():
                            dest.unlink(missing_ok=True)
                        elif dest.is_dir():
                            shutil.rmtree(dest)
                    except Exception as cleanup_exc:
                        LOG.warning("回滚清理新文件失败 (%s): %s", dest, cleanup_exc)
                    if backup_path is not None and (backup_path.exists() or backup_path.is_symlink()):
                        try:
                            shutil.move(str(backup_path), str(dest))
                        except Exception as restore_exc:
                            LOG.error("回滚恢复备份失败 (%s): %s", dest, restore_exc)
                shutil.rmtree(backup_dir, ignore_errors=True)
                raise
            else:
                shutil.rmtree(backup_dir, ignore_errors=True)

    @staticmethod
    def _schedule_restart() -> None:
        def _restart() -> None:
            time.sleep(1.5)
            # Under systemd (INVOCATION_ID present), exiting cleanly lets systemd Restart=always
            # bring up the fresh process cleanly.
            if os.getenv("INVOCATION_ID"):
                os._exit(0)
            if os.name == "nt":
                # On Windows, os.execv spawns a child while the parent still holds the port.
                # Launch a detached helper that waits briefly for this process to exit first.
                helper_code = (
                    "import subprocess, sys, time; "
                    "time.sleep(1.5); "
                    "subprocess.Popen(sys.argv[2:], cwd=sys.argv[1], close_fds=True)"
                )
                creationflags = (
                    getattr(subprocess, "DETACHED_PROCESS", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                )
                subprocess.Popen(
                    [sys.executable, "-c", helper_code, os.getcwd(), sys.executable, *sys.argv],
                    close_fds=True,
                    creationflags=creationflags,
                )
                os._exit(0)
            os.execv(sys.executable, [sys.executable, *sys.argv])

        threading.Thread(target=_restart, name="cdt-restart", daemon=True).start()
