"""Cloudflare DNS A-record synchronization."""

from __future__ import annotations

import http.client
import json
import logging
import urllib.error
import urllib.request
from dataclasses import dataclass
from ipaddress import ip_address
from typing import Any, Dict, Optional, Tuple

LOG = logging.getLogger("cdt_panel.ddns")


@dataclass(frozen=True)
class DdnsResult:
    ok: bool
    action: str  # updated / unchanged / failed / skipped
    ip: Optional[str]
    detail: str
    dns_ttl_seconds: Optional[int] = None
    proxied: bool = False


def _http_json(
    method: str,
    url: str,
    *,
    headers: Dict[str, str],
    body: Optional[Dict[str, Any]] = None,
) -> Tuple[int, Dict[str, Any]]:
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=payload, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            status = resp.status
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        LOG.error("Cloudflare %s HTTP %s: %s", method, exc.code, raw[:300])
        raise RuntimeError(f"Cloudflare HTTP {exc.code}: {raw[:200]}") from exc
    except (urllib.error.URLError, TimeoutError, http.client.HTTPException, OSError) as exc:
        LOG.error("Cloudflare %s transport failed: %s", method, exc)
        raise RuntimeError(f"Cloudflare 网络错误: {exc}") from exc

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Cloudflare 返回非 JSON: {raw[:200]}") from exc
    return status, data


def sync_cloudflare_a_record(
    *,
    api_token: str,
    zone_id: str,
    record_id: str,
    record_name: str,
    public_ip: str,
) -> DdnsResult:
    try:
        if ip_address(public_ip).version != 4:
            return DdnsResult(False, "failed", public_ip, "Cloudflare A 记录只能写入 IPv4 地址")
    except ValueError:
        return DdnsResult(False, "failed", public_ip, "ECS 返回的公网 IP 不合法")

    if not (api_token and zone_id and record_id and record_name):
        return DdnsResult(False, "failed", public_ip, "Cloudflare 参数未填写完整")

    url = f"https://api.cloudflare.com/client/v4/zones/{zone_id}/dns_records/{record_id}"
    headers = {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json",
    }
    try:
        _, current = _http_json("GET", url, headers=headers)
        if not current.get("success"):
            return DdnsResult(False, "failed", public_ip, f"读取记录失败: {current.get('errors')}")
        record = current.get("result") or {}
        if (
            record.get("type") != "A"
            or (record.get("name") or "").strip().rstrip(".").lower()
            != record_name.strip().rstrip(".").lower()
        ):
            return DdnsResult(
                False,
                "failed",
                public_ip,
                "记录 ID 对应的类型或域名与配置不一致，已拒绝覆盖",
            )
        try:
            configured_ttl = int(record.get("ttl", 0) or 0)
        except (TypeError, ValueError):
            configured_ttl = 0
        is_proxied = bool(record.get("proxied"))
        if is_proxied:
            effective_ttl = 0
        else:
            effective_ttl = 300 if configured_ttl == 1 else configured_ttl

        if record.get("content") == public_ip:
            LOG.debug("Cloudflare %s 已是 %s", record_name, public_ip)
            return DdnsResult(
                True,
                "unchanged",
                public_ip,
                "A 记录已是当前 IP",
                effective_ttl,
                proxied=is_proxied,
            )

        payload: Dict[str, Any] = {
            "type": "A",
            "name": record_name.strip().rstrip("."),
            "content": public_ip,
        }
        if "ttl" in record:
            payload["ttl"] = record["ttl"]
        if "proxied" in record:
            payload["proxied"] = record["proxied"]

        _, updated = _http_json("PATCH", url, headers=headers, body=payload)
        if not updated.get("success") or (updated.get("result") or {}).get("content") != public_ip:
            return DdnsResult(False, "failed", public_ip, f"更新失败: {updated.get('errors')}")

        LOG.info(
            "Cloudflare DNS 已更新: %s -> %s (TTL=%ss, proxied=%s)",
            record_name,
            public_ip,
            effective_ttl,
            is_proxied,
        )
        return DdnsResult(
            True,
            "updated",
            public_ip,
            "Cloudflare A 记录已更新",
            effective_ttl,
            proxied=is_proxied,
        )
    except RuntimeError as exc:
        return DdnsResult(False, "failed", public_ip, str(exc))


def check_cloudflare_record(
    *,
    api_token: str,
    zone_id: str,
    record_id: str,
    record_name: str,
) -> Dict[str, Any]:
    """Read-only verification for panel 'Test Cloudflare' button."""
    if not (api_token and zone_id and record_id and record_name):
        return {"ok": False, "detail": "Cloudflare 参数未填写完整"}
    url = f"https://api.cloudflare.com/client/v4/zones/{zone_id}/dns_records/{record_id}"
    headers = {
        "Authorization": f"Bearer {api_token}",
        "Content-Type": "application/json",
    }
    try:
        _, current = _http_json("GET", url, headers=headers)
        if not current.get("success"):
            return {"ok": False, "detail": f"API 返回错误: {current.get('errors')}"}
        rec = current.get("result") or {}
        if (
            rec.get("type") != "A"
            or (rec.get("name") or "").strip().rstrip(".").lower()
            != record_name.strip().rstrip(".").lower()
        ):
            return {
                "ok": False,
                "detail": f"记录不匹配（实际为 {rec.get('type')} {rec.get('name')}）",
            }
        return {
            "ok": True,
            "detail": f"验证通过：当前指向 {rec.get('content')} (TTL={rec.get('ttl')})",
            "content": rec.get("content"),
            "ttl": rec.get("ttl"),
        }
    except RuntimeError as exc:
        return {"ok": False, "detail": str(exc)}
