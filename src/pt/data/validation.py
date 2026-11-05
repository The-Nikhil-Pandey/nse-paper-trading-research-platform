"""Data validation. Pure functions: (bars, context) -> (bars_to_store, issues).

Policy:
  error   -> row is NOT stored (NaN, non-positive price, badly inconsistent OHLC). Full row kept in the issue.
  warning -> row stored but flagged (duplicates, zero volume, outliers, gaps, bars on non-trading days).
  info    -> explanatory (e.g. an outlier that coincides with a known split).
Nothing is silently dropped: every rejected or suspicious row produces an issue record.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime

import numpy as np
import pandas as pd

from pt.calendar.trading import IST, TradingCalendar
from pt.config import ValidationCfg
from pt.data.base import INTERVAL_MINUTES

PRICE_COLS = ["open", "high", "low", "close"]
OHLC_REL_TOL = 0.005  # inconsistencies below 0.5% are warnings (provider rounding), above are errors


@dataclass
class Issue:
    check: str
    severity: str
    ts: datetime | None = None
    details: dict = field(default_factory=dict)


def _ts(x) -> datetime:
    return pd.Timestamp(x).tz_convert("UTC").to_pydatetime()


def expected_intraday_bars(interval: str, cal: TradingCalendar) -> int:
    session_min = (cal.close_t.hour * 60 + cal.close_t.minute) - (cal.open_t.hour * 60 + cal.open_t.minute)
    return -(-session_min // INTERVAL_MINUTES[interval])  # ceil


def validate_bars(df: pd.DataFrame, interval: str, cal: TradingCalendar, cfg: ValidationCfg,
                  split_dates: set[date] | None = None,
                  expected_range: tuple[date, date] | None = None,
                  check_volume: bool = True) -> tuple[pd.DataFrame, list[Issue]]:
    issues: list[Issue] = []
    if df.empty:
        issues.append(Issue("empty_response", "warning", details={"interval": interval}))
        return df, issues
    df = df.sort_values("ts").reset_index(drop=True)
    split_dates = split_dates or set()

    # --- duplicates (keep last occurrence, it is the most recent provider value)
    dup = df["ts"].duplicated(keep="last")
    for _, r in df[dup].iterrows():
        issues.append(Issue("duplicate_ts", "warning", _ts(r["ts"]), {"dropped_row": _row(r)}))
    df = df[~dup]

    # --- hard errors: NaN / non-positive / inconsistent OHLC
    bad = pd.Series(False, index=df.index)
    nan_mask = df[PRICE_COLS].isna().any(axis=1)
    nonpos = (df[PRICE_COLS] <= 0).any(axis=1) & ~nan_mask
    hi_viol = (df[["open", "close", "low"]].max(axis=1) - df["high"]) / df["high"]
    lo_viol = (df["low"] - df[["open", "close", "high"]].min(axis=1)) / df["low"]
    viol = pd.concat([hi_viol, lo_viol], axis=1).max(axis=1).fillna(0)
    for name, mask in (("nan_values", nan_mask), ("non_positive_price", nonpos),
                       ("ohlc_inconsistent", (viol > OHLC_REL_TOL) & ~nan_mask & ~nonpos)):
        for _, r in df[mask].iterrows():
            issues.append(Issue(name, "error", _ts(r["ts"]), {"rejected_row": _row(r)}))
        bad |= mask
    for _, r in df[(viol > 1e-9) & (viol <= OHLC_REL_TOL) & ~bad].iterrows():
        issues.append(Issue("ohlc_minor_inconsistency", "warning", _ts(r["ts"]),
                            {"row": _row(r), "rel_violation": float(viol[r.name])}))
    df = df[~bad]

    ist = df["ts"].dt.tz_convert(IST)
    days = ist.dt.date

    # --- bars on non-trading days (kept: raw is raw; feature layer excludes them)
    for d in sorted(set(days)):
        if not cal.is_trading_day(d):
            issues.append(Issue("bar_on_non_trading_day", "warning", details={"date": d.isoformat(),
                                                                             "bars": int((days == d).sum())}))

    if expected_range:
        lo, hi = expected_range
    else:
        lo, hi = min(days), max(days)
    present = set(days)
    missing = [d for d in cal.trading_days(lo, hi) if d not in present]
    for d in missing:
        issues.append(Issue("missing_session", "warning", details={"date": d.isoformat()}))

    if interval == "1d":
        issues += _daily_checks(df, cfg, split_dates, check_volume)
    else:
        issues += _intraday_checks(df, days, ist, interval, cal, cfg)
    return df.reset_index(drop=True), issues


def _daily_checks(df: pd.DataFrame, cfg: ValidationCfg, split_dates: set[date],
                  check_volume: bool = True) -> list[Issue]:
    out: list[Issue] = []
    if check_volume:
        for _, r in df[df["volume"] <= 0].iterrows():
            out.append(Issue("zero_volume", "warning", _ts(r["ts"]), {"row": _row(r)}))
    same = (df[PRICE_COLS + (["volume"] if check_volume else [])].diff().abs().sum(axis=1) == 0)
    same.iloc[0] = False
    for _, r in df[same].iterrows():
        out.append(Issue("stale_repeat_bar", "warning", _ts(r["ts"]), {"row": _row(r)}))
    ret = np.log(df["close"]).diff()
    sd = ret.rolling(cfg.outlier_window, min_periods=20).std().shift(1)
    z = (ret / sd).abs()
    for i in df.index[z > cfg.outlier_return_sigma]:
        d = df.at[i, "ts"].tz_convert(IST).date()
        explained = d in split_dates
        out.append(Issue("outlier_return", "info" if explained else "warning", _ts(df.at[i, "ts"]),
                         {"log_return": float(ret[i]), "z": float(z[i]), "explained_by_split": explained}))
    return out


def _intraday_checks(df, days, ist, interval, cal, cfg) -> list[Issue]:
    out: list[Issue] = []
    exp = expected_intraday_bars(interval, cal)
    # yfinance reports volume=0 on the 09:15 bar for NSE (opening auction volume is not attributed):
    # a known provider quirk -> info. Zero volume at any other time -> warning.
    zero = df["volume"] <= 0
    at_open = ist.dt.time == cal.open_t
    by_day: dict[tuple[date, bool], int] = defaultdict(int)
    for d, o in zip(days[zero], at_open[zero], strict=True):
        by_day[(d, bool(o))] += 1
    for (d, o), n in sorted(by_day.items()):
        out.append(Issue("zero_volume_open_bar" if o else "zero_volume_bars", "info" if o else "warning",
                         details={"date": d.isoformat(), "count": n}))
    for d, grp in ist.groupby(days):
        if not cal.is_trading_day(d):
            continue
        cnt = len(grp)
        if cnt < exp:
            sev = "warning" if cnt / exp < cfg.min_intraday_completeness else "info"
            out.append(Issue("incomplete_session", sev,
                             details={"date": d.isoformat(), "bars": cnt, "expected": exp}))
        gaps = grp.sort_values().diff().dt.total_seconds().div(60)
        big = gaps[gaps > max(cfg.max_intraday_gap_minutes, INTERVAL_MINUTES[interval] * 2)]
        if len(big):
            out.append(Issue("intraday_gap", "warning",
                             details={"date": d.isoformat(), "gaps_minutes": [float(x) for x in big.tolist()]}))
        outside = grp[(grp.dt.time < cal.open_t) | (grp.dt.time >= cal.close_t)]
        if len(outside):
            out.append(Issue("bar_outside_session", "warning",
                             details={"date": d.isoformat(), "times": [t.strftime("%H:%M") for t in outside]}))
    return out


def _row(r: pd.Series) -> dict:
    return {k: (None if pd.isna(v) else (v.isoformat() if isinstance(v, pd.Timestamp) else
                                         (int(v) if k == "volume" else float(v))))
            for k, v in r.items()}
