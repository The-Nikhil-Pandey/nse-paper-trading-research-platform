"""Tick-level paper execution: conservative fills, atomic writes, spike filter (mocked DB)."""
from contextlib import contextmanager
from datetime import date, datetime
from unittest.mock import MagicMock

import pytest

from pt.calendar.trading import IST
from pt.config import load_yaml
from pt.costs.config_calculator import ConfigCostCalculator
from pt.paper import tick_watcher
from pt.paper.tick_watcher import OpenPos, TickWatcher

DAY = date(2026, 12, 28)
NOW = datetime(2026, 12, 28, 11, 0, tzinfo=IST)
VF = datetime(2026, 12, 28, 4, 30)          # naive UTC stored = 10:00 IST
VU = datetime(2026, 12, 28, 9, 0)           # = 14:30 IST


def pos(**kw):
    base = dict(trade_id=1, symbol="INFY", side="buy", kind="limit", status="waiting",
                entry=1000.0, target=1010.0, stop=990.0, qty=100, scalp=True,
                valid_from=VF, valid_until=VU)
    base.update(kw)
    return OpenPos(**base)


@pytest.fixture
def watcher():
    w = TickWatcher(ConfigCostCalculator(load_yaml("costs.yaml")), DAY)
    return w


def quote(price, ts=None):
    t = (ts or NOW).timestamp()
    return {"INFY": {"price": price, "exchange_ts": t, "received_ts": t, "sequence": 1}}


def run(w, session):
    @contextmanager
    def scope():
        yield session
    return scope


def test_scalp_limit_entry_fills_only_on_trade_through(watcher, monkeypatch):
    s = MagicMock()
    s.execute.return_value.rowcount = 1
    monkeypatch.setattr(tick_watcher, "session_scope", run(watcher, s))
    watcher.positions[1] = pos()
    # touch only (ltp == entry) -> no fill; trade-through -> fill
    assert watcher.on_quotes(quote(1000.0), NOW) == []
    fills = watcher.on_quotes(quote(999.5), NOW)
    assert fills and "BUY" in fills[0] and watcher.positions[1].status == "entered"


def test_waiting_entry_respects_valid_window(watcher, monkeypatch):
    s = MagicMock()
    s.execute.return_value.rowcount = 1
    monkeypatch.setattr(tick_watcher, "session_scope", run(watcher, s))
    watcher.positions[1] = pos()
    early = datetime(2026, 12, 28, 9, 30, tzinfo=IST)   # before valid_from (10:00)
    assert watcher.on_quotes(quote(999.0, early), early) == []


def test_target_exit_requires_trade_through(watcher, monkeypatch):
    s = MagicMock()
    s.execute.return_value.rowcount = 1
    monkeypatch.setattr(tick_watcher, "session_scope", run(watcher, s))
    watcher.positions[1] = pos(status="entered")
    assert watcher.on_quotes(quote(1010.0), NOW) == []      # touch only, no fill
    fills = watcher.on_quotes(quote(1010.5), NOW)
    assert "target_hit" in fills[0] and 1 not in watcher.positions


def test_stop_exit_uses_worse_price_on_gap(watcher, monkeypatch):
    s = MagicMock()
    s.execute.return_value.rowcount = 1
    monkeypatch.setattr(tick_watcher, "session_scope", run(watcher, s))
    watcher.positions[1] = pos(status="entered")
    watcher.last_price["INFY"] = 995.0                      # seed prev tick (avoid spike filter)
    fills = watcher.on_quotes(quote(985.0), NOW)            # gapped below stop 990
    assert "stop_hit @ 985.00" in fills[0]                  # worse observed price, not 990


def test_sell_side_rules(watcher, monkeypatch):
    s = MagicMock()
    s.execute.return_value.rowcount = 1
    monkeypatch.setattr(tick_watcher, "session_scope", run(watcher, s))
    watcher.positions[1] = pos(side="sell", status="entered", entry=1000, target=990, stop=1010)
    watcher.last_price["INFY"] = 1000.0
    assert watcher.on_quotes(quote(989.5), NOW)[0].startswith("INFY target_hit")

    s2 = MagicMock()
    s2.execute.return_value.rowcount = 1
    monkeypatch.setattr(tick_watcher, "session_scope", run(watcher, s2))
    watcher.positions[2] = pos(trade_id=2, side="sell", status="entered",
                               entry=1000, target=990, stop=1010)
    watcher.last_price["INFY"] = 1000.0
    assert watcher.on_quotes(quote(1011.5), NOW)[0].startswith("INFY stop_hit")


def test_spike_tick_ignored(watcher, monkeypatch):
    s = MagicMock()
    s.execute.return_value.rowcount = 1
    monkeypatch.setattr(tick_watcher, "session_scope", run(watcher, s))
    watcher.positions[1] = pos(status="entered")
    watcher.last_price["INFY"] = 1000.0
    assert watcher.on_quotes(quote(1050.0), NOW) == []       # 5% jump -> rejected


def test_lost_race_does_not_double_fill(watcher, monkeypatch):
    s = MagicMock()
    s.execute.return_value.rowcount = 0                     # candle job finalized first
    monkeypatch.setattr(tick_watcher, "session_scope", run(watcher, s))
    watcher.positions[1] = pos(status="entered")
    assert watcher.on_quotes(quote(1010.5), NOW)[0].startswith("INFY")  # logged
    assert 1 not in watcher.positions                                  # and dropped


def test_non_scalp_waiting_trade_never_tick_enters(watcher, monkeypatch):
    s = MagicMock()
    s.execute.return_value.rowcount = 1
    monkeypatch.setattr(tick_watcher, "session_scope", run(watcher, s))
    watcher.positions[1] = pos(scalp=False)                            # daily suggestion
    assert watcher.on_quotes(quote(999.0), NOW) == []
