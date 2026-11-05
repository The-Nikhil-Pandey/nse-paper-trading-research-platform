"""Integration test against the live DB (run_mode='backtest', cleaned up afterwards):
freeze -> intraday update -> final resolution -> costs -> mistakes; frozen suggestions are immutable."""
from datetime import date, datetime, timedelta

import pandas as pd
import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import OperationalError

from pt.calendar.trading import IST, UTC, get_calendar
from pt.config import load_yaml
from pt.costs.config_calculator import ConfigCostCalculator
from pt.db.engine import get_engine, session_scope
from pt.db.models import DailyCandidate, DayDecision, Mistake, PaperTrade, Suggestion, TradeEvent
from pt.evaluation.mistakes import log_mistakes
from pt.labeling.resolve import Bar
from pt.paper.broker import update_trades
from pt.strategy.store import freeze_plan
from pt.strategy.suggest import DayPlan

pytestmark = pytest.mark.db
DAY = date(2020, 1, 6)       # far outside real data
MODE = "backtest"


def _cleanup():
    with session_scope() as s:
        s.execute(delete(DailyCandidate).where(DailyCandidate.run_mode == MODE, DailyCandidate.trade_date == DAY))
        s.execute(delete(DayDecision).where(DayDecision.run_mode == MODE, DayDecision.trade_date == DAY))


@pytest.fixture
def frozen():
    _cleanup()
    cand = pd.DataFrame([{"symbol": "HDFCBANK", "pivot_method": "classic", "setup": "s1_bounce|T=P|S=0.35",
                          "base_setup": "s1_bounce", "side": "buy", "kind": "limit", "entry_level": "S1",
                          "entry": 1000.0, "target": 1015.0, "stop": 995.0, "atr": 15.0, "open": 1005.0, "qty": 100,
                          "rr": 3.0, "p": 0.75, "ev_net": 300.0, "window_from_min": 5, "window_until_min": 120,
                          "p_by_bucket": "{}", "vol_ratio_10_60": 1.4, "open_gap_atr": -0.5, "dist_sma20": -0.02}])
    vf = datetime(2020, 1, 6, 9, 20, tzinfo=IST).astimezone(UTC).replace(tzinfo=None)
    vu = datetime(2020, 1, 6, 11, 15, tzinfo=IST).astimezone(UTC).replace(tzinfo=None)
    sg = {"trade_date": DAY, "symbol": "HDFCBANK", "side": "buy", "setup": "s1_bounce|T=P|S=0.35",
          "pivot_method": "classic", "entry_level": "S1", "entry": 1000.0, "entry_rule": "test", "target": 1015.0,
          "stop": 995.0, "rr": 3.0, "qty": 100, "net_expected": 300.0, "costs_expected": 80.0,
          "gross_expected": 380.0, "net_if_win": 1400.0, "net_if_loss": -600.0, "probability": 0.75,
          "prob_ci_low": 0.7, "prob_ci_high": 0.8, "confidence": "high", "reason": "test", "top_features": [],
          "valid_from": vf, "valid_until": vu, "model_version": "test", "content_hash": "x" * 64,
          "_candidate_key": ("HDFCBANK", "classic", "s1_bounce|T=P|S=0.35")}
    plan = DayPlan(DAY, cand, [sg], {"status": "suggestions", "n_candidates": 1, "n_suggestions": 1,
                                     "best_p": 0.75, "best_ev": 300.0, "reason": "test"})
    assert freeze_plan(plan, MODE, "test", ["vol_ratio_10_60", "open_gap_atr", "dist_sma20"])["n_suggestions"] == 1
    assert freeze_plan(plan, MODE, "test", [])["status"] == "already_frozen"          # idempotent
    yield
    _cleanup()


def bars():
    t0 = datetime(2020, 1, 6, 9, 15, tzinfo=IST)
    ohlc = [(1005, 1006, 1003, 1004), (1004, 1004, 999.5, 1001), (1001, 1002, 994, 996)]   # entry, then stop
    return [Bar(t0 + timedelta(minutes=5 * i), t0 + timedelta(minutes=5 * (i + 1)), *x) for i, x in enumerate(ohlc)]


def test_lifecycle_costs_mistake_and_immutability(frozen):
    cal, calc = get_calendar(), ConfigCostCalculator(load_yaml("costs.yaml"))
    get = lambda s, d: (bars(), "5m")  # noqa: E731
    r = update_trades(DAY, MODE, get, cal, calc, final=False, now=datetime(2020, 1, 6, 9, 21, tzinfo=IST))
    assert r[0]["status"] == "waiting"                   # only the 09:15 bar is complete (before entry window)
    r = update_trades(DAY, MODE, get, cal, calc, final=False, now=datetime(2020, 1, 6, 9, 26, tzinfo=IST))
    assert r[0]["status"] == "entered"                   # 09:20 bar touched 1000
    r = update_trades(DAY, MODE, get, cal, calc, final=True)
    assert r[0]["status"] == "stop_hit"
    with session_scope() as s:
        pt = s.execute(select(PaperTrade).where(PaperTrade.run_mode == MODE, PaperTrade.trade_date == DAY)).scalar_one()
        assert pt.final and pt.entry_price == 1000.0 and pt.exit_price == 995.0
        assert pt.net == pytest.approx(pt.gross - pt.costs) and pt.costs > 0
        events = {e.event for e in s.execute(select(TradeEvent).where(TradeEvent.paper_trade_id == pt.id)).scalars()}
        assert events == {"created", "entered", "stop_hit"}
    assert update_trades(DAY, MODE, get, cal, calc, final=True) == []                  # final trades untouched
    assert log_mistakes(DAY, MODE) == 1
    with session_scope() as s:
        m = s.execute(select(Mistake).where(Mistake.run_mode == MODE, Mistake.trade_date == DAY)).scalar_one()
        assert "high_volatility_regime" in m.tags and "gap_against_trade" in m.tags
    with get_engine().connect() as c, pytest.raises(OperationalError, match="frozen"):
        sid = c.execute(select(Suggestion.id).where(Suggestion.run_mode == MODE, Suggestion.trade_date == DAY)).scalar()
        c.execute(text("UPDATE suggestions SET probability = 0.99 WHERE id = :i"), {"i": sid})
