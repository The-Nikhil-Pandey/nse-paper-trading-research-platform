"""yfinance implementation of DataProvider (free, unofficial, best-effort)."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

import pandas as pd
import yfinance as yf
from tenacity import Retrying, before_sleep_log, retry_if_exception_type, stop_after_attempt, wait_exponential

from pt.config import RetryCfg, SymbolCfg
from pt.data.base import BAR_COLUMNS, DataProvider, empty_bars

log = logging.getLogger(__name__)

# yfinance hard limits (as of 2026): 5m -> 60 days, 60m -> 730 days, 1d -> unlimited
_LIMITS = {"1m": timedelta(days=7), "5m": timedelta(days=60), "15m": timedelta(days=60),
           "60m": timedelta(days=730), "1d": None}


class ProviderError(RuntimeError):
    pass


class YFinanceProvider(DataProvider):
    name = "yfinance"

    def __init__(self, retry: RetryCfg, session_open: str = "09:15"):
        self._retry = retry
        self._open_h, self._open_m = (int(x) for x in session_open.split(":"))

    def max_lookback(self, interval: str) -> timedelta | None:
        if interval not in _LIMITS:
            raise ValueError(f"unsupported interval {interval}")
        return _LIMITS[interval]

    def _retrying(self) -> Retrying:
        return Retrying(stop=stop_after_attempt(self._retry.attempts),
                        wait=wait_exponential(multiplier=self._retry.initial_wait_s, max=self._retry.max_wait_s),
                        retry=retry_if_exception_type(Exception), before_sleep=before_sleep_log(log, logging.WARNING),
                        reraise=True)

    def _history(self, ticker: str, **kw) -> pd.DataFrame:
        for attempt in self._retrying():
            with attempt:
                df = yf.Ticker(ticker).history(auto_adjust=False, actions=False, raise_errors=True, timeout=10, **kw)
                if df is None:
                    raise ProviderError(f"yfinance returned None for {ticker}")
                return df
        raise ProviderError("unreachable")

    def get_bars(self, symbol: SymbolCfg, interval: str, start: datetime, end: datetime) -> pd.DataFrame:
        limit = self.max_lookback(interval)
        if limit is not None:
            earliest = datetime.now(start.tzinfo) - limit + timedelta(days=1)
            if start < earliest:
                log.info("%s %s: clamping start %s to provider limit %s", symbol.code, interval, start, earliest)
                start = earliest
        if interval == "1d":
            raw = self._history(symbol.yfinance, start=start.date(), end=(end + timedelta(days=1)).date(),
                                interval="1d")
        else:
            raw = self._history(symbol.yfinance, start=start, end=end, interval=interval)
        if raw.empty:
            return empty_bars()
        df = raw.rename(columns={"Open": "open", "High": "high", "Low": "low", "Close": "close",
                                 "Adj Close": "adj_close", "Volume": "volume"})
        if "adj_close" not in df:
            df["adj_close"] = float("nan")
        idx = df.index
        if idx.tz is None:
            idx = idx.tz_localize("Asia/Kolkata")
        idx = idx.tz_convert("Asia/Kolkata")
        if interval == "1d":
            # daily bars arrive stamped at midnight IST; re-stamp at session open
            idx = idx.normalize() + pd.Timedelta(hours=self._open_h, minutes=self._open_m)
        df.index = idx.tz_convert("UTC")
        df = df.reset_index(names="ts")[BAR_COLUMNS]
        df["volume"] = df["volume"].fillna(0).astype("int64")
        df = df[(df["ts"] >= pd.Timestamp(start).tz_convert("UTC")) & (df["ts"] < pd.Timestamp(end).tz_convert("UTC"))]
        return df.sort_values("ts").reset_index(drop=True)

    def get_corporate_actions(self, symbol: SymbolCfg) -> pd.DataFrame:
        for attempt in self._retrying():
            with attempt:
                acts = yf.Ticker(symbol.yfinance).actions
        rows = []
        if acts is not None and not acts.empty:
            for ts, r in acts.iterrows():
                d = pd.Timestamp(ts).tz_convert("Asia/Kolkata").date() if pd.Timestamp(ts).tzinfo else ts.date()
                if r.get("Dividends", 0):
                    rows.append({"ex_date": d, "action_type": "dividend", "value": float(r["Dividends"])})
                if r.get("Stock Splits", 0):
                    rows.append({"ex_date": d, "action_type": "split", "value": float(r["Stock Splits"])})
        return pd.DataFrame(rows, columns=["ex_date", "action_type", "value"])
