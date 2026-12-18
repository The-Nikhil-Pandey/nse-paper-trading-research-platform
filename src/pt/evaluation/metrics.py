"""Honest evaluation metrics: classification, calibration, trading results with uncertainty."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
from scipy import stats
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score


def wilson_ci(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, centre - half), min(1.0, centre + half))


def classification_metrics(y: np.ndarray, p: np.ndarray, threshold: float = 0.5) -> dict:
    y, p = np.asarray(y), np.asarray(p)
    pred = p >= threshold
    tp, fp = int((pred & (y == 1)).sum()), int((pred & (y == 0)).sum())
    fn = int((~pred & (y == 1)).sum())
    out = {"n": len(y), "base_rate": float(y.mean()) if len(y) else float("nan"),
           "accuracy": float((pred == (y == 1)).mean()) if len(y) else float("nan"),
           "precision": tp / (tp + fp) if tp + fp else float("nan"),
           "recall": tp / (tp + fn) if tp + fn else float("nan"),
           "brier": float(brier_score_loss(y, p)) if len(y) else float("nan"),
           "brier_baseline": float(brier_score_loss(y, np.full(len(y), y.mean()))) if len(y) else float("nan")}
    if len(np.unique(y)) == 2:
        out["auc"] = float(roc_auc_score(y, p))
        out["log_loss"] = float(log_loss(y, np.clip(p, 1e-6, 1 - 1e-6)))
    return out


def calibration_table(y: np.ndarray, p: np.ndarray, bins: int = 10) -> pd.DataFrame:
    df = pd.DataFrame({"y": y, "p": p})
    df["bin"] = pd.cut(df["p"], np.linspace(0, 1, bins + 1), include_lowest=True)
    g = df.groupby("bin", observed=True).agg(n=("y", "size"), predicted=("p", "mean"), actual=("y", "mean"),
                                             wins=("y", "sum"))
    ci = [wilson_ci(int(w), int(n)) for w, n in zip(g["wins"], g["n"], strict=True)]
    g["ci_low"], g["ci_high"] = [c[0] for c in ci], [c[1] for c in ci]
    return g.reset_index()


def max_drawdown(pnl: pd.Series) -> float:
    eq = pnl.cumsum()
    return float((eq - eq.cummax().clip(lower=0)).min()) if len(eq) else 0.0


def trading_metrics(trades: pd.DataFrame, n_boot: int = 2000, seed: int = 0) -> dict:
    """trades: rows with columns net, win, breakeven_p (optional), trade_date."""
    n = len(trades)
    if n == 0:
        return {"trades": 0}
    net = trades["net"].astype(float)
    wins = int(trades["win"].sum())
    pos, neg = net[net > 0].sum(), -net[net < 0].sum()
    rng = np.random.default_rng(seed)
    boots = rng.choice(net.values, size=(n_boot, n), replace=True).mean(axis=1)
    lo, hi = wilson_ci(wins, n)
    out = {
        "trades": n, "wins": wins, "win_rate": wins / n, "win_rate_ci95": [lo, hi],
        "avg_net": float(net.mean()), "avg_net_ci95": [float(np.percentile(boots, 2.5)),
                                                       float(np.percentile(boots, 97.5))],
        "total_gross": float(trades["gross"].sum()) if "gross" in trades else float("nan"),
        "profitable_trades": int((net > 0).sum()), "profitable_rate": float((net > 0).mean()),
        "total_net": float(net.sum()), "avg_win": float(net[net > 0].mean()) if (net > 0).any() else 0.0,
        "avg_loss": float(net[net < 0].mean()) if (net < 0).any() else 0.0,
        "profit_factor": float(pos / neg) if neg > 0 else float("inf"),
        "max_drawdown": max_drawdown(net.reset_index(drop=True)),
        "total_costs": float(trades["costs"].sum()) if "costs" in trades else float("nan"),
        "p_value_mean_net_gt_0": float(stats.ttest_1samp(net, 0, alternative="greater").pvalue) if n > 2 else 1.0,
    }
    if "breakeven_p" in trades:
        be = float(trades["breakeven_p"].mean())
        out["breakeven_win_rate"] = be
        out["p_value_win_rate_gt_breakeven"] = float(stats.binomtest(wins, n, be, alternative="greater").pvalue)
    if "trade_date" in trades:
        out["days_traded"] = int(trades["trade_date"].nunique())
    return out


def select_trades(df: pd.DataFrame, p_col: str, min_p: float, min_ev: float, max_per_day: int = 2,
                  max_per_symbol_day: int = 1) -> pd.DataFrame:
    """Portfolio policy: qualifying candidates ranked by expected net profit, at most one per symbol per day
    and `max_per_day` per day."""
    q = df[(df[p_col] >= min_p) & (df["ev_net"] >= min_ev)].sort_values(["trade_date", "ev_net"],
                                                                         ascending=[True, False])
    q = q.groupby(["trade_date", "symbol"], sort=False).head(max_per_symbol_day)
    return q.groupby("trade_date", sort=False).head(max_per_day)
