"""Daily retraining with a promotion gate.

1. Challenger check: train the production config on data before the last `validation_days` trading days and
   score those unseen days (traded symbols, intraday-resolved labels only).
2. Gate: promote only if the challenger has skill (Brier below the "always predict the base rate" Brier), is not
   clearly worse than the promoted model's own recorded validation (max_brier_degradation), and its training set
   did not shrink unexpectedly (data problem). Otherwise the new version is stored as `flagged` and an alert is sent.
3. The model that is actually stored/promoted is trained on ALL labels before today.
Today's data never influences today's suggestions: training uses trade_date < today.
"""
from __future__ import annotations

import gc
import logging
from datetime import date
from time import perf_counter

import numpy as np
import pandas as pd

from pt.config import get_settings
from pt.costs.factory import get_cost_calculator
from pt.evaluation.metrics import classification_metrics
from pt.model.dataset import build_dataset
from pt.model.production import train_production
from pt.model.registry import promoted_info, prune_artifacts, save_version
from pt.model.train import add_predictions, prepare

log = logging.getLogger(__name__)
INTRADAY = ("5m", "60m")


def gate_decision(challenger: dict, current: dict | None, n_train_new: int, max_degradation: float,
                  min_train_ratio: float = 0.9) -> tuple[bool, list[str]]:
    """Pure decision function (unit-tested)."""
    reasons = []
    if not (challenger.get("brier", 1) < challenger.get("brier_baseline", 0)):
        reasons.append(f"no skill: brier {challenger.get('brier'):.4f} >= baseline "
                       f"{challenger.get('brier_baseline'):.4f}")
    if challenger.get("n", 0) < 100:
        reasons.append(f"validation sample too small (n={challenger.get('n', 0)})")
    if current:
        ref = (current.get("metrics") or {}).get("validation", {}).get("brier")
        if ref is not None and challenger.get("brier", 1) > ref + max_degradation:
            reasons.append(f"worse than promoted: brier {challenger['brier']:.4f} > {ref:.4f} + {max_degradation}")
        if current.get("n_train") and n_train_new < min_train_ratio * current["n_train"]:
            reasons.append(f"training set shrank: {n_train_new} < {min_train_ratio:.0%} of {current['n_train']}")
    return (not reasons), reasons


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
    log.info("retrain %s: fitting challenger, %d prepared rows (elapsed %.1fs)",
             today, len(d), perf_counter() - started)
    gc.collect()
    chal = train_production(None, before=val_start, prepared=d)
    val = add_predictions(d[val_mask & (d["trade_date"] >= val_start)], chal)
    vm = classification_metrics(val["win"].to_numpy(), val["p"].to_numpy())
    vm.update(window_from=str(val_start), window_to=str(days[-1]))
    del chal, val, val_mask
    gc.collect()
    log.info("retrain %s: fitting final model (elapsed %.1fs)", today, perf_counter() - started)
    final = train_production(None, before=today, prepared=d)
    del d
    gc.collect()
    log.info("retrain %s: evaluating gate and saving (elapsed %.1fs)", today, perf_counter() - started)
    current = promoted_info()
    ok, reasons = gate_decision(vm, current, final.n_train, gate_cfg["max_brier_degradation"])
    reason = "passed gate" if ok else "; ".join(reasons)
    version = save_version(final, "daily", {"validation": vm, "gate": {"promoted": ok, "reasons": reasons},
                                            "replaced": current["version"] if current and ok else None},
                           {"strategy": cfg.strategy, "model": cfg.model}, promote=ok, reason=reason,
                           status=None if ok else "flagged")
    pruned = prune_artifacts()
    log.info("retrain %s: %s (%s) val brier=%.4f auc=%.3f", today, version, reason, vm["brier"], vm.get("auc", 0))
    return {"version": version, "promoted": ok, "reason": reason, "val_brier": vm["brier"],
            "val_brier_baseline": vm["brier_baseline"], "val_auc": vm.get("auc"), "val_n": vm["n"],
            "n_train": final.n_train, "train_to": str(final.train_range[1]), "pruned_artifacts": pruned}
