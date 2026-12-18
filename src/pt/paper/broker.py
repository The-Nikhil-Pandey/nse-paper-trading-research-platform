"""Paper broker: trade lifecycle for frozen suggestions. NEVER places real orders (no broker API here).

waiting -> entered -> target_hit | stop_hit | time_exit
waiting -> expired (entry not triggered inside the suggestion's window)
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, datetime

from sqlalchemy import insert, select

from pt.calendar.trading import IST, UTC, TradingCalendar
from pt.config import get_settings
from pt.costs.base import CostCalculator
from pt.db.engine import session_scope
from pt.db.models import CandidateOutcome, DailyCandidate, PaperTrade, Suggestion, TradeEvent
from pt.labeling.resolve import Bar, simulate
from pt.model.dataset import label_row
from pt.paper.pnl import trade_pnl

log = logging.getLogger(__name__)
BarGetter = Callable[[str, date], tuple[list[Bar], str]]
STATUS = {"target": "target_hit", "stop": "stop_hit", "time": "time_exit"}


def _ist(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC).astimezone(IST)


def _utc(dt: datetime | None) -> datetime | None:
    return dt.astimezone(UTC).replace(tzinfo=None) if dt else None


def update_trades(day: date, run_mode: str, get_bars: BarGetter, cal: TradingCalendar, calc: CostCalculator,
                  final: bool, now: datetime | None = None) -> list[dict]:
    """Advance every non-final paper trade of the day using the bars available so far (final=False, during
    market hours) or the full day (final=True, after the close). Idempotent."""
    strat, sq_txt = get_settings().strategy, get_settings().market.square_off
    now = (now or datetime.now(IST)).astimezone(IST)
    square_off = cal.session_close(day).replace(hour=int(sq_txt[:2]), minute=int(sq_txt[3:]))
    results = []
    with session_scope() as s:
        rows = s.execute(select(PaperTrade, Suggestion).join(Suggestion, PaperTrade.suggestion_id == Suggestion.id)
                         .where(PaperTrade.trade_date == day, PaperTrade.run_mode == run_mode,
                                PaperTrade.final.is_(False))).all()
        for pt, sg in rows:
            bars, src = get_bars(sg.symbol, day)
            if not bars and not final:
                continue
            if not final:
                bars = [b for b in bars if b.end <= now]
            vf, vu = _ist(sg.valid_from), _ist(sg.valid_until)
            if run_mode == "live":
                vf = max(vf, _ist(sg.frozen_at))
                bars = [b for b in bars if b.start >= vf and b.end <= square_off]
            out = simulate(bars, sg.side, _kind(sg.setup), sg.entry, sg.target, sg.stop, vf, vu, square_off)
            if out.exit_reason == "no_entry":
                status = "expired" if (final or now >= vu) else "waiting"
            elif out.exit_reason == "time" and not final and now < square_off:
                status = "entered"
            else:
                status = STATUS[out.exit_reason]
            pt.status, pt.resolution, pt.ambiguous = status, src, bool(out.ambiguous)
            if out.triggered:
                pt.entry_ts, pt.entry_price = _utc(out.entry_ts), out.entry_price
                _event(s, pt.id, "entered", out.entry_ts, out.entry_price)
            if status in ("target_hit", "stop_hit", "time_exit"):
                pt.exit_ts, pt.exit_price = _utc(out.exit_ts), out.exit_price
                p = trade_pnl(calc, strat["segment"], sg.side, _kind(sg.setup), out.entry_price, out.exit_price,
                              out.exit_reason, pt.qty, strat["slippage_bps"])
                pt.gross, pt.costs, pt.net, pt.cost_breakdown = p.gross, p.costs.total, p.net, p.costs.to_dict()
                _event(s, pt.id, status, out.exit_ts, out.exit_price,
                       {"ambiguous": out.ambiguous, "note": out.note, "net": round(p.net, 2)})
            if status == "expired":
                _event(s, pt.id, "expired", vu, None)
            pt.final = final or status in ("target_hit", "stop_hit", "time_exit", "expired")
            results.append({"paper_trade_id": pt.id, "symbol": sg.symbol, "status": status, "net": pt.net})
    return results


def _kind(setup: str) -> str:
    if setup in ("scalp_orb_break", "scalp_vwap_reclaim", "scalp_vwap_reject", "scalp_momentum"):
        return "limit"
    return get_settings().strategy["setups"][setup.split("|")[0]]["kind"]


def _event(s, pid: int, event: str, ts: datetime | None, price: float | None, details: dict | None = None) -> None:
    s.execute(insert(TradeEvent).prefix_with("IGNORE").values(paper_trade_id=pid, ts=_utc(ts), event=event,
                                                              price=price, details=details))


def label_candidates(day: date, run_mode: str, get_bars: BarGetter, cal: TradingCalendar, calc: CostCalculator) -> int:
    """After the close: label EVERY candidate of the day (not only suggested ones) for future training."""
    strat = get_settings().strategy
    n = 0
    with session_scope() as s:
        cands = s.execute(select(DailyCandidate).outerjoin(CandidateOutcome,
                                                           CandidateOutcome.candidate_id == DailyCandidate.id)
                          .where(DailyCandidate.trade_date == day, DailyCandidate.run_mode == run_mode,
                                 CandidateOutcome.id.is_(None))).scalars().all()
        rows = []
        for c in cands:
            bars, src = get_bars(c.symbol, day)
            if c.model_version == "scalp-live-v1":
                sg = s.execute(select(Suggestion).where(Suggestion.candidate_id == c.id)).scalar_one()
                sq_txt = get_settings().market.square_off
                square_off = cal.session_close(day).replace(hour=int(sq_txt[:2]), minute=int(sq_txt[3:]))
                out = simulate(bars, c.side, c.kind, c.entry, c.target, c.stop,
                               _ist(sg.valid_from), _ist(sg.valid_until), square_off)
                lab = {"triggered": out.triggered, "exit_reason": out.exit_reason, "win": out.win,
                       "ambiguous": out.ambiguous, "note": out.note, "entry_ts": out.entry_ts,
                       "exit_ts": out.exit_ts, "entry_price": out.entry_price, "exit_price": out.exit_price}
                if out.triggered:
                    pnl = trade_pnl(calc, strat["segment"], c.side, c.kind, out.entry_price, out.exit_price,
                                    out.exit_reason, c.qty, strat["slippage_bps"])
                    lab.update(gross=pnl.gross, costs=pnl.costs.total, net=pnl.net)
            else:
                lab = label_row({"side": c.side, "kind": c.kind, "entry": c.entry, "target": c.target, "stop": c.stop,
                                 "qty": c.qty}, bars, src, day, cal, calc, strat)
            rows.append({"candidate_id": c.id, "triggered": lab["triggered"], "exit_reason": lab["exit_reason"],
                         "win": bool(lab["win"]), "ambiguous": bool(lab["ambiguous"]), "resolution": src,
                         "note": lab["note"] or None, "entry_ts": _utc(lab["entry_ts"]),
                         "entry_price": lab["entry_price"], "exit_ts": _utc(lab["exit_ts"]),
                         "exit_price": lab["exit_price"], "gross": lab.get("gross"), "costs": lab.get("costs"),
                         "net": lab.get("net")})
        if rows:
            s.execute(insert(CandidateOutcome).prefix_with("IGNORE"), rows)
            n = len(rows)
    return n
