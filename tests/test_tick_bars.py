"""Tick-candle aggregation (feed) and provider+tick merge (live data path)."""
from datetime import date, datetime

import pandas as pd

import pt.data.live as live
from pt.calendar.trading import IST, TradingCalendar
from pt.jobs.feed import QuoteBook

CAL = TradingCalendar("XBOM", "09:15", "15:30", {})
DAY = date(2026, 12, 28)
OPEN_EPOCH = pd.Timestamp("2026-12-28 03:45:00", tz="UTC").timestamp()   # 09:15 IST


def packet(token: bytes, seq: int, epoch_ms: int, paise: int) -> bytes:
    import struct
    p = bytearray(51)
    p[:2] = b"\x01\x01"
    p[2:2 + len(token)] = token
    struct.pack_into("<qqq", p, 27, seq, epoch_ms, paise)
    return bytes(p)


def test_tick_bars_aggregate_per_5m_bucket(tmp_path):
    book = QuoteBook({"TK": "INFY"}, tmp_path / "q.json", tmp_path / "b.json")

    def send(seq, offset_s, paise):
        ts = OPEN_EPOCH + offset_s
        return book.accept(packet(b"TK", seq, int(ts * 1000), paise),
                           datetime.fromtimestamp(ts + 1, IST))
    assert send(1, 10, 100050)
    assert send(2, 60, 100120)
    assert send(3, 300, 100010)                          # next bucket
    bars = book.bars["INFY"]
    assert len(bars) == 2
    b0 = bars[int(OPEN_EPOCH)]
    assert (b0["o"], b0["h"], b0["l"], b0["c"], b0["n"]) == (1000.5, 1001.2, 1000.5, 1001.2, 2)


def test_merge_extends_only_contiguous_buckets():
    open_ts = pd.Timestamp(CAL.session_open(DAY))
    prov = pd.DataFrame({"ts": [open_ts], "open": [100.0], "high": [101.0],
                         "low": [99.0], "close": [100.5], "volume": [500]})
    tick = pd.DataFrame({
        "ts": [open_ts + pd.Timedelta(minutes=m) for m in (5, 10, 20)],
        "open": [100.5, 101.0, 102.0], "high": [101.0, 102.0, 103.0],
        "low": [100.0, 100.5, 101.5], "close": [100.9, 101.5, 102.5], "volume": [9, 8, 7]})
    merged = live._merge_tick_bars(prov, tick, DAY, CAL)
    assert len(merged) == 3            # 09:15 provider + 09:20,09:25 ticks; 09:35 gap stops merge
    assert list(merged["ts"]) == [open_ts, open_ts + pd.Timedelta(minutes=5),
                                  open_ts + pd.Timedelta(minutes=10)]


def test_tick_frames_filter_completed_and_stale(tmp_path, monkeypatch):
    bars = {"INFY": [
        {"ts": OPEN_EPOCH, "o": 100, "h": 101, "l": 99, "c": 100.5, "n": 12},       # completed
        {"ts": OPEN_EPOCH + 300, "o": 100.5, "h": 101, "l": 100, "c": 100.8, "n": 3},  # still forming
        {"ts": OPEN_EPOCH - 300, "o": 1, "h": 1, "l": 1, "c": 1, "n": 1},           # pre-open: dropped
    ]}
    (tmp_path / "live_tick_bars.json").write_text(
        '{"connected": true, "bars": ' + __import__("json").dumps(bars) + "}")
    monkeypatch.setattr(live, "snapshot_path", lambda name: tmp_path / f"live_{name}.json")
    now = datetime(2026, 12, 28, 9, 22, tzinfo=IST)
    frames = live._tick_frames(DAY, now, CAL)
    assert list(frames) == ["INFY"]
    assert len(frames["INFY"]) == 1 and frames["INFY"].iloc[0]["close"] == 100.5
    # disconnected snapshot yields nothing
    (tmp_path / "live_tick_bars.json").write_text('{"connected": false, "bars": {}}')
    assert live._tick_frames(DAY, now, CAL) == {}
