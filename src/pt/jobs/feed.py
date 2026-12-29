from __future__ import annotations

import json
import logging
import math
import signal
import ssl
import struct
import time
from datetime import datetime
from pathlib import Path
from threading import Event, Thread

import websocket

from pt.calendar.trading import IST, get_calendar
from pt.config import ROOT, RetryCfg, get_secrets, get_settings
from pt.data.angel import AngelOneProvider
from pt.data.live import snapshot_path, write_snapshot
from pt.paper.tick_watcher import TickWatcher

log = logging.getLogger(__name__)


class QuoteBook:
    def __init__(self, tokens: dict[str, str], path: Path, bars_path: Path | None = None):
        self.tokens, self.path = tokens, path
        self.bars_path = bars_path
        self.quotes: dict[str, dict] = {}
        self.bars: dict[str, dict[int, dict]] = {}      # symbol -> bucket_epoch -> candle
        self.connected = False
        self.last_write = 0.0
        self.last_tick = time.monotonic()

    def publish(self):
        write_snapshot(self.path, {"connected": self.connected, "quotes": self.quotes})
        if self.bars_path is not None:
            write_snapshot(self.bars_path, {"connected": self.connected, "bars": {
                sym: [{"ts": k, "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"], "n": b["n"]}
                      for k, b in sorted(bkts.items())] for sym, bkts in self.bars.items()}})

    def _add_tick_bar(self, symbol: str, exchange_ts: float, price: float) -> None:
        bucket = int(exchange_ts // 60 * 60)
        bkts = self.bars.setdefault(symbol, {})
        b = bkts.get(bucket)
        if b is None:
            bkts[bucket] = {"o": price, "h": price, "l": price, "c": price, "n": 1}
        else:
            b["h"], b["l"], b["c"] = max(b["h"], price), min(b["l"], price), price
            b["n"] += 1

    def accept(self, packet: bytes, received: datetime) -> bool:
        if (not isinstance(packet, bytes) or len(packet) < 51
                or packet[0] != 0x01 or packet[1] not in (0x01, 0x02, 0x03, 0x04, 0x05, 0x0D)):
            return False
        token = packet[2:27].split(b"\x00", 1)[0].decode("ascii", errors="replace")
        symbol = self.tokens.get(token)
        if symbol is None:
            return False
        sequence, exchange_ms, price_paise = struct.unpack_from("<qqq", packet, 27)
        exchange_ts, price = exchange_ms / 1000, price_paise / 100
        age = received.timestamp() - exchange_ts
        if not math.isfinite(price) or price <= 0 or not -2 <= age <= 15:
            return False
        previous = self.quotes.get(symbol)
        if previous and (sequence <= previous["sequence"] or exchange_ts < previous["exchange_ts"]):
            return False
        self.last_tick = time.monotonic()
        self.quotes[symbol] = {"sequence": sequence, "exchange_ts": exchange_ts,
                               "received_ts": received.timestamp(), "price": price}
        self._add_tick_bar(symbol, exchange_ts, price)
        if time.monotonic() - self.last_write >= 1:
            self.publish()
            self.last_write = time.monotonic()
        return True


def connect_once(provider: AngelOneProvider, symbols: list, book_path: Path,
                 bars_path: Path | None = None):
    api = provider._client()
    secrets = get_secrets()
    tokens = {provider._token(symbol): symbol.code for symbol in symbols}
    book = QuoteBook(tokens, book_path, bars_path)
    book.publish()
    headers = {"Authorization": api.access_token, "x-api-key": secrets.angel_api_key.get_secret_value(),
               "x-client-code": secrets.angel_client_code, "x-feed-token": api.feed_token}

    def opened(ws):
        book.connected = True
        book.publish()
        ws.send(json.dumps({"correlationID": "paper-feed", "action": 1,
                            "params": {"mode": 1, "tokenList": [{"exchangeType": 1, "tokens": list(tokens)}]}}))

    def message(ws, packet):
        if isinstance(packet, bytes):
            book.accept(packet, datetime.now(IST))

    def closed(*args):
        book.connected = False
        book.quotes.clear()
        book.publish()

    def failed(ws, error):
        log.warning("live quote connection error (%s)", type(error).__name__)
        ws.close()

    def stop(signum, frame):
        ws.close()
        raise KeyboardInterrupt

    ws = websocket.WebSocketApp("wss://smartapisocket.angelone.in/smart-stream", header=headers,
                                 on_open=opened, on_message=message, on_close=closed, on_error=failed)
    done = Event()
    watcher = TickWatcher(calc=_cost_calc(), day=datetime.now(IST).date())

    def tick_loop():
        while not done.wait(1):
            now = datetime.now(IST)
            if time.monotonic() - watcher.last_refresh > 30:
                try:
                    watcher.refresh(now)
                    watcher.last_refresh = time.monotonic()
                except Exception as exc:
                    log.warning("tick watcher refresh failed (%s)", type(exc).__name__)
                    continue
            try:
                for fill in watcher.on_quotes(book.quotes, now):
                    log.info("tick fill: %s", fill)
            except Exception as exc:
                log.warning("tick watcher error (%s)", type(exc).__name__)

    def watchdog():
        cal = get_calendar()
        while not done.wait(10):
            now = datetime.now(IST)
            if time.monotonic() - book.last_tick > 60 or now >= cal.session_close(now.date()):
                ws.close()
                return

    worker = Thread(target=watchdog, daemon=True)
    ticks = Thread(target=tick_loop, daemon=True)
    previous = signal.signal(signal.SIGTERM, stop)
    worker.start()
    ticks.start()
    try:
        ws.run_forever(sslopt={"cert_reqs": ssl.CERT_REQUIRED, "check_hostname": True},
                       ping_interval=10, ping_timeout=5, ping_payload="ping")
    finally:
        done.set()
        worker.join(timeout=2)
        ticks.join(timeout=2)
        signal.signal(signal.SIGTERM, previous)
        ws.close()
        closed()


def _cost_calc():
    from pt.costs.factory import get_cost_calculator
    return get_cost_calculator()


def run_feed():
    if get_secrets().app_env != "live":
        raise RuntimeError("quote collector may run only with APP_ENV=live on the VPS")
    cfg, cal = get_settings(), get_calendar()
    websocket.enableTrace(False)
    path = snapshot_path("quotes")
    try:
        while True:
            now = datetime.now(IST)
            active = (cal.is_trading_day(now.date())
                      and cal.session_open(now.date()) <= now < cal.session_close(now.date()))
            if not active:
                write_snapshot(path, {"connected": False, "quotes": {}})
                time.sleep(60)
                continue
            try:
                provider = AngelOneProvider(RetryCfg(attempts=1), ROOT / ".cache", cfg.market.session_open)
                connect_once(provider, cfg.symbols, path, snapshot_path("tick_bars"))
            except Exception as exc:
                log.warning("live quote collector reconnect needed (%s)", type(exc).__name__)
                write_snapshot(path, {"connected": False, "quotes": {}})
            time.sleep(60)
    except KeyboardInterrupt:
        write_snapshot(path, {"connected": False, "quotes": {}})
