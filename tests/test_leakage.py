"""Look-ahead leakage tests: features/pivots for day D must not change when D's (or later) data changes,
except the explicitly allowed opening price of D."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from pt.features.pivots import LEVELS, pivot_levels, pivot_table
from pt.features.technical import CONTEXT_COLS, OPEN_COLS, PRE_OPEN_COLS, asof_previous, build_features, context_eod


def synthetic_daily(n=150, seed=1) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    days = [d.date() for d in pd.bdate_range("2025-01-01", periods=n)]
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.012, n)))
    o = c * (1 + rng.normal(0, 0.004, n))
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.006, n)))
    lo = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.006, n)))
    v = rng.integers(1_000_000, 5_000_000, n).astype(float)
    df = pd.DataFrame({"open": o, "high": h, "low": lo, "close": c, "adj_close": c * 0.98, "volume": v,
                       "source": "1d"}, index=pd.Index(days, name="trade_date"))
    return df


def ctx_frames(n=150) -> dict:
    return {k: synthetic_daily(n, seed=s) for k, s in (("NIFTY", 7), ("BANKNIFTY", 8), ("INDIAVIX", 9))}


@pytest.mark.parametrize("method", ["classic", "fibonacci", "camarilla"])
def test_features_for_day_d_ignore_d_and_future_except_open(method):
    daily = synthetic_daily()
    ctx = ctx_frames()
    base = build_features(daily, method, context_eod(ctx))
    d = daily.index[100]
    tampered = daily.copy()
    tampered.loc[d:, ["high", "low", "close", "adj_close", "volume"]] *= 1.37   # D and after
    tampered.loc[daily.index[101]:, "open"] *= 1.37                               # future opens
    tctx = {k: v.copy() for k, v in ctx.items()}
    for v in tctx.values():
        v.loc[d:, ["open", "high", "low", "close", "adj_close"]] *= 1.5
    after = build_features(tampered, method, context_eod(tctx))
    cols = PRE_OPEN_COLS + OPEN_COLS + CONTEXT_COLS + [f"pv_{lv}" for lv in LEVELS]
    pd.testing.assert_series_equal(base.loc[d, cols], after.loc[d, cols], check_names=False)


def test_pre_open_features_ignore_day_d_open():
    daily = synthetic_daily()
    base = build_features(daily)
    d = daily.index[100]
    t = daily.copy()
    t.loc[d, "open"] *= 1.05
    after = build_features(t)
    pd.testing.assert_series_equal(base.loc[d, PRE_OPEN_COLS], after.loc[d, PRE_OPEN_COLS], check_names=False)
    assert base.loc[d, "open_gap_atr"] != after.loc[d, "open_gap_atr"]   # open features do use it (allowed)


def test_pivots_use_previous_session_only():
    daily = synthetic_daily(10)
    piv = pivot_table(daily, "classic")
    d, prev = daily.index[5], daily.index[4]
    exp = pivot_levels(daily.at[prev, "high"], daily.at[prev, "low"], daily.at[prev, "close"], "classic")
    assert piv.loc[d, "P"] == pytest.approx(exp["P"])
    assert piv.loc[d, "source_date"] == prev
    assert daily.index[0] not in piv.index


def test_context_asof_excludes_same_day_and_stale():
    eod = pd.DataFrame({"x": [1.0, 2.0, 3.0]}, index=[date(2026, 1, 1), date(2026, 1, 2), date(2026, 1, 20)])
    out = asof_previous(eod, pd.Index([date(2026, 1, 2), date(2026, 1, 5), date(2026, 1, 20)]))
    assert out["x"].tolist()[:2] == [1.0, 2.0]          # same-day value never used
    assert np.isnan(out["x"].iloc[2])                     # last prior value is 18 days old -> stale


def test_classic_pivot_formula():
    lv = pivot_levels(110, 90, 100, "classic")
    assert lv == {"P": 100, "R1": 110, "S1": 90, "R2": 120, "S2": 80, "R3": 130, "S3": 70}


def test_fibonacci_and_camarilla_formulas():
    f = pivot_levels(110, 90, 100, "fibonacci")
    assert f["R1"] == pytest.approx(107.64) and f["S2"] == pytest.approx(87.64) and f["R3"] == 120
    c = pivot_levels(110, 90, 100, "camarilla")
    assert c["R1"] == pytest.approx(100 + 20 * 1.1 / 12) and c["S3"] == pytest.approx(100 - 20 * 1.1 / 4)
