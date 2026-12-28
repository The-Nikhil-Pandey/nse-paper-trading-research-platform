"""Tick-level paper execution: watches LTP quotes and fills open paper trades in real time.

Runs inside the feed process (live only). Conservative rules:
- Limit entry (scalp waiting trades): fills only on trade-THROUGH (buy: ltp < entry, sell: ltp > entry).
- Target (limit exit): fills only on trade-through (buy: ltp > target, sell: ltp < target).
- Stop (market exit): fills when touched; if price already past the stop the fill is the worse
  observed price, never better.
- Tick sanity: a jump > max_jump_frac vs the previous accepted tick for that symbol is ignored.

Writes are atomic conditional UPDATEs (WHERE final = 0) so the candle-based intraday job can never
double-fill or overwrite a tick-recorded entry/exit. NEVER places real orders - DB rows only.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from math import isfinite

from sqlalchemy import insert, select, update

from pt.calendar.trading import IST, UTC, get_calendar
from pt.config import get_settings
from pt.costs.base import CostCalculator
from pt.db.engine import session_scope
from pt.db.models import CandidateOutcome, PaperTrade, Suggestion, TradeEvent
from pt.evaluation.forward import execution_protocol
from pt.paper.pnl import trade_pnl

log = logging.getLogger(__name__)

SCALP_VERSION_PREFIX = "scalp-live"
MAX_JUMP_FRAC = 0.02          # ignore a tick that moves >2% vs the previous accepted tick


@dataclass
class OpenPos:
    trade_id: int
    symbol: str
    side: str
    kind: str
    status: str               # waiting | entered
    entry: float
    target: float
    stop: float
    qty: int
    scalp: bool
    valid_from: datetime
    valid_until: datetime
    candidate_id: int | None = None


@dataclass
class TickWatcher:
    calc: CostCalculator
    day: date
    positions: dict[int, OpenPos] = field(default_factory=dict)   # paper_trade_id -> pos
    last_price: dict[str, float] = field(default_factory=dict)    # symbol -> last accepted ltp
    last_refresh: float = 0.0

    # ---- positions -------------------------------------------------------

    def refresh(self, now: datetime) -> None:
        with session_scope() as s:
            rows = s.execute(
                select(PaperTrade, Suggestion)
                .join(Suggestion, PaperTrade.suggestion_id == Suggestion.id)
                .where(PaperTrade.run_mode == "live", PaperTrade.trade_date == self.day,
                       PaperTrade.final.is_(False))).all()
        seen = set()
        for pt, sg in rows:
            seen.add(pt.id)
            self.positions[pt.id] = OpenPos(
                trade_id=pt.id, symbol=sg.symbol, side=sg.side,
                kind=("limit" if (sg.model_version or "").startswith(SCALP_VERSION_PREFIX)
                      else get_settings().strategy["setups"][sg.setup.split("|")[0]]["kind"]),
                status=pt.status, entry=float(sg.entry), target=float(sg.target),
                stop=float(sg.stop), qty=pt.qty,
                scalp=(sg.model_version or "").startswith(SCALP_VERSION_PREFIX),
                valid_from=sg.valid_from, valid_until=sg.valid_until,
                candidate_id=getattr(sg, "candidate_id", None))
        for pid in list(self.positions):
            if pid not in seen:
                del self.positions[pid]

    # ---- per-tick ---------------------------------------------------------

    def on_quotes(self, quotes: dict, now: datetime) -> list[str]:
        """Called ~every second with the QuoteBook quotes dict. Returns human-readable fills."""
        if not self.positions:
            return []
        cal = get_calendar()
        square_off = cal.session_close(self.day).replace(
            hour=int(get_settings().market.square_off[:2]),
            minute=int(get_settings().market.square_off[3:]))
        if now >= square_off:
            return []
        fills = []
        for pos in list(self.positions.values()):
            q = quotes.get(pos.symbol) or {}
            ltp, ex_ts = q.get("price"), q.get("exchange_ts")
            if not isinstance(ltp, (int, float)) or not isfinite(ltp) or ltp <= 0:
                continue
            prev = self.last_price.get(pos.symbol)
            if prev and abs(ltp - prev) / prev > MAX_JUMP_FRAC:
                continue                                    # bad tick / spike
            self.last_price[pos.symbol] = ltp
            ts = datetime.fromtimestamp(ex_ts, IST) if isinstance(ex_ts, (int, float)) else now
            if pos.status == "waiting" and pos.scalp:
                if pos.valid_from.tzinfo is None:
                    vf = pos.valid_from.replace(tzinfo=UTC).astimezone(IST)
                else:
                    vf = pos.valid_from.astimezone(IST)
                if ts < vf or ts >= pos.valid_until.replace(tzinfo=UTC).astimezone(IST):
                    continue
                if pos.side == "buy" and ltp < pos.entry:
                    self._record_entry(pos, ts)
                    fills.append(f"{pos.symbol} tick entry BUY @ {pos.entry:.2f}")
                elif pos.side == "sell" and ltp > pos.entry:
                    self._record_entry(pos, ts)
                    fills.append(f"{pos.symbol} tick entry SELL @ {pos.entry:.2f}")
            elif pos.status == "entered":
                if pos.side == "buy":
                    if ltp > pos.target:
                        self._record_exit(pos, ts, pos.target, "target")
                        fills.append(f"{pos.symbol} target_hit @ {pos.target:.2f}")
                    elif ltp <= pos.stop:
                        self._record_exit(pos, ts, min(pos.stop, ltp), "stop")
                        fills.append(f"{pos.symbol} stop_hit @ {min(pos.stop, ltp):.2f}")
                else:
                    if ltp < pos.target:
                        self._record_exit(pos, ts, pos.target, "target")
                        fills.append(f"{pos.symbol} target_hit @ {pos.target:.2f}")
                    elif ltp >= pos.stop:
                        self._record_exit(pos, ts, max(pos.stop, ltp), "stop")
                        fills.append(f"{pos.symbol} stop_hit @ {max(pos.stop, ltp):.2f}")
        return fills

    # ---- writes (atomic: only if still non-final) --------------------------

    def _record_entry(self, pos: OpenPos, ts: datetime) -> bool:
        with session_scope() as s:
            done = s.execute(update(PaperTrade).where(PaperTrade.id == pos.trade_id,
                                                      PaperTrade.final.is_(False),
                                                      PaperTrade.status == "waiting")
                             .values(status="entered", entry_ts=ts.astimezone(UTC).replace(tzinfo=None),
                                     entry_price=pos.entry,
                                     cost_breakdown={"tick_entry": True})).rowcount
            if not done:
                self.positions.pop(pos.trade_id, None)
                return False
            s.execute(insert(TradeEvent).values(paper_trade_id=pos.trade_id, event="entered",
                                                ts=ts.astimezone(UTC).replace(tzinfo=None),
                                                price=pos.entry,
                                                details={"fill": "tick-ltp-v1"}))
            pos.status = "entered"
            return True

    def _record_exit(self, pos: OpenPos, ts: datetime, price: float, reason: str) -> bool:
        strat = get_settings().strategy
        p = trade_pnl(self.calc, strat["segment"], pos.side, pos.kind, pos.entry, price,
                      reason, pos.qty, strat["slippage_bps"])
        status = "target_hit" if reason == "target" else "stop_hit"
        bd = p.costs.to_dict()
        bd["execution"] = {"protocol": execution_protocol(), "protocol_verified": None,
                           "fill_model": "tick-ltp-v1",
                           "cost_version": getattr(self.calc, "version", None),
                           "segment": strat["segment"], "raw_entry": pos.entry, "raw_exit": price,
                           "raw_gross": p.raw_gross, "slippage_bps": strat["slippage_bps"],
                           "slippage_cost": p.slippage_cost,
                           "limitations": "LTP tick; no depth/spread observed"}
        with session_scope() as s:
            done = s.execute(update(PaperTrade).where(PaperTrade.id == pos.trade_id,
                                                      PaperTrade.final.is_(False))
                             .values(status=status, final=True, resolution="tick",
                                     exit_ts=ts.astimezone(UTC).replace(tzinfo=None),
                                     exit_price=p.exit_fill, entry_price=p.entry_fill,
                                     gross=p.gross, costs=p.costs.total, net=p.net,
                                     cost_breakdown=bd)).rowcount
            if not done:
                self.positions.pop(pos.trade_id, None)
                return False
            s.execute(insert(TradeEvent).values(paper_trade_id=pos.trade_id, event=status,
                                                ts=ts.astimezone(UTC).replace(tzinfo=None),
                                                price=p.exit_fill,
                                                details={"fill": "tick-ltp-v1",
                                                         "net": round(p.net, 2)}))
            if pos.candidate_id is not None:
                s.execute(insert(CandidateOutcome).prefix_with("IGNORE").values(
                    candidate_id=pos.candidate_id, triggered=True, exit_reason=reason,
                    win=p.net > 0, ambiguous=False, resolution="tick", note=None,
                    entry_ts=None, entry_price=pos.entry,
                    exit_ts=ts.astimezone(UTC).replace(tzinfo=None), exit_price=price,
                    gross=p.gross, costs=p.costs.total, net=p.net))
            self.positions.pop(pos.trade_id, None)
            return True
