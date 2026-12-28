from __future__ import annotations

import json
import logging
import math
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from pt.calendar.trading import TradingCalendar
from pt.config import ROOT, RetryCfg, get_settings

log = logging.getLogger(__name__)


def snapshot_path(name: str) -> Path:
    return ROOT / ".cache" / f"live_{name}.json"


def read_snapshot(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def write_snapshot(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, allow_nan=False), encoding="utf-8")
    temp.replace(path)


def completed_bars(df: pd.DataFrame, day: date, now: datetime, cal: TradingCalendar) -> pd.DataFrame:
    if df.empty:
        return df.copy()
    out = df.copy()
    out["ts"] = pd.to_datetime(out["ts"], utc=True, errors="raise")
    start, end = pd.Timestamp(cal.session_open(day)), pd.Timestamp(cal.session_close(day))
    ts = out["ts"]
    out = out[(ts >= start) & (ts + pd.Timedelta(minutes=5) <= min(pd.Timestamp(now), end))]
    if out.empty:
        return out
    if out["ts"].duplicated().any():
        raise ValueError("duplicate live candle timestamps")
    values = out[["open", "high", "low", "close", "volume"]].apply(pd.to_numeric, errors="raise")
    if not np.isfinite(values.to_numpy()).all() or (values[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError("invalid live candle price/volume")
    if ((values["volume"] < 0) | (values["high"] < values[["open", "close", "low"]].max(axis=1))
            | (values["low"] > values[["open", "close", "high"]].min(axis=1))).any():
        raise ValueError("invalid live OHLC geometry")
    if (((out["ts"] - start).dt.total_seconds() % 300) != 0).any():
        raise ValueError("unaligned live candles")
    out[values.columns] = values
    return out.sort_values("ts").reset_index(drop=True)


def bar_problem(df: pd.DataFrame, day: date, now: datetime, cal: TradingCalendar, min_bars: int = 1) -> str | None:
    if len(df) < min_bars:
        return "insufficient completed bars"
    expected = pd.date_range(cal.session_open(day), periods=len(df), freq="5min").tz_convert("UTC")
    if list(df["ts"]) != list(expected):
        return "missing opening/session candles"
    last_end = pd.Timestamp(df.iloc[-1]["ts"]) + pd.Timedelta(minutes=5)
    reference = min(pd.Timestamp(now).floor("5min"), pd.Timestamp(cal.session_close(day)))
    age = (reference - last_end).total_seconds()
    if age < 0 or age > 90:
        return "stale completed candles"
    return None


def quote_problem(snapshot: dict, symbol: str, now: datetime, max_age_s: float = 15) -> str | None:
    if snapshot.get("connected") is not True:
        return "stream disconnected/unavailable"
    quotes = snapshot.get("quotes", {})
    quote = quotes.get(symbol, {}) if isinstance(quotes, dict) else {}
    if not isinstance(quote, dict):
        return "quote missing/invalid"
    try:
        price = float(quote["price"])
        exchange_age = now.timestamp() - float(quote["exchange_ts"])
        received_age = now.timestamp() - float(quote["received_ts"])
    except (KeyError, TypeError, ValueError):
        return "quote missing/invalid"
    if not all(math.isfinite(v) for v in (price, exchange_age, received_age)) or price <= 0:
        return "quote missing/invalid"
    if not (-2 <= exchange_age <= max_age_s and 0 <= received_age <= max_age_s):
        return "quote stale/future-dated"
    return None


@lru_cache
def live_providers():
    from pt.data.angel import AngelOneProvider
    from pt.data.yfinance_provider import YFinanceProvider
    cfg = get_settings()
    retry = RetryCfg(attempts=1)
    yf = YFinanceProvider(retry, cfg.market.session_open)
    primary = (AngelOneProvider(retry, ROOT / ".cache", cfg.market.session_open)
               if cfg.data.provider == "angelone" else yf)
    return (primary, yf) if primary is not yf else (yf,)


def _tick_frames(day: date, now: datetime, cal: TradingCalendar) -> dict[str, pd.DataFrame]:
    """Today's 5m candles rebuilt from websocket 1m tick buckets (live_tick_bars.json).
    A 5m slot is used only when all five 1m sub-buckets are complete; tick count stands in
    for volume. Returns {} when the snapshot is missing/stale/disconnected."""
    snap = read_snapshot(snapshot_path("tick_bars"))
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


def _merge_tick_bars(frame: pd.DataFrame, tick: pd.DataFrame | None, day: date,
                     cal: TradingCalendar) -> pd.DataFrame:
    """Extend provider bars with tick-built buckets for any 5m slots the provider lacks.
    Contiguity enforced: extension stops at the first slot missing from the tick source."""
    if tick is None or tick.empty:
        return frame
    cursor = (frame["ts"].iloc[-1] + pd.Timedelta(minutes=5)) if len(frame) \
        else pd.Timestamp(cal.session_open(day))
    have = {r["ts"]: r for _, r in tick.iterrows()}
    extra = []
    while cursor in have:
        extra.append(have[cursor])
        cursor += pd.Timedelta(minutes=5)
    if not extra:
        return frame
    add = pd.DataFrame(extra)[["ts", "open", "high", "low", "close", "volume"]]
    return pd.concat([frame, add], ignore_index=True).sort_values("ts").reset_index(drop=True)


def today_bars(day: date, now: datetime, cal: TradingCalendar, symbols: list, path: Path | None = None,
               providers: tuple | None = None) -> tuple[dict[str, pd.DataFrame], dict]:
    path = path or snapshot_path("candles")
    state = read_snapshot(path)
    if state.get("day") != str(day) or not isinstance(state.get("symbols"), dict):
        state = {"day": str(day), "symbols": {}}
    providers = providers or live_providers()
    output, diagnostics = {}, {}
    for symbol in symbols:
        cached = state["symbols"].get(symbol.code, {})
        try:
            frame = completed_bars(pd.DataFrame(cached.get("bars", [])), day, now, cal)
            problem = bar_problem(frame, day, now, cal)
        except (ValueError, TypeError, KeyError, AttributeError):
            problem = "invalid cached candles"
        if problem is None:
            output[symbol.code] = frame
            diagnostics[symbol.code] = {"source": cached.get("source"), "cache": True,
                                        "latest_bar": frame.iloc[-1]["ts"].isoformat()}
            continue
        failures = []
        for provider in providers:
            if provider.name == "angelone" and state.get("angel_retry_after", 0) > now.timestamp():
                failures.append("angelone: cooldown")
                continue
            try:
                frame = provider.get_bars(symbol, "5m", cal.session_open(day), now)
                frame = completed_bars(frame, day, now, cal)
                problem = bar_problem(frame, day, now, cal)
                if problem:
                    failures.append(f"{provider.name}: {problem}")
                    continue
                output[symbol.code] = frame
                stored = frame[["ts", "open", "high", "low", "close", "volume"]].copy()
                stored["ts"] = stored["ts"].map(lambda x: x.isoformat())
                state["symbols"][symbol.code] = {"source": provider.name, "bars": stored.to_dict("records")}
                diagnostics[symbol.code] = {"source": provider.name, "cache": False,
                                            "latest_bar": frame.iloc[-1]["ts"].isoformat(),
                                            "fallback_reasons": failures}
                break
            except Exception as exc:
                failures.append(f"{provider.name}: {type(exc).__name__}")
                message = str(exc).lower()
                limited = any(x in message for x in ("ab1021", "access rate", "too many", "exceeding"))
                if provider.name == "angelone" and limited:
                    state["angel_retry_after"] = (now + timedelta(minutes=2)).timestamp()
        if symbol.code not in output:
            diagnostics[symbol.code] = {"blocked": failures or ["no usable live data"]}
            log.warning("live data blocked for %s: %s", symbol.code, diagnostics[symbol.code])
    tick = _tick_frames(day, now, cal)
    for symbol in symbols:
        tf = tick.get(symbol.code)
        if tf is None:
            continue
        merged = _merge_tick_bars(output.get(symbol.code, pd.DataFrame(
            columns=["ts", "open", "high", "low", "close", "volume"])), tf, day, cal)
        if len(merged) > len(output.get(symbol.code, [])):
            output[symbol.code] = merged
            d = diagnostics.setdefault(symbol.code, {})
            d["tick_bars"] = True
            d.pop("blocked", None)
            d["source"] = d.get("source") or "tick"
            d["latest_bar"] = merged.iloc[-1]["ts"].isoformat()
    write_snapshot(path, state)
    return output, diagnostics
