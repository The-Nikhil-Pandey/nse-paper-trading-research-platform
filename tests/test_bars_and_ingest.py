"""Incomplete-bar removal (leakage guard) and append-only version diffing."""
from datetime import datetime

import pandas as pd

from pt.calendar.trading import IST
from pt.data.bars import drop_incomplete
from pt.data.ingest import diff_against_current
from tests.conftest import make_daily, make_intraday


def test_forming_intraday_bars_dropped(cal):
    df = make_intraday("2026-11-05")
    now = datetime(2026, 11, 5, 10, 2, tzinfo=IST)  # 10:00 bar still forming at 10:02; 09:55 bar closed at 10:00
    out, dropped = drop_incomplete(df, "5m", now, cal)
    assert out["ts"].max().tz_convert(IST).strftime("%H:%M") == "09:55"
    assert dropped == len(df) - len(out)


def test_last_60m_bar_ends_at_session_close(cal):
    df = make_intraday("2026-11-05", minutes=60)  # last bar 15:15 -> ends 15:30, not 16:15
    out, _ = drop_incomplete(df, "60m", datetime(2026, 11, 5, 15, 31, tzinfo=IST), cal)
    assert len(out) == len(df) == 7


def test_today_daily_bar_dropped_until_after_close_buffer(cal):
    df = make_daily(["2026-11-04", "2026-11-05"])
    out, d = drop_incomplete(df, "1d", datetime(2026, 11, 5, 15, 45, tzinfo=IST), cal)
    assert len(out) == 1 and d == 1
    out, d = drop_incomplete(df, "1d", datetime(2026, 11, 5, 16, 1, tzinfo=IST), cal)
    assert len(out) == 2 and d == 0


def _current_from(df: pd.DataFrame, version: int = 1) -> pd.DataFrame:
    c = df.copy()
    c["ts"] = c["ts"].dt.tz_convert("UTC").dt.tz_localize(None)
    c["version"] = version
    return c


def test_diff_new_unchanged_revised():
    stored = make_daily(["2026-11-02", "2026-11-03"])
    fetched = make_daily(["2026-11-02", "2026-11-03", "2026-11-04"])
    fetched.loc[1, "close"] = fetched.loc[1, "close"] * 1.01   # provider revised one bar
    new, revised, unchanged = diff_against_current(fetched, _current_from(stored, version=2))
    assert len(new) == 1 and new.iloc[0]["version"] == 1
    assert len(revised) == 1 and revised.iloc[0]["version"] == 3
    assert revised.iloc[0]["prev_values"]["close"] == stored.loc[1, "close"]
    assert unchanged == 1


def test_diff_is_idempotent_and_tolerates_float_noise():
    stored = make_daily(["2026-11-02", "2026-11-03"])
    fetched = stored.copy()
    fetched["close"] = fetched["close"] * (1 + 1e-9)
    new, revised, unchanged = diff_against_current(fetched, _current_from(stored))
    assert len(new) == 0 and len(revised) == 0 and unchanged == 2


def test_diff_volume_change_is_revision():
    stored = make_daily(["2026-11-02"])
    fetched = stored.copy()
    fetched["volume"] = 2000
    _, revised, _ = diff_against_current(fetched, _current_from(stored))
    assert len(revised) == 1
