"""Clean daily series used by features and pivots.

Rules (all deterministic, all flagged via the `source` column):
- Only exchange trading days (Muhurat / provider bars on holidays are excluded).
- Provider "placeholder" bars (O=H=L=C and volume 0) are treated as missing.
- A missing trading day is rebuilt from intraday bars (5m preferred, then 60m) when that day's
  intraday coverage is complete enough. Its adj_close uses the previous day's adj/close ratio.
- Days that cannot be rebuilt stay missing (pivots for the next day are then not computed).
"""
from __future__ import annotations

import pandas as pd

from pt.calendar.trading import IST, TradingCalendar
from pt.data.validation import expected_intraday_bars

DAILY_COLS = ["open", "high", "low", "close", "adj_close", "volume", "source"]


def _with_date(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["trade_date"] = df["ts"].dt.tz_convert(IST).dt.date
    return df


def aggregate_intraday(bars: pd.DataFrame) -> pd.DataFrame:
    b = _with_date(bars).sort_values("ts")
    g = b.groupby("trade_date")
    out = pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(), "low": g["low"].min(),
                        "close": g["close"].last(), "volume": g["volume"].sum(), "n_bars": g.size()})
    return out


def build_daily(d1: pd.DataFrame, intraday: dict[str, pd.DataFrame], cal: TradingCalendar,
                min_completeness: float = 0.9) -> pd.DataFrame:
    d = _with_date(d1)
    d = d[d["trade_date"].map(cal.is_trading_day)]
    placeholder = (d["open"] == d["high"]) & (d["high"] == d["low"]) & (d["low"] == d["close"]) & (d["volume"] <= 0)
    d = d[~placeholder].set_index("trade_date")[["open", "high", "low", "close", "adj_close", "volume"]]
    d["source"] = "1d"
    if d.empty:
        return pd.DataFrame(columns=DAILY_COLS)

    last_day = d.index.max()
    for iv in ("5m", "60m"):
        bars = intraday.get(iv)
        if bars is not None and not bars.empty:
            last_day = max(last_day, bars["ts"].max().tz_convert(IST).date())
    wanted = cal.trading_days(d.index.min(), last_day)
    missing = [x for x in wanted if x not in d.index]
    rebuilt = []
    for iv in ("5m", "60m"):
        bars = intraday.get(iv)
        if not missing or bars is None or bars.empty:
            continue
        agg = aggregate_intraday(bars)
        need = expected_intraday_bars(iv, cal) * min_completeness
        for day in list(missing):
            if day in agg.index and agg.at[day, "n_bars"] >= need:
                r = agg.loc[day]
                rebuilt.append({"trade_date": day, "open": r["open"], "high": r["high"], "low": r["low"],
                                "close": r["close"], "adj_close": float("nan"), "volume": int(r["volume"]),
                                "source": f"agg_{iv}"})
                missing.remove(day)
    if rebuilt:
        d = pd.concat([d, pd.DataFrame(rebuilt).set_index("trade_date")]).sort_index()
        ratio = (d["adj_close"] / d["close"]).ffill()
        d["adj_close"] = d["adj_close"].fillna(d["close"] * ratio)
    d["adj_close"] = d["adj_close"].fillna(d["close"])    # no corporate actions: adj == close
    d.index.name = "trade_date"
    return d.sort_index()[DAILY_COLS]


def load_daily(symbol: str) -> pd.DataFrame:
    from pt.calendar.trading import get_calendar
    from pt.data.ingest import load_bars
    return build_daily(load_bars(symbol, "1d"), {"5m": load_bars(symbol, "5m"), "60m": load_bars(symbol, "60m")},
                       get_calendar())
