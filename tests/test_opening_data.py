import time
from datetime import date, datetime, timedelta
from threading import Event
from types import SimpleNamespace
from unittest.mock import MagicMock

import pandas as pd
import pytest

from pt.calendar.trading import IST
from pt.jobs import daily
from pt.model import registry
from pt.strategy import store, suggest

DAY = date(2026, 12, 18)
NOW = datetime(2026, 12, 18, 9, 22, tzinfo=IST)


def frame(stamp="2026-12-18 09:15", price=1000.0):
    return pd.DataFrame({"ts": pd.DatetimeIndex([stamp], tz=IST), "open": [price]})


@pytest.fixture
def opening(monkeypatch, cal):
    source = MagicMock()
    source.name = "synthetic"
    source.get_bars.return_value = frame()
    cfg = SimpleNamespace(symbol=lambda sym: SimpleNamespace(code=sym), strategy={})
    monkeypatch.setattr(daily, "get_settings", lambda: cfg)
    monkeypatch.setattr(daily, "get_calendar", lambda: cal)
    monkeypatch.setattr(daily, "get_provider", lambda: source)
    monkeypatch.setattr(daily, "live_providers", lambda: (source,), raising=False)
    monkeypatch.setattr(daily, "_now", lambda: NOW)
    monkeypatch.setattr(daily, "_skip_if_holiday", lambda day: None)
    monkeypatch.setattr(daily, "get_cost_calculator", lambda: None)
    monkeypatch.setattr(daily, "run_job", lambda name, day, body, **kwargs: body())
    monkeypatch.setattr(daily, "send", MagicMock())
    monkeypatch.setattr(registry, "load_promoted", lambda: ("test-model", SimpleNamespace(features=[])))
    md = MagicMock()
    monkeypatch.setattr(daily.MarketData, "load", md)
    plan = MagicMock(return_value=SimpleNamespace(suggestions=[], decision={"reason": "synthetic"}))
    freeze = MagicMock(return_value={"frozen": True})
    monkeypatch.setattr(suggest, "plan_day", plan)
    monkeypatch.setattr(store, "freeze_plan", freeze)

    def forbidden():
        raise AssertionError("opening unit test attempted database access")

    monkeypatch.setattr(daily, "session_scope", forbidden)
    monkeypatch.setattr(daily, "_trade_symbols", lambda: ["INFY"])
    return SimpleNamespace(source=source, plan=plan, freeze=freeze, md=md)


@pytest.mark.parametrize("stamp", ["2026-12-18 09:15", "2026-12-18 09:20"])
def test_open_job_does_not_substitute_intraday_price(opening, monkeypatch, stamp):
    fetch = daily._today_opens
    monkeypatch.setattr(daily, "_today_opens", lambda symbols, day: fetch(symbols, day, wait_minutes=0.001))
    opening.source.get_bars.side_effect = lambda symbol, interval, *args: (
        frame().iloc[:0] if interval == "1d" else frame(stamp, 1234))
    result = daily.open_job(DAY)
    assert result["opens"]["INFY"] is None
    assert result["_status"] == "failed"
    opening.freeze.assert_not_called()
    opening.md.assert_not_called()


def test_15_symbol_outage_has_one_shared_budget(opening, monkeypatch):
    clock = SimpleNamespace(seconds=0.0)

    def sleep(seconds):
        clock.seconds += seconds

    def unavailable(*args):
        clock.seconds += 100
        raise ConnectionError("synthetic outage")

    monkeypatch.setattr(daily.time, "monotonic", lambda: clock.seconds)
    monkeypatch.setattr(daily.time, "sleep", sleep)
    monkeypatch.setattr(daily, "_trade_symbols", lambda: [f"STOCK-{i}" for i in range(15)])
    opening.source.get_bars.side_effect = unavailable
    result = daily.open_job(DAY)
    assert clock.seconds <= 930
    assert result["_status"] == "failed" and all(value is None for value in result["opens"].values())
    opening.freeze.assert_not_called()


@pytest.mark.parametrize("bad", [frame("2026-12-17 09:15"), frame("2026-12-18 09:20"),
                                 frame(price=float("inf")), frame(price=float("nan")), frame(price=0),
                                 frame(price=-1), frame(price=True), frame(price=False),
                                 pd.concat([frame(), frame()]), pd.DataFrame(),
                                 pd.DataFrame({"ts": [datetime(2026, 12, 18, 9, 15)], "open": [1000]}),
                                 pd.DataFrame({"ts": ["invalid"], "open": [1000]})])
def test_only_finite_unambiguous_current_daily_open_is_accepted(opening, bad):
    opening.source.get_bars.return_value = bad
    assert daily._today_open("INFY", DAY, opening.source) is None
    assert all(call.args[1] == "1d" for call in opening.source.get_bars.call_args_list)


def test_official_open_does_not_read_today_high_low_close_or_volume(opening):
    observed = frame().assign(high=999999, low=1, close=999999, volume=999999)
    opening.source.get_bars.return_value = observed
    assert daily._today_open("INFY", DAY, opening.source) == 1000
    call = opening.source.get_bars.call_args
    assert call.args[1] == "1d" and call.args[3] <= NOW


def test_wrong_day_or_preopen_invocation_never_reads_provider(opening, monkeypatch):
    assert daily._today_open("INFY", DAY - timedelta(days=1), opening.source) is None
    monkeypatch.setattr(daily, "_now", lambda: NOW.replace(hour=9, minute=0))
    assert daily._today_open("INFY", DAY, opening.source) is None
    opening.source.get_bars.assert_not_called()


def test_past_day_live_fetch_returns_immediately_without_provider_reads(opening, monkeypatch):
    monkeypatch.setattr(daily, "_now", lambda: NOW + timedelta(days=1))
    started = time.monotonic()
    opens, info = daily._today_opens(["INFY"], DAY)
    assert time.monotonic() - started < 1
    assert opens == {"INFY": None} and info["missing"] == ["INFY"]
    opening.source.get_bars.assert_not_called()


def test_non_live_dry_run_uses_stored_daily_open_not_live_or_intraday(opening, monkeypatch):
    from pt.data import ingest
    stored = {"1d": pd.DataFrame({"ts": pd.DatetimeIndex(["2026-12-17 09:15", "2026-12-18 09:15"], tz=IST),
                                  "open": [990.0, 1001.0]})}
    monkeypatch.setattr(ingest, "load_bars", lambda sym, interval: stored[interval])
    monkeypatch.setattr(daily, "_today_opens", MagicMock(side_effect=AssertionError("live fetch in dry run")))
    result = daily.open_job(DAY, run_mode="backtest")
    assert result["_status"] == "success" and result["opens"] == {"INFY": 1001.0}
    opening.source.get_bars.assert_not_called()
    assert all("opening price" not in call.args[0] for call in daily.send.call_args_list)


def test_failed_primary_uses_valid_official_daily_fallback(opening):
    opening.source.get_bars.side_effect = ConnectionError("synthetic outage")
    fallback = MagicMock()
    fallback.name = "fallback"
    fallback.get_bars.return_value = frame(price=1234)
    opens, info = daily._today_opens(["INFY"], DAY, wait_minutes=0.1, providers=(opening.source, fallback))
    assert opens == {"INFY": 1234}
    assert info["symbols"]["INFY"]["source"] == "fallback"
    assert all(call.args[1] == "1d" for call in fallback.get_bars.call_args_list)


def test_unavailable_symbol_does_not_hold_other_symbol_until_its_retry(opening):
    seen = []

    def get(symbol, *args):
        seen.append(symbol.code)
        return frame() if symbol.code == "TCS" else frame().iloc[:0]

    opening.source.get_bars.side_effect = get
    opens, info = daily._today_opens(["INFY", "TCS"], DAY, wait_minutes=0.001)
    assert opens == {"INFY": None, "TCS": 1000}
    assert seen[:2] == ["INFY", "TCS"]
    assert info["missing"] == ["INFY"]


def test_hung_provider_cannot_hold_main_job_past_batch_deadline(opening):
    release, finished = Event(), Event()

    def hung(*args):
        release.wait(5)
        finished.set()
        return frame(price=7777)

    opening.source.get_bars.side_effect = hung
    try:
        opens, info = daily._today_opens(["INFY"], DAY, wait_minutes=0.001)
        assert not finished.is_set()
        assert opens == {"INFY": None} and info["missing"] == ["INFY"]
    finally:
        release.set()
        assert finished.wait(2)
    assert opens["INFY"] is None


def test_partial_open_job_freezes_only_usable_inputs_and_reports_failure(opening, monkeypatch):
    monkeypatch.setattr(daily, "_trade_symbols", lambda: ["INFY", "TCS"])
    report = {"missing": ["INFY"], "symbols": {"TCS": {"source": "synthetic"}}}
    monkeypatch.setattr(daily, "_today_opens", lambda *args: ({"INFY": None, "TCS": 1000.0}, report))
    result = daily.open_job(DAY)
    assert result["_status"] == "failed" and result["opening_data"] == report
    assert opening.plan.call_args.args[2] == {"INFY": None, "TCS": 1000.0}
    opening.freeze.assert_called_once()
    opening.md.assert_called_once_with(["TCS"])


def test_complete_open_job_has_success_status_and_source_diagnostics(opening):
    result = daily.open_job(DAY)
    assert result["_status"] == "success"
    assert result["opening_data"]["symbols"]["INFY"]["source"] == "synthetic"
    opening.freeze.assert_called_once()


def test_utc_stamped_daily_bar_matches_exchange_open(opening):
    observed = frame()
    observed["ts"] = observed["ts"].dt.tz_convert("UTC")
    opening.source.get_bars.return_value = observed
    assert daily._today_open("INFY", DAY, opening.source) == 1000


def test_delayed_daily_publication_is_retried_within_same_budget(opening, monkeypatch):
    clock = SimpleNamespace(seconds=0.0)

    class Stop:
        stopped = False

        def is_set(self):
            return self.stopped

        def set(self):
            self.stopped = True

        def wait(self, seconds):
            clock.seconds += seconds
            return self.stopped

    monkeypatch.setattr(daily, "Event", Stop)
    monkeypatch.setattr(daily.time, "monotonic", lambda: clock.seconds)
    opening.source.get_bars.side_effect = [frame().iloc[:0], frame()]
    opens, info = daily._today_opens(["INFY"], DAY, wait_minutes=2)
    assert opens == {"INFY": 1000}
    assert opening.source.get_bars.call_count == 2
    assert info["elapsed_seconds"] == 60 and info["symbols"]["INFY"]["observed_attempts"] == 2
