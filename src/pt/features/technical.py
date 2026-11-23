"""Per-day features for trade_date D.

Leakage contract (tested in tests/test_leakage.py):
- PRE-OPEN features (no prefix) use only sessions strictly before D: everything is computed on
  the daily series and then shifted by one session.
- OPEN features (prefix `open_`) additionally use D's opening price, which is known at 09:15 IST,
  before any entry is allowed (entries start at strategy.entry_start, default 09:20).
- Nothing uses D's high, low, close or volume.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from pt.features.pivots import LEVELS, pivot_table


def _pct(s: pd.Series, n: int) -> pd.Series:
    return s.pct_change(n, fill_method=None)


def _rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False, min_periods=n).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def _atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - pc).abs(), (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()


def end_of_day_indicators(daily: pd.DataFrame) -> pd.DataFrame:
    """Indicators known at the CLOSE of each row's session (not yet shifted)."""
    c, ac = daily["close"], daily["adj_close"]
    lr = np.log(ac).diff()
    atr = _atr(daily)
    sma20, sma50 = c.rolling(20).mean(), c.rolling(50).mean()
    vol20 = daily["volume"].rolling(20).mean()
    rng = (daily["high"] - daily["low"]).replace(0, np.nan)
    return pd.DataFrame({
        "ret_1": _pct(ac, 1), "ret_3": _pct(ac, 3), "ret_5": _pct(ac, 5), "ret_10": _pct(ac, 10),
        "atr14": atr, "atr_pct": atr / c,
        "vol_10": lr.rolling(10).std(), "vol_20": lr.rolling(20).std(),
        "vol_ratio_10_60": lr.rolling(10).std() / lr.rolling(60).std(),
        "range_pct": (daily["high"] - daily["low"]) / c,
        "range_atr": (daily["high"] - daily["low"]) / atr,
        "body_atr": (c - daily["open"]) / atr,
        "close_loc": (c - daily["low"]) / rng,
        "volume_chg": np.log(daily["volume"].replace(0, np.nan) / vol20),
        "dist_sma20": c / sma20 - 1, "dist_sma50": c / sma50 - 1,
        "sma20_slope5": _pct(sma20, 5),
        "rsi14": _rsi(c),
        "close": c,
    }, index=daily.index)


def context_eod(ctx: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Market-context indicators known at each context session's close (NOT shifted; see asof join)."""
    parts = []
    for code, prefix in (("NIFTY", "nifty"), ("BANKNIFTY", "bank")):
        d = ctx.get(code)
        if d is None or d.empty:
            continue
        c = d["close"]
        lr = np.log(c).diff()
        parts.append(pd.DataFrame({f"{prefix}_ret_1": c.pct_change(1), f"{prefix}_ret_5": c.pct_change(5),
                                   f"{prefix}_dist_sma20": c / c.rolling(20).mean() - 1,
                                   f"{prefix}_vol_20": lr.rolling(20).std()}, index=d.index))
    v = ctx.get("INDIAVIX")
    if v is not None and not v.empty:
        parts.append(pd.DataFrame({"vix_level": v["close"], "vix_chg_5": v["close"].pct_change(5)}, index=v.index))
    return pd.concat(parts, axis=1).sort_index() if parts else pd.DataFrame()


def asof_previous(eod: pd.DataFrame, dates: pd.Index, max_age_days: int = 7) -> pd.DataFrame:
    """For each date D take the latest row strictly before D (no same-day leakage); stale rows -> NaN."""
    left = pd.DataFrame({"trade_date": pd.to_datetime(list(dates))})
    right = eod.copy()
    right.index = pd.to_datetime(right.index)
    right = right.reset_index(names="ctx_date").sort_values("ctx_date")
    m = pd.merge_asof(left, right, left_on="trade_date", right_on="ctx_date", allow_exact_matches=False)
    stale = (m["trade_date"] - m["ctx_date"]).dt.days > max_age_days
    m.loc[stale, eod.columns] = np.nan
    m.index = dates
    return m[eod.columns]


def build_features(daily: pd.DataFrame, method: str = "classic", ctx_eod: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per trade_date D (from the 2nd available session), pre-open + open features + pivots."""
    from pt.features.market_structure import structure_features
    atr_now = _atr(daily)
    eod = pd.concat([end_of_day_indicators(daily), structure_features(daily, atr_now)], axis=1).shift(1)
    piv = pivot_table(daily, method)
    f = eod.loc[piv.index].copy()
    if ctx_eod is not None and not ctx_eod.empty:
        cf = asof_previous(ctx_eod, piv.index)
        f = pd.concat([f, cf], axis=1)
        if "nifty_ret_5" in f:
            f["rel_strength_5"] = f["ret_5"] - f["nifty_ret_5"]
    f = f.rename(columns={"close": "prev_close"})
    atr = f["atr14"]
    for lv in LEVELS:
        f[f"pc_dist_{lv}"] = (f["prev_close"] - piv[lv]) / atr
    f["pivot_width_atr"] = (piv["R1"] - piv["S1"]) / atr
    f["dow"] = [d.weekday() for d in f.index]

    o = daily.loc[piv.index, "open"]
    f["open_gap_atr"] = (o - f["prev_close"]) / atr
    f["open_gap_pct"] = o / f["prev_close"] - 1
    for lv in LEVELS:
        f[f"open_dist_{lv}"] = (o - piv[lv]) / atr
    # zone index: number of levels at or below the open (0 = below S3 ... 7 = above R3)
    f["open_zone"] = sum((o >= piv[lv]).astype(int) for lv in LEVELS)
    # distance of today's open to the last breakout level (breakout-retest proxy)
    if "brk_level" in f:
        f["open_dist_brk"] = (o - f["brk_level"]) / atr

    out = pd.concat([f, piv.add_prefix("pv_")], axis=1)
    out["open"] = o
    out.index.name = "trade_date"
    return out


PRE_OPEN_COLS = ["ret_1", "ret_3", "ret_5", "ret_10", "atr_pct", "vol_10", "vol_20", "vol_ratio_10_60",
                 "range_pct", "range_atr", "body_atr", "close_loc", "volume_chg", "dist_sma20", "dist_sma50",
                 "sma20_slope5", "rsi14", "pivot_width_atr", "dow",
                 "ema20_dist", "ema50_dist", "ema20_slope5", "ema_cross", "liquidity_20",
                 "structure_score", "bos_up_5", "bos_dn_5", "choch_5", "fvg_up_atr", "fvg_dn_atr",
                 "ob_dist_atr"] + [f"pc_dist_{lv}" for lv in LEVELS]
CONTEXT_COLS = ["nifty_ret_1", "nifty_ret_5", "nifty_dist_sma20", "nifty_vol_20", "bank_ret_1", "bank_ret_5",
                "bank_dist_sma20", "bank_vol_20", "vix_level", "vix_chg_5", "rel_strength_5"]
OPEN_COLS = ["open_gap_atr", "open_gap_pct", "open_zone", "open_dist_brk"] + [f"open_dist_{lv}" for lv in LEVELS]
# open_dist_vwap is produced in candidate_rows (needs intraday VWAP) — listed in feature_cols_for.
