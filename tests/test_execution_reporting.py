from contextlib import contextmanager
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pandas as pd
import pytest

from pt.calendar.trading import IST
from pt.config import load_yaml
from pt.costs.config_calculator import ConfigCostCalculator
from pt.evaluation.metrics import max_drawdown
from pt.labeling.resolve import Bar, simulate
from pt.paper.pnl import trade_pnl


def test_drawdown_includes_initial_loss():
    assert max_drawdown(pd.Series([-100.0, -50.0, 200.0])) == -150
    assert max_drawdown(pd.Series([-100.0])) == -100


@pytest.mark.parametrize("side,direction", [("buy", 1), ("sell", -1)])
def test_execution_prices_and_slippage_reconcile(side, direction):
    result = trade_pnl(ConfigCostCalculator(load_yaml("costs.yaml")), "equity_intraday", side, "stop",
                       1000, 1000 + direction * 10, "time", 100, 3)
    assert result.slippage_cost > 0
    assert result.raw_gross == pytest.approx(1000)
    assert result.gross == pytest.approx(result.raw_gross - result.slippage_cost)
    assert result.net == pytest.approx(direction * (result.exit_fill - result.entry_fill) * 100 - result.costs.total)


@pytest.mark.parametrize("side,sign", [("buy", 1), ("sell", -1)])
def test_strict_live_limits_require_trade_through_and_no_target_gap_bonus(side, sign):
    start = datetime(2026, 12, 18, 11, 0, tzinfo=IST)

    def bar(minute, o, h, low, c):
        prices = (o, h, low, c) if sign == 1 else (200 - o, 200 - low, 200 - h, 200 - c)
        return Bar(start + timedelta(minutes=minute), start + timedelta(minutes=minute + 5), *prices)

    def run(rows, strict):
        return simulate(rows, side, "limit", 100, 100 + sign * 2, 100 - sign,
                        start, start + timedelta(hours=1), start + timedelta(hours=2), strict_limits=strict)

    touch = [bar(0, 101, 101, 100, 100.5)]
    assert not run(touch, True).triggered
    assert run(touch, False).triggered
    entered = [bar(0, 100, 100.5, 99.5, 100.2)]
    target_touch = run(entered + [bar(5, 100.2, 102, 100.1, 101)], True)
    assert target_touch.exit_reason == "time"
    gap = run(entered + [bar(5, 103, 104, 102.5, 103)], True)
    assert gap.exit_reason == "target" and gap.exit_price == 100 + sign * 2


def test_active_nse_cash_fee_split_matches_official_published_rates():
    calc = ConfigCostCalculator(load_yaml("costs.yaml"))
    costs = calc.order_costs("equity_intraday", "buy", 1000, 100)
    assert costs.exchange_txn == pytest.approx(3.0699)
    assert costs.ipft == pytest.approx(0.0001)
    assert costs.exchange_txn + costs.ipft == pytest.approx(3.07)


def test_engine_reports_exclude_bad_timing_and_reconcile_stress(monkeypatch):
    from pt.api import queries
    rows = [{"id": i, "trade_date": date(2026, 12, 18), "exit_time": f"2026-12-18T11:{i:02}:00+05:30",
             "status": "target_hit" if net > 0 else "stop_hit", "net": net, "gross": net + 10,
             "costs": 10.0, "win": int(net > 0), "ambiguous": False, "timing_status": timing,
             "model_version": version, "symbol": "INFY", "setup": "scalp_momentum", "qty": 10,
             "accounting_entry_price": 1000, "accounting_exit_price": 1001,
             "fill_model": "strict-bars-v2" if i == 0 else "legacy/unversioned"}
            for i, (net, timing, version) in enumerate([
                (-100, "timing_eligible", "v-daily"), (50, "timing_eligible", "scalp-live-v1"),
                (500, "pre_creation", "scalp-live-v1")])]
    frame = pd.DataFrame(rows)
    original = frame.copy(deep=True)
    monkeypatch.setattr(queries, "trades_df", lambda *args: frame)
    result = queries.performance("live")
    engines = {r["engine"]: r for r in result["by_engine"]}
    assert engines["daily_ml"]["metrics"]["total_net"] == -100
    assert engines["scalp_heuristic"]["metrics"]["total_net"] == 50
    assert engines["scalp_heuristic"]["excluded_trades"] == 1
    assert sum(r["metrics"].get("total_net", 0) for r in engines.values()) == result["metrics"]["total_net"]
    assert result["metrics"]["max_drawdown"] == -100
    assert result["equity"][0]["drawdown"] == -50
    assert sum(r["net"] for r in result["by_fill_model"]) == -50
    scenario = result["execution_stress"]["scenarios"][0]
    assert scenario["additional_drag"] == pytest.approx(4.002)
    assert scenario["net"] == pytest.approx(-54.002)
    pd.testing.assert_frame_equal(frame, original)


def test_legacy_accounting_prices_reconcile_without_rewriting_history():
    from pt.api.queries import execution_view
    result = trade_pnl(ConfigCostCalculator(load_yaml("costs.yaml")), "equity_intraday", "buy", "stop",
                       1000, 1010, "time", 100, 3)
    pt = SimpleNamespace(entry_price=1000, exit_price=1010, qty=100, net=result.net,
                         costs=result.costs.total, cost_breakdown=result.costs.to_dict())
    view = execution_view(pt, "buy")
    assert abs(view["pnl_reconciliation_error"]) < 1e-8
    assert view["accounting_entry_price"] == result.entry_fill
    assert pt.entry_price == 1000 and pt.exit_price == 1010
    assert view["fill_model"] == "legacy/unversioned" and view["slippage_cost"] is None


def test_heuristic_probabilities_do_not_enter_ml_calibration(monkeypatch):
    from pt.api import queries
    candidates = pd.DataFrame([{"trade_date": date(2026, 12, 18), "p": p, "win": win, "engine": engine}
                               for p, win, engine in [(0.6, 1, "daily_ml"), (0.55, 0, "scalp_heuristic")]])
    trades = candidates.rename(columns={"p": "probability"}).assign(status="target_hit",
                                                                   timing_status="timing_eligible")
    monkeypatch.setattr(queries, "candidates_outcomes", lambda *args: candidates)
    monkeypatch.setattr(queries, "trades_df", lambda *args: trades)
    result = queries.calibration.__wrapped__("live")
    assert result["n_candidates"] == result["n_trades"] == 1
    assert result["heuristic_candidates_excluded"] == result["heuristic_trades_excluded"] == 1
    assert result["candidates"][0]["predicted"] == 0.6


@pytest.mark.parametrize("price,qty", [(float("nan"), 1), (float("inf"), 1), (100, 0.5), (100, -1)])
def test_cost_inputs_reject_invalid_or_fractional_shares(price, qty):
    with pytest.raises(ValueError):
        ConfigCostCalculator(load_yaml("costs.yaml")).order_costs("equity_intraday", "buy", price, qty)


def test_strict_live_limit_entry_has_no_favorable_gap_bonus():
    start = datetime(2026, 12, 18, 11, 0, tzinfo=IST)
    rows = [Bar(start, start + timedelta(minutes=5), 99.5, 100.5, 99.1, 100)]
    out = simulate(rows, "buy", "limit", 100, 102, 99, start, start + timedelta(hours=1),
                   start + timedelta(hours=2), strict_limits=True)
    assert out.entry_price == 100


@pytest.mark.parametrize("entered", [False, True])
def test_postmarket_incomplete_data_stays_pending_and_can_be_recovered(monkeypatch, cal, entered):
    from pt.calendar.trading import UTC
    from pt.paper import broker
    start = datetime(2026, 12, 18, 11, 5, tzinfo=IST)

    def utc(dt):
        return dt.astimezone(UTC).replace(tzinfo=None)

    sg = SimpleNamespace(symbol="INFY", setup="scalp_momentum", side="buy", entry=1000, target=1010, stop=995,
                         valid_from=utc(start), frozen_at=utc(start - timedelta(minutes=3)),
                         valid_until=utc(start.replace(hour=14, minute=30)))
    pt = SimpleNamespace(id=1, qty=100, net=None, final=False)
    candle = (1000, 1002, 999, 1001) if entered else (1002, 1004, 1001, 1003)
    rows = [Bar(start, start + timedelta(minutes=5), *candle)]
    session = MagicMock()
    session.execute.return_value.all.return_value = [(pt, sg)]

    @contextmanager
    def scope():
        yield session

    monkeypatch.setattr(broker, "session_scope", scope)
    calc = ConfigCostCalculator(load_yaml("costs.yaml"))
    result = broker.update_trades(start.date(), "live", lambda *args: (rows, "5m"), cal, calc, final=True)
    assert not pt.final and pt.net is None and result[0]["data_pending"]
    assert result[0]["status"] == ("entered" if entered else "waiting")
    cursor = rows[-1].end
    while cursor < start.replace(hour=15, minute=15):
        rows.append(Bar(cursor, cursor + timedelta(minutes=5), *candle))
        cursor += timedelta(minutes=5)
    result = broker.update_trades(start.date(), "live", lambda *args: (rows, "5m"), cal, calc, final=True)
    assert pt.final and not result[0]["data_pending"]
    assert result[0]["status"] == ("time_exit" if entered else "expired")


@pytest.mark.parametrize("missing_first", [False, True])
def test_missing_candle_blocks_later_optimistic_target(missing_first):
    from pt.paper.broker import _live_prefix
    start = datetime(2026, 12, 18, 11, 5, tzinfo=IST)
    first = Bar(start, start + timedelta(minutes=5), 1000, 1002, 999, 1001)
    later = Bar(start + timedelta(minutes=10), start + timedelta(minutes=15), 1001, 1012, 1000, 1011)
    prefix = _live_prefix([later] if missing_first else [first, later], start,
                          start.replace(hour=15, minute=15), start.replace(hour=9, minute=15))
    assert prefix == ([] if missing_first else [first])
