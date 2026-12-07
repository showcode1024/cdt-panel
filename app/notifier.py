"""Telegram notification helper."""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request

LOG = logging.getLogger("cdt_panel.telegram")


def send_telegram_message(bot_token: str, chat_id: str, text: str) -> bool:
    if not bot_token or not chat_id:
        LOG.debug("Telegram 未配置，跳过发送")
        return False

    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    body = urllib.parse.urlencode(
        {
            "chat_id": chat_id,
            "text": text,
            "disable_web_page_preview": "true",
        }
    ).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8")
            data = json.loads(raw)
        if resp.status != 200 or not data.get("ok"):
            LOG.error("Telegram 发送失败: %s", str(data)[:200])
            return False
        LOG.info("Telegram 通知发送成功")
        return True
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        # Never log request URL because it contains the bot token.
        LOG.error("Telegram HTTP %s: %s", exc.code, raw[:200])
        return False
    except Exception as exc:
        LOG.error("Telegram 发送异常: %s", type(exc).__name__)
        return False
