"""Bar helpers shared by ingestion and (later) feature building."""
from __future__ import annotations

from datetime import datetime, timedelta

import pandas as pd

from pt.calendar.trading import IST, TradingCalendar
from pt.data.base import INTERVAL_MINUTES

DAILY_SETTLE_BUFFER = timedelta(minutes=30)  # daily close can be revised by the closing auction


def bar_end(ts: pd.Timestamp, interval: str, cal: TradingCalendar) -> pd.Timestamp:
    d = ts.tz_convert(IST).date()
    close = pd.Timestamp(cal.session_close(d))
    if interval == "1d":
        return close + DAILY_SETTLE_BUFFER
    return min(ts + pd.Timedelta(minutes=INTERVAL_MINUTES[interval]), close)


def drop_incomplete(df: pd.DataFrame, interval: str, now: datetime, cal: TradingCalendar) -> tuple[pd.DataFrame, int]:
    """Remove bars that are still forming at `now`. Storing a partial bar would leak a wrong value into history."""
    if df.empty:
        return df, 0
    now_ts = pd.Timestamp(now).tz_convert("UTC")
    ends = df["ts"].map(lambda t: bar_end(t, interval, cal))
    keep = ends <= now_ts
    return df[keep].reset_index(drop=True), int((~keep).sum())
