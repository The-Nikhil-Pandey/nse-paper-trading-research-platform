"""Daily suggestion generation: candidates -> calibrated probability per entry-time window -> expected value
after costs -> abstain-by-default selection -> frozen suggestions.

Information used for day D: completed sessions before D, D's opening price, and the model trained on labels
before D. Nothing else (enforced by masking D's high/low/close, see `masked_daily`; tested in tests/).
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from pt.calendar.trading import IST, UTC, TradingCalendar
from pt.costs.base import CostCalculator
from pt.features.technical import build_features
from pt.labeling.setups import parse_specs
from pt.model.dataset import candidate_rows, feature_cols_for
from pt.model.train import CATEGORICAL, CalibratedModel, bucket_minutes
from pt.paper.pnl import expected_net
from pt.strategy.explain import reason_text, top_drivers

log = logging.getLogger(__name__)


def masked_daily(daily_full: pd.DataFrame, day: date, open_price: float) -> pd.DataFrame:
    """History strictly before `day` plus a row for `day` that holds ONLY the opening price."""
    hist = daily_full[daily_full.index < day]
    row = pd.DataFrame({"open": [open_price], "high": [np.nan], "low": [np.nan], "close": [np.nan],
                        "adj_close": [np.nan], "volume": [np.nan], "source": ["open_only"]}, index=[day])
    out = pd.concat([hist, row])
    out.index.name = "trade_date"
    return out


def build_day_candidates(day: date, daily_by_symbol: dict[str, pd.DataFrame], opens: dict[str, float],
                         ctx_eod: pd.DataFrame | None, cal: TradingCalendar, strat: dict,
                         vwap_maps: dict[str, dict] | None = None) -> pd.DataFrame:
    specs = parse_specs(strat["setups"])
    ctx = ctx_eod[ctx_eod.index < day] if ctx_eod is not None and not ctx_eod.empty else ctx_eod
    feat_cols = feature_cols_for(ctx)
    vwap_maps = vwap_maps or {}
    rows = []
    for sym, daily in daily_by_symbol.items():
        o = opens.get(sym)
        if o is None or not math.isfinite(o):
            log.warning("%s %s: no opening price; no candidates", sym, day)
            continue
        md = masked_daily(daily, day, o)
        vw = vwap_maps.get(sym, {}).get(day)
        for method in strat["pivot_methods"]:
            feats = build_features(md, method, ctx)
            if day in feats.index:
                rows += candidate_rows(sym, day, method, feats.loc[day], specs, strat, cal, feat_cols, vw)
    return pd.DataFrame(rows)


def _onehot(d: pd.DataFrame, features: list[str]) -> pd.DataFrame:
    d = d.copy()
    for f in features:
        if "=" in f and f.split("=", 1)[0] in CATEGORICAL:
            k, v = f.split("=", 1)
            d[f] = (d[k].astype(str) == v).astype(int)
    return d


def _minutes(day: date, hhmm: str, cal: TradingCalendar) -> float:
    h, m = (int(x) for x in hhmm.split(":"))
    return (datetime.combine(day, datetime.min.time().replace(hour=h, minute=m), IST)
            - cal.session_open(day)).total_seconds() / 60


def score_candidates(cands: pd.DataFrame, model: CalibratedModel, strat: dict, calc: CostCalculator,
                     cal: TradingCalendar, bucket: int = 60) -> pd.DataFrame:
    """Adds p, ev_net, qualifies, window_from/window_until. With an entry-time model the probability is
    computed for every entry-time bucket and the suggestion is valid only in the first contiguous run of
    qualifying buckets; the reported p / EV are the minimum over that window (conservative)."""
    if cands.empty:
        return cands
    d = _onehot(cands, model.features)
    ev = [expected_net(calc, strat["segment"], r.side, r.kind, r.entry, r.target, r.stop, int(r.qty), 0.5,
                       strat["slippage_bps"]) for r in d.itertuples()]
    d["net_win"] = [e["net_win"] for e in ev]
    d["net_loss"] = [e["net_loss"] for e in ev]
    lf = model.expected_loss_factor(d["base_setup"])
    day = d["trade_date"].iloc[0]
    start_m, cut_m = _minutes(day, strat["entry_start"], cal), _minutes(day, strat["entry_cutoff"], cal)
    uses_time = "entry_minutes" in model.features
    buckets = (list(np.arange(bucket_minutes([start_m], bucket)[0], cut_m, bucket)) if uses_time else [None])
    P, EV = np.zeros((len(d), len(buckets))), np.zeros((len(d), len(buckets)))
    for j, b in enumerate(buckets):
        if uses_time:
            d["entry_minutes"] = float(b)
        P[:, j] = model.predict(d)
        EV[:, j] = P[:, j] * d["net_win"] + (1 - P[:, j]) * d["net_loss"] * lf
    qual = (P >= strat["min_probability"]) & (EV >= strat["min_net_expected_profit"]) & \
        (d["rr"].to_numpy()[:, None] >= strat.get("min_risk_reward", 0))
    p_out, ev_out, q_out, wf, wu, b_first = [], [], [], [], [], []
    for i in range(len(d)):
        js = np.flatnonzero(qual[i])
        if len(js):
            j0 = j1 = js[0]
            while j1 + 1 < len(buckets) and qual[i, j1 + 1]:
                j1 += 1
            sl = slice(j0, j1 + 1)
            p_out.append(P[i, sl].min())
            ev_out.append(EV[i, sl].min())
            q_out.append(True)
        else:
            j0 = j1 = int(np.argmax(EV[i]))
            p_out.append(P[i, j0])
            ev_out.append(EV[i, j0])
            q_out.append(False)
        if uses_time:
            wf.append(max(start_m, buckets[j0]))
            wu.append(min(cut_m, buckets[j1] + bucket))
        else:
            wf.append(start_m)
            wu.append(cut_m)
        b_first.append(buckets[j0] if uses_time else np.nan)
    d["p"], d["ev_net"], d["qualifies"] = p_out, ev_out, q_out
    d["window_from_min"], d["window_until_min"], d["entry_minutes"] = wf, wu, b_first
    d["p_by_bucket"] = [json.dumps({str(int(b)) if b is not None else "all": round(float(x), 4)
                                    for b, x in zip(buckets, P[i], strict=True)}) for i in range(len(d))]
    return d


def select(scored: pd.DataFrame, strat: dict) -> pd.DataFrame:
    q = scored[scored["qualifies"]].sort_values("ev_net", ascending=False)
    q = q.groupby("symbol", sort=False).head(1)
    return q.head(strat.get("max_open_trades", 2))


def _hhmm(day: date, minutes: float, cal: TradingCalendar) -> datetime:
    return cal.session_open(day) + timedelta(minutes=float(minutes))


def entry_rule(r: pd.Series, t0: str, t1: str) -> str:
    if r["kind"] == "limit":
        verb = "falls to" if r["side"] == "buy" else "rises to"
        order = "BUY LIMIT" if r["side"] == "buy" else "SELL LIMIT"
    else:
        verb = "rises above" if r["side"] == "buy" else "falls below"
        order = "BUY STOP" if r["side"] == "buy" else "SELL STOP"
    return (f"{order} {r['qty']} @ {r['entry']:.2f}: enter only if price {verb} {r['entry']:.2f} between {t0} and "
            f"{t1} IST. If not triggered by {t1}, the suggestion expires. Exit at target {r['target']:.2f}, stop "
            f"{r['stop']:.2f}, or square-off at 15:15.")


@dataclass
class DayPlan:
    day: date
    candidates: pd.DataFrame
    suggestions: list[dict] = field(default_factory=list)
    decision: dict = field(default_factory=dict)


def plan_day(day: date, daily_by_symbol: dict[str, pd.DataFrame], opens: dict[str, float],
             ctx_eod: pd.DataFrame | None, model: CalibratedModel, version: str, cal: TradingCalendar,
             strat: dict, calc: CostCalculator, vwap_maps: dict[str, dict] | None = None) -> DayPlan:
    cands = build_day_candidates(day, daily_by_symbol, opens, ctx_eod, cal, strat, vwap_maps)
    scored = score_candidates(cands, model, strat, calc, cal)
    plan = DayPlan(day, scored)
    if scored.empty:
        plan.decision = {"status": "no_trade", "n_candidates": 0, "n_suggestions": 0, "best_p": None,
                         "best_ev": None, "reason": "No valid candidate setups today (open outside setup zones, "
                                                    "missing data, or indicator warm-up)."}
        return plan
    sel = select(scored, strat)
    if not sel.empty:
        contrib = model.contributions(sel.assign(entry_minutes=sel["entry_minutes"]))
    for idx, r in sel.iterrows():
        t0, t1 = _hhmm(day, r["window_from_min"], cal), _hhmm(day, r["window_until_min"], cal)
        win = (t0.strftime("%H:%M"), t1.strftime("%H:%M"))
        drivers = top_drivers(contrib.loc[idx])
        rel = model.reliability(float(r["p"]))
        width = rel["ci_high"] - rel["ci_low"]
        conf = "high" if rel["n"] >= 150 and width <= 0.12 else "medium" if rel["n"] >= 40 else "low"
        ex = expected_net(calc, strat["segment"], r["side"], r["kind"], r["entry"], r["target"], r["stop"],
                          int(r["qty"]), float(r["p"]), strat["slippage_bps"])
        s = {"trade_date": day, "symbol": r["symbol"], "side": r["side"], "setup": r["setup"],
             "pivot_method": r["pivot_method"], "entry_level": r["entry_level"], "entry": float(r["entry"]),
             "entry_rule": entry_rule(r, *win), "target": float(r["target"]), "stop": float(r["stop"]),
             "rr": float(r["rr"]), "qty": int(r["qty"]), "net_expected": float(r["ev_net"]),
             "costs_expected": float(ex["costs_expected"]),
             "gross_expected": float(r["ev_net"] + ex["costs_expected"]),
             "net_if_win": float(r["net_win"]), "net_if_loss": float(r["net_loss"]),
             "probability": float(r["p"]), "prob_ci_low": rel["ci_low"], "prob_ci_high": rel["ci_high"],
             "confidence": conf, "reason": reason_text(r, drivers, win), "top_features": drivers,
             "valid_from": t0.astimezone(UTC).replace(tzinfo=None),
             "valid_until": t1.astimezone(UTC).replace(tzinfo=None), "model_version": version,
             "_candidate_key": (r["symbol"], r["pivot_method"], r["setup"])}
        s["content_hash"] = hashlib.sha256(json.dumps({k: v for k, v in s.items() if not k.startswith("_")},
                                                      default=str, sort_keys=True).encode()).hexdigest()
        plan.suggestions.append(s)
    best = scored.sort_values("ev_net", ascending=False).iloc[0]
    if plan.suggestions:
        reason = f"{len(plan.suggestions)} setup(s) passed p >= {strat['min_probability']:.0%} and net EV >= " \
                 f"Rs {strat['min_net_expected_profit']:.0f}."
    else:
        n_p = int((scored["p"] >= strat["min_probability"]).sum())
        reason = (f"No trade: {len(scored)} candidates checked, {n_p} reached p >= {strat['min_probability']:.0%}, "
                  f"none also had net expected profit >= Rs {strat['min_net_expected_profit']:.0f}. "
                  f"Best: {best['symbol']} {best['setup']} p={best['p']:.0%}, EV Rs {best['ev_net']:.0f}.")
    plan.decision = {"status": "suggestions" if plan.suggestions else "no_trade", "n_candidates": int(len(scored)),
                     "n_suggestions": len(plan.suggestions), "best_p": float(scored["p"].max()),
                     "best_ev": float(scored["ev_net"].max()), "reason": reason}
    return plan
