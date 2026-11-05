"""Provider contract tests with yfinance mocked (no network)."""
from datetime import datetime, timedelta

import pandas as pd
import pytest

from pt.calendar.trading import IST
from pt.config import RetryCfg, SymbolCfg
from pt.data import yfinance_provider as yp
from pt.data.base import BAR_COLUMNS

SYM = SymbolCfg(code="HDFCBANK", yfinance="HDFCBANK.NS")


class FakeTicker:
    calls: list = []
    frame: pd.DataFrame = pd.DataFrame()
    fail_times = 0

    def __init__(self, t):
        self.t = t

    def history(self, **kw):
        FakeTicker.calls.append(kw)
        if FakeTicker.fail_times > 0:
            FakeTicker.fail_times -= 1
            raise ConnectionError("boom")
        return FakeTicker.frame

    @property
    def actions(self):
        idx = pd.DatetimeIndex([pd.Timestamp("2025-08-26 09:15", tz="Asia/Kolkata"),
                                pd.Timestamp("2026-06-19 09:15", tz="Asia/Kolkata")])
        return pd.DataFrame({"Dividends": [0.0, 13.0], "Stock Splits": [2.0, 0.0]}, index=idx)


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setattr(yp.yf, "Ticker", FakeTicker)
    FakeTicker.calls, FakeTicker.fail_times = [], 0
    return yp.YFinanceProvider(RetryCfg(attempts=3, initial_wait_s=0, max_wait_s=0))


def _yf_daily(days):
    idx = pd.DatetimeIndex(pd.to_datetime(days)).tz_localize("Asia/Kolkata")
    n = len(days)
    return pd.DataFrame({"Open": [10.0] * n, "High": [11.0] * n, "Low": [9.0] * n, "Close": [10.5] * n,
                         "Adj Close": [10.2] * n, "Volume": [100] * n}, index=idx)


def test_daily_bars_restamped_to_session_open_utc(provider):
    FakeTicker.frame = _yf_daily(["2026-11-04", "2026-11-05"])
    df = provider.get_bars(SYM, "1d", datetime(2026, 11, 1, tzinfo=IST), datetime(2026, 11, 6, tzinfo=IST))
    assert list(df.columns) == BAR_COLUMNS
    assert df["ts"].iloc[0] == pd.Timestamp("2026-11-04 03:45", tz="UTC")
    assert FakeTicker.calls[0]["auto_adjust"] is False


def test_intraday_start_clamped_to_provider_limit(provider):
    FakeTicker.frame = pd.DataFrame()
    now = datetime.now(IST)
    provider.get_bars(SYM, "5m", now - timedelta(days=200), now)
    assert FakeTicker.calls[0]["start"] >= now - timedelta(days=60)


def test_retries_then_succeeds(provider):
    FakeTicker.frame = _yf_daily(["2026-11-05"])
    FakeTicker.fail_times = 2
    df = provider.get_bars(SYM, "1d", datetime(2026, 11, 1, tzinfo=IST), datetime(2026, 11, 6, tzinfo=IST))
    assert len(df) == 1 and len(FakeTicker.calls) == 3


def test_corporate_actions_parsed(provider):
    ca = provider.get_corporate_actions(SYM)
    assert set(map(tuple, ca[["action_type", "value"]].values.tolist())) == {("split", 2.0), ("dividend", 13.0)}
