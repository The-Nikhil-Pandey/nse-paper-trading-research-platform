from __future__ import annotations

import hashlib
import json
from datetime import date, datetime

import numpy as np
import pandas as pd

from pt.calendar.trading import IST
from pt.evaluation.metrics import calibration_table, max_drawdown, select_trades

PROTOCOL = "forward-v2"


def execution_protocol() -> dict:
    from pt.config import get_settings
    from pt.costs.factory import get_cost_rates
    cfg = get_settings()
    costs = get_cost_rates()
    payload = {"protocol": PROTOCOL, "strategy": cfg.strategy, "square_off": cfg.market.square_off, "costs": costs}
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
    return {"id": PROTOCOL, "hash": digest, "cost_version": str(costs["version"])}


def day_evidence(trades: pd.DataFrame, extra_bps: float = 3, n_boot: int = 2000) -> dict:
    if not np.isfinite(extra_bps) or extra_bps < 0 or n_boot < 1:
        raise ValueError("execution drag must be finite/nonnegative and bootstrap count positive")
    if trades.empty:
        return {"n": 0, "days": 0, "total_net": 0, "stressed_net": None, "avg_net_ci95": [None, None]}
    trades = trades.sort_values([c for c in ("trade_date", "exit_time", "exit_ts", "id") if c in trades])
    daily = trades.groupby("trade_date")["net"].agg(["sum", "count"])
    values = daily.to_numpy(dtype=float)
    rng = np.random.default_rng(0)
    means = np.empty(n_boot)
    for start in range(0, n_boot, 64):
        end = min(start + 64, n_boot)
        samples = rng.integers(0, len(values), size=(end - start, len(values)))
        totals = values[samples].sum(axis=1)
        means[start:end] = totals[:, 0] / totals[:, 1]
    stress = None
    columns = ["qty", "entry_price", "exit_price"]
    if all(c in trades for c in columns):
        prices = trades[columns].to_numpy(dtype=float)
        if np.isfinite(prices).all() and (prices > 0).all():
            stress = float(trades["net"].sum() - (prices[:, 0] * (prices[:, 1] + prices[:, 2])).sum() * extra_bps / 1e4)
    return {"n": len(trades), "days": len(daily), "total_net": float(trades["net"].sum()),
            "stressed_net": stress, "extra_bps_per_leg": extra_bps,
            "avg_net_ci95": np.percentile(means, [2.5, 97.5]).tolist(),
            "max_drawdown": max_drawdown(trades["net"].astype(float).reset_index(drop=True)),
            "uncertainty": "daily-cluster bootstrap; cross-day dependence and multiple testing remain"}


def policy_probe(predictions: pd.DataFrame, strategy: dict, extra_bps: float = 3) -> dict:
    rows = predictions.assign(ev_net=predictions["p"] * predictions["net_win"]
                              + (1 - predictions["p"]) * predictions["net_loss"])
    selected = select_trades(rows, "p", strategy["min_probability"], strategy["min_net_expected_profit"],
                             max_per_day=strategy["max_open_trades"])
    return {**day_evidence(selected, extra_bps),
            "basis": "triggered-candidate historical proxy, not a pre-open portfolio backtest or forward profit proof"}


def forward_cohorts(trades: pd.DataFrame, model_dates: dict, run_mode: str = "live",
                    as_of: date | None = None, blocked_dates: set | None = None) -> dict:
    as_of = as_of or datetime.now(IST).date()
    current_protocol = execution_protocol()
    required = {"accounting_entry_price", "accounting_exit_price", "qty", "net", "fill_model", "resolution",
                "timing_status", "protocol_id", "protocol_verified", "policy_hash",
                "pnl_reconciliation_error", "engine", "model_version", "cost_version", "frozen_at", "trade_date"}
    eligible = trades.iloc[:0].copy()
    if run_mode == "live" and required.issubset(trades.columns):
        columns = ["qty", "accounting_entry_price", "accounting_exit_price"]
        amounts = trades[columns].apply(pd.to_numeric, errors="coerce")
        valid_amounts = np.isfinite(amounts).all(axis=1) & amounts.gt(0).all(axis=1) & amounts["qty"].mod(1).eq(0)
        mask = ((trades["fill_model"] == "strict-bars-v2") & (trades["resolution"] == "5m")
                & (trades["timing_status"] == "timing_eligible") & (trades["protocol_id"] == PROTOCOL)
                & trades["protocol_verified"].eq(True) & trades["policy_hash"].notna()
                & trades["cost_version"].notna()
                & pd.to_numeric(trades["pnl_reconciliation_error"], errors="coerce").abs().le(0.01)
                & trades["trade_date"].lt(as_of) & ~trades["trade_date"].isin(blocked_dates or set())
                & np.isfinite(pd.to_numeric(trades["net"], errors="coerce")) & valid_amounts)
        eligible = trades[mask].copy()
        proven = []
        for row in eligible.itertuples():
            frozen = pd.to_datetime(row.frozen_at, utc=True, errors="coerce")
            valid = not pd.isna(frozen) and frozen.tz_convert("Asia/Kolkata").date() == row.trade_date
            if row.engine == "daily_ml":
                info = model_dates.get(row.model_version, {})
                trained = info.get("train_to")
                promoted = pd.to_datetime(info.get("promoted_at"), utc=True, errors="coerce")
                valid = valid and isinstance(trained, date) and trained < row.trade_date
                valid = valid and not pd.isna(promoted) and promoted <= frozen
            else:
                valid = valid and row.engine == "scalp_heuristic"
            proven.append(bool(valid))
        eligible = eligible.loc[proven]
    groups = []
    if len(eligible):
        eligible = eligible.sort_values([c for c in ("trade_date", "exit_time", "id") if c in eligible])
        eligible = eligible.assign(entry_price=eligible["accounting_entry_price"],
                                   exit_price=eligible["accounting_exit_price"])
        for key, frame in eligible.groupby(["engine", "model_version", "cost_version", "policy_hash"]):
            active = key[3] == current_protocol["hash"] and key[2] == current_protocol["cost_version"] and (
                model_dates.get(key[1], {}).get("active", False) if key[0] == "daily_ml" else key[1] == "scalp-live-v1")
            ece = None
            if key[0] == "daily_ml" and {"probability", "win"}.issubset(frame.columns):
                probabilities = pd.to_numeric(frame["probability"], errors="coerce")
                if probabilities.between(0, 1).all():
                    bins = calibration_table(frame["win"].to_numpy(), probabilities.to_numpy())
                    ece = float(((bins["predicted"] - bins["actual"]).abs() * bins["n"]).sum() / len(frame))
            groups.append(dict(zip(("engine", "model_version", "cost_version", "policy_hash"), key, strict=True))
                          | {"evidence": day_evidence(frame), "current": bool(active), "ece": ece})
    return {"protocol": PROTOCOL, "eligible_trades": len(eligible), "excluded_trades": len(trades) - len(eligible),
            "cohorts": groups, "basis": "Frozen-version/config forward paper cohorts; not randomized A/B evidence",
            "execution_validated": False,
            "limitations": "Spread, queue, partial fills and market impact remain unvalidated; paper only"}
