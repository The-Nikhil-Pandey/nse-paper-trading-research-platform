"""Tick-derived candles for the F&O feed snapshot (fno_tick_bars.json, 1m buckets).
Mirrors the equity path: 5m bar only when all five 1m sub-buckets are complete.
"""
from __future__ import annotations

import math
from datetime import date, datetime

import pandas as pd

from pt.calendar.trading import TradingCalendar
from pt.data.live import read_snapshot, snapshot_path


def fno_bars_5m(day: date, now: datetime, cal: TradingCalendar) -> dict[str, pd.DataFrame]:
    snap = read_snapshot(snapshot_path("fno_tick_bars"))
    if snap.get("connected") is not True or not isinstance(snap.get("bars"), dict):
        return {}
    open_ts, close_ts = pd.Timestamp(cal.session_open(day)), pd.Timestamp(cal.session_close(day))
    cutoff = min(pd.Timestamp(now), close_ts).timestamp()
    out = {}
    for sym, bars in snap["bars"].items():
        minute: dict[int, dict] = {}
        for b in bars:
            try:
                t = int(float(b["ts"]))
                o, h, lo, c, n = (float(b[k]) for k in ("o", "h", "l", "c", "n"))
            except (KeyError, TypeError, ValueError):
                continue
            if t % 60 or t < open_ts.timestamp() or t + 60 > cutoff or not all(
                    math.isfinite(x) and x > 0 for x in (o, h, lo, c)):
                continue
            minute[t] = {"o": o, "h": h, "l": lo, "c": c, "n": max(int(n), 0)}
        rows = []
        slot = int(open_ts.timestamp())
        while slot + 300 <= cutoff:
            parts = [minute.get(slot + 60 * i) for i in range(5)]
            if all(parts):
                rows.append({"ts": pd.Timestamp(slot, unit="s", tz="UTC"),
                             "open": parts[0]["o"], "high": max(p["h"] for p in parts),
                             "low": min(p["l"] for p in parts), "close": parts[-1]["c"],
                             "volume": sum(p["n"] for p in parts)})
            slot += 300
        if rows:
            out[sym] = pd.DataFrame(rows).sort_values("ts").reset_index(drop=True)
    return out


def atr(frame: pd.DataFrame, period: int = 14) -> float:
    if len(frame) < period:
        return 0.0
    h, lo, c = frame["high"], frame["low"], frame["close"]
    tr = pd.concat([h - lo, (h - c.shift()).abs(), (lo - c.shift()).abs()], axis=1).max(axis=1)
    return float(tr.iloc[-period:].mean())
