"""Provider selection by config (`data.provider`). Switching providers is a config change only."""
from __future__ import annotations

from functools import lru_cache

from pt.config import get_settings
from pt.data.base import DataProvider


@lru_cache
def get_provider(name: str | None = None) -> DataProvider:
    cfg = get_settings()
    name = name or cfg.data.provider
    if name == "yfinance":
        from pt.data.yfinance_provider import YFinanceProvider
        return YFinanceProvider(cfg.data.retry, cfg.market.session_open)
    if name == "angelone":
        from pt.config import ROOT
        from pt.data.angel import AngelOneProvider
        from pt.data.yfinance_provider import YFinanceProvider
        yf_delegate = YFinanceProvider(cfg.data.retry, cfg.market.session_open)
        return AngelOneProvider(cfg.data.retry, ROOT / ".cache", cfg.market.session_open,
                                actions_delegate=yf_delegate)
    raise ValueError(f"unknown data provider {name!r}")
