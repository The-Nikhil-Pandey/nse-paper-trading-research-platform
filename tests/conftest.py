import os

import pandas as pd
import pytest

from pt.calendar.trading import TradingCalendar


def pytest_collection_modifyitems(config, items):
    for item in items:
        if "db" in item.keywords and os.environ.get("PT_TEST_DB") != "1":
            item.add_marker(pytest.mark.skip(reason="set PT_TEST_DB=1 to run DB tests"))
        if "network" in item.keywords and os.environ.get("PT_TEST_NETWORK") != "1":
            item.add_marker(pytest.mark.skip(reason="set PT_TEST_NETWORK=1 to run network tests"))


@pytest.fixture(scope="session")
def cal() -> TradingCalendar:
    return TradingCalendar("XBOM", "09:15", "15:30", {})


def make_daily(days: list[str], close: list[float] | None = None, volume: int = 1000) -> pd.DataFrame:
    close = close or [100.0 + i for i in range(len(days))]
    ts = pd.to_datetime(days).tz_localize("Asia/Kolkata") + pd.Timedelta(hours=9, minutes=15)
    return pd.DataFrame({"ts": ts.tz_convert("UTC"), "open": close, "high": [c * 1.01 for c in close],
                         "low": [c * 0.99 for c in close], "close": close, "adj_close": close,
                         "volume": [volume] * len(days)})


def make_intraday(day: str, minutes: int = 5, volume: int = 500) -> pd.DataFrame:
    start = pd.Timestamp(f"{day} 09:15", tz="Asia/Kolkata")
    ts = pd.date_range(start, pd.Timestamp(f"{day} 15:30", tz="Asia/Kolkata"), freq=f"{minutes}min",
                       inclusive="left")
    n = len(ts)
    return pd.DataFrame({"ts": ts.tz_convert("UTC"), "open": [100.0] * n, "high": [101.0] * n, "low": [99.0] * n,
                         "close": [100.5] * n, "adj_close": [100.5] * n, "volume": [volume] * n})
