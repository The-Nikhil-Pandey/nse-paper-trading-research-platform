import asyncio
import json
import struct
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest

from pt.calendar.trading import IST, TradingCalendar
from pt.data.live import read_snapshot, write_snapshot
from pt.fno.book import FnoQuoteBook, preserve_closed
from pt.fno.config import get_fno_settings
from pt.fno.instruments import FuturesContract
from pt.fno.strategy import regime_bias, signal_for
from pt.fno.tickbars import SCHEMA, atr, fno_bars_5m, frame_problem, opening_present

DAY = date(2026, 12, 28)
OPEN = datetime(2026, 12, 28, 9, 15, tzinfo=IST)
CAL = TradingCalendar("XBOM", "09:15", "15:30", {})
CFG = get_fno_settings()
CONTRACT = FuturesContract("INFY", "FUT", "1", "2027-01-28", 100, False)


def packet(now, sequence=1, price=1000):
    return b"\x01\x02" + b"1".ljust(25, b"\0") + struct.pack("<qqq", sequence,
                                      int(now.timestamp() * 1000), int(price * 100))


@pytest.fixture
def state(tmp_path, monkeypatch):
    import pt.fno.tickbars as tb

    clock = SimpleNamespace(now=OPEN - timedelta(minutes=1))
    quotes, bars = tmp_path / "quotes.json", tmp_path / "bars.json"
    monkeypatch.setattr(tb, "snapshot_path", lambda name: bars)

    def make(tokens=None, day=DAY):
        return FnoQuoteBook(tokens or {"1": "FUT"}, quotes, bars, day, CAL, clock=lambda: clock.now)

    return SimpleNamespace(clock=clock, quotes=quotes, bars=bars, make=make)


def collect(state, minutes=70):
    book = state.make()
    book.set_connected(True)
    for i in range(minutes):
        state.clock.now = OPEN + timedelta(minutes=i, seconds=1)
        assert book.accept(packet(state.clock.now, i + 1, 1000 + i), state.clock.now)
    state.clock.now = OPEN + timedelta(minutes=minutes)
    book.publish()
    return book


def test_restart_preserves_completed_history_but_never_restores_quotes(state):
    collect(state)
    before = fno_bars_5m(DAY, state.clock.now, CAL)["FUT"]
    assert len(before) == 14
    resumed = state.make()
    assert resumed.restored == 70
    assert resumed.connected is False and resumed.quotes == {}
    resumed.publish()
    assert read_snapshot(state.quotes) == {"connected": False, "quotes": {}}
    resumed.set_connected(True)
    after = fno_bars_5m(DAY, state.clock.now, CAL)["FUT"]
    pd.testing.assert_frame_equal(before, after)
    assert atr(after) == atr(before)
    old = state.clock.now - timedelta(seconds=1)
    assert not resumed.accept(packet(old), state.clock.now)
    state.clock.now += timedelta(seconds=1)
    assert resumed.accept(packet(state.clock.now), state.clock.now)
    assert resumed.quotes["FUT"]["sequence"] == 1


def test_gap_and_interrupted_minutes_are_persisted_not_backfilled(state):
    collect(state, 10)
    state.clock.now += timedelta(minutes=2, seconds=20)
    resumed = state.make()
    resumed.set_connected(True)
    state.clock.now += timedelta(seconds=1)
    assert resumed.accept(packet(state.clock.now), state.clock.now)
    resumed.publish()
    data = read_snapshot(state.bars)
    gap = [int((OPEN + timedelta(minutes=i)).timestamp()) for i in (10, 11, 12)]
    assert set(gap).issubset(data["partial_minutes"])
    assert len(data["bars"]["FUT"]) == 11
    assert data["bars"]["FUT"][-1]["partial"] is True
    assert len(fno_bars_5m(DAY, state.clock.now, CAL)["FUT"]) == 2
    state.clock.now += timedelta(minutes=1)
    second = state.make()
    assert set(gap).issubset(second.partial_minutes)


def test_disconnect_just_after_minute_boundary_preserves_older_valid_history(state):
    book = collect(state, 9)
    state.clock.now = OPEN + timedelta(minutes=9, seconds=59, milliseconds=900)
    book.publish()
    book.last_write = float("inf")
    state.clock.now = OPEN + timedelta(minutes=10, milliseconds=100)
    assert book.accept(packet(state.clock.now, 100), state.clock.now)
    book.set_connected(False)
    restored = state.make()
    assert restored.restored == 10
    assert int((OPEN + timedelta(minutes=10)).timestamp()) in restored.partial_minutes
    assert restored.quotes == {}


def test_tolerated_future_tick_cannot_poison_the_saved_history(state):
    book = collect(state, 9)
    state.clock.now = OPEN + timedelta(minutes=9, seconds=59, milliseconds=500)
    future = OPEN + timedelta(minutes=10)
    assert book.accept(packet(future, 100), state.clock.now)
    book.publish()
    assert all(b["ts"] <= state.clock.now.timestamp() for b in read_snapshot(state.bars)["bars"]["FUT"])
    assert state.make().restored == 9


def test_previous_day_and_changed_tokens_never_supply_current_history(state):
    collect(state, 10)
    assert state.make({"2": "FUT"}).restored == 0
    state.clock.now = OPEN + timedelta(days=1)
    next_day = state.make(day=DAY + timedelta(days=1))
    assert next_day.restored == 0 and next_day.quotes == {}


@pytest.mark.parametrize("corruption", ["duplicate", "nan", "negative", "ohlc", "count", "boolean", "future"])
def test_corrupt_saved_symbol_is_rejected_without_guessing(state, corruption):
    collect(state, 10)
    data = read_snapshot(state.bars)
    row = data["bars"]["FUT"][0]
    if corruption == "duplicate":
        data["bars"]["FUT"].append(dict(row))
    elif corruption == "nan":
        row["c"] = float("nan")
    elif corruption == "negative":
        row["l"] = -1
    elif corruption == "ohlc":
        row["h"] = row["l"] - 1
    elif corruption == "count":
        row["n"] = 1.5
    elif corruption == "boolean":
        row["n"] = True
    else:
        row["ts"] = (state.clock.now + timedelta(minutes=1)).timestamp()
    state.bars.write_text(json.dumps(data))
    assert state.make().restored == 0
    assert fno_bars_5m(DAY, state.clock.now, CAL) == {}


def test_corrupt_header_and_truncated_json_do_not_restore(state):
    collect(state, 10)
    data = read_snapshot(state.bars)
    data["schema"] = "legacy"
    write_snapshot(state.bars, data)
    assert state.make().restored == 0
    data["schema"] = SCHEMA
    data["observed_until"] = state.clock.now.timestamp() + 60
    write_snapshot(state.bars, data)
    assert state.make().restored == 0
    state.bars.write_text('{"broken":')
    assert state.make().restored == 0


def test_offmarket_preserves_chart_history_and_stale_snapshot_cannot_scan(state):
    collect(state, 10)
    saved = read_snapshot(state.bars)["bars"]
    preserve_closed(state.bars)
    assert read_snapshot(state.bars)["bars"] == saved
    assert read_snapshot(state.bars)["connected"] is False
    assert fno_bars_5m(DAY, state.clock.now, CAL) == {}
    book = state.make()
    book.set_connected(True)
    state.clock.now += timedelta(seconds=16)
    assert fno_bars_5m(DAY, state.clock.now, CAL) == {}


def test_heartbeat_seals_completed_minute_without_a_tick_in_next_minute(state):
    book = collect(state, 5)
    assert len(fno_bars_5m(DAY, state.clock.now, CAL)["FUT"]) == 1
    state.clock.now += timedelta(minutes=1)
    book.last_write = 0
    book.heartbeat()
    assert read_snapshot(state.bars)["observed_until"] == state.clock.now.timestamp()
    assert len(read_snapshot(state.bars)["bars"]["FUT"]) == 5


def test_invalid_publish_leaves_last_atomic_checkpoint_intact(state):
    book = collect(state, 5)
    saved = state.bars.read_text()
    book.bars["FUT"][int(OPEN.timestamp())]["c"] = float("nan")
    with pytest.raises(ValueError):
        book.publish()
    assert state.bars.read_text() == saved


def frame(n=40):
    return pd.DataFrame({"ts": pd.date_range(OPEN, periods=n, freq="5min").tz_convert("UTC"),
                         "open": [1000 + i for i in range(n)], "high": [1004 + i for i in range(n)],
                         "low": [998 + i for i in range(n)], "close": [1002 + i for i in range(n)],
                         "volume": 100})


def test_late_start_never_becomes_a_fake_opening_range_or_vwap(monkeypatch):
    import pt.fno.strategy as strategy

    late = frame().iloc[2:].reset_index(drop=True)
    late.loc[late.index[-1], ["close", "high", "volume"]] = [1200, 1205, 5000]
    monkeypatch.setattr(strategy, "_vwap", lambda *args: pytest.fail("VWAP used without complete session"))
    assert not opening_present(late, 6)
    assert signal_for(late, CONTRACT, CFG, "both") is None
    assert regime_bias({"FUT": late}, CFG) == "both"


def test_atr_does_not_stitch_over_gap_but_valid_opening_range_survives(monkeypatch):
    import pt.fno.strategy as strategy

    data = frame()
    recent_gap = data.drop(index=35).reset_index(drop=True)
    assert atr(recent_gap) == 0
    assert frame_problem(recent_gap, OPEN + timedelta(minutes=200)) == "insufficient contiguous ATR candles"
    older_gap = data.drop(index=10).reset_index(drop=True)
    older_gap.loc[older_gap.index[-1], ["close", "high", "volume"]] = [1200, 1205, 5000]
    assert opening_present(older_gap, 6)
    assert not opening_present(older_gap, len(older_gap))
    monkeypatch.setattr(strategy, "_vwap", lambda *args: pytest.fail("VWAP stitched across gap"))
    assert atr(older_gap) > 0
    sig = signal_for(older_gap, CONTRACT, CFG, "both")
    assert sig is not None and sig.setup == "fno_orb_break"


def test_stale_and_incomplete_candle_coverage_block_entry_scan(state, monkeypatch):
    import pt.fno.jobs as jobs

    collect(state, 70)
    data = fno_bars_5m(DAY, state.clock.now, CAL)["FUT"]
    assert frame_problem(data, state.clock.now) is None
    assert frame_problem(data, state.clock.now + timedelta(minutes=5)) == "stale completed candles"
    monkeypatch.setattr(jobs, "get_calendar", lambda: CAL)
    monkeypatch.setattr(jobs, "cached_contracts", lambda day: {"INFY": CONTRACT})
    monkeypatch.setattr(jobs, "read_snapshot", lambda *args: {"connected": True})
    monkeypatch.setattr(jobs, "fno_bars_5m", lambda *args: {"FUT": data.iloc[:-1]})
    monkeypatch.setattr(jobs, "regime_bias", lambda frames, cfg: "both")
    monkeypatch.setattr(jobs, "signal_for", lambda *args: pytest.fail("incomplete warmup scanned"))
    from contextlib import contextmanager
    from unittest.mock import MagicMock

    @contextmanager
    def session():
        db = MagicMock()
        db.execute.return_value.scalar.return_value = 0
        db.execute.return_value.scalars.return_value.all.return_value = []
        db.scalars.return_value.all.return_value = []
        yield db

    monkeypatch.setattr(jobs, "fno_session", session)
    result = jobs.scan(state.clock.now)
    assert result["skipped"]["INFY"] == "insufficient contiguous ATR candles"
    late = frame().iloc[2:].reset_index(drop=True)
    monkeypatch.setattr(jobs, "fno_bars_5m", lambda *args: {"FUT": late})
    result = jobs.scan(OPEN + timedelta(minutes=200))
    assert result["skipped"]["INFY"] == "missing actual opening range"


@pytest.mark.parametrize("minutes, expected", [(-6, False), (-5, True)])
def test_feed_prewarms_before_open_without_running_paper_jobs(state, monkeypatch, minutes, expected):
    import pt.fno.feed as feed

    now = OPEN + timedelta(minutes=minutes)
    connected = []

    def stop(*args):
        raise KeyboardInterrupt

    def connect(*args):
        connected.append(True)
        raise KeyboardInterrupt

    monkeypatch.setattr(feed, "get_secrets", lambda: SimpleNamespace(app_env="live"))
    monkeypatch.setattr(feed, "get_calendar", lambda: CAL)
    monkeypatch.setattr(feed, "datetime", SimpleNamespace(now=lambda tz: now))
    monkeypatch.setattr(feed, "snapshot_path", lambda name: state.bars if "bars" in name else state.quotes)
    monkeypatch.setattr(feed, "cached_contracts", lambda day: {"INFY": CONTRACT})
    monkeypatch.setattr(feed, "AngelOneProvider", lambda *args: object())
    monkeypatch.setattr(feed, "time", SimpleNamespace(sleep=stop))
    monkeypatch.setattr(feed, "_connect", connect)
    feed.run_fno_feed()
    assert bool(connected) is expected


def test_offline_websocket_sends_position_changes_without_new_ticks(monkeypatch):
    import importlib

    from fastapi import WebSocketDisconnect

    from pt.fno import queries

    api = importlib.import_module("pt.api.app")
    clock = SimpleNamespace(now=10.0, sleeps=0)
    messages = []

    async def sleep(_):
        clock.sleeps += 1
        if clock.sleeps == 2:
            raise WebSocketDisconnect()
        clock.now += 6

    class Socket:
        cookies = {}

        async def accept(self):
            pass

        async def send_json(self, message):
            messages.append(message)

    positions = iter([{"positions": [{"id": 1, "status": "entered"}]}, {"positions": []}])
    monkeypatch.setattr(api, "_verify", lambda value: True)
    monkeypatch.setattr(api, "read_snapshot", lambda path: {
        "connected": False, "bars": {}, "day": str(DAY), "schema": SCHEMA})
    monkeypatch.setattr(api, "asyncio", SimpleNamespace(
        sleep=sleep, get_event_loop=lambda: SimpleNamespace(time=lambda: clock.now)))
    monkeypatch.setattr(queries, "live_mtm", lambda: next(positions))
    asyncio.run(api.ws_fno_live(Socket()))
    assert len(messages) == 2
    assert messages[0]["positions"][0]["status"] == "entered"
    assert messages[1]["positions"] == [] and messages[1]["day"] == str(DAY)
