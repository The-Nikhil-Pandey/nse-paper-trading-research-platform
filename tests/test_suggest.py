"""Suggestion generation: no look-ahead, entry-time windows, abstain-by-default selection."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from pt.config import get_settings, load_yaml
from pt.costs.config_calculator import ConfigCostCalculator
from pt.model.production import train_production
from pt.strategy.suggest import build_day_candidates, masked_daily, plan_day, score_candidates, select
from tests.test_leakage import synthetic_daily

STRAT = get_settings().strategy
CALC = ConfigCostCalculator(load_yaml("costs.yaml"))


def test_masked_daily_hides_day_values(cal):
    daily = synthetic_daily(80)
    d = daily.index[70]
    m = masked_daily(daily, d, 123.0)
    assert m.index[-1] == d and m.at[d, "open"] == 123.0
    assert m.loc[d, ["high", "low", "close", "volume"]].isna().all()
    assert (m.index <= d).all()


def test_day_candidates_ignore_day_and_future_data(cal):
    daily = synthetic_daily(150)
    days = [x for x in daily.index if cal.is_trading_day(x)]
    daily = daily.loc[days]
    d = daily.index[120]
    o = float(daily.at[d, "open"])
    base = build_day_candidates(d, {"X": daily}, {"X": o}, None, cal, STRAT)
    t = daily.copy()
    t.loc[d:, ["high", "low", "close", "adj_close", "volume"]] *= 1.4
    t.loc[daily.index[121]:, "open"] *= 1.4
    after = build_day_candidates(d, {"X": t}, {"X": o}, None, cal, STRAT)
    pd.testing.assert_frame_equal(base, after)


class StubModel:
    """p depends only on entry time: 0.8 before 11:15 (minutes < 120), 0.4 later."""
    features = ["entry_minutes", "rr"]
    loss_factor: dict = {}

    def predict(self, X):
        return np.where(X["entry_minutes"] < 120, 0.8, 0.4)

    def expected_loss_factor(self, s):
        return np.full(len(s), 0.5)

    def reliability(self, p):
        return {"n": 200, "ci_low": p - 0.05, "ci_high": p + 0.05}

    def contributions(self, X):
        return pd.DataFrame({"entry_minutes": 0.3, "rr": -0.1}, index=X.index)


def _cands(n=1, symbol="HDFCBANK", side="buy", entry=1000.0, target=1015.0, stop=995.0):
    rows = [{"symbol": symbol, "trade_date": date(2026, 11, 5), "pivot_method": "classic",
             "setup": "s1_bounce|T=P|S=0.35", "base_setup": "s1_bounce", "side": side, "kind": "limit",
             "entry_level": "S1", "target_level": "P", "entry": entry, "target": target, "stop": stop, "atr": 15.0,
             "open": 1005.0, "qty": 100, "rr": abs(target - entry) / abs(entry - stop), "risk_atr": 0.33}] * n
    return pd.DataFrame(rows)


def test_entry_time_window_is_first_contiguous_qualifying_run(cal):
    s = score_candidates(_cands(), StubModel(), STRAT, CALC, cal)
    r = s.iloc[0]
    assert r["qualifies"]
    assert r["window_from_min"] == 5          # 09:20
    assert r["window_until_min"] == 120       # valid only until 11:15
    assert r["p"] == pytest.approx(0.8)


def test_not_qualifying_when_ev_below_threshold(cal):
    s = score_candidates(_cands(target=1001.0), StubModel(), STRAT, CALC, cal)   # tiny target -> EV < 100
    assert not s.iloc[0]["qualifies"]


def test_select_one_per_symbol_max_two(cal):
    df = pd.concat([_cands(symbol="A"), _cands(symbol="A", target=1020), _cands(symbol="B"), _cands(symbol="C")],
                   ignore_index=True)
    s = score_candidates(df, StubModel(), STRAT, CALC, cal)
    sel = select(s, STRAT)
    assert len(sel) == 2 and sel["symbol"].is_unique


def test_plan_day_no_trade_reason(cal):
    daily = synthetic_daily(150)
    daily = daily.loc[[x for x in daily.index if cal.is_trading_day(x)]]
    d = daily.index[120]

    class Never(StubModel):
        def predict(self, X):
            return np.full(len(X), 0.2)
    plan = plan_day(d, {"X": daily}, {"X": float(daily.at[d, "open"])}, None, Never(), "test", cal, STRAT, CALC)
    assert plan.decision["status"] == "no_trade" and plan.suggestions == []
    assert "No" in plan.decision["reason"]


def test_train_production_never_sees_rows_on_or_after_cutoff():
    rng = np.random.default_rng(0)
    days = [x.date() for x in pd.bdate_range("2024-01-01", periods=400)]
    n = 6000
    d = pd.DataFrame({"trade_date": rng.choice(days, n), "symbol": rng.choice(["HDFCBANK", "TCS"], n),
                      "base_setup": "s1_bounce", "pivot_method": "classic", "win": rng.integers(0, 2, n),
                      "net": rng.normal(-50, 300, n), "net_loss": -900.0, "net_win": 500.0,
                      "resolution": "60m", "entry_minutes": 60.0})
    d["is_trade_symbol"] = d["symbol"] == "HDFCBANK"
    from pt.features.technical import OPEN_COLS, PRE_OPEN_COLS
    for c in ["rr", "reward_atr", "risk_atr", "entry_dist_open_atr", "is_buy", "is_limit"] + PRE_OPEN_COLS + OPEN_COLS:
        d[c] = rng.normal(size=n)
    d = d.sort_values("trade_date").reset_index(drop=True)
    cutoff = days[300]
    m = train_production(None, before=cutoff, prepared=d)
    assert m.train_range[1] < cutoff
