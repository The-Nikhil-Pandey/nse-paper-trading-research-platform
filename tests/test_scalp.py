from contextlib import contextmanager
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pandas as pd
import pytest

from pt.calendar.trading import IST, UTC
from pt.config import load_yaml
from pt.costs.config_calculator import ConfigCostCalculator
from pt.labeling.resolve import Bar
from pt.paper import broker
from pt.strategy import scalp


@pytest.mark.parametrize("side", ["buy", "sell"])
def test_scalp_signal_creates_records_with_real_cost_calculator(monkeypatch, side):
    session = MagicMock()
    session.execute.return_value.scalars.return_value.all.return_value = []
    session.execute.return_value.__iter__.return_value = iter([])
    session.execute.return_value.inserted_primary_key = [1]

    @contextmanager
    def scope():
        yield session

    direction = 1 if side == "buy" else -1
    signal = {"setup": "scalp_momentum", "side": side, "entry": 1000.0,
              "target": 1000 + direction * 10, "stop": 1000 - direction * 5, "reason": "test signal"}
    monkeypatch.setattr(scalp, "session_scope", scope)
    monkeypatch.setattr(scalp, "signals_for", lambda *args: [signal, {**signal, "setup": "scalp_vwap_reclaim"}])
    day = date(2026, 12, 18)
    created = scalp.take_scalps(day, datetime(2026, 12, 18, 11, 2, tzinfo=IST),
                                {"INFY": pd.DataFrame()}, {"INFY": 20.0}, {"INFY": 1000.0},
                                ConfigCostCalculator(load_yaml("costs.yaml")), 100000, 1, "14:30")
    assert len(created) == 1
    inserts = [call.args[0] for call in session.execute.call_args_list if call.args[0].is_insert]
    assert [stmt.table.name for stmt in inserts] == [
        "daily_candidates", "suggestions", "paper_trades", "trade_events"]
    assert inserts[0].compile().params["features"]["execution_protocol"]["id"] == "forward-v2"
    values = inserts[1].compile().params
    assert values["costs_expected"] > 0
    assert values["net_if_win"] > 0
    assert values["net_if_loss"] < 0
    assert values["net_expected"] == pytest.approx(values["gross_expected"] - values["costs_expected"])
    assert values["valid_from"] == datetime(2026, 12, 18, 5, 35)
    assert values["valid_until"] == datetime(2026, 12, 18, 9, 0)


@pytest.mark.parametrize("side", ["buy", "sell"])
@pytest.mark.parametrize("outcome", ["target_hit", "stop_hit", "time_exit", "expired", "entered"])
def test_scalp_broker_lifecycle(monkeypatch, cal, side, outcome):
    day = date(2026, 12, 18)

    def at(hour, minute):
        return datetime(2026, 12, 18, hour, minute, tzinfo=IST)

    def utc(dt):
        return dt.astimezone(UTC).replace(tzinfo=None)

    direction = 1 if side == "buy" else -1
    sg = SimpleNamespace(symbol="INFY", setup="scalp_momentum", side=side,
                         entry=1000, target=1000 + direction * 10, stop=1000 - direction * 5,
                         valid_from=utc(at(11, 5)), valid_until=utc(at(14, 30)), frozen_at=utc(at(11, 2)))
    pt = SimpleNamespace(id=1, qty=100, net=None, final=False)
    if outcome == "target_hit":
        bar = Bar(at(11, 5), at(11, 10), 1000, 1011, 999, 1010.5)
    elif outcome == "stop_hit":
        bar = Bar(at(11, 5), at(11, 10), 1000, 1001, 994, 995)
    elif outcome == "expired":
        bar = Bar(at(11, 5), at(11, 10), 1002, 1004, 1001, 1003)
    else:
        bar = Bar(at(11, 5), at(11, 10), 1000, 1002, 999, 1001)
    if side == "sell":
        bar = Bar(bar.start, bar.end, 2000 - bar.o, 2000 - bar.l, 2000 - bar.h, 2000 - bar.c)
    day_bars = [bar]
    if outcome in ("time_exit", "expired"):
        cursor = bar.end
        while cursor < at(15, 15):
            day_bars.append(Bar(cursor, cursor + timedelta(minutes=5), bar.o, bar.h, bar.l, bar.c))
            cursor += timedelta(minutes=5)
    session = MagicMock()
    session.execute.return_value.all.return_value = [(pt, sg)]

    @contextmanager
    def scope():
        yield session

    monkeypatch.setattr(broker, "session_scope", scope)
    final = outcome != "entered"
    result = broker.update_trades(day, "live", lambda *args: (day_bars, "5m"), cal,
                                  ConfigCostCalculator(load_yaml("costs.yaml")), final=final,
                                  now=at(16, 5) if final else at(11, 10))
    assert result[0]["status"] == outcome
    assert pt.final == final
    if outcome not in ("expired", "entered"):
        assert pt.costs > 0
        assert pt.net == pytest.approx(pt.gross - pt.costs)
        assert pt.gross == pytest.approx(direction * (pt.exit_price - pt.entry_price) * pt.qty)
        assert pt.cost_breakdown["execution"]["fill_model"] == "strict-bars-v2"


@pytest.mark.parametrize("hour,minute,triggered", [(10, 0, False), (11, 5, True)])
def test_scalp_labels_use_suggestion_window(monkeypatch, cal, hour, minute, triggered):
    day = date(2026, 12, 18)
    c = SimpleNamespace(id=1, side="buy", kind="limit", entry=1000, target=1010, stop=995,
                        qty=100, model_version="scalp-live-v1", symbol="INFY")
    sg = SimpleNamespace(valid_from=datetime(2026, 12, 18, 5, 35),
                         valid_until=datetime(2026, 12, 18, 9, 0))
    bars = [Bar(datetime(2026, 12, 18, hour, minute, tzinfo=IST),
                datetime(2026, 12, 18, hour, minute + 5, tzinfo=IST),
                1000, 1012, 998, 1011)]
    if triggered:
        signal_bar = bars[0]
        bars = []
        cursor = cal.session_open(day)
        while cursor < cal.session_close(day).replace(hour=15, minute=15):
            bars.append(signal_bar if cursor == signal_bar.start else
                        Bar(cursor, cursor + timedelta(minutes=5), 1002, 1004, 1001, 1003))
            cursor += timedelta(minutes=5)
    session = MagicMock()
    session.execute.return_value.scalars.return_value.all.return_value = [c]
    session.execute.return_value.scalar_one.return_value = sg

    @contextmanager
    def scope():
        yield session

    monkeypatch.setattr(broker, "session_scope", scope)
    assert broker.label_candidates(day, "live", lambda *args: (bars, "5m"), cal,
                                    ConfigCostCalculator(load_yaml("costs.yaml"))) == int(triggered)
    if not triggered:
        return
    rows = session.execute.call_args.args[1]
    assert rows[0]["triggered"] is triggered
    assert rows[0]["exit_reason"] == ("target" if triggered else "no_entry")
    if triggered:
        assert rows[0]["costs"] > 0
        assert rows[0]["net"] == pytest.approx(rows[0]["gross"] - rows[0]["costs"])


@pytest.mark.parametrize("start_minute", [15, 20, 25, 30])
@pytest.mark.parametrize("run_mode", ["live", "replay"])
def test_broker_rejects_pre_creation_and_straddling_bars(monkeypatch, cal, start_minute, run_mode):
    day = date(2026, 12, 18)
    sg = SimpleNamespace(symbol="INFY", setup="scalp_momentum", side="buy", entry=1000,
                         target=1010, stop=995, valid_from=datetime(2026, 12, 18, 3, 50),
                         valid_until=datetime(2026, 12, 18, 9), frozen_at=datetime(2026, 12, 18, 3, 57, 59))
    pt = SimpleNamespace(id=1, qty=100, net=None, final=False)
    bar = Bar(datetime(2026, 12, 18, 9, start_minute, tzinfo=IST),
              datetime(2026, 12, 18, 9, start_minute + 5, tzinfo=IST), 1000, 1012, 998, 1011)
    session = MagicMock()
    session.execute.return_value.all.return_value = [(pt, sg)]

    @contextmanager
    def scope():
        yield session

    monkeypatch.setattr(broker, "session_scope", scope)
    result = broker.update_trades(day, run_mode, lambda *args: ([bar], "5m"), cal,
                                  ConfigCostCalculator(load_yaml("costs.yaml")), final=True)
    eligible = start_minute >= (30 if run_mode == "live" else 20)
    if run_mode == "live" and not eligible:
        assert result == [] and not pt.final
    else:
        assert result[0]["status"] == ("target_hit" if eligible else "expired")


@pytest.mark.parametrize("final", [False, True])
def test_missing_live_data_does_not_expire_waiting_trade(monkeypatch, cal, final):
    pt = SimpleNamespace(id=1, status="waiting", final=False)
    sg = SimpleNamespace(symbol="INFY")
    session = MagicMock()
    session.execute.return_value.all.return_value = [(pt, sg)]

    @contextmanager
    def scope():
        yield session

    monkeypatch.setattr(broker, "session_scope", scope)
    result = broker.update_trades(date(2026, 12, 18), "live", lambda *args: ([], "5m"), cal,
                                  ConfigCostCalculator(load_yaml("costs.yaml")), final=final,
                                  now=datetime(2026, 12, 18, 15, 15, tzinfo=IST))
    assert result == [] and pt.status == "waiting" and not pt.final


@pytest.mark.parametrize("notional,target", [(500, 1010), (100000, 1001.6)])
def test_scalp_rejects_unaffordable_or_negative_net_ev(monkeypatch, notional, target):
    session = MagicMock()
    session.execute.return_value.scalars.return_value.all.return_value = []
    session.execute.return_value.__iter__.return_value = iter([])

    @contextmanager
    def scope():
        yield session

    signal = {"side": "buy", "entry": 1000, "target": target, "stop": 995,
              "setup": "scalp_momentum", "reason": "test"}
    monkeypatch.setattr(scalp, "session_scope", scope)
    monkeypatch.setattr(scalp, "signals_for", lambda *args: [signal])
    result = scalp.take_scalps(date(2026, 12, 18), datetime(2026, 12, 18, 11, 2, tzinfo=IST),
                               {"INFY": pd.DataFrame()}, {"INFY": 20}, {"INFY": 1000},
                               ConfigCostCalculator(load_yaml("costs.yaml")), notional, 4, "14:30")
    assert result == []
    assert session.execute.call_count == 3  # open positions + done setups + closed-scalp stats


def test_scalp_regime_bias_and_learned_throttle(monkeypatch):
    session = MagicMock()
    session.execute.return_value.scalars.return_value.all.return_value = []
    session.execute.return_value.__iter__.return_value = iter([])

    @contextmanager
    def scope():
        yield session

    sig = {"side": "sell", "entry": 1000, "target": 990, "stop": 1010,
           "setup": "scalp_momentum", "reason": "t"}
    monkeypatch.setattr(scalp, "session_scope", scope)
    monkeypatch.setattr(scalp, "signals_for", lambda *a: [sig])
    monkeypatch.setattr(scalp, "_closed_scalp_stats", lambda d: {})
    d = {}
    scalp.take_scalps(date(2026, 12, 28), datetime(2026, 12, 28, 11, 0, tzinfo=IST),
                      {"INFY": pd.DataFrame()}, {"INFY": 20.0}, {"INFY": 1000.0},
                      ConfigCostCalculator(load_yaml("costs.yaml")), 100000, 4, "14:30",
                      diag_out=d, bias="long")
    assert d["filtered"]["regime_bias"] == 1

    monkeypatch.setattr(scalp, "_closed_scalp_stats",
                        lambda d: {("INFY", "scalp_momentum"): [-100.0] * 9})
    d = {}
    scalp.take_scalps(date(2026, 12, 28), datetime(2026, 12, 28, 11, 0, tzinfo=IST),
                      {"INFY": pd.DataFrame()}, {"INFY": 20.0}, {"INFY": 1000.0},
                      ConfigCostCalculator(load_yaml("costs.yaml")), 100000, 4, "14:30",
                      diag_out=d, bias="both")
    assert d["filtered"]["learned_throttle"] == 1


def test_day_bias_from_breadth():
    def df(c):
        return pd.DataFrame({"ts": [pd.Timestamp("2026-12-28 09:15", tz="Asia/Kolkata")],
                             "open": [100], "high": [101], "low": [99], "close": [c],
                             "volume": [1]})
    syms = [f"S{i}" for i in range(15)]
    opens = dict.fromkeys(syms, 100.0)
    assert scalp.day_bias({s: df(110 if i < 9 else 90) for i, s in enumerate(syms)}, opens) == "long"
    assert scalp.day_bias({s: df(110 if i < 3 else 90) for i, s in enumerate(syms)}, opens) == "short"
    assert scalp.day_bias({s: df(110 if i < 8 else 90) for i, s in enumerate(syms)}, opens) == "both"
