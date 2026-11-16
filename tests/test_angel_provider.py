"""AngelOneProvider: candle parsing, chunking, and corporate-action adjustment (mocked)."""
from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd
import pytest

from pt.config import RetryCfg, SymbolCfg
from pt.data.angel import AngelOneProvider

SYM = SymbolCfg(code="TST", yfinance="TST.NS")


def make_provider(candles, actions=None):
    p = AngelOneProvider(RetryCfg(attempts=1, initial_wait_s=0, max_wait_s=1),
                         Path("/tmp/x"), min_interval_s=0)
    p._candles = lambda token, interval, s, e: candles
    p._token = lambda s: "999"
    if actions is None:
        p._actions = lambda s: pd.DataFrame(columns=["ex_date", "action_type", "value"])
    else:
        p._actions = lambda s: actions
    return p


def candle(day, minute=0, o=100.0, h=101.0, lo=99.0, c=100.5, v=1000):
    return [f"2026-11-{day:02d}T09:{15 + minute:02d}:00", o, h, lo, c, v]


def test_parse_5m_bars():
    p = make_provider([candle(10), candle(10, 5)])
    df = p.get_bars(SYM, "5m", datetime(2026, 11, 1, tzinfo=UTC),
                    datetime(2026, 11, 20, tzinfo=UTC))
    assert len(df) == 2
    assert df["ts"].iloc[0] == pd.Timestamp("2026-11-10T03:45:00Z")  # 09:15 IST
    assert df["close"].iloc[1] == 100.5
    assert df["volume"].dtype.kind == "i"


def test_split_adjustment_halves_earlier_prices():
    # 1:1 bonus on 2026-11-12: raw pre-bonus prices are 2x
    candles = [candle(10, 0, 200, 202, 198, 200, 500), candle(13, 0, 100, 101, 99, 100, 1000)]
    acts = pd.DataFrame([{"ex_date": date(2026, 11, 12), "action_type": "split", "value": 2.0}])
    p = make_provider(candles, acts)
    df = p.get_bars(SYM, "5m", datetime(2026, 11, 1, tzinfo=UTC),
                    datetime(2026, 11, 20, tzinfo=UTC))
    assert df["close"].iloc[0] == pytest.approx(100.0)   # 200 / 2
    assert df["close"].iloc[1] == pytest.approx(100.0)
    assert df["volume"].iloc[0] == 1000                  # 500 * 2


def test_dividend_adjusts_adj_close_only():
    candles = [candle(10, 0, 100, 101, 99, 100, 500), candle(13, 0, 98, 99, 97, 98, 600)]
    acts = pd.DataFrame([{"ex_date": date(2026, 11, 12), "action_type": "dividend", "value": 1.0}])
    p = make_provider(candles, acts)
    df = p.get_bars(SYM, "5m", datetime(2026, 11, 1, tzinfo=UTC),
                    datetime(2026, 11, 20, tzinfo=UTC))
    assert df["close"].iloc[0] == pytest.approx(100.0)        # raw close unchanged by dividend
    # factor = 1 - div/close_prev_session = 1 - 1/100 = 0.99 applied to bars before ex-date
    assert df["adj_close"].iloc[0] == pytest.approx(99.0)
    assert df["adj_close"].iloc[1] == pytest.approx(98.0)


def test_daily_bars_restamped_to_session_open():
    p = make_provider([["2026-11-10T00:00:00", 100, 101, 99, 100.5, 1000]])
    df = p.get_bars(SYM, "1d", datetime(2026, 11, 1, tzinfo=UTC),
                    datetime(2026, 11, 20, tzinfo=UTC))
    assert df["ts"].iloc[0] == pd.Timestamp("2026-11-10T03:45:00Z")


def test_index_symbols_rejected():
    p = make_provider([])
    with pytest.raises(Exception, match="index"):
        p.get_bars(SymbolCfg(code="NIFTY", yfinance="^NSEI", is_index=True), "1d",
                   datetime(2026, 1, 1, tzinfo=UTC),
                   datetime(2026, 1, 2, tzinfo=UTC))
