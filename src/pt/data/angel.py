"""Angel One SmartAPI implementation of DataProvider.

Notes vs yfinance:
- Requires TOTP login (api key + client code + PIN + TOTP secret in .env).
- Access is IP-restricted: the SmartAPI app whitelist must contain the calling host's IP.
- Historical candle limits per Angel docs (approx, conservative):
    1m -> 30 d, 5m -> 100 d, 15m -> 200 d, 60m -> 400 d, 1d -> 2000 d
- Angel equity candles are returned for the traded series; corporate-action adjustment
  is verified empirically by scripts/compare_providers.py against stored bars.
- get_corporate_actions has no Angel feed; a delegate provider (yfinance) supplies it.
- Rate limit for historical API: ~3 requests/second -> self._throttle().
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from threading import Lock

import pandas as pd
import pyotp
from tenacity import Retrying, before_sleep_log, retry_if_exception_type, stop_after_attempt, wait_exponential

from pt.config import RetryCfg, SymbolCfg, get_secrets
from pt.data.base import BAR_COLUMNS, INTERVAL_MINUTES, DataProvider, empty_bars

log = logging.getLogger(__name__)

SCRIP_MASTER_URL = "https://margincalculator.angelone.in/OpenAPI_File/files/OpenAPIScripMaster.json"

_ANGEL_INTERVAL = {
    "1m": ("ONE_MINUTE", timedelta(days=29)),
    "5m": ("FIVE_MINUTE", timedelta(days=99)),
    "15m": ("FIFTEEN_MINUTE", timedelta(days=199)),
    "60m": ("ONE_HOUR", timedelta(days=399)),
    "1d": ("ONE_DAY", timedelta(days=1999)),
}

# One getCandleData call may span at most this much history (Angel silently truncates otherwise).
_MAX_SPAN = {
    "1m": timedelta(days=29),
    "5m": timedelta(days=99),
    "15m": timedelta(days=199),
    "60m": timedelta(days=399),
    "1d": timedelta(days=1999),
}

_MIN_INTERVAL_S = 0.36  # historical API: 3 req/s


class ProviderError(RuntimeError):
    pass


class AngelOneProvider(DataProvider):
    name = "angelone"

    def __init__(self, retry: RetryCfg, cache_dir: Path, session_open: str = "09:15",
                 actions_delegate: DataProvider | None = None,
                 min_interval_s: float = _MIN_INTERVAL_S):
        self._retry = retry
        self._cache_dir = cache_dir
        self._open_h, self._open_m = (int(x) for x in session_open.split(":"))
        self._actions_delegate = actions_delegate
        self._min_interval_s = min_interval_s
        self._api = None
        self._tokens: dict[str, str] | None = None
        self._lock = Lock()

    # ---- session ---------------------------------------------------------

    def _client(self):
        if self._api is not None:
            return self._api
        from SmartApi import SmartConnect

        s = get_secrets()
        if not (s.angel_api_key.get_secret_value() and s.angel_client_code
                and s.angel_pin.get_secret_value() and s.angel_totp_secret.get_secret_value()):
            raise ProviderError("ANGEL_* credentials missing in .env")
        api = SmartConnect(api_key=s.angel_api_key.get_secret_value(), timeout=10)
        totp = pyotp.TOTP(s.angel_totp_secret.get_secret_value()).now()
        resp = api.generateSession(clientCode=s.angel_client_code,
                                   password=s.angel_pin.get_secret_value(), totp=totp)
        if not resp or not resp.get("status"):
            raise ProviderError(f"Angel login failed: {resp.get('message') if isinstance(resp, dict) else resp}")
        # generateSession already calls setAccessToken/setRefreshToken/setFeedToken internally
        # (resp['data']['jwtToken'] carries a 'Bearer ' prefix - do NOT feed it back).
        self._api = api
        log.info("Angel One session established for client %s", s.angel_client_code)
        return api

    def _throttle(self):
        if self._min_interval_s <= 0:
            return
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        path = self._cache_dir / "angel_rate_limit.sqlite3"
        with self._lock, closing(sqlite3.connect(path, timeout=10)) as conn, conn:
            conn.execute("CREATE TABLE IF NOT EXISTS throttle (id INTEGER PRIMARY KEY, last_call REAL NOT NULL)")
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT last_call FROM throttle WHERE id = 1").fetchone()
            last = row[0] if row else 0
            wait = min(self._min_interval_s, max(0, last + self._min_interval_s - time.time()))
            if wait > 0:
                time.sleep(wait)
            conn.execute("INSERT INTO throttle (id, last_call) VALUES (1, ?) "
                         "ON CONFLICT(id) DO UPDATE SET last_call=excluded.last_call", (time.time(),))

    def _retrying(self) -> Retrying:
        return Retrying(stop=stop_after_attempt(self._retry.attempts),
                        wait=wait_exponential(multiplier=self._retry.initial_wait_s,
                                              max=self._retry.max_wait_s),
                        retry=retry_if_exception_type(Exception),
                        before_sleep=before_sleep_log(log, logging.WARNING), reraise=True)

    # ---- instrument tokens ------------------------------------------------

    def _scrip_master_path(self) -> Path:
        return self._cache_dir / "scrip_master.json"

    def _load_scrip_master(self) -> list[dict]:
        path = self._scrip_master_path()
        if path.exists() and time.time() - path.stat().st_mtime < 24 * 3600:
            return json.loads(path.read_text())
        import requests
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        r = requests.get(SCRIP_MASTER_URL, timeout=120)
        r.raise_for_status()
        path.write_bytes(r.content)
        return r.json()

    def _token(self, symbol: SymbolCfg) -> str:
        if symbol.angelone_token:
            return symbol.angelone_token
        if self._tokens is None:
            self._tokens = {}
            wanted = {s.code for s in _all_symbols()}
            for row in self._load_scrip_master():
                if row.get("exch_seg") == "NSE" and row.get("symbol", "").endswith("-EQ"):
                    base = row["symbol"][:-3]
                    if base in wanted:
                        self._tokens[base] = str(row["token"])
        try:
            return self._tokens[symbol.code]
        except KeyError:
            raise ProviderError(f"no Angel token found for {symbol.code}") from None

    # ---- bars -------------------------------------------------------------

    def max_lookback(self, interval: str) -> timedelta | None:
        if interval not in _ANGEL_INTERVAL:
            raise ValueError(f"unsupported interval {interval}")
        return _ANGEL_INTERVAL[interval][1]

    def _candles(self, token: str, interval: str, start: datetime, end: datetime) -> list:
        angel_interval = _ANGEL_INTERVAL[interval][0]
        out: list = []
        span = _MAX_SPAN[interval]
        api = self._client()
        lo = pd.Timestamp(start).tz_convert("Asia/Kolkata")
        hi = pd.Timestamp(end).tz_convert("Asia/Kolkata")
        while lo < hi:
            chunk_end = min(lo + span, hi)
            params = {"exchange": "NSE", "symboltoken": token, "interval": angel_interval,
                      "fromdate": lo.strftime("%Y-%m-%d %H:%M"),
                      "todate": chunk_end.strftime("%Y-%m-%d %H:%M")}
            resp = None
            for attempt in self._retrying():
                with attempt:
                    self._throttle()
                    resp = api.getCandleData(params)
                    if not (isinstance(resp, dict) and resp.get("status")):
                        raise ProviderError(f"getCandleData failed: "
                                            f"{resp.get('message') if isinstance(resp, dict) else resp}")
            if resp.get("data"):
                out.extend(resp["data"])
            lo = chunk_end
        return out

    def get_bars(self, symbol: SymbolCfg, interval: str, start: datetime, end: datetime) -> pd.DataFrame:
        limit = self.max_lookback(interval)
        earliest = datetime.now(start.tzinfo) - limit + timedelta(days=1)
        if start < earliest:
            log.info("%s %s: clamping start %s to provider limit %s", symbol.code, interval, start, earliest)
            start = earliest
        if symbol.is_index:
            raise ProviderError(f"{symbol.code}: index data not wired for Angel One yet")
        rows = self._candles(self._token(symbol), interval, start, end)
        if not rows:
            return empty_bars()
        df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume"])
        ts = pd.to_datetime(df["ts"])
        ts = ts.dt.tz_localize("Asia/Kolkata") if ts.dt.tz is None else ts.dt.tz_convert("Asia/Kolkata")
        if interval == "1d":
            ts = ts.dt.normalize() + pd.Timedelta(hours=self._open_h, minutes=self._open_m)
        df["ts"] = ts.dt.tz_convert("UTC")
        df["adj_close"] = float("nan")
        df["volume"] = df["volume"].astype("int64")
        df = df[BAR_COLUMNS]
        lo_utc, hi_utc = pd.Timestamp(start).tz_convert("UTC"), pd.Timestamp(end).tz_convert("UTC")
        df = df[(df["ts"] >= lo_utc) & (df["ts"] < hi_utc)].sort_values("ts").reset_index(drop=True)
        if not df.empty:
            df = self._apply_adjustments(df, symbol)
        return df

    # ---- corporate-action adjustment -------------------------------------
    # Angel returns UNADJUSTED prices (their FAQ confirms). To keep stored bars on the
    # same convention as yfinance (split/bonus-adjusted OHLCV; split+dividend adj_close),
    # we back-adjust using the delegate provider's corporate actions feed.

    def _actions(self, symbol: SymbolCfg) -> pd.DataFrame:
        if not hasattr(self, "_actions_cache"):
            self._actions_cache = {}
        if symbol.code not in self._actions_cache:
            self._actions_cache[symbol.code] = self.get_corporate_actions(symbol)
        return self._actions_cache[symbol.code]

    def _apply_adjustments(self, df: pd.DataFrame, symbol: SymbolCfg) -> pd.DataFrame:
        acts = self._actions(symbol)
        if acts.empty:
            df["adj_close"] = df["close"]
            return df
        bar_date = df["ts"].dt.tz_convert("Asia/Kolkata").dt.date
        # raw close of each session, for dividend-factor denominators
        day_close = df.groupby(bar_date)["close"].last()
        session_dates = sorted(day_close.index)

        price_f = pd.Series(1.0, index=df.index)
        vol_f = pd.Series(1.0, index=df.index)
        div_f = pd.Series(1.0, index=df.index)
        for _, a in acts.iterrows():
            ex = a["ex_date"]
            before = bar_date < ex
            if a["action_type"] == "split" and a["value"]:
                price_f[before] /= a["value"]
                vol_f[before] *= a["value"]
            elif a["action_type"] == "dividend" and a["value"]:
                prev = max((d for d in session_dates if d < ex), default=None)
                base = float(day_close[prev]) if prev is not None else None
                if base:
                    div_f[before] *= 1.0 - float(a["value"]) / float(base)
        for col in ("open", "high", "low", "close"):
            df[col] = df[col] * price_f
        df["volume"] = (df["volume"] * vol_f).astype("int64")
        df["adj_close"] = df["close"] * div_f
        return df

    def get_corporate_actions(self, symbol: SymbolCfg) -> pd.DataFrame:
        if self._actions_delegate is None:
            return pd.DataFrame(columns=["ex_date", "action_type", "value"])
        return self._actions_delegate.get_corporate_actions(symbol)


def _all_symbols() -> list[SymbolCfg]:
    from pt.config import get_settings
    cfg = get_settings()
    return cfg.symbols + cfg.training_symbols + cfg.context_symbols


__all__ = ["AngelOneProvider", "ProviderError", "INTERVAL_MINUTES", "BAR_COLUMNS"]
