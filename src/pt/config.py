"""Configuration: secrets from .env (gitignored) + parameters from config/*.yaml.

The same code runs locally and on the VPS; APP_ENV selects the settings.<env>.yaml overlay.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(os.environ.get("PT_ROOT", Path(__file__).resolve().parents[2]))


class LiveTradingForbidden(RuntimeError):
    pass


class Secrets(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["local", "live"] = "local"
    live_trading_enabled: bool = False

    db_host: str = "127.0.0.1"
    db_port: int = 3306
    db_name: str = "paper_trading"
    db_user: str = "pt_app"
    db_pass: SecretStr = SecretStr("")
    db_admin_user: str = ""
    db_admin_pass: SecretStr = SecretStr("")

    dashboard_user: str = "admin"
    dashboard_pass: SecretStr = SecretStr("")
    telegram_bot_token: SecretStr = SecretStr("")
    telegram_chat_id: str = ""

    angel_api_key: SecretStr = SecretStr("")
    angel_client_code: str = ""
    angel_pin: SecretStr = SecretStr("")
    angel_totp_secret: SecretStr = SecretStr("")

    @field_validator("live_trading_enabled")
    @classmethod
    def _no_live(cls, v: bool) -> bool:
        if v:
            raise LiveTradingForbidden(
                "LIVE_TRADING_ENABLED=true is not allowed. This build is paper-trading only and "
                "contains no order execution code."
            )
        return v

    @field_validator("db_name")
    @classmethod
    def _db_name_safe(cls, v: str) -> str:
        if not v.replace("_", "").isalnum():
            raise ValueError("DB_NAME must be alphanumeric/underscore")
        return v


class SymbolCfg(BaseModel):
    code: str
    yfinance: str
    angelone_token: str | None = None
    is_index: bool = False


class RetryCfg(BaseModel):
    attempts: int = 5
    initial_wait_s: float = 2
    max_wait_s: float = 60


class ValidationCfg(BaseModel):
    outlier_return_sigma: float = 6.0
    outlier_window: int = 60
    max_intraday_gap_minutes: int = 15
    min_intraday_completeness: float = 0.95


class IntervalCfg(BaseModel):
    lookback_days: int | None = None


class DataCfg(BaseModel):
    provider: Literal["yfinance", "angelone"] = "yfinance"
    history_years: int = Field(6, ge=5)
    intervals: dict[str, IntervalCfg]
    retry: RetryCfg = RetryCfg()
    validation: ValidationCfg = ValidationCfg()


class MarketCfg(BaseModel):
    exchange: str = "NSE"
    calendar: str = "XBOM"
    session_open: str = "09:15"
    session_close: str = "15:30"
    square_off: str = "15:15"


class AppCfg(BaseModel):
    timezone: str = "Asia/Kolkata"
    log_level: str = "INFO"
    log_dir: str = "logs"


class Settings(BaseModel):
    app: AppCfg
    market: MarketCfg
    symbols: list[SymbolCfg]
    training_symbols: list[SymbolCfg] = []
    context_symbols: list[SymbolCfg] = []
    data: DataCfg
    strategy: dict[str, Any]
    model: dict[str, Any]
    costs: dict[str, Any]
    paper: dict[str, Any] = {}

    def symbol(self, code: str) -> SymbolCfg:
        for s in self.symbols + self.training_symbols + self.context_symbols:
            if s.code == code:
                return s
        raise KeyError(code)


def _deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_yaml(name: str) -> dict:
    p = ROOT / "config" / name
    if not p.exists():
        return {}
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


@lru_cache
def get_secrets() -> Secrets:
    return Secrets()


@lru_cache
def get_settings() -> Settings:
    env = get_secrets().app_env
    return Settings.model_validate(_deep_merge(load_yaml("settings.yaml"), load_yaml(f"settings.{env}.yaml")))
