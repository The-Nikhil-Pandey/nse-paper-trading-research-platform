"""Phase 2 experiment: walk-forward model selection on the development period, then ONE evaluation
on the untouched final 6 months, then a production model trained on everything.

Model/variant choice is made on walk-forward results only. The holdout is touched exactly once.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd
from dateutil.relativedelta import relativedelta

from pt.config import get_settings
from pt.costs.factory import get_cost_calculator
from pt.evaluation.metrics import calibration_table, classification_metrics, select_trades, trading_metrics
from pt.model.train import add_predictions, feature_columns, fit_calibrated, prepare, walk_forward

log = logging.getLogger(__name__)
INTRADAY = ("5m", "60m")
THRESHOLDS = (0.5, 0.6, 0.7, 0.8)


@dataclass
class Variant:
    name: str
    description: str
    train_resolutions: tuple[str, ...]
    use_open: bool
    train_years: float | None


VARIANTS = [
    Variant("A_intraday_open", "train on intraday-resolved labels only, pre-open + open features, expanding",
            INTRADAY, True, None),
    Variant("B_all_open", "train on all labels incl. daily-resolved, pre-open + open features, rolling 3y",
            INTRADAY + ("1d",), True, 3),
    Variant("C_intraday_preopen", "intraday-resolved labels, pre-open features only (no open), expanding",
            INTRADAY, False, None),
]


def evaluate(pred: pd.DataFrame, strat: dict) -> dict:
    ev = pred[pred["resolution"].isin(INTRADAY)]          # judge only on reliable labels
    out = {"classification": classification_metrics(ev["win"], ev["p"]),
           "calibration": calibration_table(ev["win"].values, ev["p"].values).to_dict("records"),
           "policies": {}}
    for th in THRESHOLDS:
        sel = select_trades(ev, "p", th, strat["min_net_expected_profit"], strat["max_open_trades"])
        out["policies"][f"p>={th:.2f}&ev>={strat['min_net_expected_profit']:.0f}"] = trading_metrics(sel)
    out["baseline_all_triggered"] = trading_metrics(ev)
    out["baseline_one_per_symbol_day"] = trading_metrics(
        ev.sort_values("trade_date").groupby(["trade_date", "symbol"]).head(1))
    return out


def run(dataset: pd.DataFrame, evaluate_holdout: bool = False) -> dict:
    cfg = get_settings()
    strat, mcfg = cfg.strategy, cfg.model
    d = prepare(dataset, get_cost_calculator(), strat)
    last = d["trade_date"].max()
    holdout_start = last - relativedelta(months=mcfg["final_test_months"]) + relativedelta(days=1)
    dev, hold = d[d["trade_date"] < holdout_start], d[d["trade_date"] >= holdout_start]
    intraday_dev = dev[dev["resolution"].isin(INTRADAY)]
    wf_start = intraday_dev["trade_date"].min() + relativedelta(months=9)  # need >= 9 months of intraday labels
    report: dict = {"data": {
        "candidates": len(dataset), "triggered": len(d), "date_from": str(d["trade_date"].min()),
        "date_to": str(last), "holdout_from": str(holdout_start), "dev_rows": len(dev), "holdout_rows": len(hold),
        "resolution_counts": d["resolution"].value_counts().to_dict(),
        "ambiguous_share_by_resolution": d.groupby("resolution")["ambiguous"].mean().round(3).to_dict(),
        "walk_forward_test_from": str(wf_start)},
        "per_setup_dev_intraday": _setup_table(intraday_dev), "variants": {}}

    best, best_score = None, -np.inf
    for v in VARIANTS:
        feats = feature_columns(d, v.use_open)
        train_pool = dev[dev["resolution"].isin(v.train_resolutions)]
        pred, folds = walk_forward(train_pool, feats, wf_start, holdout_start, test_months=mcfg["walk_forward"][
            "test_months"], train_years=v.train_years, calib_method=mcfg["calibration"])
        res = evaluate(pred, strat) if len(pred) else {}
        res["folds"], res["description"] = folds, v.description
        report["variants"][v.name] = res
        score = -res["classification"]["brier"] if res else -np.inf      # proper scoring rule picks the variant
        log.info("variant %s: brier=%.4f auc=%.3f", v.name, res["classification"]["brier"],
                 res["classification"].get("auc", float("nan")))
        if score > best_score:
            best, best_score = v, score
    report["selected_variant"] = best.name
    if not evaluate_holdout:
        return {"report": report, "holdout_pred": None, "prepared": d, "best": best}

    # ---- single holdout evaluation
    feats = feature_columns(d, best.use_open)
    lo = date.min if best.train_years is None else holdout_start - relativedelta(months=int(best.train_years * 12))
    tr = dev[(dev["resolution"].isin(best.train_resolutions)) & (dev["trade_date"] >= lo)]
    m = fit_calibrated(tr, feats, calib_method=mcfg["calibration"])
    hp = add_predictions(hold, m)
    report["holdout"] = evaluate(hp, strat)
    report["holdout"]["train_range"] = [str(x) for x in m.train_range]
    report["holdout"]["feature_importance_top15"] = m.feature_importance().head(15).round(1).to_dict()
    report["per_setup_holdout"] = _setup_table(hold[hold["resolution"].isin(INTRADAY)])
    report["pivot_method_holdout"] = _group_table(hp[hp["resolution"].isin(INTRADAY)], "pivot_method")
    return {"report": report, "holdout_pred": hp, "prepared": d, "best": best}


def _group_table(x: pd.DataFrame, col: str) -> list[dict]:
    if x.empty:
        return []
    g = x.groupby(col).agg(n=("win", "size"), win_rate=("win", "mean"), avg_net=("net", "mean"),
                           avg_p=("p", "mean")).round(3)
    return g.reset_index().to_dict("records")


def _setup_table(x: pd.DataFrame) -> list[dict]:
    g = x.groupby(["pivot_method", "setup"]).agg(n=("win", "size"), win_rate=("win", "mean"),
                                                 breakeven=("breakeven_p", "mean"), avg_net=("net", "mean"),
                                                 time_exit_share=("exit_reason", lambda s: (s == "time").mean()),
                                                 ambiguous=("ambiguous", "mean"), rr=("rr", "mean")).round(3)
    return g.reset_index().to_dict("records")


@dataclass
class Step:
    name: str
    description: str
    universe: bool          # train on trade + training_symbols
    trigger_time: bool      # entry-time feature
    half_life_days: float | None


LADDER = [
    Step("B0_baseline", "Phase 2 production setup (HDFCBANK + INFY only)", False, False, None),
    Step("B1_universe", "+ 9 extra liquid bank/IT stocks in training (pooled model)", True, False, None),
    Step("B2_trigger_time", "+ entry-time feature (minutes from open when entry triggers)", True, True, None),
    Step("B3_recency", "+ recency weighting (half-life 1 year)", True, True, 365.0),
]


def improvement_study(dataset: pd.DataFrame, min_brier_gain: float = 0.0005, max_auc_loss: float = 0.005) -> dict:
    """Ladder of candidate improvements, each judged ONLY on development walk-forward predictions for the
    traded symbols with intraday-resolved labels. A step is kept only if Brier improves by min_brier_gain and AUC
    does not drop by more than max_auc_loss versus the currently accepted configuration."""
    cfg = get_settings()
    strat, mcfg = cfg.strategy, cfg.model
    d = prepare(dataset, get_cost_calculator(), strat)
    last = d["trade_date"].max()
    holdout_start = last - relativedelta(months=mcfg["final_test_months"]) + relativedelta(days=1)
    dev = d[d["trade_date"] < holdout_start]
    wf_start = dev[dev["resolution"].isin(INTRADAY)]["trade_date"].min() + relativedelta(months=9)
    trade_mask = dev["is_trade_symbol"]
    results, accepted = {}, None
    for st in LADDER:
        pool = dev if st.universe else dev[trade_mask]
        feats = feature_columns(d, True, st.trigger_time)
        pred, folds = walk_forward(pool, feats, wf_start, holdout_start,
                                   test_months=mcfg["walk_forward"]["test_months"], train_years=3,
                                   calib_method=mcfg["calibration"], half_life_days=st.half_life_days,
                                   calib_rows=pool["is_trade_symbol"])
        ev_pred = pred[pred["is_trade_symbol"]]
        res = evaluate(ev_pred, strat)
        res.update(description=st.description, folds=folds, n_train_rows=int(len(pool)))
        c = res["classification"]
        if accepted is None:
            res["decision"] = "baseline"
            accepted = (st, c)
        else:
            gain = accepted[1]["brier"] - c["brier"]
            auc_drop = accepted[1].get("auc", 0) - c.get("auc", 0)
            keep = gain >= min_brier_gain and auc_drop <= max_auc_loss
            res["decision"] = (f"ACCEPTED (brier -{gain:.4f}, auc {-auc_drop:+.3f})" if keep else
                               f"rejected (brier {-gain:+.4f}, auc {-auc_drop:+.3f})")
            if keep:
                accepted = (st, c)
        log.info("%s: brier=%.4f auc=%.3f %s", st.name, c["brier"], c.get("auc", float("nan")), res["decision"])
        results[st.name] = res
    return {"steps": results, "accepted": accepted[0].__dict__, "walk_forward_test_from": str(wf_start),
            "holdout_from": str(holdout_start)}


def dump(report: dict, path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, default=str)
