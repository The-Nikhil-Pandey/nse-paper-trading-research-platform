"""Model training: LightGBM classifier + time-ordered probability calibration + walk-forward validation."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date

import lightgbm as lgb
import numpy as np
import pandas as pd
from dateutil.relativedelta import relativedelta
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression

from pt.costs.base import CostCalculator
from pt.features.technical import CONTEXT_COLS, OPEN_COLS, PRE_OPEN_COLS
from pt.model.dataset import CANDIDATE_COLS
from pt.paper.pnl import expected_net

log = logging.getLogger(__name__)

CATEGORICAL = {"base_setup": None, "pivot_method": None, "symbol": None}
DEFAULT_PARAMS = dict(objective="binary", learning_rate=0.03, n_estimators=300, num_leaves=15, max_depth=5,
                      min_child_samples=60, subsample=0.8, subsample_freq=1, colsample_bytree=0.7,
                      reg_lambda=2.0, verbose=-1, random_state=42, n_jobs=4)


def feature_columns(df: pd.DataFrame, use_open: bool = True) -> list[str]:
    cols = PRE_OPEN_COLS + (OPEN_COLS if use_open else []) + CANDIDATE_COLS
    cols += [c for c in CONTEXT_COLS if c in df.columns]
    return cols + [c for c in df.columns if c.startswith(tuple(f"{k}=" for k in CATEGORICAL))]


def prepare(df: pd.DataFrame, calc: CostCalculator, strat: dict) -> pd.DataFrame:
    """Triggered candidates with one-hot categoricals and per-row win/loss net values for EV."""
    d = df[df["triggered"] & (df["qty"] > 0)].copy()
    for c in CATEGORICAL:
        for v in sorted(df[c].unique()):
            d[f"{c}={v}"] = (d[c] == v).astype(int)
    ev = [expected_net(calc, strat["segment"], r.side, r.kind, r.entry, r.target, r.stop, int(r.qty), 0.5,
                       strat["slippage_bps"]) for r in d.itertuples()]
    d["net_win"] = [e["net_win"] for e in ev]
    d["net_loss"] = [e["net_loss"] for e in ev]
    d["breakeven_p"] = [e["breakeven_p"] for e in ev]
    d["trade_date"] = pd.to_datetime(d["trade_date"]).dt.date
    return d.sort_values(["trade_date", "symbol", "pivot_method", "setup"]).reset_index(drop=True)


@dataclass
class CalibratedModel:
    features: list[str]
    model: lgb.LGBMClassifier
    calibrator: object
    calib_method: str
    train_range: tuple[date, date]
    n_train: int
    params: dict = field(default_factory=dict)
    # realized net of non-winning trades as a fraction of a full stop-out, per base setup (training data only).
    # Time exits make a typical non-win cheaper than a full stop.
    loss_factor: dict = field(default_factory=dict)

    def expected_loss_factor(self, base_setup: pd.Series) -> np.ndarray:
        return base_setup.map(self.loss_factor).fillna(1.0).to_numpy()

    def predict_raw(self, X: pd.DataFrame) -> np.ndarray:
        return self.model.predict_proba(X[self.features])[:, 1]

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        raw = self.predict_raw(X)
        if self.calib_method == "isotonic":
            return self.calibrator.predict(raw)
        return self.calibrator.predict_proba(_logit(raw).reshape(-1, 1))[:, 1]

    def feature_importance(self) -> pd.Series:
        return pd.Series(self.model.booster_.feature_importance("gain"), index=self.features).sort_values(
            ascending=False)


def _logit(p: np.ndarray) -> np.ndarray:
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


def fit_calibrated(d: pd.DataFrame, features: list[str], params: dict | None = None, calib_method: str = "isotonic",
                   calib_frac: float = 0.25) -> CalibratedModel:
    """Fit on the earlier (1 - calib_frac) of dates, calibrate on the most recent calib_frac (time-ordered,
    no shuffling). Isotonic falls back to sigmoid when the calibration slice is small."""
    params = {**DEFAULT_PARAMS, **(params or {})}
    dates = np.array(sorted(d["trade_date"].unique()))
    cut = dates[int(len(dates) * (1 - calib_frac))]
    fit, cal = d[d["trade_date"] < cut], d[d["trade_date"] >= cut]
    model = lgb.LGBMClassifier(**params).fit(fit[features], fit["win"])
    raw = model.predict_proba(cal[features])[:, 1]
    method = calib_method if (calib_method != "isotonic" or len(cal) >= 400) else "sigmoid"
    if method == "isotonic":
        calibrator = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0).fit(raw, cal["win"])
    else:
        calibrator = LogisticRegression(C=1.0).fit(_logit(raw).reshape(-1, 1), cal["win"])
    losers = d[d["win"] == 0]
    lf = (losers.groupby("base_setup")["net"].mean() / losers.groupby("base_setup")["net_loss"].mean())
    lf = lf.clip(lower=0.3, upper=1.0).round(3).to_dict()       # bounded: never assume losses are tiny
    return CalibratedModel(features, model, calibrator, method, (d["trade_date"].min(), d["trade_date"].max()),
                           len(d), params, lf)


def add_predictions(d: pd.DataFrame, m: CalibratedModel) -> pd.DataFrame:
    out = d.copy()
    out["p_raw"] = m.predict_raw(out)
    out["p"] = m.predict(out)
    out["ev_net"] = out["p"] * out["net_win"] + (1 - out["p"]) * out["net_loss"] * m.expected_loss_factor(
        out["base_setup"])
    return out


def walk_forward(d: pd.DataFrame, features: list[str], start: date, end: date, test_months: int = 3,
                 train_years: float | None = None, min_train_days: int = 180, **fit_kw) -> tuple[pd.DataFrame, list]:
    """Train on data before each fold, predict the next `test_months`; roll forward.
    train_years=None -> expanding window; otherwise a rolling window of that length."""
    preds, folds = [], []
    fold_start = start
    while fold_start < end:
        fold_end = min(fold_start + relativedelta(months=test_months), end)
        lo = date.min if train_years is None else fold_start - relativedelta(months=int(train_years * 12))
        tr = d[(d["trade_date"] >= lo) & (d["trade_date"] < fold_start)]
        te = d[(d["trade_date"] >= fold_start) & (d["trade_date"] < fold_end)]
        if tr["trade_date"].nunique() >= min_train_days and len(te):
            m = fit_calibrated(tr, features, **fit_kw)
            p = add_predictions(te, m)
            p["fold"] = len(folds)
            preds.append(p)
            folds.append({"fold": len(folds), "train_from": str(tr["trade_date"].min()), "train_to": str(
                tr["trade_date"].max()), "test_from": str(fold_start), "test_to": str(fold_end),
                "n_train": len(tr), "n_test": len(te), "calibration": m.calib_method})
        fold_start = fold_end
    return (pd.concat(preds, ignore_index=True) if preds else pd.DataFrame()), folds
