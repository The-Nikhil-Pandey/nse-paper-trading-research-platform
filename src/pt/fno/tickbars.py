"""Tick-derived candles for the F&O feed snapshot (fno_tick_bars.json, 1m buckets).
Mirrors the equity path: 5m bar only when all five 1m sub-buckets are complete.
"""
from __future__ import annotations

import math
from datetime import date, datetime

import pandas as pd

from pt.calendar.trading import IST, TradingCalendar, get_calendar
from pt.data.live import read_snapshot, snapshot_path

SCHEMA = "fno-observed-minutes-v1"


def valid_minutes(bars, start: float, end: float, until: float) -> dict[int, dict] | None:
    if not isinstance(bars, list) or len(bars) > (end - start) / 60:
        return None
    minute = {}
    for b in bars:
        try:
            raw = [b[k] for k in ("ts", "o", "h", "l", "c", "n")]
            if any(isinstance(v, bool) for v in raw):
                return None
            t, o, h, lo, c, n = map(float, raw)
            partial = b["partial"]
        except (KeyError, TypeError, ValueError):
            return None
        if (not all(math.isfinite(x) for x in (t, o, h, lo, c, n)) or t % 60
                or not start <= t < end or t > until or t in minute
                or min(o, h, lo, c) <= 0 or h < max(o, lo, c) or lo > min(o, h, c)
                or n < 1 or not n.is_integer() or not isinstance(partial, bool)):
            return None
        minute[int(t)] = {"o": o, "h": h, "l": lo, "c": c, "n": int(n), "partial": partial}
    return minute


def fno_bars_5m(day: date, now: datetime, cal: TradingCalendar) -> dict[str, pd.DataFrame]:
    snap = read_snapshot(snapshot_path("fno_tick_bars"))
    if (snap.get("connected") is not True or not isinstance(snap.get("bars"), dict)
            or snap.get("schema") != SCHEMA or snap.get("day") != str(day)
            or snap.get("volume_kind") != "tick_count"):
        return {}
    open_ts, close_ts = pd.Timestamp(cal.session_open(day)), pd.Timestamp(cal.session_close(day))
    try:
        observed = float(snap["observed_until"])
    except (KeyError, TypeError, ValueError):
        return {}
    if not math.isfinite(observed) or not 0 <= now.timestamp() - observed <= 15:
        return {}
    partial = snap.get("partial_minutes", [])
    if (not isinstance(partial, list) or len(partial) > (close_ts.timestamp() - open_ts.timestamp()) / 60
            or any(not isinstance(t, int) or t % 60 or not open_ts.timestamp() <= t < close_ts.timestamp()
                   for t in partial)):
        return {}
    partial = set(partial)
    cutoff = min(now.timestamp(), close_ts.timestamp(), observed)
    out = {}
    for sym, bars in snap["bars"].items():
        minute = valid_minutes(bars, open_ts.timestamp(), close_ts.timestamp(), observed)
        if minute is None:
            continue
        minute = {t: b for t, b in minute.items() if t + 60 <= cutoff and not b["partial"] and t not in partial}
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
            out[sym].attrs["session_open"] = open_ts
    return out


def opening_present(frame: pd.DataFrame, count: int) -> bool:
    if len(frame) < count or "ts" not in frame:
        return False
    first = pd.Timestamp(frame.iloc[0]["ts"])
    if first.tzinfo is None:
        return False
    start = frame.attrs.get("session_open")
    if start is None:
        start = get_calendar().session_open(first.tz_convert(IST).date())
    expected = pd.date_range(start, periods=count, freq="5min").tz_convert("UTC")
    return list(pd.to_datetime(frame["ts"].iloc[:count], utc=True)) == list(expected)


def contiguous_tail(frame: pd.DataFrame, count: int) -> bool:
    if len(frame) < count or "ts" not in frame:
        return False
    stamps = pd.to_datetime(frame["ts"].iloc[-count:], utc=True)
    return bool((stamps.diff().iloc[1:] == pd.Timedelta(minutes=5)).all())


def frame_problem(frame: pd.DataFrame, now: datetime, min_bars: int = 14) -> str | None:
    if not contiguous_tail(frame, min_bars):
        return "insufficient contiguous ATR candles"
    age = now.timestamp() - pd.Timestamp(frame.iloc[-1]["ts"]).timestamp() - 300
    if not 0 <= age < 300:
        return "stale completed candles"
    return None


def atr(frame: pd.DataFrame, period: int = 14) -> float:
    if not contiguous_tail(frame, period):
        return 0.0
    tail = frame.iloc[-period:]
    h, lo, c = tail["high"], tail["low"], tail["close"]
    tr = pd.concat([h - lo, (h - c.shift()).abs(), (lo - c.shift()).abs()], axis=1).max(axis=1)
    return float(tr.iloc[-period:].mean())
