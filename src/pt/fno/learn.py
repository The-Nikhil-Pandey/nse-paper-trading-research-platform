"""F&O nightly learning — the fno-learn postmarket job.

Reads every resolved outcome, recomputes cumulative stats per
(underlying, setup) plus a global ("__ALL__") row per setup, and stores
them in fno_stats for the next day's scan to gate on. Also emits a
human-readable summary of what the day taught the system.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, datetime

from sqlalchemy import and_, case, delete, func, or_, select

from pt.calendar.trading import IST
from pt.fno.models import FnoOutcome, FnoSignal, FnoStat, FnoTrade, fno_session

log = logging.getLogger(__name__)


def compute_stats(rows: list[tuple[str, str, float, bool]]) -> dict[tuple[str, str], dict]:
    """rows: (underlying, setup, net, win). Returns {(key, setup): stats} including __ALL__."""
    groups: dict[tuple[str, str], list] = defaultdict(lambda: [0, 0, 0.0])
    for underlying, setup, net, win in rows:
        for key in ((underlying, setup), ("__ALL__", setup)):
            g = groups[key]
            g[0] += 1
            g[1] += 1 if win else 0
            g[2] += net
    return {k: {"n": v[0], "wins": v[1], "net": v[2], "expectancy": v[2] / v[0]}
            for k, v in groups.items()}


def eligible_outcome():
    return select(FnoTrade.id).join(FnoSignal, FnoSignal.id == FnoTrade.signal_id).where(
        FnoTrade.id == FnoOutcome.trade_id,
        FnoTrade.signal_id == FnoOutcome.signal_id,
        FnoTrade.trade_date == FnoOutcome.trade_date,
        FnoTrade.underlying == FnoOutcome.underlying,
        FnoTrade.setup == FnoOutcome.setup,
        FnoTrade.side == FnoOutcome.side,
        FnoTrade.qty_units > 0,
        FnoTrade.entry_ts >= FnoSignal.frozen_at,
        FnoTrade.exit_ts >= FnoTrade.entry_ts,
        FnoTrade.status.in_(["target_hit", "stop_hit", "time_exit"]),
        FnoOutcome.triggered.is_(True),
        func.abs(FnoOutcome.net - FnoTrade.net) <= 0.1,
        func.abs(FnoTrade.gross - FnoTrade.costs - FnoTrade.net) <= 0.1,
        func.abs(FnoTrade.gross - case((FnoTrade.side == "buy", 1), else_=-1)
                 * (FnoTrade.exit_price - FnoTrade.entry_price) * FnoTrade.qty_units)
        <= 0.1 + 0.02 * FnoTrade.qty_units,
        or_(and_(FnoTrade.side == "buy", FnoTrade.entry_price > FnoSignal.stop,
                 FnoTrade.entry_price < FnoSignal.target),
            and_(FnoTrade.side == "sell", FnoTrade.entry_price < FnoSignal.stop,
                 FnoTrade.entry_price > FnoSignal.target)),
    ).exists()


def current_cohort():
    from pt.fno.config import get_fno_settings
    from pt.fno.ml import context_key

    return select(FnoSignal.id).where(
        FnoSignal.id == FnoOutcome.signal_id,
        FnoSignal.features["learning"]["context_key"].as_string() == context_key(get_fno_settings()),
    ).exists()


def learn(day: date | None = None) -> dict:
    from pt.fno.config import get_fno_settings
    from pt.fno.ml import train_nightly
    from pt.fno.shadow import learn_recovery

    day = day or datetime.now(IST).date()
    naive = datetime.now(IST).replace(tzinfo=None)
    with fno_session() as s:
        rows = s.execute(select(FnoOutcome.underlying, FnoOutcome.setup, FnoOutcome.net,
                                FnoOutcome.win)
                         .where(FnoOutcome.triggered.is_(True), FnoOutcome.net.isnot(None),
                                FnoOutcome.trade_date <= day, eligible_outcome(), current_cohort())).all()
        stats = compute_stats([(r[0], r[1], float(r[2]), float(r[2]) > 0) for r in rows])
        s.execute(delete(FnoStat).where(FnoStat.asof == day))
        for (underlying, setup), v in stats.items():
            s.add(FnoStat(asof=day, underlying=underlying, setup=setup, n=v["n"],
                          wins=v["wins"], net=v["net"], expectancy=v["expectancy"],
                          updated_at=naive))
        model_result = train_nightly(s, day, datetime.now(IST), eligible_outcome(), stats=stats)
        recovery_result = learn_recovery(s, day, datetime.now(IST), get_fno_settings())
    losers = sorted(((f"{u}/{st}", v["expectancy"], v["n"]) for (u, st), v in stats.items()
                     if v["expectancy"] < 0), key=lambda x: x[1])
    winners = sorted(((f"{u}/{st}", v["expectancy"], v["n"]) for (u, st), v in stats.items()
                      if v["expectancy"] > 0), key=lambda x: -x[1])
    return {"status": "ok", "day": str(day), "trades_seen": len(rows),
            "cells": len(stats), "losers": losers[:10], "winners": winners[:10],
            "model": model_result, "shadow_recovery": recovery_result}
