"""Daily retraining with a promotion gate.

Challenger and incumbent comparisons require the same unseen window. Cost evidence is a
historical triggered-candidate proxy, not executable forward profit. The final full-data refit
is a new artifact whose performance must subsequently be measured in forward paper cohorts.
Today's data never influences today's suggestions: training uses trade_date < today.
"""
from __future__ import annotations

import gc
import logging
import math
from datetime import date
from time import perf_counter

import numpy as np
import pandas as pd

from pt.calendar.trading import get_calendar
from pt.config import get_settings
from pt.costs.factory import get_cost_calculator
from pt.evaluation.forward import policy_probe
from pt.evaluation.metrics import calibration_table, classification_metrics
from pt.model.dataset import build_dataset
from pt.model.production import train_production
from pt.model.registry import load_promoted, promoted_info, prune_artifacts, save_version
from pt.model.train import add_predictions, prepare

log = logging.getLogger(__name__)
INTRADAY = ("5m", "60m")


def _finite(value) -> bool:
    return isinstance(value, (int, float, np.number)) and math.isfinite(value)


def gate_decision(challenger: dict, current: dict | None, n_train_new: int, max_degradation: float,
                  min_train_ratio: float = 0.9, policy: dict | None = None) -> tuple[bool, list[str]]:
    """Pure decision function (unit-tested)."""
    policy = policy or {}
    reasons = []
    brier, baseline = challenger.get("brier"), challenger.get("brier_baseline")
    if not (_finite(brier) and _finite(baseline) and 0 <= brier < baseline <= 0.25):
        reasons.append(f"no skill or invalid metrics: brier={brier}, baseline={baseline}")
    if not _finite(challenger.get("n")) or challenger["n"] < 100:
        reasons.append(f"validation sample too small (n={challenger.get('n', 0)})")
    if challenger.get("fresh_data") is not True:
        reasons.append("latest completed validation session missing or freshness unverified")
    proxy = challenger.get("policy", {})
    if (proxy.get("n", 0) < policy.get("min_policy_trades", 30)
            or proxy.get("days", 0) < policy.get("min_policy_days", 20)):
        reasons.append("cost-aware proxy sample/days insufficient")
    low = proxy.get("avg_net_ci95", [None, None])[0]
    if not all(_finite(x) and x > 0 for x in (proxy.get("total_net"), proxy.get("stressed_net"), low)):
        reasons.append("cost-aware proxy is not positive after uncertainty and additional execution drag")
    ece, drawdown = challenger.get("ece"), proxy.get("max_drawdown")
    if not _finite(ece) or not 0 <= ece <= policy.get("max_ece", 0.05):
        reasons.append("validation calibration missing or outside limit")
    if not _finite(drawdown) or drawdown > 0 or -drawdown > policy.get("max_policy_drawdown_rs", 10000):
        reasons.append("cost-aware proxy drawdown missing or outside limit")
    if current:
        comparison = challenger.get("incumbent_comparison", {})
        ref = comparison.get("metrics", {}).get("brier")
        if not comparison.get("comparable") or not _finite(ref):
            reasons.append("no common unseen incumbent window: " + comparison.get("reason", "evidence missing"))
        elif _finite(brier) and brier > ref + max_degradation:
            reasons.append(f"worse than promoted on same window: {brier:.4f} > {ref:.4f} + {max_degradation}")
        ref_net = comparison.get("policy", {}).get("total_net")
        if comparison.get("comparable") and (not _finite(ref_net) or not _finite(proxy.get("total_net"))
                                             or proxy["total_net"] < ref_net):
            reasons.append("cost-aware proxy worse than promoted on same window or reference missing")
        if current.get("n_train") and n_train_new < min_train_ratio * current["n_train"]:
            reasons.append(f"training set shrank: {n_train_new} < {min_train_ratio:.0%} of {current['n_train']}")
    return (not reasons), reasons


def comparable_window(current: dict, start: date) -> tuple[bool, str]:
    trained = pd.to_datetime(current.get("train_to"), utc=True, errors="coerce")
    promoted = pd.to_datetime(current.get("promoted_at"), utc=True, errors="coerce")
    if pd.isna(trained) or pd.isna(promoted):
        return False, "incumbent training/promotion timestamps missing"
    promoted_day = promoted.tz_convert("Asia/Kolkata").date()
    if trained.date() >= start or promoted_day >= start:
        return False, "incumbent trained or selected during validation; wait for a fresh common window"
    return True, "incumbent trained/promoted before window; retrospective challenger recipe check"


def retrain_and_gate(today: date, dataset: pd.DataFrame | None = None) -> dict:
    cfg = get_settings()
    gate_cfg = cfg.model["promotion"]
    started = perf_counter()
    log.info("retrain %s: building dataset", today)
    ds = dataset if dataset is not None else build_dataset()
    log.info("retrain %s: preparing %d rows (elapsed %.1fs)", today, len(ds), perf_counter() - started)
    d = prepare(ds, get_cost_calculator(), cfg.strategy)
    del ds
    d = d[d["trade_date"] < today]                                    # leakage guard
    val_mask = d["is_trade_symbol"] & d["resolution"].isin(INTRADAY)
    days = np.array(sorted(d.loc[val_mask, "trade_date"].unique()))
    validation_days = gate_cfg["validation_days"]
    if len(days) < validation_days:
        raise ValueError(f"need {validation_days} intraday validation sessions; found {len(days)}")
    val_start = days[-validation_days]
    current = promoted_info()
    log.info("retrain %s: fitting challenger (elapsed %.1fs)", today, perf_counter() - started)
    gc.collect()
    chal = train_production(None, before=val_start, prepared=d)
    if chal.train_range[1] >= val_start:
        raise ValueError("challenger training overlaps validation")
    val = add_predictions(d[val_mask & (d["trade_date"] >= val_start)], chal)
    vm = classification_metrics(val["win"].to_numpy(), val["p"].to_numpy())
    bins = calibration_table(val["win"].to_numpy(), val["p"].to_numpy())
    vm["ece"] = float(((bins["predicted"] - bins["actual"]).abs() * bins["n"]).sum() / len(val))
    extra_bps = gate_cfg.get("extra_drag_bps", 3)
    expected_session = get_calendar().previous_trading_day(today)
    vm.update(window_from=str(val_start), window_to=str(days[-1]), days=len(days[-validation_days:]),
              expected_latest_session=str(expected_session), fresh_data=bool(days[-1] == expected_session),
              policy=policy_probe(val, cfg.strategy, extra_bps))
    comparison = {"comparable": False, "reason": "no incumbent"}
    if current:
        comparison["comparable"], comparison["reason"] = comparable_window(current, val_start)
        if comparison["comparable"]:
            log.info("retrain %s: scoring incumbent on common window (elapsed %.1fs)",
                     today, perf_counter() - started)
            del chal, val
            gc.collect()
            try:
                version, incumbent = load_promoted()
                if version != current["version"] or incumbent.train_range[1] >= val_start:
                    raise ValueError("incumbent changed or its artifact overlaps validation")
                reference = add_predictions(d[val_mask & (d["trade_date"] >= val_start)], incumbent)
                reference_metrics = classification_metrics(reference["win"].to_numpy(), reference["p"].to_numpy())
                comparison.update(metrics=reference_metrics,
                                  policy=policy_probe(reference, cfg.strategy, extra_bps),
                                  version=version, window_from=str(val_start), window_to=str(days[-1]))
                del incumbent, reference
            except (KeyError, ValueError, LookupError) as exc:
                comparison.update(comparable=False, reason=f"incumbent evaluation unavailable: {type(exc).__name__}")
            incumbent = reference = None
        else:
            del chal, val
    else:
        del chal, val
    vm["incumbent_comparison"] = comparison
    del val_mask
    gc.collect()
    log.info("retrain %s: fitting final refit (elapsed %.1fs)", today, perf_counter() - started)
    final = train_production(None, before=today, prepared=d)
    if final.train_range[1] >= today:
        raise ValueError("final model includes today's labels")
    del d
    gc.collect()
    log.info("retrain %s: evaluating gate and saving (elapsed %.1fs)", today, perf_counter() - started)
    ok, reasons = gate_decision(vm, current, final.n_train, gate_cfg["max_brier_degradation"], policy=gate_cfg)
    reason = "passed research gate; forward paper verification still required" if ok else "; ".join(reasons)
    version = save_version(final, "daily", {"validation": vm, "gate": {"promoted": ok, "reasons": reasons},
                                            "validation_basis": "chronological recipe check; final refit is unverified",
                                            "replaced": current["version"] if current and ok else None},
                           {"strategy": cfg.strategy, "model": cfg.model}, promote=ok, reason=reason,
                           status=None if ok else "flagged", expected_current=current["version"] if current else "")
    pruned = prune_artifacts()
    log.info("retrain %s: %s (%s), elapsed %.1fs", today, version, reason, perf_counter() - started)
    return {"version": version, "promoted": ok, "reason": reason, "val_brier": vm["brier"],
            "val_brier_baseline": vm["brier_baseline"], "val_auc": vm.get("auc"), "val_n": vm["n"],
            "n_train": final.n_train, "train_to": str(final.train_range[1]), "pruned_artifacts": pruned}
