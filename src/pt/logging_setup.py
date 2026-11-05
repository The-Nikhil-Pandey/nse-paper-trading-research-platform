"""Structured (JSON-lines) logging with secret redaction and size-based rotation."""
from __future__ import annotations

import json
import logging
import logging.handlers
import sys
from datetime import UTC, datetime
from pathlib import Path

from pt.config import ROOT, get_secrets, get_settings

_configured = False


class _RedactFilter(logging.Filter):
    def __init__(self) -> None:
        super().__init__()
        s = get_secrets()
        vals = [s.db_pass, s.db_admin_pass, s.dashboard_pass, s.telegram_bot_token,
                s.angel_api_key, s.angel_pin, s.angel_totp_secret]
        self._secrets = [v.get_secret_value() for v in vals if v.get_secret_value()]

    def filter(self, record: logging.LogRecord) -> bool:
        if self._secrets:
            msg = record.getMessage()
            for sec in self._secrets:
                msg = msg.replace(sec, "***")
            record.msg, record.args = msg, None
        return True


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        d = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if extra := getattr(record, "ctx", None):
            d.update(extra)
        if record.exc_info:
            d["exc"] = self.formatException(record.exc_info)
        return json.dumps(d, default=str)


def setup_logging(name: str = "pt") -> None:
    global _configured
    if _configured:
        return
    cfg = get_settings().app
    log_dir = Path(cfg.log_dir)
    if not log_dir.is_absolute():
        log_dir = ROOT / log_dir
    log_dir.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    root.setLevel(cfg.log_level)
    redact = _RedactFilter()

    fh = logging.handlers.RotatingFileHandler(log_dir / f"{name}.jsonl", maxBytes=10_000_000, backupCount=10,
                                              encoding="utf-8")
    fh.setFormatter(_JsonFormatter())
    fh.addFilter(redact)
    ch = logging.StreamHandler(sys.stderr)
    ch.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    ch.addFilter(redact)
    root.addHandler(fh)
    root.addHandler(ch)
    for noisy in ("yfinance", "urllib3", "peewee", "sqlalchemy.engine"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _configured = True


def log_ctx(logger: logging.Logger, level: int, msg: str, **ctx) -> None:
    logger.log(level, msg, extra={"ctx": ctx})
