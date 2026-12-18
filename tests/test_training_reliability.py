import signal
from contextlib import contextmanager
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pandas as pd
import pytest

from pt.config import get_settings, load_yaml
from pt.costs.config_calculator import ConfigCostCalculator
from pt.jobs import runner
from pt.model import lifecycle
from pt.model.train import prepare
from pt.paper.pnl import expected_net


def test_prepare_streamed_costs_preserve_values_and_compact_categories():
    strat = get_settings().strategy
    calc = ConfigCostCalculator(load_yaml("costs.yaml"))
    data = pd.DataFrame([{"trade_date": date(2026, 12, 18), "triggered": True, "qty": 100,
                          "symbol": "INFY", "base_setup": "s1_bounce", "setup": "s1_bounce|T=P",
                          "pivot_method": "classic", "side": side, "kind": "limit", "entry": 1000.0,
                          "target": 1000 + direction * 10, "stop": 1000 - direction * 5}
                         for side, direction in [("buy", 1), ("sell", -1)]])
    out = prepare(data, calc, strat)
    for row in out.itertuples():
        expected = expected_net(calc, strat["segment"], row.side, row.kind, row.entry, row.target, row.stop,
                                row.qty, 0.5, strat["slippage_bps"])
        for key in ("net_win", "net_loss", "breakeven_p"):
            assert getattr(row, key) == pytest.approx(expected[key])
    assert out["symbol=INFY"].dtype == np.dtype("int8")
    assert prepare(data.iloc[:0], calc, strat).empty


def test_insufficient_validation_history_fails_before_training(monkeypatch):
    data = pd.DataFrame({"trade_date": [date(2026, 12, 17)], "is_trade_symbol": [True], "resolution": ["5m"]})
    monkeypatch.setattr(lifecycle, "prepare", lambda *args: data)
    monkeypatch.setattr(lifecycle, "get_cost_calculator", lambda: None)
    train = MagicMock()
    monkeypatch.setattr(lifecycle, "train_production", train)
    with pytest.raises(ValueError, match="intraday validation sessions; found 1"):
        lifecycle.retrain_and_gate(date(2026, 12, 18), dataset=data)
    train.assert_not_called()


def test_termination_guard_restores_handler():
    previous = signal.getsignal(signal.SIGTERM)
    with pytest.raises(runner.JobInterrupted):
        with runner.termination_guard():
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
    assert signal.getsignal(signal.SIGTERM) == previous


@pytest.mark.parametrize("acquired", [0, 1])
def test_job_lock_excludes_overlap_and_releases_on_failure(monkeypatch, acquired):
    engine = MagicMock()
    conn = engine.connect.return_value.__enter__.return_value
    conn.execute.return_value.scalar.return_value = acquired
    monkeypatch.setattr(runner, "get_engine", lambda: engine)
    with pytest.raises(RuntimeError, match="body failed" if acquired else "already running"):
        with runner.job_lock("premarket", "live"):
            raise RuntimeError("body failed")
    statements = [str(c.args[0]) for c in conn.execute.call_args_list]
    assert any("RELEASE_LOCK" in q for q in statements) == bool(acquired)


@pytest.mark.parametrize("failure", [None, runner.JobInterrupted("SIGTERM")])
def test_runner_records_termination_and_resets_retry_fields(monkeypatch, failure):
    jr = SimpleNamespace(status="failed", attempts=1, started_at=None, error="old error",
                         finished_at=datetime(2026, 12, 17), details={"old": True})
    session = MagicMock()
    session.execute.return_value.scalar_one_or_none.return_value = jr
    session.execute.return_value.scalar_one.return_value = jr

    @contextmanager
    def scope():
        yield session

    monkeypatch.setattr(runner, "session_scope", scope)
    monkeypatch.setattr(runner, "send", MagicMock())

    def body():
        assert jr.finished_at is None and jr.details is None
        if failure:
            raise failure
        return {"trained": True}

    if failure:
        with pytest.raises(runner.JobInterrupted):
            runner._run_job("premarket", date(2026, 12, 18), body, "live", "", False)
        assert jr.status == "failed" and "SIGTERM" in jr.error
    else:
        runner._run_job("premarket", date(2026, 12, 18), body, "live", "", False)
        assert jr.status == "success" and jr.details == {"trained": True}
    assert jr.finished_at is not None and jr.attempts == 2


def test_runner_recovers_orphans_only_under_exclusive_lock(monkeypatch):
    owned = []
    jr = SimpleNamespace(status="running", finished_at=None, error=None, idempotency_key="old")
    session = MagicMock()
    session.execute.return_value.scalars.return_value.all.return_value = [jr]

    @contextmanager
    def lock(*args):
        owned.append(True)
        try:
            yield
        finally:
            owned.pop()

    @contextmanager
    def scope():
        assert owned
        yield session

    def body(*args):
        assert owned and jr.status == "failed" and jr.finished_at is not None
        return {"status": "success"}

    monkeypatch.setattr(runner, "job_lock", lock)
    monkeypatch.setattr(runner, "session_scope", scope)
    monkeypatch.setattr(runner, "_run_job", body)
    assert runner.run_job("premarket", date(2026, 12, 18), lambda: {})["status"] == "success"
