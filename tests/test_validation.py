from datetime import date

import numpy as np
import pandas as pd

from pt.config import ValidationCfg
from pt.data.validation import validate_bars
from tests.conftest import make_daily, make_intraday

CFG = ValidationCfg()


def checks(issues, sev=None):
    return [i.check for i in issues if sev is None or i.severity == sev]


def test_clean_daily_has_no_issues(cal):
    df = make_daily(["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"])
    out, issues = validate_bars(df, "1d", cal, CFG)
    assert len(out) == 5 and issues == []


def test_nan_and_nonpositive_rows_rejected_and_logged(cal):
    df = make_daily(["2026-11-02", "2026-11-03", "2026-11-04"])
    df.loc[1, "close"] = np.nan
    df.loc[2, "low"] = 0
    out, issues = validate_bars(df, "1d", cal, CFG)
    assert len(out) == 1
    assert sorted(checks(issues, "error")) == ["nan_values", "non_positive_price"]
    assert "missing_session" not in checks(issues)  # expected_range defaults to observed days


def test_ohlc_inconsistency_error_vs_minor(cal):
    df = make_daily(["2026-11-02", "2026-11-03"])
    df.loc[0, "high"] = df.loc[0, "close"] * 0.9      # 10% below close -> reject
    df.loc[1, "high"] = df.loc[1, "close"] * 0.999    # 0.1% -> warning, kept
    out, issues = validate_bars(df, "1d", cal, CFG)
    assert len(out) == 1
    assert "ohlc_inconsistent" in checks(issues, "error")
    assert "ohlc_minor_inconsistency" in checks(issues, "warning")


def test_duplicates_keep_last(cal):
    df = make_daily(["2026-11-02", "2026-11-03"])
    dup = df.iloc[[1]].copy()
    dup["close"] = 999.0
    dup["high"] = 1000.0
    out, issues = validate_bars(pd.concat([df, dup]), "1d", cal, CFG)
    assert len(out) == 2 and out.iloc[-1]["close"] == 999.0
    assert checks(issues) == ["duplicate_ts"]


def test_missing_session_and_non_trading_day(cal):
    # 2026-11-04 missing; 2026-11-07 is Saturday
    df = make_daily(["2026-11-02", "2026-11-03", "2026-11-05", "2026-11-07"])
    _, issues = validate_bars(df, "1d", cal, CFG, expected_range=(date(2026, 11, 2), date(2026, 11, 6)))
    missing = [i.details["date"] for i in issues if i.check == "missing_session"]
    assert missing == ["2026-11-04", "2026-11-06"]
    assert "bar_on_non_trading_day" in checks(issues)


def test_zero_volume_daily_flagged(cal):
    df = make_daily(["2026-11-02", "2026-11-03"])
    df.loc[1, "volume"] = 0
    _, issues = validate_bars(df, "1d", cal, CFG)
    assert checks(issues) == ["zero_volume"]


def test_outlier_return_flagged_and_split_explains(cal):
    days = [d.date().isoformat() for d in pd.bdate_range("2026-06-01", periods=60)]
    days = [d for d in days if cal.is_trading_day(date.fromisoformat(d))]
    rng = np.random.default_rng(0)
    close = list(100 * np.exp(np.cumsum(rng.normal(0, 0.01, len(days)))))
    close[-1] = close[-2] * 0.5
    df = make_daily(days, close)
    _, issues = validate_bars(df, "1d", cal, CFG)
    assert [i.severity for i in issues if i.check == "outlier_return"] == ["warning"]
    split_day = date.fromisoformat(days[-1])
    _, issues = validate_bars(df, "1d", cal, CFG, split_dates={split_day})
    assert [i.severity for i in issues if i.check == "outlier_return"] == ["info"]


def test_intraday_complete_session_clean(cal):
    df = make_intraday("2026-11-05")
    assert len(df) == 75
    _, issues = validate_bars(df, "5m", cal, CFG)
    assert issues == []


def test_intraday_open_bar_zero_volume_is_info_quirk(cal):
    df = make_intraday("2026-11-05")
    df.loc[0, "volume"] = 0
    df.loc[10, "volume"] = 0
    _, issues = validate_bars(df, "5m", cal, CFG)
    assert {(i.check, i.severity) for i in issues} == {("zero_volume_open_bar", "info"),
                                                       ("zero_volume_bars", "warning")}


def test_intraday_gap_and_incomplete(cal):
    df = make_intraday("2026-11-05").drop(index=range(20, 30)).reset_index(drop=True)
    _, issues = validate_bars(df, "5m", cal, CFG)
    sev = {i.check: i.severity for i in issues}
    assert sev["intraday_gap"] == "warning"
    assert sev["incomplete_session"] == "warning"   # 65/75 < 95%
