"""Promotion gate, job runner idempotency (DB), live env generation, health report shape."""
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import delete

from pt.model.lifecycle import gate_decision

GOOD = {"brier": 0.140, "brier_baseline": 0.160, "n": 900, "ece": 0.02, "fresh_data": True,
        "policy": {"n": 30, "days": 20, "total_net": 3000, "stressed_net": 2400,
                   "avg_net_ci95": [50, 150], "max_drawdown": -100},
        "incumbent_comparison": {"comparable": True, "metrics": {"brier": 0.140}, "policy": {"total_net": 2900}}}


def test_gate_promotes_skilled_model():
    ok, reasons = gate_decision(GOOD, {"metrics": {"validation": {"brier": 0.142}}, "n_train": 100000}, 101000, 0.01)
    assert ok and reasons == []


def test_gate_rejects_no_skill():
    ok, reasons = gate_decision({**GOOD, "brier": 0.165}, None, 1000, 0.01)
    assert not ok and "no skill" in reasons[0]


def test_gate_rejects_clearly_worse_than_promoted():
    ok, reasons = gate_decision({**GOOD, "brier": 0.155}, {"metrics": {"validation": {"brier": 0.140}}}, 1000, 0.01)
    assert not ok and any("worse than promoted" in r for r in reasons)


def test_gate_rejects_shrunken_training_set_and_small_validation():
    ok, reasons = gate_decision({**GOOD, "n": 50}, {"metrics": {}, "n_train": 100000}, 50000, 0.01)
    assert not ok and len(reasons) == 2


def test_gate_first_model_without_reference():
    assert gate_decision(GOOD, None, 1000, 0.01)[0]


def test_make_live_env(tmp_path):
    out = tmp_path / "live.env"
    root = Path(__file__).resolve().parents[1]
    if not (root / ".env").exists():
        pytest.skip("no local .env")
    r = subprocess.run([sys.executable, str(root / "scripts" / "make_live_env.py"), str(out), "10.0.0.5"],
                       capture_output=True, text=True, check=True)
    txt = out.read_text()
    assert "APP_ENV=live" in txt and "DB_HOST=10.0.0.5" in txt and "LIVE_TRADING_ENABLED=false" in txt
    assert "DB_ADMIN_PASS=\n" in txt or "DB_ADMIN_PASS=" in txt.splitlines()
    assert "password" not in r.stdout.lower()


@pytest.mark.db
def test_job_runner_idempotent_and_records_failures():
    from pt.db.engine import session_scope
    from pt.db.models import JobRun
    from pt.jobs.runner import run_job
    day, calls = date(2020, 1, 1), []

    def ok():
        calls.append(1)
        return {"x": 1}
    try:
        assert run_job("unittest", day, ok, run_mode="backtest")["status"] == "success"
        assert run_job("unittest", day, ok, run_mode="backtest")["status"] == "already_done"
        assert len(calls) == 1
        with pytest.raises(ValueError):
            run_job("unittest_fail", day, lambda: (_ for _ in ()).throw(ValueError("boom")), run_mode="backtest")
        with session_scope() as s:
            jr = s.query(JobRun).filter_by(idempotency_key="unittest_fail:backtest:2020-01-01").one()
            assert jr.status == "failed" and "boom" in jr.error
    finally:
        with session_scope() as s:
            s.execute(delete(JobRun).where(JobRun.job_name.in_(["unittest", "unittest_fail"])))


@pytest.mark.db
def test_health_report_shape():
    from pt.jobs.maintenance import health_report
    r = health_report()
    assert {"problems", "ok", "jobs", "data_freshness_5m", "provider", "cost_calculator"} <= set(r)
