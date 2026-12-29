from contextlib import contextmanager
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pandas as pd
import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from pt.calendar.trading import IST
from pt.fno.config import get_fno_settings
from pt.fno.costs import round_trip
from pt.fno.ml import context, context_key
from pt.fno.models import FnoBase, FnoModel, FnoOutcome, FnoRecovery, FnoShadow, FnoSignal, FnoTrade
from pt.fno.shadow import POLICY, ShadowWatcher, advance, capture, learn_recovery, recovery_evidence, recovery_ready

CFG = get_fno_settings()
NOW = datetime(2026, 12, 29, 11, tzinfo=IST)
DAY = NOW.date()


@pytest.fixture
def database(monkeypatch):
    import pt.fno.shadow as shadow

    engine = create_engine("sqlite://")
    FnoBase.metadata.create_all(engine)

    @contextmanager
    def scope():
        with Session(engine) as session:
            yield session
            session.commit()

    monkeypatch.setattr(shadow, "fno_session", scope)
    return scope


def scenario(now=NOW, side="buy"):
    return FnoShadow(candidate_key=str(now), trade_date=now.date(), underlying="INFY", setup="orb",
                     contract="FUT", side=side, status="waiting", block_reason="learned skip",
                     created_at=now.replace(tzinfo=None),
                     valid_until=(now + timedelta(minutes=15)).replace(tzinfo=None),
                     snapshot={"context": context(CFG), "policy": POLICY, "features": {},
                               "source_bucket": (now - timedelta(minutes=5)).isoformat(),
                               "entry": 1000.0, "target": 1020.0 if side == "buy" else 980.0,
                               "stop": 990.0 if side == "buy" else 1010.0, "qty_units": 100})


def quote(price, now):
    return {"price": price, "exchange_ts": now.timestamp(), "received_ts": now.timestamp()}


def closed_scenarios():
    rows = []
    for day in (date(2026, 12, 21), date(2026, 12, 22), date(2026, 12, 23),
                date(2026, 12, 24), date(2026, 12, 28)):
        for i in range(6):
            now = datetime.combine(day, datetime.min.time(), tzinfo=IST).replace(hour=9, minute=30)
            row = scenario(now + timedelta(minutes=45 * i))
            entered = now + timedelta(minutes=45 * i, seconds=1)
            advance(row, quote(1000, entered), entered, CFG)
            exited = entered + timedelta(seconds=1)
            advance(row, quote(1021, exited), exited, CFG)
            rows.append(row)
    return rows


def test_shadow_accounts_for_both_slippage_legs_and_fees():
    row = scenario()
    first = NOW + timedelta(seconds=1)
    assert advance(row, quote(1000, first), first, CFG) == "entered"
    assert row.entry_price == pytest.approx(1000 * (1 + CFG.paper.slippage_pct))
    later = first + timedelta(seconds=1)
    assert advance(row, quote(1021, later), later, CFG) == "closed"
    expected_exit = 1021 * (1 - CFG.paper.slippage_pct)
    expected_gross = (expected_exit - row.entry_price) * 100
    expected_costs = round_trip(row.entry_price, expected_exit, 100, "buy")["total"]
    assert row.exit_reason == "target_hit"
    assert row.gross == pytest.approx(expected_gross)
    assert row.net == pytest.approx(expected_gross - expected_costs)


def test_short_shadow_stop_is_a_net_loss():
    row = scenario(side="sell")
    first, later = NOW + timedelta(seconds=1), NOW + timedelta(seconds=2)
    assert advance(row, quote(1000, first), first, CFG) == "entered"
    assert advance(row, quote(1011, later), later, CFG) == "closed"
    assert row.exit_reason == "stop_hit" and row.net < 0


def test_no_same_quote_exit_or_rewrite_of_final_outcome():
    row = scenario()
    first = NOW + timedelta(seconds=1)
    advance(row, quote(1000, first), first, CFG)
    assert advance(row, quote(1021, first), first + timedelta(seconds=1), CFG) is None
    assert row.status == "entered"
    later = first + timedelta(seconds=2)
    advance(row, quote(1021, later), later, CFG)
    final = row.net
    assert advance(row, quote(990, later + timedelta(seconds=1)), later + timedelta(seconds=1), CFG) is None
    assert row.net == final


@pytest.mark.parametrize("price", [1021, 989])
def test_dead_setups_do_not_fill(price):
    row = scenario()
    later = NOW + timedelta(seconds=1)
    assert advance(row, quote(price, later), later, CFG) == "expired"
    assert row.entry_price is None and row.net is None


def test_quote_gaps_restart_and_context_changes_are_not_fake_exits():
    row = scenario()
    first = NOW + timedelta(seconds=1)
    advance(row, quote(1000, first), first, CFG)
    later = first + timedelta(seconds=CFG.paper.max_quote_age_s + 1)
    assert advance(row, quote(1021, later), later, CFG) == "incomplete"
    assert row.net is None
    row = scenario()
    row.snapshot = {**row.snapshot, "policy": "old"}
    assert advance(row, quote(1000, first), first, CFG) == "incomplete"


def test_predecision_future_and_invalid_quotes_cannot_fill():
    for q in (quote(1000, NOW - timedelta(seconds=1)), quote(1000, NOW + timedelta(seconds=10)),
              quote(float("nan"), NOW), {"price": 1000}):
        row = scenario()
        assert advance(row, q, NOW, CFG) is None
        assert row.entry_price is None


def test_waiting_expiry_and_squareoff():
    row = scenario()
    assert advance(row, None, NOW + timedelta(minutes=16), CFG) == "expired"
    row = scenario(NOW.replace(hour=15, minute=14, second=59))
    assert advance(row, None, NOW.replace(hour=15, minute=15), CFG) == "expired"
    row = scenario(NOW.replace(hour=15, minute=14, second=57))
    first = NOW.replace(hour=15, minute=14, second=58)
    advance(row, quote(1000, first), first, CFG)
    later = NOW.replace(hour=15, minute=15)
    assert advance(row, quote(1001, later), later, CFG) == "closed"
    assert row.exit_reason == "time_exit"


def test_shadow_persistence_never_writes_actual_trade_outcomes(database):
    with database() as s:
        s.add(scenario())
    watcher = ShadowWatcher()
    first = NOW + timedelta(seconds=1)
    watcher.on_quotes({"FUT": quote(1000, first)}, first)
    later = first + timedelta(seconds=1)
    watcher.on_quotes({"FUT": quote(1021, later)}, later)
    with database() as s:
        assert s.scalar(select(func.count()).select_from(FnoTrade)) == 0
        assert s.scalar(select(func.count()).select_from(FnoOutcome)) == 0
        assert s.scalars(select(FnoShadow)).one().net > 0


def test_shadow_dashboard_never_mixes_research_into_paper_totals(database, monkeypatch):
    from pt.fno import queries

    with database() as s:
        s.add_all(closed_scenarios())
    monkeypatch.setattr(queries, "fno_session", database)
    data = queries.overview(DAY)
    assert data["total"]["net"] == 0 and data["total"]["trades"] == 0
    assert data["evidence"]["net"] == 0
    assert data["shadow"]["counts"]["closed"] == 30
    assert len(data["shadow"]["latest"]) == 10
    assert data["shadow"]["latest"][0]["net"] > 0


def test_shadow_checks_actual_clock_after_database_wait(database):
    with database() as s:
        s.add(scenario())
    later = NOW + timedelta(seconds=CFG.paper.max_quote_age_s + 1)
    ShadowWatcher(clock=lambda: later).on_quotes({"FUT": quote(1000, NOW)}, NOW)
    with database() as s:
        row = s.scalars(select(FnoShadow)).one()
        assert row.status == "incomplete" and row.entry_price is None


def test_shadow_capture_deduplicates_and_limits_overlapping_underlying(database):
    contract = SimpleNamespace(contract="FUT")
    sig = SimpleNamespace(setup="orb", side="buy", entry=1000, target=1020, stop=990, qty_units=100)
    bucket = (NOW - timedelta(minutes=5)).isoformat()
    with database() as s:
        assert not capture(s, "INFY", contract, sig, {}, "learned skip", NOW, CFG, NOW.isoformat())
        assert not capture(s, "INFY", contract, sig, {}, "learned skip", NOW, CFG,
                           (NOW - timedelta(minutes=15)).isoformat())
        assert capture(s, "INFY", contract, sig, {}, "learned skip", NOW, CFG, bucket)
        s.flush()
        assert not capture(s, "INFY", contract, sig, {}, "learned skip", NOW, CFG, bucket)
        assert not capture(s, "INFY", contract, sig, {}, "learned skip", NOW, CFG, bucket)
        row = s.scalars(select(FnoShadow)).one()
        row.status = "expired"
        s.flush()
        assert not capture(s, "INFY", contract, sig, {}, None, NOW + timedelta(minutes=1), CFG, bucket)


def test_recovery_needs_samples_sessions_freshness_and_complete_coverage():
    rows = closed_scenarios()
    day = date(2026, 12, 28)
    evidence = recovery_evidence(rows, CFG, day, None)
    assert evidence["approved"] and evidence["samples"] == 30
    assert recovery_evidence(rows[:10], CFG, day, None)["approved"] is False
    assert recovery_evidence(rows, CFG, DAY, None)["reason"] == "latest_session_missing"
    missing = scenario(datetime(2026, 12, 28, 14, 0, tzinfo=IST))
    missing.status = "incomplete"
    assert recovery_evidence([*rows, missing], CFG, day, None)["reason"] == "incomplete_coverage"
    rows[0].net += 100
    assert recovery_evidence(rows, CFG, day, None)["reason"] == "invalid_evidence"


def test_negative_shadow_evidence_and_pre_loss_history_cannot_recover():
    rows = closed_scenarios()
    for row in rows:
        row.exit_price = 980
        row.gross = (row.exit_price - row.entry_price) * 100
        row.costs = round_trip(row.entry_price, row.exit_price, 100, "buy")["total"]
        row.net = row.gross - row.costs
    day = date(2026, 12, 28)
    assert recovery_evidence(rows, CFG, day, None)["reason"] == "nonpositive_stressed_evidence"
    assert not recovery_evidence(rows, CFG, day, datetime(2026, 12, 28))["approved"]


def test_nightly_recovery_is_separate_and_next_day_only(database, monkeypatch):
    import pt.fno.shadow as shadow

    day = date(2026, 12, 28)
    with database() as s:
        s.add_all(closed_scenarios())
    with database() as s:
        result = learn_recovery(s, day, datetime(2026, 12, 28, 17, tzinfo=IST), CFG)
        assert result["probation_ready"] == ["INFY/orb"]
    with database() as s:
        assert recovery_ready(s, "INFY", "orb", NOW, CFG)
        assert not recovery_ready(s, "INFY", "orb", NOW - timedelta(days=1), CFG)
        assert not recovery_ready(s, "INFY", "orb", NOW + timedelta(days=8), CFG)
        assert recovery_ready(s, "INFY", "orb", NOW, CFG, claim=True)
        assert not recovery_ready(s, "INFY", "orb", NOW, CFG, claim=True)
        monkeypatch.setattr(shadow, "last_adverse", lambda *args: NOW.replace(tzinfo=None))
        assert not recovery_ready(s, "INFY", "orb", NOW, CFG)


@pytest.fixture
def scan_job(database, monkeypatch):
    import pt.fno.jobs as jobs

    stamp = NOW
    contract = SimpleNamespace(contract="FUT", token="1", expiry=DAY, lot_size=1)
    sig = SimpleNamespace(setup="orb", side="buy", entry=1000, target=1020, stop=990,
                          qty_lots=1, qty_units=100, ev_net=100, reason="orb rr=2.0")
    monkeypatch.setattr(jobs, "fno_session", database)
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
    return jobs


def test_scan_records_blocked_shadow_even_when_capacity_is_full(database, scan_job):
    with database() as s:
        for i in range(CFG.paper.max_open):
            s.add(FnoTrade(signal_id=i + 100, trade_date=DAY, underlying=f"OTHER{i}", contract="OTHER",
                           token="1", side="buy", setup="orb", qty_units=1, qty_lots=1,
                           status="entered", created_at=NOW.replace(tzinfo=None)))
    result = scan_job.scan(NOW)
    assert result["shadow_created"] == 1
    assert result["skipped"]["INFY"] == "capacity"
    assert result["created"] == []
    with database() as s:
        assert s.scalars(select(FnoShadow)).one().block_reason == "capacity"


def test_probation_never_bypasses_model_and_allows_one_paper_attempt(database, scan_job):
    previous = DAY - timedelta(days=1)
    metrics = {"context_key": context_key(CFG),
               "setup_stats": [{"underlying": "INFY", "setup": "orb", "n": 10, "expectancy": -10}]}
    with database() as s:
        s.add(FnoModel(asof=previous, trained_through=None, status="not_ready", artifact={}, metrics=metrics,
                       created_at=datetime.combine(previous, datetime.min.time())))
        s.add(FnoRecovery(asof=previous, underlying="INFY", setup="orb", approved=True,
                          evidence={"context": context(CFG), "policy": POLICY, "anchor": None},
                          created_at=datetime.combine(previous, datetime.min.time())))
        s.add(FnoModel(asof=previous, trained_through=previous, status="promoted", metrics=metrics,
                       artifact={"context": context(CFG), "weights": {}, "intercept": -10,
                                 "calibration_slope": 1, "calibration_intercept": 0, "threshold": 0.6},
                       created_at=datetime.combine(previous, datetime.min.time())))
    result = scan_job.scan(NOW)
    assert result["created"] == []
    assert result["skipped"]["INFY"] == "model net-positive probability"
    with database() as s:
        s.delete(s.get(FnoModel, 2))
    result = scan_job.scan(NOW)
    assert result["created"][0]["shadow_probation"] is True
    with database() as s:
        assert s.scalars(select(FnoSignal)).one().features["shadow_probation"] is True
        s.scalars(select(FnoTrade)).one().status = "expired"
    result = scan_job.scan(NOW + timedelta(minutes=46))
    assert result["created"] == []
    assert result["skipped"]["INFY"] == "probation daily cap"


def test_legacy_or_same_day_stat_snapshots_do_not_gate_current_paper_scan(database, scan_job):
    previous = DAY - timedelta(days=1)
    stats = [{"underlying": "INFY", "setup": "orb", "n": 10, "expectancy": -10}]
    with database() as s:
        s.add(FnoModel(asof=previous, trained_through=None, status="not_ready", artifact={},
                       metrics={"context_key": "old-policy", "setup_stats": stats},
                       created_at=datetime.combine(previous, datetime.min.time())))
        s.add(FnoModel(asof=previous, trained_through=None, status="not_ready", artifact={},
                       metrics={"context_key": context_key(CFG), "setup_stats": stats},
                       created_at=NOW.replace(tzinfo=None)))
    assert len(scan_job.scan(NOW)["created"]) == 1


def test_eligible_paper_loss_revokes_approved_recovery(database):
    previous = DAY - timedelta(days=1)
    stamp = (NOW - timedelta(minutes=1)).replace(tzinfo=None)
    with database() as s:
        s.add(FnoRecovery(asof=previous, underlying="INFY", setup="orb", approved=True,
                          evidence={"context": context(CFG), "policy": POLICY, "anchor": None},
                          created_at=datetime.combine(previous, datetime.min.time())))
    with database() as s:
        assert recovery_ready(s, "INFY", "orb", NOW, CFG)
        s.add(FnoSignal(id=1, trade_date=DAY, underlying="INFY", contract="FUT", token="1", expiry=DAY,
                        lot_size=100, side="buy", setup="orb", entry=1000, target=1020, stop=990, rr=2,
                        qty_lots=1, qty_units=100, probability=0.55, ev_net=1, frozen_at=stamp,
                        features={"learning": {"context": context(CFG), "context_key": context_key(CFG)}}))
        s.add(FnoTrade(id=1, signal_id=1, trade_date=DAY, underlying="INFY", contract="FUT", token="1",
                       side="buy", setup="orb", qty_units=100, qty_lots=1, status="stop_hit", entry_ts=stamp,
                       exit_ts=stamp, entry_price=1000, exit_price=990, gross=-1000, costs=100, net=-1100,
                       created_at=stamp))
        s.add(FnoOutcome(signal_id=1, trade_id=1, trade_date=DAY, underlying="INFY", setup="orb", side="buy",
                         triggered=True, win=False, exit_reason="stop_hit", gross=-1000, costs=100, net=-1100,
                         resolved_at=stamp))
    with database() as s:
        assert not recovery_ready(s, "INFY", "orb", NOW, CFG)


def test_small_positive_net_fails_additional_execution_drag():
    rows = closed_scenarios()
    for row in rows:
        row.exit_price = row.entry_price + 0.8
        row.gross = 80.0
        row.costs = round_trip(row.entry_price, row.exit_price, 100, "buy")["total"]
        row.net = row.gross - row.costs
        assert row.net > 0
    result = recovery_evidence(rows, CFG, date(2026, 12, 28), None)
    assert not result["approved"]
    assert result["reason"] == "nonpositive_stressed_evidence"
