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


def build_symbol_dataset(sd: SymbolData, cal: TradingCalendar, calc: CostCalculator, strat: dict,
                         methods: list[str], ctx_eod: pd.DataFrame | None = None) -> pd.DataFrame:
    daily = build_daily(sd.d1, {"5m": sd.m5, "60m": sd.m60}, cal)
    m5, m60 = _group_by_day(sd.m5), _group_by_day(sd.m60)
    specs = parse_specs(strat["setups"])
    feat_cols = PRE_OPEN_COLS + OPEN_COLS + (CONTEXT_COLS if ctx_eod is not None and not ctx_eod.empty else [])
    rows = []
    for method in methods:
        feats = build_features(daily, method, ctx_eod)
        for day, f in feats.iterrows():
            src = f["pv_source_date"]
            if src != cal.previous_trading_day(day):          # previous session missing -> pivots stale
                continue
            atr = f["atr14"]
            if not np.isfinite(atr) or not np.isfinite(f.get("vol_ratio_10_60", np.nan)):
                continue                                       # indicator warm-up
            levels = {lv: f[f"pv_{lv}"] for lv in LEVELS}
            bars, bar_src = None, None
            for spec in specs:
                c = make_candidate(spec, sd.symbol, day, levels, atr, f["open"], strat.get("min_candidate_rr", 0.0))
                if c is None:
                    continue
                if bars is None:
                    bars, bar_src = choose_bars(day, m5, m60, daily.loc[day], cal)
                es, ec, sq = day_times(day, strat["entry_start"], strat["entry_cutoff"],
                                       get_settings().market.square_off)
                out = simulate(bars, c.side, c.kind, c.entry, c.target, c.stop, es, ec, sq)
                qty = quantity_for(strat["capital_per_trade"], c.entry)
                row = {"symbol": sd.symbol, "trade_date": day, "pivot_method": method, "setup": c.setup,
                       "base_setup": c.setup.split("|")[0],
                       "side": c.side, "kind": c.kind, "entry_level": c.entry_level, "entry": c.entry,
                       "target": c.target, "stop": c.stop, "atr": atr, "open": c.open, "qty": qty,
                       "rr": c.rr, "reward_atr": c.reward / atr, "risk_atr": c.risk / atr,
                       "entry_dist_open_atr": c.direction * (c.open - c.entry) / atr,
                       "is_buy": int(c.side == "buy"), "is_limit": int(c.kind == "limit"),
                       "triggered": out.triggered, "exit_reason": out.exit_reason, "win": int(out.win),
                       "ambiguous": out.ambiguous, "resolution": bar_src, "note": out.note,
                       "entry_ts": out.entry_ts, "exit_ts": out.exit_ts, "entry_price": out.entry_price,
                       "exit_price": out.exit_price, "daily_source": daily.at[day, "source"]}
                if out.triggered and qty > 0:
                    p = trade_pnl(calc, strat["segment"], c.side, c.kind, out.entry_price, out.exit_price,
                                  out.exit_reason, qty, strat["slippage_bps"])
                    row.update(gross=p.gross, costs=p.costs.total, net=p.net)
                row.update({k: f.get(k, np.nan) for k in feat_cols})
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


def build_dataset(symbols: list[str] | None = None) -> pd.DataFrame:
    cfg = get_settings()
    cal, calc = get_calendar(), get_cost_calculator()
    syms = symbols or [s.code for s in cfg.symbols]
    ctx = load_context_eod()
    parts = [build_symbol_dataset(load_symbol_data(s), cal, calc, cfg.strategy, cfg.strategy["pivot_methods"], ctx)
             for s in syms]
    df = pd.concat(parts, ignore_index=True)
    log.info("dataset: %d candidates, %d triggered", len(df), int(df["triggered"].sum()))
    return df
