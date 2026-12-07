"""Telegram notification helper with HTML formatting and plain-text fallback."""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

LOG = logging.getLogger("cdt_panel.telegram")


def _post_telegram(bot_token: str, payload: dict) -> tuple[int, dict]:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    body = urllib.parse.urlencode(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read().decode("utf-8")
        return resp.status, json.loads(raw)


def send_telegram_message(
    bot_token: str,
    chat_id: str,
    text: str,
    *,
    parse_mode: Optional[str] = "HTML",
) -> bool:
    if not bot_token or not chat_id:
        LOG.debug("Telegram 未配置，跳过发送")
        return False

    payload = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": "true",
    }
    if parse_mode:
        payload["parse_mode"] = parse_mode

    try:
        status, data = _post_telegram(bot_token, payload)
        if status == 200 and data.get("ok"):
            LOG.info("Telegram 通知发送成功")
            return True
        LOG.error("Telegram 发送失败: %s", str(data)[:200])
        return False
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        # If custom template contains invalid HTML tags, retry once as plain text so alerts aren't lost.
        if exc.code == 400 and parse_mode:
            LOG.warning("Telegram HTML 解析失败，降级纯文本重试: %s", raw[:160])
            payload.pop("parse_mode", None)
            try:
                status, data = _post_telegram(bot_token, payload)
                if status == 200 and data.get("ok"):
                    LOG.info("Telegram 通知降级纯文本发送成功")
                    return True
            except Exception as retry_exc:
                LOG.error("Telegram 降级发送失败: %s", type(retry_exc).__name__)
                return False
        # Never log request URL because it contains the bot token.
        LOG.error("Telegram HTTP %s: %s", exc.code, raw[:200])
        return False
    except Exception as exc:
        LOG.error("Telegram 发送异常: %s", type(exc).__name__)
        return False
