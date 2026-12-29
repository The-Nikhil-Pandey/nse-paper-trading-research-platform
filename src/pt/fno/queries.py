"""Dashboard queries for the F&O subsystem — reads its own database only.
fno timestamps are stored as naive IST (unlike the equity DB's UTC); emitted as-is.
"""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import desc, func, select

from pt.fno.config import get_fno_settings
from pt.fno.learn import current_cohort, eligible_outcome
from pt.fno.ml import active_model
from pt.fno.models import FnoModel, FnoOutcome, FnoRecovery, FnoShadow, FnoSignal, FnoTrade, fno_session


def _row(t: FnoTrade, sig: FnoSignal | None) -> dict:
    return {
        "id": t.id, "signal_id": t.signal_id, "trade_date": t.trade_date.isoformat(),
        "underlying": t.underlying, "contract": t.contract, "side": t.side, "setup": t.setup,
        "qty_lots": t.qty_lots, "qty_units": t.qty_units, "status": t.status,
        "entry_price": t.entry_price, "exit_price": t.exit_price,
        "entry_time": t.entry_ts.isoformat() if t.entry_ts else None,
        "exit_time": t.exit_ts.isoformat() if t.exit_ts else None,
        "exit_reason": t.exit_reason, "gross": t.gross, "costs": t.costs, "net": t.net,
        "entry_mode": t.entry_mode, "exit_mode": t.exit_mode,
        "target": sig.target if sig else None, "stop": sig.stop if sig else None,
        "lot_size": sig.lot_size if sig else None,
        "expiry": sig.expiry.isoformat() if sig else None,
    }


def overview(day: date) -> dict:
    with fno_session() as s:
        today_trades = s.execute(select(FnoTrade).where(FnoTrade.trade_date == day)
                                 ).scalars().all()
        week_start = day - timedelta(days=day.weekday())
        month_start = day.replace(day=1)

        def net_since(start: date) -> float:
            return float(s.execute(select(func.coalesce(func.sum(FnoTrade.net), 0)).where(
                FnoTrade.trade_date >= start, FnoTrade.net.isnot(None))).scalar())

        closed = [t for t in today_trades if t.net is not None]
        wins = sum(1 for t in closed if t.net > 0)
        total_closed = s.execute(select(func.count(FnoTrade.id), func.coalesce(func.sum(FnoTrade.net), 0),
                                        func.sum(FnoTrade.net > 0)).where(FnoTrade.net.isnot(None))).one()
        setup_stats = s.execute(
            select(FnoTrade.setup, func.count(), func.coalesce(func.sum(FnoTrade.net), 0),
                   func.sum(FnoTrade.net > 0)).where(FnoTrade.net.isnot(None))
            .group_by(FnoTrade.setup)).all()
        evidence_ids = select(FnoOutcome.trade_id).where(eligible_outcome())
        evidence = s.execute(select(func.count(FnoTrade.id), func.coalesce(func.sum(FnoTrade.net), 0))
                             .where(FnoTrade.id.in_(evidence_ids))).one()
        cohort_ids = select(FnoOutcome.trade_id).where(eligible_outcome(), current_cohort())
        cohort = s.execute(select(func.count(FnoTrade.id), func.coalesce(func.sum(FnoTrade.net), 0))
                           .where(FnoTrade.id.in_(cohort_ids))).one()
        active = active_model(s, day, get_fno_settings())
        latest = s.scalars(select(FnoModel).order_by(FnoModel.id.desc()).limit(1)).first()
        shadow_counts = s.execute(select(FnoShadow.status, func.count()).group_by(FnoShadow.status)).all()
        shadow_rows = s.scalars(select(FnoShadow).order_by(FnoShadow.id.desc()).limit(10)).all()
        recoveries = s.scalars(select(FnoRecovery).order_by(FnoRecovery.id.desc()).limit(10)).all()
        return {
            "shadow": {"counts": dict(shadow_counts),
                       "latest": [{"id": r.id, "underlying": r.underlying, "setup": r.setup,
                                   "status": r.status, "net": r.net, "blocked_by": r.block_reason}
                                  for r in shadow_rows],
                       "assessments": [{"underlying": r.underlying, "setup": r.setup,
                                        "asof": r.asof.isoformat(), "approved": r.approved,
                                        "reason": r.evidence.get("reason"), "samples": r.evidence.get("samples", 0)}
                                       for r in recoveries]},
            "learning": {"status": "active" if active else "not_ready",
                         "active_model_id": active.id if active else None,
                         "latest_run": latest.metrics if latest else {"reason": "not_trained"},
                         "population": "Eligible executed paper trades only; not all market opportunities."},
            "evidence": {"trades": int(evidence[0]), "net": float(evidence[1]),
                         "current_cohort": {"trades": int(cohort[0]), "net": float(cohort[1])},
                         "excluded_closed": int(total_closed[0] - evidence[0]),
                         "note": "Recorded totals retain excluded history; eligibility is not proof of profitability."},
            "day": day.isoformat(),
            "today": {"trades": len(closed), "wins": wins,
                      "open": sum(1 for t in today_trades if t.status == "entered"),
                      "waiting": sum(1 for t in today_trades if t.status == "waiting")},
            "period_pnl": {"today": float(sum(t.net for t in closed)), "week": net_since(week_start),
                           "month": net_since(month_start)},
            "total": {"trades": int(total_closed[0]), "net": float(total_closed[1]),
                      "win_rate": float(total_closed[2] / total_closed[0]) if total_closed[0] else None},
            "by_setup": [{"setup": r[0], "n": int(r[1]), "net": float(r[2]),
                          "wins": int(r[3] or 0)} for r in setup_stats],
        }


def trades(start: date | None = None, end: date | None = None, limit: int = 200,
           offset: int = 0) -> list[dict]:
    with fno_session() as s:
        q = (select(FnoTrade).order_by(desc(FnoTrade.trade_date), desc(FnoTrade.id))
             .limit(limit).offset(offset))
        if start:
            q = q.where(FnoTrade.trade_date >= start)
        if end:
            q = q.where(FnoTrade.trade_date <= end)
        rows = s.execute(q).scalars().all()
        sigs = {sig.id: sig for sig in s.execute(
            select(FnoSignal).where(FnoSignal.id.in_([t.signal_id for t in rows] or [0]))).scalars().all()}
        return [_row(t, sigs.get(t.signal_id)) for t in rows]


def live_mtm() -> dict:
    """Open positions + waiting signals for the live dashboard card."""
    with fno_session() as s:
        rows = s.execute(select(FnoTrade).where(FnoTrade.status.in_(["waiting", "entered"]))
                         .order_by(FnoTrade.id)).scalars().all()
        sigs = {sig.id: sig for sig in s.execute(
            select(FnoSignal).where(FnoSignal.id.in_([t.signal_id for t in rows] or [0]))).scalars().all()}
        return {"positions": [_row(t, sigs.get(t.signal_id)) for t in rows]}
