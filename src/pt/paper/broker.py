"""Paper broker: trade lifecycle for frozen suggestions. NEVER places real orders (no broker API here).

waiting -> entered -> target_hit | stop_hit | time_exit
waiting -> expired (entry not triggered inside the suggestion's window)
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, datetime, timedelta
from math import ceil, isfinite

from sqlalchemy import func, insert, select

from pt.calendar.trading import IST, UTC, TradingCalendar
from pt.config import get_settings
from pt.costs.base import CostCalculator
from pt.db.engine import session_scope
from pt.db.models import CandidateOutcome, DailyCandidate, PaperTrade, Suggestion, TradeEvent
from pt.evaluation.forward import execution_protocol
from pt.labeling.resolve import Bar, simulate
from pt.model.dataset import label_row
from pt.paper.pnl import entry_fill_price, trade_pnl

log = logging.getLogger(__name__)
BarGetter = Callable[[str, date], tuple[list[Bar], str]]
STATUS = {"target": "target_hit", "stop": "stop_hit", "time": "time_exit"}


def _ist(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC).astimezone(IST)


def _utc(dt: datetime | None) -> datetime | None:
    return dt.astimezone(UTC).replace(tzinfo=None) if dt else None


def _live_prefix(bars: list[Bar], valid_from: datetime, square_off: datetime, session_open: datetime) -> list[Bar]:
    cursor = session_open + timedelta(minutes=5 * ceil((valid_from - session_open).total_seconds() / 300))
    usable = []
    for bar in sorted(bars, key=lambda b: b.start):
        if bar.start < cursor and not usable:
            continue
        if (bar.start != cursor or bar.end > square_off or bar.end - bar.start != timedelta(minutes=5)
                or not all(isfinite(x) and x > 0 for x in (bar.o, bar.h, bar.l, bar.c))
                or bar.h < max(bar.o, bar.l, bar.c) or bar.l > min(bar.o, bar.h, bar.c)):
            break
        usable.append(bar)
        cursor = bar.end
    return usable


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
            if not bars and (run_mode == "live" or not final):
                continue
            if not final:
                bars = [b for b in bars if b.end <= now]
            vf, vu = _ist(sg.valid_from), _ist(sg.valid_until)
            if run_mode == "live":
                vf = max(vf, _ist(sg.frozen_at))
                bars = _live_prefix(bars, vf, square_off, cal.session_open(day))
                if not bars:
                    log.warning("paper result pending: no contiguous eligible bars for %s on %s", sg.symbol, day)
                    continue
            out = simulate(bars, sg.side, _kind(sg.setup), sg.entry, sg.target, sg.stop, vf, vu, square_off,
                           strict_limits=run_mode == "live")
            if out.exit_reason == "no_entry":
                observed_window = run_mode != "live" or bars[-1].end >= vu
                status = "expired" if (final or now >= vu) and observed_window else "waiting"
            elif out.exit_reason == "time" and ((run_mode == "live" and bars[-1].end < square_off)
                                                or (not final and now < square_off)):
                status = "entered"
            else:
                status = STATUS[out.exit_reason]
            pt.status, pt.resolution, pt.ambiguous = status, src, bool(out.ambiguous)
            tick_entry = bool((getattr(pt, "cost_breakdown", None) or {}).get("tick_entry"))
            if out.triggered and not tick_entry:
                pt.entry_ts = _utc(out.entry_ts)
                pt.entry_price = entry_fill_price(sg.side, _kind(sg.setup), out.entry_price, strat["slippage_bps"])
                _event(s, pt.id, "entered", out.entry_ts, pt.entry_price)
            if status in ("target_hit", "stop_hit", "time_exit"):
                pt.exit_ts, pt.exit_price = _utc(out.exit_ts), out.exit_price
                raw_entry = float(pt.entry_price) if tick_entry and pt.entry_price else out.entry_price
                p = trade_pnl(calc, strat["segment"], sg.side, _kind(sg.setup), raw_entry, out.exit_price,
                              out.exit_reason, pt.qty, strat["slippage_bps"])
                pt.entry_price, pt.exit_price = p.entry_fill, p.exit_fill
                pt.gross, pt.costs, pt.net, pt.cost_breakdown = p.gross, p.costs.total, p.net, p.costs.to_dict()
                features = s.execute(select(DailyCandidate.features).where(
                    DailyCandidate.id == sg.candidate_id)).scalar_one_or_none() if hasattr(sg, "candidate_id") else {}
                frozen_protocol = features.get("execution_protocol") if isinstance(features, dict) else None
                current_protocol = execution_protocol()
                pt.cost_breakdown["execution"] = {
                    "protocol": frozen_protocol, "protocol_verified": (frozen_protocol == current_protocol
                        and getattr(calc, "version", None) == current_protocol["cost_version"]),
                    "fill_model": "strict-bars-v2" if run_mode == "live" else "legacy-bars",
                    "cost_version": getattr(calc, "version", None), "segment": strat["segment"],
                    "raw_entry": raw_entry, "raw_exit": out.exit_price, "raw_gross": p.raw_gross,
                    "slippage_bps": strat["slippage_bps"], "slippage_cost": p.slippage_cost,
                    "limitations": "OHLC simulation; queue, partial fills and spread not observed"}
                _event(s, pt.id, status, out.exit_ts, pt.exit_price,
                       {"ambiguous": out.ambiguous, "note": out.note, "net": round(p.net, 2)})
                if (getattr(sg, "model_version", "") or "").startswith("scalp-live") \
                        and getattr(sg, "candidate_id", None):
                    s.execute(insert(CandidateOutcome).prefix_with("IGNORE").values(
                        candidate_id=sg.candidate_id, triggered=True,
                        exit_reason=out.exit_reason, win=bool(p.net > 0),
                        ambiguous=bool(out.ambiguous), resolution=src, note=out.note or None,
                        entry_ts=_utc(out.entry_ts), entry_price=raw_entry,
                        exit_ts=_utc(out.exit_ts), exit_price=out.exit_price,
                        gross=p.gross, costs=p.costs.total, net=p.net))
            if status == "expired":
                _event(s, pt.id, "expired", vu, None)
            pt.final = (final and run_mode != "live") or status in ("target_hit", "stop_hit", "time_exit", "expired")
            results.append({"paper_trade_id": pt.id, "symbol": sg.symbol, "status": status, "net": pt.net,
                            "data_pending": bool(final and not pt.final)})
    return results


def _kind(setup: str) -> str:
    if setup in ("scalp_orb_break", "scalp_vwap_reclaim", "scalp_vwap_reject", "scalp_momentum"):
        return "limit"
    return get_settings().strategy["setups"][setup.split("|")[0]]["kind"]


def _event(s, pid: int, event: str, ts: datetime | None, price: float | None, details: dict | None = None) -> None:
    s.execute(insert(TradeEvent).prefix_with("IGNORE").values(paper_trade_id=pid, ts=_utc(ts), event=event,
                                                              price=price, details=details))


def pending_counts(day: date, before: bool = False) -> dict:
    with session_scope() as s:
        trades = s.execute(select(func.count()).select_from(PaperTrade).where(
            PaperTrade.run_mode == "live", PaperTrade.final.is_(False),
            PaperTrade.trade_date < day if before else PaperTrade.trade_date == day)).scalar() or 0
        candidates = s.execute(select(func.count()).select_from(DailyCandidate).outerjoin(
            CandidateOutcome, CandidateOutcome.candidate_id == DailyCandidate.id).where(
            DailyCandidate.run_mode == "live", CandidateOutcome.id.is_(None),
            DailyCandidate.trade_date < day if before else DailyCandidate.trade_date == day)).scalar() or 0
    return {"pending_trades": trades, "pending_candidates": candidates}


def label_candidates(day: date, run_mode: str, get_bars: BarGetter, cal: TradingCalendar, calc: CostCalculator) -> int:
    """After the close: label EVERY candidate of the day (not only suggested ones) for future training."""
    strat = get_settings().strategy
    n = 0
    with session_scope() as s:
        cands = s.execute(select(DailyCandidate).outerjoin(CandidateOutcome,
                                                           CandidateOutcome.candidate_id == DailyCandidate.id)
                          .where(DailyCandidate.trade_date == day, DailyCandidate.run_mode == run_mode,
                                 CandidateOutcome.id.is_(None))).scalars().all()
        rows, cached = [], {}
        sq_txt = get_settings().market.square_off
        square_off = cal.session_close(day).replace(hour=int(sq_txt[:2]), minute=int(sq_txt[3:]))
        for c in cands:
            if c.symbol not in cached:
                bars, src = get_bars(c.symbol, day)
                if run_mode == "live":
                    bars = (_live_prefix(bars, cal.session_open(day), square_off, cal.session_open(day))
                            if src == "5m" else [])
                    if not bars or bars[-1].end < square_off:
                        bars = []
                cached[c.symbol] = bars, src
            bars, src = cached[c.symbol]
            if run_mode == "live" and not bars:
                continue
            if c.model_version == "scalp-live-v1":
                sg = s.execute(select(Suggestion).where(Suggestion.candidate_id == c.id)).scalar_one()
                vf = _ist(sg.valid_from)
                if run_mode == "live":
                    vf = max(vf, _ist(getattr(sg, "frozen_at", sg.valid_from)))
                    bars = _live_prefix(bars, vf, square_off, cal.session_open(day))
                    if not bars:
                        continue
                out = simulate(bars, c.side, c.kind, c.entry, c.target, c.stop,
                               vf, _ist(sg.valid_until), square_off, strict_limits=run_mode == "live")
                required_end = _ist(sg.valid_until) if out.exit_reason == "no_entry" else square_off
                if run_mode == "live" and out.exit_reason in ("no_entry", "time") and bars[-1].end < required_end:
                    continue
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
