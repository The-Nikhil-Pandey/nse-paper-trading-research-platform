"""F&O websocket feed — subscribes NFO futures tokens (exchangeType=2) on the
Angel smart-stream, publishes fno_quotes.json + fno_tick_bars.json, and drives
FnoWatcher every second. Mirrors the equity feed; separate snapshots/DB.
"""
from __future__ import annotations

import json
import logging
import signal
import ssl
import time
from datetime import datetime, timedelta
from threading import Event, Thread

import websocket

from pt.calendar.trading import IST, get_calendar
from pt.config import ROOT, RetryCfg, get_secrets
from pt.data.angel import AngelOneProvider
from pt.data.live import snapshot_path, write_snapshot
from pt.fno.book import FnoQuoteBook, preserve_closed
from pt.fno.instruments import cached_contracts
from pt.fno.shadow import ShadowWatcher
from pt.fno.watcher import FnoWatcher

log = logging.getLogger(__name__)


def run_fno_feed():
    if get_secrets().app_env != "live":
        raise RuntimeError("fno quote collector may run only with APP_ENV=live on the VPS")
    cal = get_calendar()
    websocket.enableTrace(False)
    qpath, bpath = snapshot_path("fno_quotes"), snapshot_path("fno_tick_bars")
    write_snapshot(qpath, {"connected": False, "quotes": {}})
    try:
        while True:
            now = datetime.now(IST)
            if not (cal.is_trading_day(now.date())
                    and cal.session_open(now.date()) - timedelta(minutes=5) <= now < cal.session_close(now.date())):
                write_snapshot(qpath, {"connected": False, "quotes": {}})
                preserve_closed(bpath)
                time.sleep(60)
                continue
            try:
                contracts = cached_contracts(now.date())
                if not contracts:
                    raise RuntimeError("no futures contracts resolved")
                provider = AngelOneProvider(RetryCfg(attempts=1), ROOT / ".cache")
                _connect(provider, contracts, qpath, bpath, cal, now.date())
            except Exception as exc:
                log.warning("fno feed reconnect needed (%s)", type(exc).__name__)
                write_snapshot(qpath, {"connected": False, "quotes": {}})
            time.sleep(60)
    except KeyboardInterrupt:
        write_snapshot(qpath, {"connected": False, "quotes": {}})


def _connect(provider, contracts, qpath, bpath, cal, day):
    api = provider._client()
    secrets = get_secrets()
    tokens = {c.token: c.contract for c in contracts.values()}
    book = FnoQuoteBook(tokens, qpath, bpath, day, cal)
    log.info("fno restored %s saved minute buckets; restored quotes: 0", book.restored)
    book.publish()
    headers = {"Authorization": api.access_token, "x-api-key": secrets.angel_api_key.get_secret_value(),
               "x-client-code": secrets.angel_client_code, "x-feed-token": api.feed_token}

    def opened(ws):
        ws.send(json.dumps({"correlationID": "fno-feed", "action": 1,
                            "params": {"mode": 1, "tokenList": [{"exchangeType": 2, "tokens": list(tokens)}]}}))
        book.set_connected(True)

    def message(ws, packet):
        if isinstance(packet, bytes):
            book.accept(packet, datetime.now(IST))

    def closed(*args):
        book.set_connected(False)

    def failed(ws, error):
        log.warning("fno feed error (%s)", type(error).__name__)
        ws.close()

    def stop(signum, frame):
        ws.close()
        raise KeyboardInterrupt

    ws = websocket.WebSocketApp("wss://smartapisocket.angelone.in/smart-stream", header=headers,
                                on_open=opened, on_message=message, on_close=closed, on_error=failed)
    done = Event()
    watcher = FnoWatcher(day=day)
    shadow = ShadowWatcher(clock=lambda: datetime.now(IST))

    def tick_loop():
        while not done.wait(1):
            now = datetime.now(IST)
            if time.monotonic() - watcher.last_refresh > 30:
                try:
                    watcher.refresh(now)
                    watcher.last_refresh = time.monotonic()
                except Exception as exc:
                    log.warning("fno watcher refresh failed (%s)", type(exc).__name__)
                    continue
            try:
                for act in watcher.on_quotes(book.quotes, now):
                    log.info("fno tick action: %s", act)
            except Exception as exc:
                log.warning("fno watcher error (%s)", type(exc).__name__)

    def shadow_loop():
        while not done.wait(1):
            try:
                for act in shadow.on_quotes(book.quotes, datetime.now(IST)):
                    log.info("fno shadow action: %s", act)
            except Exception as exc:
                log.warning("fno shadow error (%s)", type(exc).__name__)

    def publish_loop():
        while not done.wait(1):
            try:
                book.heartbeat()
            except Exception as exc:
                log.warning("fno candle checkpoint failed (%s)", type(exc).__name__)
                ws.close()
                return

    def watchdog():
        while not done.wait(10):
            now = datetime.now(IST)
            if (now >= cal.session_close(day) or (now >= cal.session_open(day) + timedelta(seconds=60)
                                                 and time.monotonic() - book.last_tick > 60)):
                ws.close()
                return

    worker = Thread(target=watchdog, daemon=True)
    ticks = Thread(target=tick_loop, daemon=True)
    research = Thread(target=shadow_loop, daemon=True)
    publisher = Thread(target=publish_loop, daemon=True)
    previous = signal.signal(signal.SIGTERM, stop)
    worker.start()
    ticks.start()
    research.start()
    publisher.start()
    try:
        ws.run_forever(sslopt={"cert_reqs": ssl.CERT_REQUIRED, "check_hostname": True},
                       ping_interval=10, ping_timeout=5, ping_payload="ping")
    finally:
        done.set()
        worker.join(timeout=2)
        ticks.join(timeout=2)
        research.join(timeout=2)
        publisher.join(timeout=2)
        signal.signal(signal.SIGTERM, previous)
        ws.close()
        closed()
