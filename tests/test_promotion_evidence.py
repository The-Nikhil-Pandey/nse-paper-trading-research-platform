from contextlib import contextmanager, nullcontext
from copy import deepcopy
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pandas as pd
import pytest

from pt.api import queries
from pt.evaluation import forward
from pt.jobs import daily
from pt.model import lifecycle, registry
from pt.paper import broker


@pytest.fixture(autouse=True)
def prevent_database_access(monkeypatch):
    def forbidden():
        raise AssertionError("unit test attempted database access")
    for module in (queries, daily, registry, broker):
        monkeypatch.setattr(module, "session_scope", forbidden)
    monkeypatch.setattr(daily, "job_lock", lambda *args: nullcontext())


def good_metrics():
    return {"brier": 0.14, "brier_baseline": 0.16, "n": 900, "ece": 0.02, "fresh_data": True,
            "policy": {"n": 100, "days": 30, "total_net": 1000, "stressed_net": 800,
                       "avg_net_ci95": [1, 20], "max_drawdown": -100}}


def test_old_different_window_score_cannot_approve_promotion():
    current = {"metrics": {"validation": {"brier": 0.15}}, "n_train": 1000}
    ok, reasons = lifecycle.gate_decision(good_metrics(), current, 1000, 0.01)
    assert not ok and any("common unseen" in reason for reason in reasons)


def test_negative_cost_evidence_blocks_otherwise_skilled_model():
    metrics = good_metrics()
    metrics["policy"].update(total_net=-100, stressed_net=-200, avg_net_ci95=[-20, 10])
    assert not lifecycle.gate_decision(metrics, None, 1000, 0.01)[0]


@pytest.mark.parametrize("key,value", [("brier", None), ("brier", float("nan")), ("brier", -0.1),
                                       ("ece", 0.2), ("n", float("nan")), ("fresh_data", False)])
def test_invalid_or_uncalibrated_metrics_fail_closed(key, value):
    metrics = good_metrics()
    metrics[key] = value
    assert not lifecycle.gate_decision(metrics, None, 1000, 0.01)[0]


@pytest.mark.parametrize("key,value", [("max_drawdown", -20000), ("days", 1), ("n", 1),
                                       ("stressed_net", -1), ("avg_net_ci95", [-1, 20])])
def test_policy_risk_and_sample_gates(key, value):
    metrics = good_metrics()
    metrics["policy"][key] = value
    assert not lifecycle.gate_decision(metrics, None, 1000, 0.01)[0]


@pytest.mark.parametrize("trained,promoted,expected", [
    (date(2026, 11, 1), datetime(2026, 11, 2), True),
    (date(2026, 12, 1), datetime(2026, 11, 2), False),
    (date(2026, 11, 1), datetime(2026, 11, 30, 20), False),
    (None, datetime(2026, 11, 2), False),
    (date(2026, 11, 1), None, False),
])
def test_comparison_requires_unseen_and_unselected_window_in_ist(trained, promoted, expected):
    assert lifecycle.comparable_window({"train_to": trained, "promoted_at": promoted}, date(2026, 12, 1))[0] == expected


def test_cluster_uncertainty_does_not_count_same_day_variants_as_independent():
    rows = pd.DataFrame({"trade_date": [date(2026, 12, 17)] * 50 + [date(2026, 12, 18)] * 50,
                         "net": [100] * 50 + [-100] * 50})
    evidence = forward.day_evidence(rows)
    assert evidence["n"] == 100 and evidence["days"] == 2
    assert evidence["avg_net_ci95"] == [-100, 100]
    assert evidence["stressed_net"] is None


def clean_forward_row():
    return {"id": 1, "trade_date": date(2026, 12, 18), "net": 100.0, "qty": 10,
            "accounting_entry_price": 1000.0, "accounting_exit_price": 1011.0,
            "fill_model": "strict-bars-v2", "resolution": "5m", "timing_status": "timing_eligible",
            "protocol_id": forward.PROTOCOL, "protocol_verified": True,
            "policy_hash": forward.execution_protocol()["hash"], "pnl_reconciliation_error": 0.0,
            "engine": "daily_ml", "model_version": "v-test",
            "cost_version": forward.execution_protocol()["cost_version"],
            "frozen_at": "2026-12-18T09:28:00+05:30", "probability": 0.6, "win": 1}


def model_dates():
    return {"v-test": {"train_to": date(2026, 12, 16), "promoted_at": datetime(2026, 12, 17), "active": True}}


@pytest.mark.parametrize("key,value", [("fill_model", "legacy-bars"), ("resolution", "60m"),
                                       ("timing_status", "pre_creation"), ("protocol_verified", False),
                                       ("policy_hash", None), ("cost_version", None),
                                       ("pnl_reconciliation_error", None), ("pnl_reconciliation_error", 0.1),
                                       ("qty", 0), ("qty", 0.5), ("accounting_entry_price", None),
                                       ("frozen_at", "2026-12-19T09:28:00+05:30")])
def test_unverified_records_cannot_enter_forward_evidence(key, value):
    row = clean_forward_row()
    row[key] = value
    assert forward.forward_cohorts(pd.DataFrame([row]), model_dates(), as_of=date(2026, 12, 19))["eligible_trades"] == 0


def test_forward_cohorts_are_separate_from_replay_and_incomplete_days():
    frame = pd.DataFrame([clean_forward_row()])
    original = frame.copy(deep=True)
    info = model_dates()
    result = forward.forward_cohorts(frame, info, as_of=date(2026, 12, 19))
    assert result["eligible_trades"] == 1 and result["cohorts"][0]["current"]
    assert not result["execution_validated"]
    assert forward.forward_cohorts(frame, info, "replay")["eligible_trades"] == 0
    assert forward.forward_cohorts(frame, info, as_of=date(2026, 12, 18))["eligible_trades"] == 0
    assert forward.forward_cohorts(frame, info, blocked_dates={date(2026, 12, 18)})["eligible_trades"] == 0
    for field, invalid in [("train_to", date(2026, 12, 18)), ("promoted_at", datetime(2026, 12, 19))]:
        bad = deepcopy(info)
        bad["v-test"][field] = invalid
        assert forward.forward_cohorts(frame, bad)["eligible_trades"] == 0
    pd.testing.assert_frame_equal(frame, original)


def test_missing_symbol_does_not_block_other_symbol_resolution(monkeypatch):
    day = date(2026, 12, 18)
    md = SimpleNamespace(symbols=["INFY", "TCS"], m5={"INFY": {}, "TCS": {}})
    update = MagicMock(return_value=[])
    monkeypatch.setattr(daily, "update_trades", update)
    monkeypatch.setattr(daily, "label_candidates", lambda *args: 0)
    monkeypatch.setattr(daily, "log_mistakes", lambda *args: 0)
    monkeypatch.setattr(daily, "pending_counts", lambda *args: {"pending_trades": 1, "pending_candidates": 2})
    result = daily._finalize_day(day, md)
    update.assert_called_once()
    assert result["incomplete"] and result["pending_candidates"] == 2
    assert update.call_args.args[2]("TCS", day) == ([], "5m")


def test_recovery_rotates_bounded_backlog_and_keeps_partial_days_pending(monkeypatch, tmp_path):
    from pt.data.live import read_snapshot, write_snapshot
    day = date(2026, 12, 18)
    session = MagicMock()
    rows = [(day - timedelta(days=i), "RETIRED") for i in range(4)]
    session.execute.return_value.all.return_value = rows

    @contextmanager
    def scope():
        yield session

    monkeypatch.setattr(daily, "session_scope", scope)
    monkeypatch.setattr(daily, "snapshot_path", lambda *args: tmp_path / "recovery.json")
    monkeypatch.setattr(daily, "get_settings", lambda: SimpleNamespace(paper={"pending_recovery_days_per_run": 2}))
    load = MagicMock(return_value=object())
    monkeypatch.setattr(daily.MarketData, "load", load)
    finalize = MagicMock(return_value={"trades_updated": 1, "candidates_labeled": 0, "incomplete": True})
    monkeypatch.setattr(daily, "_finalize_day", finalize)
    first = daily.resolve_pending(day + timedelta(days=1))
    second = daily.resolve_pending(day + timedelta(days=1))
    assert first["completed"] == second["completed"] == []
    assert len(set(first["pending"] + second["pending"])) == 4
    assert load.call_args.args == (["RETIRED"],)
    assert load.call_args.kwargs == {"allow_missing": True}
    assert read_snapshot(tmp_path / "recovery.json")["cursor"] == 0
    write_snapshot(tmp_path / "recovery.json", {"cursor": 0})
    finalize.return_value["incomplete"] = False
    assert len(daily.resolve_pending(day + timedelta(days=1))["completed"]) == 2


def test_registry_race_does_not_replace_new_incumbent(monkeypatch):
    model = SimpleNamespace(calib_method="sigmoid", train_range=(date(2026, 1, 1), date(2026, 12, 1)),
                            n_train=1000, features=[], params={})
    session = MagicMock()
    session.execute.return_value.scalars.return_value.all.return_value = ["newer"]

    @contextmanager
    def scope():
        yield session

    monkeypatch.setattr(registry, "session_scope", scope)
    with pytest.raises(ValueError, match="changed while evaluating"):
        registry.save_version(model, "daily", {}, {}, True, expected_current="old")
    session.add.assert_not_called()
    assert session.execute.call_count == 1
    assert registry._safe_metrics({"bad": float("nan"), "nested": [np.float64(1), float("inf")]}) == {
        "bad": None, "nested": [1.0, None]}


def test_readiness_never_equates_paper_significance_with_executable_proof(monkeypatch):
    report = forward.forward_cohorts(pd.DataFrame(), {})
    monkeypatch.setattr(queries, "forward_evaluation", lambda *args: report)
    monkeypatch.setattr(queries, "health", lambda: {"problems": []})
    result = queries.readiness()
    assert not result["ready"] and not result["reliable"] and not result["paper_evidence_sufficient"]
    assert result["p_value"] is None
    assert next(row for row in result["items"] if row["key"] == "execution")["status"] == "fail"


@pytest.mark.parametrize("paired", [False, True])
def test_retrain_scores_only_unseen_incumbent_and_records_refit_caveat(monkeypatch, paired):
    today = date(2026, 12, 19)
    data = pd.DataFrame([{"trade_date": today - timedelta(days=i), "resolution": "5m", "is_trade_symbol": True,
                          "win": j % 2} for i in range(50) for j in range(10)])
    monkeypatch.setattr(lifecycle, "prepare", lambda *args: data)
    monkeypatch.setattr(lifecycle, "get_cost_calculator", lambda: None)
    cutoff = today - timedelta(days=60 if paired else 1)
    current = {"version": "active", "train_to": cutoff, "promoted_at": datetime.combine(cutoff, datetime.min.time()),
               "n_train": 1000, "metrics": {"validation": {"brier": 0.01}}}
    monkeypatch.setattr(lifecycle, "promoted_info", lambda: current)
    challenger = SimpleNamespace(train_range=(today - timedelta(days=100), today - timedelta(days=60)), n_train=1000)
    final = SimpleNamespace(train_range=(today - timedelta(days=100), today - timedelta(days=1)), n_train=1000)
    train = MagicMock(side_effect=[challenger, final])
    monkeypatch.setattr(lifecycle, "train_production", train)
    monkeypatch.setattr(lifecycle, "add_predictions", lambda frame, model: frame.assign(p=0.5))
    monkeypatch.setattr(lifecycle, "policy_probe", lambda *args: good_metrics()["policy"])
    load = MagicMock(return_value=("active", SimpleNamespace(train_range=(today - timedelta(days=100), cutoff))))
    monkeypatch.setattr(lifecycle, "load_promoted", load)
    save = MagicMock(return_value="refit")
    monkeypatch.setattr(lifecycle, "save_version", save)
    monkeypatch.setattr(lifecycle, "prune_artifacts", lambda: 0)
    result = lifecycle.retrain_and_gate(today, dataset=data)
    assert not result["promoted"]
    assert load.call_count == int(paired)
    metrics = save.call_args.args[2]
    comparison = metrics["validation"]["incumbent_comparison"]
    assert comparison["comparable"] is paired
    if paired:
        assert comparison["metrics"]["brier"] == 0.25
    assert "refit" in metrics["validation_basis"]
    assert save.call_args.kwargs["expected_current"] == "active"
    assert train.call_args_list[1].kwargs["before"] == today
    assert all(call.kwargs["prepared"]["trade_date"].max() < today for call in train.call_args_list)


@pytest.mark.parametrize("matching", [False, True])
def test_closed_trade_retains_creation_protocol_and_detects_drift(monkeypatch, cal, matching):
    from pt.config import load_yaml
    from pt.costs.config_calculator import ConfigCostCalculator
    from pt.labeling.resolve import Bar
    protocol = forward.execution_protocol()
    if not matching:
        protocol = {**protocol, "hash": "old-config"}
    sg = SimpleNamespace(symbol="INFY", setup="scalp_momentum", side="buy", entry=1000, target=1010, stop=995,
                         candidate_id=7, valid_from=datetime(2026, 12, 18, 5, 35),
                         frozen_at=datetime(2026, 12, 18, 5, 32), valid_until=datetime(2026, 12, 18, 9))
    trade = SimpleNamespace(id=1, qty=100, net=None, final=False)
    session = MagicMock()
    session.execute.return_value.all.return_value = [(trade, sg)]
    session.execute.return_value.scalar_one_or_none.return_value = {"execution_protocol": protocol}

    @contextmanager
    def scope():
        yield session

    monkeypatch.setattr(broker, "session_scope", scope)
    start = datetime(2026, 12, 18, 11, 5, tzinfo=forward.IST)
    bars = [Bar(start, start + timedelta(minutes=5), 1000, 1012, 999, 1011)]
    broker.update_trades(start.date(), "live", lambda *args: (bars, "5m"), cal,
                         ConfigCostCalculator(load_yaml("costs.yaml")), final=True)
    view = queries.execution_view(trade, "buy")
    assert view["protocol_verified"] is matching
    assert view["policy_hash"] == protocol["hash"]
    assert view["pnl_reconciliation_error"] == pytest.approx(0)


def test_postmarket_keeps_failed_status_and_details_without_restart_loop(monkeypatch):
    monkeypatch.setattr(daily, "run_job", lambda name, day, body: body())
    monkeypatch.setattr(daily, "_skip_if_holiday", lambda day: None)
    monkeypatch.setattr(daily, "run_ingestion", lambda: [])
    monkeypatch.setattr(daily, "_finalize_day", lambda day: {"incomplete": True, "pending_trades": 1,
                                                           "pending_candidates": 4, "trades": []})
    monkeypatch.setattr(daily, "resolve_pending", lambda day: {"completed": []})
    send = MagicMock()
    monkeypatch.setattr(daily, "send", send)
    result = daily.postmarket(date(2026, 12, 18))
    assert result["_status"] == "failed" and result["pending_candidates"] == 4
    assert "recovery will retry" in result["reason"]
    assert send.call_count == 1


def test_day_resolution_owns_shared_lock(monkeypatch):
    owned = []

    @contextmanager
    def lock(name, mode):
        assert name == "resolve-2026-12-18" and mode == "live"
        owned.append(True)
        yield
        owned.pop()

    def resolve(*args):
        assert owned
        return {"locked": True}

    monkeypatch.setattr(daily, "job_lock", lock)
    monkeypatch.setattr(daily, "_resolve_day", resolve)
    assert daily._finalize_day(date(2026, 12, 18)) == {"locked": True}
    assert not owned


def test_protocol_uses_the_same_configured_cost_source_as_calculator(monkeypatch):
    from pt.costs import factory
    cfg = SimpleNamespace(costs={"file": "config/custom-fees.yaml"})
    monkeypatch.setattr(factory, "get_settings", lambda: cfg)
    load = MagicMock(return_value={"version": "custom", "rate": 1})
    monkeypatch.setattr(factory, "load_yaml", load)
    assert factory.get_cost_rates()["version"] == "custom"
    load.assert_called_once_with("custom-fees.yaml")
    first = forward.execution_protocol()
    load.return_value = {"version": "custom", "rate": 2}
    assert first["hash"] != forward.execution_protocol()["hash"]


def test_policy_proxy_does_not_reuse_optimistic_expected_loss_factor():
    frame = pd.DataFrame([{"trade_date": date(2026, 12, 18), "symbol": "INFY", "p": 0.5,
                           "net_win": 10, "net_loss": -100, "ev_net": 1000, "net": 10}])
    result = forward.policy_probe(frame, {"min_probability": 0.5, "min_net_expected_profit": 0,
                                         "max_open_trades": 4})
    assert result["n"] == 0


def test_recovery_market_data_tolerates_empty_daily_history_without_context_load(monkeypatch):
    from pt.jobs import replay
    monkeypatch.setattr(replay, "load_bars", lambda *args: pd.DataFrame(columns=["ts"]))
    context = MagicMock()
    monkeypatch.setattr(replay, "load_context_eod", context)
    md = replay.MarketData.load(["RETIRED"], allow_missing=True)
    assert md.daily["RETIRED"].empty and md.m5["RETIRED"] == {}
    assert md.ctx is None
    context.assert_not_called()
