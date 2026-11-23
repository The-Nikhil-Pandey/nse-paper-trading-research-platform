"""Build the labeled candidate dataset: one row per (symbol, day, pivot method, setup).

Every valid candidate is labeled - not just the ones that would have been suggested - so the model
never learns only from its own past choices (selection bias).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd

from pt.calendar.trading import IST, TradingCalendar, get_calendar
from pt.config import get_settings
from pt.costs.base import CostCalculator
from pt.costs.factory import get_cost_calculator
from pt.data.daily import build_daily
from pt.data.validation import expected_intraday_bars
from pt.features.pivots import LEVELS
from pt.features.technical import CONTEXT_COLS, OPEN_COLS, PRE_OPEN_COLS, build_features, context_eod
from pt.labeling.resolve import bars_from_df, day_times, simulate
from pt.labeling.setups import make_candidate, parse_specs
from pt.paper.pnl import quantity_for, trade_pnl

log = logging.getLogger(__name__)
CANDIDATE_COLS = ["rr", "reward_atr", "risk_atr", "entry_dist_open_atr", "is_buy", "is_limit"]


@dataclass
class SymbolData:
    symbol: str
    d1: pd.DataFrame
    m5: pd.DataFrame
    m60: pd.DataFrame


def _group_by_day(df: pd.DataFrame) -> dict:
    if df is None or df.empty:
        return {}
    days = df["ts"].dt.tz_convert(IST).dt.date
    return {d: g.sort_values("ts") for d, g in df.groupby(days)}


def choose_bars(day, m5: dict, m60: dict, d1_row: pd.Series, cal: TradingCalendar, min_cov: float = 0.9):
    """Best available resolution for a day: 5m -> 60m -> the daily bar."""
    close = cal.session_close(day)
    if day in m5 and len(m5[day]) >= expected_intraday_bars("5m", cal) * min_cov:
        return bars_from_df(m5[day], "5m", close), "5m"
    if day in m60 and len(m60[day]) >= expected_intraday_bars("60m", cal) - 1:
        return bars_from_df(m60[day], "60m", close), "60m"
    ts = pd.Timestamp(cal.session_open(day)).tz_convert("UTC")
    one = pd.DataFrame([{"ts": ts, "open": d1_row["open"], "high": d1_row["high"], "low": d1_row["low"],
                         "close": d1_row["close"]}])
    return bars_from_df(one, "1d", close), "1d"


def candidate_rows(symbol: str, day, method: str, f: pd.Series, specs, strat: dict, cal: TradingCalendar,
                   feat_cols: list[str], vwap: float | None = None) -> list[dict]:
    """Unlabeled candidate rows for one (symbol, day, pivot method) from that day's feature row.
    Shared by the training dataset and the live suggestion generator (identical logic)."""
    if f["pv_source_date"] != cal.previous_trading_day(day):      # previous session missing -> pivots stale
        return []
    atr = f["atr14"]
    if not np.isfinite(atr) or not np.isfinite(f.get("vol_ratio_10_60", np.nan)) or not np.isfinite(f["open"]):
        return []                                                  # indicator warm-up / no open yet
    levels = {lv: f[f"pv_{lv}"] for lv in LEVELS}
    if vwap and np.isfinite(vwap):
        levels |= {"PVWAP": vwap, "PVWAP_H": vwap + 0.25 * atr, "PVWAP_L": vwap - 0.25 * atr}
    rows = []
    for spec in specs:
        c = make_candidate(spec, symbol, day, levels, atr, f["open"], strat.get("min_candidate_rr", 0.0))
        if c is None:
            continue
        row = {"symbol": symbol, "trade_date": day, "pivot_method": method, "setup": c.setup,
               "base_setup": c.setup.split("|")[0], "side": c.side, "kind": c.kind, "entry_level": c.entry_level,
               "target_level": spec.target, "entry": c.entry, "target": c.target, "stop": c.stop, "atr": atr,
               "open": c.open, "qty": quantity_for(strat["capital_per_trade"], c.entry),
               "rr": c.rr, "reward_atr": c.reward / atr, "risk_atr": c.risk / atr,
               "entry_dist_open_atr": c.direction * (c.open - c.entry) / atr,
               "is_buy": int(c.side == "buy"), "is_limit": int(c.kind == "limit")}
        row["open_dist_vwap"] = (f["open"] - vwap) / atr if vwap and np.isfinite(vwap) else np.nan
        row.update({k: f.get(k, np.nan) for k in feat_cols})
        rows.append(row)
    return rows


def label_row(row: dict, bars, bar_src: str, day, cal: TradingCalendar, calc: CostCalculator, strat: dict,
              entry_start: str | None = None, entry_cutoff: str | None = None) -> dict:
    """Resolve one candidate on the day's bars and attach outcome + P&L after costs."""
    es, ec, sq = day_times(day, entry_start or strat["entry_start"], entry_cutoff or strat["entry_cutoff"],
                           get_settings().market.square_off)
    out = simulate(bars, row["side"], row["kind"], row["entry"], row["target"], row["stop"], es, ec, sq)
    lab = {"triggered": out.triggered, "exit_reason": out.exit_reason, "win": int(out.win),
           "ambiguous": out.ambiguous, "resolution": bar_src, "note": out.note, "entry_ts": out.entry_ts,
           "exit_ts": out.exit_ts, "entry_price": out.entry_price, "exit_price": out.exit_price,
           # minutes from open to the start of the entry bar (known at entry time live); unknown for daily bars
           "entry_minutes": ((out.entry_ts - cal.session_open(day)).total_seconds() / 60
                             if out.triggered and bar_src != "1d" else np.nan)}
    if out.triggered and row["qty"] > 0:
        p = trade_pnl(calc, strat["segment"], row["side"], row["kind"], out.entry_price, out.exit_price,
                      out.exit_reason, row["qty"], strat["slippage_bps"])
        lab.update(gross=p.gross, costs=p.costs.total, net=p.net, cost_breakdown=p.costs.to_dict())
    return lab


def feature_cols_for(ctx_eod: pd.DataFrame | None) -> list[str]:
    return (PRE_OPEN_COLS + OPEN_COLS + ["open_dist_vwap"]
            + (CONTEXT_COLS if ctx_eod is not None and not ctx_eod.empty else []))


def build_symbol_dataset(sd: SymbolData, cal: TradingCalendar, calc: CostCalculator, strat: dict,
                         methods: list[str], ctx_eod: pd.DataFrame | None = None) -> pd.DataFrame:
    daily = build_daily(sd.d1, {"5m": sd.m5, "60m": sd.m60}, cal)
    m5, m60 = _group_by_day(sd.m5), _group_by_day(sd.m60)
    from pt.features.market_structure import prev_vwap_map
    vw = prev_vwap_map(m5) or prev_vwap_map(m60)
    specs = parse_specs(strat["setups"])
    feat_cols = feature_cols_for(ctx_eod)
    rows = []
    for method in methods:
        feats = build_features(daily, method, ctx_eod)
        for day, f in feats.iterrows():
            cands = candidate_rows(sd.symbol, day, method, f, specs, strat, cal, feat_cols, vw.get(day))
            if not cands:
                continue
            bars, bar_src = choose_bars(day, m5, m60, daily.loc[day], cal)
            for row in cands:
                lab = label_row(row, bars, bar_src, day, cal, calc, strat)
                lab.pop("cost_breakdown", None)
                row.update(lab)
                row["daily_source"] = daily.at[day, "source"]
                rows.append(row)
    return pd.DataFrame(rows)


def load_symbol_data(symbol: str) -> SymbolData:
    from pt.data.ingest import load_bars
    return SymbolData(symbol, load_bars(symbol, "1d"), load_bars(symbol, "5m"), load_bars(symbol, "60m"))


def load_context_eod() -> pd.DataFrame:
    from pt.data.ingest import load_bars
    cal = get_calendar()
    ctx = {s.code: build_daily(load_bars(s.code, "1d"), {}, cal) for s in get_settings().context_symbols}
    return context_eod(ctx)


def build_dataset(symbols: list[str] | None = None, keep_untriggered: bool = False) -> pd.DataFrame:
    cfg = get_settings()
    cal, calc = get_calendar(), get_cost_calculator()
    trade = {s.code for s in cfg.symbols}
    syms = symbols or [s.code for s in cfg.symbols + cfg.training_symbols]
    ctx = load_context_eod()
    parts = []
    for s in syms:
        sd = load_symbol_data(s)
        if sd.d1.empty:
            log.warning("no daily data for %s; skipped", s)
            continue
        part = build_symbol_dataset(sd, cal, calc, cfg.strategy, cfg.strategy["pivot_methods"], ctx)
        n_all = len(part)
        if not keep_untriggered:              # only triggered candidates are ever trained on; saves ~60% memory
            part = part[part["triggered"]]
        fcols = part.select_dtypes("float64").columns.difference(
            ["entry", "target", "stop", "atr", "open", "entry_price", "exit_price", "gross", "costs", "net"])
        part[fcols] = part[fcols].astype("float32")
        log.info("dataset %s: %d candidates, %d kept", s, n_all, len(part))
        parts.append(part)
        del sd
    df = pd.concat(parts, ignore_index=True)
    df["is_trade_symbol"] = df["symbol"].isin(trade)
    log.info("dataset: %d candidates, %d triggered", len(df), int(df["triggered"].sum()))
    return df
