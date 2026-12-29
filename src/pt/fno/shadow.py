from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import func, select

from pt.calendar.trading import IST, get_calendar
from pt.fno.config import get_fno_settings
from pt.fno.costs import round_trip
from pt.fno.ml import context
from pt.fno.models import FnoOutcome, FnoRecovery, FnoShadow, fno_session

POLICY = "shadow-tick-recovery-v2-observed-coverage"
MIN_TRADES = 20
MIN_DAYS = 5
LOOKBACK = 30
RECOVERY_AGE_DAYS = 7


def fresh_source(bucket, now: datetime) -> bool:
    try:
        source = datetime.fromisoformat(bucket)
    except (TypeError, ValueError):
        return False
    return source.tzinfo is not None and 0 <= now.timestamp() - source.timestamp() - 300 < 300


def capture(session, code, contract, sig, features, reason, now, cfg, bucket) -> bool:
    if not fresh_source(bucket, now):
        return False
    stamp = now.replace(tzinfo=None)
    key = f"{now.date()}|{contract.contract}|{sig.setup}|{bucket}"
    previous = session.scalars(select(FnoShadow).where(
        FnoShadow.underlying == code).order_by(FnoShadow.id.desc()).limit(1)).first()
    if previous and (previous.status in ("waiting", "entered")
                     or stamp - previous.created_at < timedelta(minutes=cfg.strategy.setup_cooldown_min)):
        return False
    if session.scalar(select(FnoShadow.id).where(FnoShadow.candidate_key == key)) is not None:
        return False
    session.add(FnoShadow(candidate_key=key, trade_date=now.date(), underlying=code,
                          setup=sig.setup, contract=contract.contract, side=sig.side,
                          block_reason=reason or "admitted", status="waiting", created_at=stamp,
                          valid_until=stamp + timedelta(minutes=15), snapshot={
                              "policy": POLICY, "context": context(cfg), "features": features,
                              "source_bucket": bucket,
                              "entry": sig.entry, "target": sig.target, "stop": sig.stop,
                              "qty_units": sig.qty_units}))
    return True


def advance(row: FnoShadow, quote: dict | None, now: datetime, cfg) -> str | None:
    if row.status not in ("waiting", "entered"):
        return None
    stamp = now.replace(tzinfo=None)
    snap = row.snapshot
    cutoff = datetime.combine(row.trade_date, datetime.strptime(cfg.paper.square_off, "%H:%M").time())
    if (row.trade_date != now.date() or snap.get("policy") != POLICY
            or snap.get("context") != context(cfg)):
        row.status, row.exit_reason = "incomplete", "session_or_context_changed"
        return row.status
    if row.status == "waiting" and (stamp >= row.valid_until or stamp >= cutoff):
        row.status, row.exit_reason = "expired", "entry_window_closed"
        return row.status
    last = row.last_quote_ts or row.created_at.replace(tzinfo=IST).timestamp()
    if now.timestamp() - last > cfg.paper.max_quote_age_s:
        row.status, row.exit_reason = "incomplete", "quote_coverage_gap"
        return row.status
    if not quote:
        return None
    try:
        ts, received, price = (float(quote[k]) for k in ("exchange_ts", "received_ts", "price"))
    except (KeyError, TypeError, ValueError):
        return None
    if (not all(math.isfinite(v) for v in (ts, received, price)) or price <= 0
            or not -2 <= now.timestamp() - ts <= cfg.paper.max_quote_age_s
            or not -2 <= now.timestamp() - received <= cfg.paper.max_quote_age_s
            or ts < row.created_at.replace(tzinfo=IST).timestamp()
            or received < row.created_at.replace(tzinfo=IST).timestamp()
            or (row.last_quote_ts is not None and ts <= row.last_quote_ts)):
        return None
    row.last_quote_ts = ts
    buy = row.side == "buy"
    low, high = (snap["stop"], snap["target"]) if buy else (snap["target"], snap["stop"])
    slip = cfg.paper.slippage_pct
    if row.status == "waiting":
        if not low < price < high:
            row.status, row.exit_reason = "expired", "setup_already_completed"
            return row.status
        if (buy and price < snap["entry"]) or (not buy and price > snap["entry"]):
            return None
        fill = price * (1 + slip if buy else 1 - slip)
        if not low < fill < high:
            row.status, row.exit_reason = "expired", "slippage_outside_setup"
            return row.status
        row.status, row.entry_ts, row.entry_price = "entered", stamp, fill
        return row.status
    reason = "time_exit" if stamp >= cutoff else None
    if reason is None:
        if (buy and price >= snap["target"]) or (not buy and price <= snap["target"]):
            reason = "target_hit"
        elif (buy and price <= snap["stop"]) or (not buy and price >= snap["stop"]):
            reason = "stop_hit"
    if reason is None:
        return None
    fill = price * (1 - slip if buy else 1 + slip)
    costs = round_trip(row.entry_price, fill, snap["qty_units"], row.side)
    gross = (1 if buy else -1) * (fill - row.entry_price) * snap["qty_units"]
    row.status, row.exit_ts, row.exit_price = "closed", stamp, fill
    row.exit_reason, row.gross, row.costs = reason, gross, costs["total"]
    row.net, row.cost_breakdown = gross - costs["total"], costs
    return row.status


class ShadowWatcher:
    def __init__(self, clock=None):
        self.clock = clock

    def on_quotes(self, quotes: dict, now: datetime) -> list[dict]:
        cfg = get_fno_settings()
        actions = []
        with fno_session() as session:
            rows = session.scalars(select(FnoShadow).where(
                FnoShadow.status.in_(["waiting", "entered"])).with_for_update()).all()
            now = self.clock() if self.clock else now
            for row in rows:
                action = advance(row, quotes.get(row.contract), now, cfg)
                if action:
                    actions.append({"shadow_id": row.id, "status": action})
        return actions


def last_adverse(session, code, setup, end: datetime) -> datetime | None:
    from pt.fno.learn import current_cohort, eligible_outcome

    return session.scalar(select(func.max(FnoOutcome.resolved_at)).where(
        FnoOutcome.underlying == code, FnoOutcome.setup == setup,
        FnoOutcome.net <= 0, FnoOutcome.resolved_at < end, eligible_outcome(), current_cohort()))


def recovery_evidence(rows: list[FnoShadow], cfg, day: date, anchor: datetime | None) -> dict:
    rows = sorted((r for r in rows if r.created_at > (anchor or datetime.min)), key=lambda r: r.created_at)
    result = {"approved": False, "reason": "insufficient_samples", "policy": POLICY,
              "context": context(cfg), "anchor": anchor.isoformat() if anchor else None,
              "required_trades": MIN_TRADES, "required_sessions": MIN_DAYS}
    closed = [r for r in rows if r.status == "closed"][-LOOKBACK:]
    result.update(samples=len(closed), sessions=len({r.trade_date for r in closed}))
    if len(closed) < MIN_TRADES or len({r.trade_date for r in closed}) < MIN_DAYS:
        return result
    if max(r.trade_date for r in closed) != day:
        result["reason"] = "latest_session_missing"
        return result
    window = [r for r in rows if r.created_at >= closed[0].created_at]
    if any(r.status not in ("closed", "expired") for r in window):
        result["reason"] = "incomplete_coverage"
        return result
    for row in closed:
        snap = row.snapshot
        qty = snap.get("qty_units", 0)
        values = (row.net, row.gross, row.costs, row.entry_price, row.exit_price, qty)
        if (snap.get("context") != context(cfg) or snap.get("policy") != POLICY
                or not fresh_source(snap.get("source_bucket"), row.created_at.replace(tzinfo=IST))
                or any(v is None or not math.isfinite(v) for v in values) or qty <= 0
                or not row.entry_ts or not row.exit_ts or row.entry_ts < row.created_at
                or row.exit_ts < row.entry_ts or row.exit_ts.date() > day
                or abs(row.gross - row.costs - row.net) > 0.1):
            result["reason"] = "invalid_evidence"
            return result
        low, high = (snap["stop"], snap["target"]) if row.side == "buy" else (snap["target"], snap["stop"])
        gross = (1 if row.side == "buy" else -1) * (row.exit_price - row.entry_price) * qty
        costs = round_trip(row.entry_price, row.exit_price, qty, row.side)["total"]
        if (not low < row.entry_price < high or abs(row.gross - gross) > 0.1 + 0.02 * qty
                or abs(row.costs - costs) > 0.1):
            result["reason"] = "invalid_evidence"
            return result
    import numpy as np

    days = sorted({r.trade_date for r in closed})
    daily = np.array([sum(r.net - (r.entry_price + r.exit_price) * r.snapshot["qty_units"] * 0.0001
                         for r in closed if r.trade_date == d) for d in days])
    rng = np.random.default_rng(29)
    lower = float(np.quantile(rng.choice(daily, size=(2000, len(days))).mean(axis=1), 0.025))
    result.update(approved=lower > 0, reason="probation_ready" if lower > 0 else "nonpositive_stressed_evidence",
                  net=float(sum(r.net for r in closed)), stressed_daily_ci_lower=lower,
                  window_from=closed[0].created_at.isoformat(), window_to=closed[-1].created_at.isoformat())
    return result


def learn_recovery(session, day: date, now: datetime, cfg) -> dict:
    if day >= now.date() and (day > now.date() or now < get_calendar().session_close(day)):
        return {"status": "not_ready", "reason": "session_not_closed"}
    end = datetime.combine(day + timedelta(days=1), datetime.min.time())
    rows = session.scalars(select(FnoShadow).where(
        FnoShadow.trade_date <= day, FnoShadow.trade_date >= day - timedelta(days=30),
        FnoShadow.created_at < end,
    ).order_by(FnoShadow.id)).all()
    groups = defaultdict(list)
    for row in rows:
        if row.snapshot.get("context") == context(cfg) and row.snapshot.get("policy") == POLICY:
            groups[(row.underlying, row.setup)].append(row)
    ready = []
    for (code, setup), group in groups.items():
        evidence = recovery_evidence(group, cfg, day, last_adverse(session, code, setup, end))
        session.add(FnoRecovery(asof=day, underlying=code, setup=setup, approved=evidence["approved"],
                                evidence=evidence, created_at=now.replace(tzinfo=None)))
        if evidence["approved"]:
            ready.append(f"{code}/{setup}")
    return {"status": "ok", "cells": len(groups), "probation_ready": ready}


def recovery_ready(session, code: str, setup: str, now: datetime, cfg, claim: bool = False) -> bool:
    start = datetime.combine(now.date(), datetime.min.time())
    query = select(FnoRecovery).where(
        FnoRecovery.underlying == code, FnoRecovery.setup == setup,
        FnoRecovery.asof < now.date(), FnoRecovery.asof >= now.date() - timedelta(days=RECOVERY_AGE_DAYS),
        FnoRecovery.created_at < start,
    ).order_by(FnoRecovery.id.desc()).limit(1)
    record = session.scalars(query.with_for_update().execution_options(populate_existing=True)
                             if claim else query).first()
    if not record or not record.approved:
        return False
    evidence = record.evidence
    anchor = last_adverse(session, code, setup, now.replace(tzinfo=None) + timedelta(microseconds=1))
    ready = (evidence.get("context") == context(cfg) and evidence.get("policy") == POLICY
             and evidence.get("anchor") == (anchor.isoformat() if anchor else None))
    if not ready or (claim and record.attempt_day == now.date()):
        return False
    if claim:
        record.attempt_day = now.date()
    return True
