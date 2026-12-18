import json
import ssl
import struct
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pandas as pd
import pytest

from pt.calendar.trading import IST
from pt.config import RetryCfg, SymbolCfg
from pt.data.live import bar_problem, completed_bars, quote_problem, read_snapshot, today_bars, write_snapshot
from pt.jobs import daily, feed

DAY = date(2026, 12, 18)
NOW = datetime(2026, 12, 18, 10, 16, tzinfo=IST)
SYMBOL = SymbolCfg(code="INFY", yfinance="INFY.NS")


def bars(n=12):
    return pd.DataFrame({"ts": pd.date_range("2026-12-18 09:15", periods=n, freq="5min", tz=IST),
                         "open": 1000.0, "high": 1002.0, "low": 999.0, "close": 1001.0, "volume": 100})


def provider(name, frame=None, error=None):
    obj = MagicMock(name=name)
    obj.name = name
    obj.get_bars.return_value = frame if frame is not None else bars()
    if error:
        obj.get_bars.side_effect = error
    return obj


def test_only_completed_session_candles_are_usable(cal):
    result = completed_bars(bars(14), DAY, NOW, cal)
    assert len(result) == 12
    assert bar_problem(result, DAY, NOW, cal, min_bars=12) is None
    assert bar_problem(result, DAY, NOW + timedelta(minutes=5), cal) == "stale completed candles"
    assert bar_problem(result.iloc[1:], DAY, NOW, cal) == "missing opening/session candles"
    assert bar_problem(result.iloc[:3], DAY, NOW, cal, min_bars=12) == "insufficient completed bars"
    assert bar_problem(result, DAY, NOW.replace(minute=19), cal) is None


@pytest.mark.parametrize("corrupt", ["duplicate", "nan", "negative", "ohlc", "unaligned"])
def test_bad_candles_rejected(cal, corrupt):
    df = bars()
    if corrupt == "duplicate":
        df = pd.concat([df, df.iloc[[0]]])
    elif corrupt == "nan":
        df.loc[0, "close"] = float("nan")
    elif corrupt == "negative":
        df.loc[0, "volume"] = -1
    elif corrupt == "ohlc":
        df.loc[0, "high"] = 900
    else:
        df.loc[0, "ts"] += pd.Timedelta(seconds=1)
    with pytest.raises(ValueError):
        completed_bars(df, DAY, NOW, cal)


def test_cache_reuses_only_current_bucket_and_rejects_corruption(tmp_path, cal):
    path = tmp_path / "candles.json"
    primary = provider("angelone")
    result, info = today_bars(DAY, NOW, cal, [SYMBOL], path, (primary,))
    assert len(result["INFY"]) == 12 and not info["INFY"]["cache"]
    result, info = today_bars(DAY, NOW + timedelta(minutes=2), cal, [SYMBOL], path, (primary,))
    assert info["INFY"]["cache"] and primary.get_bars.call_count == 1
    primary.get_bars.return_value = bars(13)
    result, info = today_bars(DAY, NOW + timedelta(minutes=5), cal, [SYMBOL], path, (primary,))
    assert not info["INFY"]["cache"] and primary.get_bars.call_count == 2
    path.write_text("broken json")
    assert read_snapshot(path) == {}
    today_bars(DAY, NOW, cal, [SYMBOL], path, (primary,))
    assert primary.get_bars.call_count == 3


def test_rate_limit_cooldown_shared_across_symbols_and_invocations(tmp_path, cal):
    path = tmp_path / "candles.json"
    primary = provider("angelone", error=RuntimeError("AB1021 Too many requests"))
    fallback = provider("yfinance")
    second = SymbolCfg(code="TCS", yfinance="TCS.NS")
    result, info = today_bars(DAY, NOW, cal, [SYMBOL, second], path, (primary, fallback))
    assert set(result) == {"INFY", "TCS"} and primary.get_bars.call_count == 1
    assert info["TCS"]["fallback_reasons"] == ["angelone: cooldown"]
    state = read_snapshot(path)
    state["symbols"] = {}
    write_snapshot(path, state)
    today_bars(DAY, NOW + timedelta(seconds=30), cal, [SYMBOL], path, (primary, fallback))
    assert primary.get_bars.call_count == 1
    state = read_snapshot(path)
    state["symbols"] = {}
    write_snapshot(path, state)
    today_bars(DAY, NOW + timedelta(seconds=121), cal, [SYMBOL], path, (primary, fallback))
    assert primary.get_bars.call_count == 2


def test_stale_primary_triggers_fallback_and_both_stale_block(tmp_path, cal):
    primary = provider("angelone", bars(10))
    fallback = provider("yfinance")
    result, info = today_bars(DAY, NOW, cal, [SYMBOL], tmp_path / "a.json", (primary, fallback))
    assert "INFY" in result and info["INFY"]["source"] == "yfinance"
    fallback.get_bars.return_value = bars(10)
    result, info = today_bars(DAY, NOW, cal, [SYMBOL], tmp_path / "b.json", (primary, fallback))
    assert not result and "blocked" in info["INFY"]


@pytest.mark.parametrize("age", [-5, 16, 300])
def test_old_or_future_quotes_block_entries(age):
    snapshot = {"connected": True, "quotes": {"INFY": {"price": 1000,
                "exchange_ts": NOW.timestamp() - age, "received_ts": NOW.timestamp()}}}
    assert quote_problem(snapshot, "INFY", NOW) is not None


def packet(sequence=1, timestamp=None, token=b"1594"):
    return b"\x01\x01" + token.ljust(25, b"\x00") + struct.pack("<qqq", sequence,
                            int((timestamp or NOW.timestamp()) * 1000), 123456)


def test_quote_book_validates_prices_timestamps_sequence_and_reconnect(tmp_path):
    book = feed.QuoteBook({"1594": "INFY"}, tmp_path / "quotes.json")
    book.connected = True
    assert book.accept(packet(), NOW)
    snapshot = read_snapshot(book.path)
    assert snapshot["quotes"]["INFY"]["price"] == 1234.56
    assert quote_problem(snapshot, "INFY", NOW) is None
    assert not book.accept(packet(), NOW)
    assert not book.accept(packet(sequence=2, timestamp=NOW.timestamp() - 30), NOW)
    assert not book.accept(packet(sequence=2, token=b"unknown"), NOW)
    assert not book.accept(b"bad", NOW)
    assert not book.accept(packet()[:1] + b"\x02" + packet()[2:], NOW)
    book.connected = False
    book.publish()
    assert quote_problem(read_snapshot(book.path), "INFY", NOW) == "stream disconnected/unavailable"


def test_stream_subscribes_all_tokens_and_requires_tls_verification(monkeypatch, tmp_path):
    api = SimpleNamespace(access_token="test-only", feed_token="test-only")
    source = MagicMock()
    source._client.return_value = api
    source._token.return_value = "1594"
    secrets = SimpleNamespace(angel_api_key=SimpleNamespace(get_secret_value=lambda: "test-only"),
                              angel_client_code="test-only")
    monkeypatch.setattr(feed, "get_secrets", lambda: secrets)
    app = MagicMock()

    def create(url, **kwargs):
        def connect(**options):
            assert options["sslopt"]["cert_reqs"] == ssl.CERT_REQUIRED
            assert options["sslopt"]["check_hostname"] is True
            kwargs["on_open"](app)
            subscription = json.loads(app.send.call_args.args[0])
            assert subscription["params"]["tokenList"] == [{"exchangeType": 1, "tokens": ["1594"]}]
            kwargs["on_message"](app, packet())
            kwargs["on_close"](app, 1000, "closed")
        app.run_forever.side_effect = connect
        return app

    monkeypatch.setattr(feed.websocket, "WebSocketApp", create)
    feed.connect_once(source, [SYMBOL], tmp_path / "quotes.json")
    assert read_snapshot(tmp_path / "quotes.json") == {"connected": False, "quotes": {}}


def test_atr_excludes_current_partial_daily_bar(monkeypatch):
    d = pd.DataFrame({"ts": pd.date_range("2026-12-10", periods=9, freq="D", tz=IST),
                      "open": 100, "high": 102, "low": 98, "close": 100})
    d.loc[len(d) - 1, "high"] = 9999
    monkeypatch.setattr("pt.data.ingest.load_bars", lambda *args: d)
    assert daily._recent_atr("INFY", DAY) == 4


@pytest.mark.parametrize("fresh", [False, True])
def test_intraday_requires_fresh_stream_quotes_before_creating_signals(monkeypatch, fresh):
    from pt.config import get_settings
    from pt.strategy import scalp
    cfg = get_settings().model_copy(deep=True)
    cfg.symbols = [SYMBOL]
    cfg.paper["require_live_quotes"] = True
    monkeypatch.setattr(daily, "get_settings", lambda: cfg)
    monkeypatch.setattr(daily, "_now", lambda: NOW)
    monkeypatch.setattr(daily, "_today_bars", lambda day: {
        "INFY": completed_bars(bars(), DAY, NOW, daily.get_calendar())})
    monkeypatch.setattr(daily, "_statuses", lambda day: {})
    monkeypatch.setattr(daily, "_recent_atr", lambda *args: 20)
    monkeypatch.setattr(daily, "update_trades", lambda *args, **kwargs: [])
    monkeypatch.setattr(daily, "get_cost_calculator", lambda: None)
    monkeypatch.setattr(daily, "run_job", lambda name, day, body, **kwargs: body())
    quotes = {"connected": True, "quotes": {"INFY": {"price": 1001,
              "exchange_ts": NOW.timestamp() - (0 if fresh else 30), "received_ts": NOW.timestamp()}}}
    monkeypatch.setattr(daily, "read_snapshot", lambda path: quotes)
    take = MagicMock(return_value=[])
    monkeypatch.setattr(scalp, "take_scalps", take)
    result = daily.intraday(DAY)
    assert bool(take.call_args.args[2]) == fresh
    assert ("INFY" in result["scan_blocked"]) != fresh


def test_collector_refuses_local_runner(monkeypatch):
    monkeypatch.setattr(feed, "get_secrets", lambda: SimpleNamespace(app_env="local"))
    with pytest.raises(RuntimeError, match="only with APP_ENV=live"):
        feed.run_feed()


def test_slow_fetch_rechecks_wall_clock_before_signal(monkeypatch):
    from pt.config import get_settings
    from pt.strategy import scalp
    cfg = get_settings().model_copy(deep=True)
    cfg.symbols = [SYMBOL]
    cfg.paper["require_live_quotes"] = False
    clock = [NOW]

    def slow_fetch(day):
        clock[0] = NOW + timedelta(minutes=5)
        return {"INFY": completed_bars(bars(), DAY, NOW, daily.get_calendar())}

    monkeypatch.setattr(daily, "get_settings", lambda: cfg)
    monkeypatch.setattr(daily, "_now", lambda: clock[0])
    monkeypatch.setattr(daily, "_today_bars", slow_fetch)
    monkeypatch.setattr(daily, "_statuses", lambda day: {})
    monkeypatch.setattr(daily, "_recent_atr", lambda *args: 20)
    monkeypatch.setattr(daily, "update_trades", lambda *args, **kwargs: [])
    monkeypatch.setattr(daily, "get_cost_calculator", lambda: None)
    monkeypatch.setattr(daily, "run_job", lambda name, day, body, **kwargs: body())
    monkeypatch.setattr(daily, "read_snapshot", lambda path: {})
    take = MagicMock(return_value=[])
    monkeypatch.setattr(scalp, "take_scalps", take)
    result = daily.intraday(DAY)
    assert not take.call_args.args[2]
    assert result["data_unavailable"] == ["INFY"]


def test_angel_throttle_is_shared_between_provider_instances(monkeypatch, tmp_path):
    from pt.data import angel
    monkeypatch.setattr(angel.time, "time", lambda: 1000.0)
    sleep = MagicMock()
    monkeypatch.setattr(angel.time, "sleep", sleep)
    first = angel.AngelOneProvider(RetryCfg(attempts=1), tmp_path)
    second = angel.AngelOneProvider(RetryCfg(attempts=1), tmp_path)
    first._throttle()
    sleep.assert_not_called()
    second._throttle()
    sleep.assert_called_once_with(pytest.approx(0.36))

