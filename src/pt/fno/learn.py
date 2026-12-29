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

from sqlalchemy import delete, select

from pt.fno.models import FnoOutcome, FnoStat, fno_session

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


def learn(day: date | None = None) -> dict:
    day = day or date.today()
    naive = datetime.now().replace(tzinfo=None)
    with fno_session() as s:
        rows = s.execute(select(FnoOutcome.underlying, FnoOutcome.setup, FnoOutcome.net,
                                FnoOutcome.win)
                         .where(FnoOutcome.triggered.is_(True), FnoOutcome.net.isnot(None),
                                FnoOutcome.trade_date <= day)).all()
        stats = compute_stats([(r[0], r[1], float(r[2]), bool(r[3])) for r in rows])
        s.execute(delete(FnoStat).where(FnoStat.asof == day))
        for (underlying, setup), v in stats.items():
            s.add(FnoStat(asof=day, underlying=underlying, setup=setup, n=v["n"],
                          wins=v["wins"], net=v["net"], expectancy=v["expectancy"],
                          updated_at=naive))
    losers = sorted(((f"{u}/{st}", v["expectancy"], v["n"]) for (u, st), v in stats.items()
                     if v["expectancy"] < 0), key=lambda x: x[1])
    winners = sorted(((f"{u}/{st}", v["expectancy"], v["n"]) for (u, st), v in stats.items()
                      if v["expectancy"] > 0), key=lambda x: -x[1])
    return {"status": "ok", "day": str(day), "trades_seen": len(rows),
            "cells": len(stats), "losers": losers[:10], "winners": winners[:10]}
