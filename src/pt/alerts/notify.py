"""Free alerts: Telegram bot (if TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID are set), always also logged."""
from __future__ import annotations

import json
import logging
import urllib.parse
import urllib.request

from pt.config import get_secrets

log = logging.getLogger("pt.alerts")
LEVEL_ICON = {"info": "[INFO]", "warning": "[WARN]", "error": "[ERROR]"}


def send(title: str, body: str = "", level: str = "info") -> bool:
    text = f"{LEVEL_ICON.get(level, '')} paper-trading: {title}\n{body}".strip()[:4000]
    log.log({"info": logging.INFO, "warning": logging.WARNING}.get(level, logging.ERROR), "ALERT %s", text)
    s = get_secrets()
    token, chat = s.telegram_bot_token.get_secret_value(), s.telegram_chat_id
    if not token or not chat:
        return False
    try:
        data = urllib.parse.urlencode({"chat_id": chat, "text": text, "disable_web_page_preview": "true"}).encode()
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data)
        with urllib.request.urlopen(req, timeout=15) as r:
            return bool(json.loads(r.read()).get("ok"))
    except Exception as e:  # alerts must never crash a job
        log.warning("telegram send failed: %s", type(e).__name__)
        return False
