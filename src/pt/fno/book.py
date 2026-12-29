from __future__ import annotations

import math
import struct
import time
from datetime import datetime
from threading import RLock

from pt.calendar.trading import IST
from pt.data.live import read_snapshot, write_snapshot
from pt.fno.tickbars import SCHEMA, valid_minutes
from pt.jobs.feed import QuoteBook


class FnoQuoteBook(QuoteBook):
    def __init__(self, tokens, path, bars_path, day, cal, clock=None):
        super().__init__(tokens, path, bars_path)
        self.day, self.cal = day, cal
        self.clock = clock or (lambda: datetime.now(IST))
        self.lock = RLock()
        self.start = cal.session_open(day).timestamp()
        self.end = cal.session_close(day).timestamp()
        self.observed_until = None
        self.live_after = math.inf
        self.partial_minutes = set()
        self.restored = 0
        self._restore()

    def _restore(self):
        state = read_snapshot(self.bars_path)
        if (state.get("schema") != SCHEMA or state.get("day") != str(self.day)
                or state.get("volume_kind") != "tick_count"):
            return
        try:
            until = float(state["observed_until"])
        except (KeyError, TypeError, ValueError):
            return
        if not math.isfinite(until) or not self.start - 300 <= until <= min(self.clock().timestamp(), self.end):
            return
        partial = state.get("partial_minutes")
        saved_tokens, bars = state.get("tokens"), state.get("bars")
        if (not isinstance(partial, list) or not isinstance(saved_tokens, dict) or not isinstance(bars, dict)
                or len(partial) > (self.end - self.start) / 60):
            return
        if any(not isinstance(t, int) or t % 60 or not self.start <= t < self.end for t in partial):
            return
        self.partial_minutes = set(partial)
        self.observed_until = until
        for token, symbol in self.tokens.items():
            if saved_tokens.get(token) != symbol:
                continue
            minutes = valid_minutes(bars.get(symbol), self.start, self.end, until)
            if minutes is None:
                continue
            self.bars[symbol] = minutes
            self.partial_minutes.update(t for t, b in minutes.items() if b["partial"])
            self.restored += len(minutes)

    def _gap(self, start, end):
        start, end = max(start, self.start), min(end, self.end)
        minute = int(start // 60 * 60)
        while minute < end:
            self.partial_minutes.add(minute)
            minute += 60

    def set_connected(self, connected: bool):
        with self.lock:
            now = self.clock().timestamp()
            if connected and not self.connected:
                self._gap(self.observed_until if self.observed_until is not None else self.start, now)
                if self.start <= now < self.end and now % 60:
                    self.partial_minutes.add(int(now // 60 * 60))
                self.live_after = now
            if not connected:
                if self.connected:
                    self._gap(self.observed_until if self.observed_until is not None else self.start, now)
                    self.observed_until = min(now, self.end)
                self.quotes.clear()
                self.live_after = math.inf
            self.connected = connected
            self.publish()

    def _add_tick_bar(self, symbol: str, exchange_ts: float, price: float):
        super()._add_tick_bar(symbol, exchange_ts, price)
        minute = int(exchange_ts // 60 * 60)
        self.bars[symbol][minute]["partial"] = minute in self.partial_minutes

    def accept(self, packet: bytes, received: datetime) -> bool:
        with self.lock:
            if not self.connected or not isinstance(packet, bytes) or len(packet) < 51 or packet[:2] != b"\x01\x02":
                return False
            exchange_ts = struct.unpack_from("<q", packet, 35)[0] / 1000
            if not self.start <= exchange_ts < self.end or exchange_ts <= self.live_after:
                return False
            return super().accept(packet, received)

    def publish(self):
        with self.lock:
            if self.connected:
                self.observed_until = min(self.clock().timestamp(), self.end)
            until = self.observed_until if self.observed_until is not None else -math.inf
            bars = {symbol: [{"ts": t, **b, "partial": bool(b.get("partial") or t in self.partial_minutes)}
                             for t, b in sorted(minutes.items()) if t <= until]
                    for symbol, minutes in self.bars.items()}
            write_snapshot(self.bars_path, {"schema": SCHEMA, "day": str(self.day), "tokens": self.tokens,
                                           "volume_kind": "tick_count",
                                           "observed_until": self.observed_until,
                                           "partial_minutes": sorted(self.partial_minutes),
                                           "restored_buckets": self.restored,
                                           "connected": self.connected, "bars": bars})
            write_snapshot(self.path, {"connected": self.connected, "quotes": self.quotes})
            self.last_write = time.monotonic()

    def heartbeat(self):
        with self.lock:
            if time.monotonic() - self.last_write >= 1:
                self.publish()


def preserve_closed(path):
    state = read_snapshot(path)
    if state.get("schema") != SCHEMA:
        state = {"bars": {}}
    write_snapshot(path, {**state, "connected": False})
