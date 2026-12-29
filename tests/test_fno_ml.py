from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from pt.calendar.trading import IST
from pt.fno.config import get_fno_settings
from pt.fno.ml import active_model, context, probability, signal_features, train_nightly, validate_model
from pt.fno.models import FnoBase, FnoModel

CFG = get_fno_settings()
DAY = date(2026, 12, 29)


def samples(n_days=35):
    return [{"id": d * 10 + i, "day": DAY - timedelta(days=n_days - d),
             "features": {"setup=good" if i % 2 else "setup=bad": 1.0},
             "net": 100.0 if i % 2 else -100.0}
            for d in range(n_days) for i in range(10)]


def test_insufficient_sessions_never_trains():
    result = validate_model(samples(1), CFG)
    assert result["status"] == "not_ready"
    assert result["reason"] == "insufficient_sessions"
    assert result["artifact"] == {}


def test_disjoint_days_and_serialized_calibrated_predictions():
    result = validate_model(samples(), CFG)
    assert result["status"] == "promoted"
    train, calibration, validation = result["splits"]
    assert train["to"] < calibration["from"] <= calibration["to"] < validation["from"]
    assert result["trained_through"].isoformat() == calibration["to"]
    assert result["brier"] < result["baseline_brier"]
    assert result["daily_net_ci_lower"] > 0
    assert probability(result["artifact"], {"setup=good": 1.0}) > 0.6
    assert probability(result["artifact"], {"setup=bad": 1.0}) < 0.4


def test_validation_labels_cannot_change_fitted_artifact():
    rows = samples()
    before = validate_model(rows, CFG)
    valid_start = date.fromisoformat(before["validation_start"])
    changed = [{**r, "net": -r["net"] if r["day"] >= valid_start else r["net"]} for r in rows]
    after = validate_model(changed, CFG)
    assert after["artifact"] == before["artifact"]
    assert after["status"] == "rejected"


def test_one_class_and_small_splits_are_not_ready():
    rows = samples()
    assert validate_model([{**r, "net": 1.0} for r in rows], CFG)["reason"] == "insufficient_class_samples"
    assert validate_model(rows[::10], CFG)["reason"] == "insufficient_split_samples"


def test_recent_incumbent_cannot_use_unseen_validation_scores():
    result = validate_model(samples(), CFG)
    incumbent = SimpleNamespace(trained_through=result["trained_through"],
                                created_at=datetime.combine(DAY, datetime.min.time()),
                                artifact=result["artifact"])
    checked = validate_model(samples(), CFG, incumbent)
    assert checked["status"] == "not_ready"
    assert checked["reason"] == "insufficient_common_incumbent_window"


def test_better_incumbent_is_not_replaced():
    fitted = validate_model(samples(), CFG)
    artifact = {**fitted["artifact"], "weights": {"setup=good": 20.0, "setup=bad": -20.0},
                "intercept": 0.0, "calibration_slope": 1.0, "calibration_intercept": 0.0}
    incumbent = SimpleNamespace(trained_through=DAY - timedelta(days=40),
                                created_at=datetime(2026, 10, 1), artifact=artifact)
    result = validate_model(samples(), CFG, incumbent)
    assert result["status"] == "rejected"
    assert result["reason"] == "incumbent_not_improved"


def test_activation_requires_prior_day_matching_context_and_fresh_model():
    engine = create_engine("sqlite://")
    FnoBase.metadata.create_all(engine)
    with Session(engine) as s:
        def add(asof, created, artifact):
            row = FnoModel(asof=asof, trained_through=asof - timedelta(days=10), status="promoted",
                           artifact=artifact, metrics={}, created_at=created)
            s.add(row)
            s.flush()
            return row

        previous = DAY - timedelta(days=1)
        good = add(previous, datetime.combine(previous, datetime.min.time()), {"context": context(CFG)})
        add(DAY, datetime.combine(DAY, datetime.min.time()), {"context": context(CFG)})
        add(previous, datetime.combine(DAY, datetime.min.time()), {"context": context(CFG)})
        add(previous, datetime.combine(previous, datetime.min.time()), {"context": {"schema": "old"}})
        add(DAY - timedelta(days=8), datetime(2026, 12, 1), {"context": context(CFG)})
        assert active_model(s, DAY, CFG).id == good.id
        s.delete(good)
        s.flush()
        assert active_model(s, DAY, CFG) is None


def test_intraday_learning_cannot_promote():
    assert train_nightly(None, DAY, datetime(2026, 12, 29, 12, tzinfo=IST), None) == {
        "status": "not_ready", "reason": "session_not_closed"}


def test_nightly_registry_is_json_and_only_activates_tomorrow(monkeypatch):
    import pt.fno.ml as ml

    engine = create_engine("sqlite://")
    FnoBase.metadata.create_all(engine)
    monkeypatch.setattr(ml, "training_rows", lambda *args: [
        {**r, "day": r["day"] + timedelta(days=1)} for r in samples()])
    with Session(engine) as s:
        result = train_nightly(s, DAY, datetime(2026, 12, 29, 17, tzinfo=IST), None)
        s.commit()
        assert result["status"] == "promoted"
        assert active_model(s, DAY, CFG) is None
        active = active_model(s, DAY + timedelta(days=1), CFG)
        assert active.id == result["id"]
        assert probability(active.artifact, {"setup=good": 1.0}) > 0.6


def test_not_ready_model_still_freezes_current_policy_stats(monkeypatch):
    import pt.fno.ml as ml

    engine = create_engine("sqlite://")
    FnoBase.metadata.create_all(engine)
    monkeypatch.setattr(ml, "training_rows", lambda *args: [])
    with Session(engine) as s:
        result = train_nightly(s, DAY, datetime(2026, 12, 29, 17, tzinfo=IST), None,
                               stats={("INFY", "orb"): {"n": 5, "expectancy": -10}})
        s.commit()
        snapshot = s.get(FnoModel, result["id"])
        assert result["status"] == "not_ready"
        assert snapshot.metrics["context_key"] == ml.context_key(CFG)
        assert snapshot.metrics["setup_stats"] == [{"underlying": "INFY", "setup": "orb",
                                                    "n": 5, "expectancy": -10}]
        assert active_model(s, DAY + timedelta(days=1), CFG) is None


def test_training_rows_require_frozen_context_and_eligible_completed_trade():
    from pt.fno.learn import eligible_outcome
    from pt.fno.ml import training_rows
    from pt.fno.models import FnoOutcome, FnoSignal, FnoTrade

    engine = create_engine("sqlite://")
    FnoBase.metadata.create_all(engine)
    stamp = datetime(2026, 12, 29, 11)
    with Session(engine) as s:
        for ident in (1, 2, 3):
            signal = FnoSignal(id=ident, trade_date=DAY, underlying="INFY", contract="FUT", token="1",
                               expiry=DAY, lot_size=1, side="buy", setup="orb", entry=100, target=110,
                               stop=95, rr=2, qty_lots=1, qty_units=1, probability=0.55, ev_net=1,
                               frozen_at=stamp, features={"learning": {"context": context(CFG),
                                                                        "features": {"setup=orb": 1.0}}})
            trade = FnoTrade(id=ident, signal_id=ident, trade_date=DAY, underlying="INFY", contract="FUT",
                             token="1", side="buy", setup="orb", qty_units=1, qty_lots=1, status="target_hit",
                             entry_ts=stamp, exit_ts=stamp, entry_price=100, exit_price=110, gross=10,
                             costs=1, net=9, created_at=stamp)
            outcome = FnoOutcome(id=ident, signal_id=ident, trade_id=ident, trade_date=DAY, underlying="INFY",
                                 setup="orb", side="buy", triggered=True, win=True, net=9, gross=10,
                                 costs=1, exit_reason="target_hit", resolved_at=stamp)
            if ident == 2:
                signal.features = {}
            if ident == 3:
                trade.entry_price = 111
            s.add_all([signal, trade, outcome])
        s.commit()
        rows = training_rows(s, DAY, eligible_outcome(), CFG)
        assert [r["id"] for r in rows] == [1]
        s.get(FnoTrade, 3).status = "entered"
        s.commit()
        assert training_rows(s, DAY, eligible_outcome(), CFG) == []


def test_scan_uses_promoted_gate_and_freezes_fallback_features(monkeypatch):
    from contextlib import contextmanager

    import pandas as pd

    import pt.fno.jobs as jobs
    from pt.fno.models import FnoSignal, FnoTrade

    engine = create_engine("sqlite://")
    FnoBase.metadata.create_all(engine)

    @contextmanager
    def session_scope():
        with Session(engine) as session:
            yield session
            session.commit()

    stamp = datetime(2026, 12, 29, 11, tzinfo=IST)
    contract = SimpleNamespace(contract="FUT", token="1", expiry=DAY, lot_size=1)
    sig = SimpleNamespace(setup="orb", side="buy", entry=100, target=110, stop=95,
                          qty_lots=1, qty_units=1, ev_net=9, reason="orb rr=2.0")
    monkeypatch.setattr(jobs, "fno_session", session_scope)
    monkeypatch.setattr(jobs, "get_calendar", lambda: SimpleNamespace(
        is_trading_day=lambda day: True, session_open=lambda day: stamp.replace(hour=9, minute=15)))
    monkeypatch.setattr(jobs, "cached_contracts", lambda day: {"INFY": contract})
    frame = pd.DataFrame({"ts": [stamp - timedelta(minutes=5)]})
    monkeypatch.setattr(jobs, "fno_bars_5m", lambda *args: {"FUT": frame})
    monkeypatch.setattr(jobs, "frame_problem", lambda *args: None)
    monkeypatch.setattr(jobs, "opening_present", lambda *args: True)
    monkeypatch.setattr(jobs, "regime_bias", lambda *args: "both")
    monkeypatch.setattr(jobs, "signal_for", lambda *args: sig)
    monkeypatch.setattr(jobs, "throttled", lambda *args: False)
    monkeypatch.setattr(jobs, "read_snapshot", lambda *args: {"connected": True})
    previous = DAY - timedelta(days=1)
    with session_scope() as s:
        s.add(FnoModel(asof=previous, trained_through=previous, status="promoted",
                       artifact={"context": context(CFG), "weights": {}, "intercept": -10,
                                 "calibration_slope": 1, "calibration_intercept": 0, "threshold": 0.6},
                       metrics={}, created_at=datetime.combine(previous, datetime.min.time())))
    result = jobs.scan(stamp)
    assert result["skipped"]["INFY"] == "model net-positive probability"
    with session_scope() as s:
        assert s.query(FnoTrade).count() == 0
        s.delete(s.get(FnoModel, 1))
    result = jobs.scan(stamp)
    assert len(result["created"]) == 1
    with session_scope() as s:
        frozen = s.query(FnoSignal).one()
        assert frozen.probability == 0.55
        assert frozen.features["probability_source"] == "heuristic_assumed"
        assert frozen.features["learning"]["context"] == context(CFG)


def test_features_are_only_decision_time_inputs():
    stamp = datetime(2026, 12, 29, 11, 5, tzinfo=IST)
    features = signal_features("INFY", "vwap", "sell", "short", 1000, 980, 1010, stamp)
    assert features["rr"] == 2
    assert features["stop_pct"] == pytest.approx(0.01)
    assert features["hour=11"] == 1
    assert not any("net" in k or "exit" in k or "outcome" in k for k in features)
