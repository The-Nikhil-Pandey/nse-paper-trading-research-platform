"""Production training with the accepted configuration (config: model.production)."""
from __future__ import annotations

from datetime import date

import pandas as pd
from dateutil.relativedelta import relativedelta

from pt.config import get_settings
from pt.costs.factory import get_cost_calculator
from pt.model.train import CalibratedModel, feature_columns, fit_calibrated, prepare


def train_production(dataset: pd.DataFrame, before: date | None = None,
                     prepared: pd.DataFrame | None = None) -> CalibratedModel:
    """Train on labeled candidates with trade_date < `before` (default: everything).
    Leakage guard: rows on/after `before` are never seen."""
    cfg = get_settings()
    pc = cfg.model["production"]
    d = prepared if prepared is not None else prepare(dataset, get_cost_calculator(), cfg.strategy)
    if before is not None:
        d = d[d["trade_date"] < before]
    if not pc["universe"]:
        d = d[d["is_trade_symbol"]]
    if pc.get("train_years"):
        d = d[d["trade_date"] >= d["trade_date"].max() - relativedelta(months=int(pc["train_years"] * 12))]
    feats = feature_columns(d, pc.get("use_open", True), pc["trigger_time"])
    m = fit_calibrated(d, feats, calib_method=cfg.model["calibration"], half_life_days=pc.get("half_life_days"),
                       calib_rows=d["is_trade_symbol"])
    m.config = dict(pc)
    return m
