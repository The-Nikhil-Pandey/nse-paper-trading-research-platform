"""DataProvider interface. Nothing outside `pt.data` may import yfinance / SmartAPI directly.

Price convention (documented in README "Prices and corporate actions"):
  open/high/low/close : split- and bonus-adjusted, NOT dividend-adjusted. Used for pivots and trade simulation.
  adj_close           : split + dividend adjusted. Used only for return/momentum features.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta

import pandas as pd

from pt.config import SymbolCfg

BAR_COLUMNS = ["ts", "open", "high", "low", "close", "adj_close", "volume"]
INTERVAL_MINUTES = {"1m": 1, "5m": 5, "15m": 15, "60m": 60, "1d": 375}


@dataclass(frozen=True)
class Tick:
    symbol: str
    ts: datetime
    ltp: float
    volume: int | None = None


class DataProvider(ABC):
    """Return bars as a DataFrame with BAR_COLUMNS:
    - ts: tz-aware UTC bar START time (daily bars: session open 09:15 IST)
    - only COMPLETED bars (a bar still forming at call time must not be returned)
    - sorted ascending, may contain provider quirks; validation happens in pt.data.validation
    """

    name: str

    @abstractmethod
    def max_lookback(self, interval: str) -> timedelta | None:
        """Maximum history available for an interval (None = unlimited)."""

    @abstractmethod
    def get_bars(self, symbol: SymbolCfg, interval: str, start: datetime, end: datetime) -> pd.DataFrame:
        """Bars with start in [start, end)."""

    @abstractmethod
    def get_corporate_actions(self, symbol: SymbolCfg) -> pd.DataFrame:
        """Columns: ex_date (date), action_type ('dividend'|'split'), value (float)."""

    def stream_ticks(self, symbols: list[SymbolCfg], on_tick: Callable[[Tick], None]) -> Iterator[None]:
        """Live ticks (Angel One websocket in Phase 6). Not available for every provider."""
        raise NotImplementedError(f"{self.name} does not support live ticks")


def empty_bars() -> pd.DataFrame:
    return pd.DataFrame({c: pd.Series(dtype="float64") for c in BAR_COLUMNS}).astype(
        {"ts": "datetime64[ns, UTC]", "volume": "int64"})
