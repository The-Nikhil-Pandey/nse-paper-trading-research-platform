from datetime import date, datetime

import pandas as pd
import pytest

from pt.api import queries


@pytest.mark.parametrize("mode,entry,frozen,expected", [
    ("live", datetime(2026, 12, 18, 3, 50), datetime(2026, 12, 18, 3, 58), "pre_creation"),
    ("live", datetime(2026, 12, 18, 4), datetime(2026, 12, 18, 3, 58), "timing_eligible"),
    ("live", datetime(2026, 12, 18, 4), datetime(2026, 12, 18, 4), "timing_eligible"),
    ("live", datetime(2026, 12, 18, 4), None, "unknown"),
    ("live", None, datetime(2026, 12, 18, 4), "not_entered"),
    ("replay", datetime(2026, 12, 18, 3, 50), datetime(2026, 12, 18, 4), "replay"),
])
def test_timing_status(mode, entry, frozen, expected):
    assert queries.timing_status(mode, entry, frozen) == expected


@pytest.mark.parametrize("eligible", [True, False])
def test_performance_separates_recorded_history_without_mutating(monkeypatch, eligible):
    rows = [{"id": i, "trade_date": date(2026, 12, 18), "status": "target_hit" if net > 0 else "stop_hit",
             "net": net, "costs": 10.0, "gross": net + 10, "win": int(net > 0), "probability": 0.55,
             "symbol": "INFY", "setup": "s1_bounce|T=P|S=0.35", "ambiguous": False,
             "timing_status": timing}
            for i, (net, timing) in enumerate([(100.0, "timing_eligible" if eligible else "unknown"),
                                               (500.0, "pre_creation"), (-600.0, "pre_creation")])]
    df = pd.DataFrame(rows)
    original = df.copy(deep=True)
    monkeypatch.setattr(queries, "trades_df", lambda *args: df)
    result = queries.performance("live")
    assert result["integrity"]["recorded_trades"] == 3
    assert result["integrity"]["recorded_net"] == 0
    assert result["integrity"]["excluded_trades"] == (2 if eligible else 3)
    assert result["integrity"]["excluded_net"] == (-100 if eligible else 0)
    assert result["metrics"]["trades"] == int(eligible)
    if eligible:
        assert result["metrics"]["total_net"] == 100
    else:
        assert result["monthly"] == []
    assert len(queries.trades("live")) == 3
    assert "pre_creation" in queries.trades_csv("live")
    pd.testing.assert_frame_equal(df, original)
