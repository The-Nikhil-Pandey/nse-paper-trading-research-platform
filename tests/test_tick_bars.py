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


def test_tick_bars_aggregate_per_1m_bucket(tmp_path):
    book = QuoteBook({"TK": "INFY"}, tmp_path / "q.json", tmp_path / "b.json")

    def send(seq, offset_s, paise):
        ts = OPEN_EPOCH + offset_s
        return book.accept(packet(b"TK", seq, int(ts * 1000), paise),
                           datetime.fromtimestamp(ts + 1, IST))
    assert send(1, 10, 100050)
    assert send(2, 30, 100120)
    assert send(3, 60, 100010)                           # next 1m bucket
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


def test_tick_frames_rebuild_5m_from_1m_buckets(tmp_path, monkeypatch):
    bars = {"INFY": [
        *[{"ts": OPEN_EPOCH + 60 * i, "o": 100 + i, "h": 101 + i, "l": 99 + i,
           "c": 100.5 + i, "n": 4} for i in range(5)],     # complete 09:15-09:20 5m slot
        {"ts": OPEN_EPOCH + 300, "o": 105, "h": 106, "l": 104, "c": 105.5, "n": 3},  # forming next
        {"ts": OPEN_EPOCH - 60, "o": 1, "h": 1, "l": 1, "c": 1, "n": 1},             # pre-open: dropped
    ]}
    (tmp_path / "live_tick_bars.json").write_text(
        '{"connected": true, "bars": ' + __import__("json").dumps(bars) + "}")
    monkeypatch.setattr(live, "snapshot_path", lambda name: tmp_path / f"live_{name}.json")
    now = datetime(2026, 12, 28, 9, 22, tzinfo=IST)
    frames = live._tick_frames(DAY, now, CAL)
    assert list(frames) == ["INFY"]
    row = frames["INFY"].iloc[0]
    assert (row["open"], row["high"], row["low"], row["close"], row["volume"]) == (100, 105, 99, 104.5, 20)
    assert len(frames["INFY"]) == 1
    # disconnected snapshot yields nothing
    (tmp_path / "live_tick_bars.json").write_text('{"connected": false, "bars": {}}')
    assert live._tick_frames(DAY, now, CAL) == {}
