"""F&O tick watcher — runs inside the F&O feed process. Every LTP tick:
waiting signals fill at LTP±slippage when touched; open positions exit at
target/stop touch or 15:15 square-off. Atomic conditional UPDATEs guard
against races with the scan job. Paper-only fills.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from datetime import time as dtime

from sqlalchemy import select, update

from pt.fno.config import get_fno_settings
from pt.fno.costs import round_trip
from pt.fno.learn import current_cohort, eligible_outcome
from pt.fno.models import FnoEvent, FnoOutcome, FnoSignal, FnoTrade, fno_session

log = logging.getLogger(__name__)


@dataclass
class OpenPos:
    trade_id: int
    side: str
    qty: int
    entry: float
    target: float
    stop: float
    signal_id: int


class FnoWatcher:
    def __init__(self, day, square_off: str | None = None):
        self.cfg = get_fno_settings()
        self.day = day
        hh, mm = (square_off or self.cfg.paper.square_off).split(":")
        self.square_off = dtime(int(hh), int(mm))
        self.positions: dict[int, OpenPos] = {}          # token? -> keyed by trade_id
        self.waiting: dict[int, dict] = {}               # signal_id -> row dict
        self.last_refresh = 0.0
        self._done: set[int] = set()

    def refresh(self, now: datetime) -> None:
        with fno_session() as s:
            trades = s.execute(select(FnoTrade).where(
                FnoTrade.trade_date == self.day, FnoTrade.status == "entered")).scalars().all()
            for t in trades:
                sig = s.get(FnoSignal, t.signal_id)
                if sig:
                    self.positions[t.id] = OpenPos(t.id, t.side, t.qty_units, t.entry_price,
                                                   sig.target, sig.stop, sig.id)
            wait = s.execute(select(FnoTrade, FnoSignal).join(FnoSignal, FnoTrade.signal_id == FnoSignal.id)
                             .where(FnoTrade.trade_date == self.day, FnoTrade.status == "waiting")).all()
            for t, sig in wait:
                self.waiting[t.id] = {"trade_id": t.id, "contract": t.contract, "side": t.side,
                                      "entry": sig.entry, "target": sig.target, "stop": sig.stop,
                                      "valid_from": sig.valid_from,
                                      "valid_until": sig.valid_until, "setup": t.setup}
        # drop local entries that disappeared from DB (closed by scan job)
        live_ids = set(self.positions) | set(self.waiting)
        with fno_session() as s:
            db_ids = set(s.execute(select(FnoTrade.id).where(
                FnoTrade.trade_date == self.day,
                FnoTrade.status.in_(["entered", "waiting"]))).scalars().all())
        for tid in live_ids - db_ids:
            self.positions.pop(tid, None)
            self.waiting.pop(tid, None)

    def _slip(self, price: float, adverse_side: str) -> float:
        pct = self.cfg.paper.slippage_pct
        return price * (1 + pct) if adverse_side == "buy" else price * (1 - pct)

    def on_quotes(self, quotes: dict, now: datetime) -> list[dict]:
        """quotes: contract symbol -> quote. Returns actions taken."""
        actions: list[dict] = []
        max_age = self.cfg.paper.max_quote_age_s
        squared = now.time() >= self.square_off

        # --- entries: waiting trade touched its entry price
        for tid, w in list(self.waiting.items()):
            q = quotes.get(w["contract"])
            if not q or now.timestamp() - float(q["exchange_ts"]) > max_age:
                continue
            if w["valid_from"] and now < w["valid_from"].replace(tzinfo=now.tzinfo):
                continue
            if (w["valid_until"] and now > w["valid_until"].replace(tzinfo=now.tzinfo)) or squared:
                self._expire(tid)
                self.waiting.pop(tid, None)
                continue
            ltp = float(q["price"])
            # The move already completed before our fill — filling here would open
            # a dead setup (e.g. sell filled below its own target). Expire instead.
            dead = (ltp >= w["target"] or ltp <= w["stop"]) if w["side"] == "buy" \
                else (ltp <= w["target"] or ltp >= w["stop"])
            if dead:
                self._expire(tid)
                self.waiting.pop(tid, None)
                continue
            touched = ltp >= w["entry"] if w["side"] == "buy" else ltp <= w["entry"]
            if not touched:
                continue
            fill = self._slip(ltp, w["side"])
            if self._enter(tid, fill, now):
                self.positions[tid] = OpenPos(tid, w["side"], 0, fill, 0, 0, 0)
                self.refresh(now)          # reload with full target/stop/qty
                actions.append({"entry": tid, "price": fill})
                self.waiting.pop(tid, None)

        # --- exits: entered position target/stop touch or square-off
        contract_by_trade = self._contract_map()
        for tid, pos in list(self.positions.items()):
            contract = contract_by_trade.get(tid)
            q = quotes.get(contract) if contract else None
            if not q or now.timestamp() - float(q["exchange_ts"]) > max_age:
                continue
            ltp = float(q["price"])
            if squared:
                reason = "time_exit"
            elif pos.side == "buy" and ltp >= pos.target:
                reason = "target_hit"
            elif pos.side == "buy" and ltp <= pos.stop:
                reason = "stop_hit"
            elif pos.side == "sell" and ltp <= pos.target:
                reason = "target_hit"
            elif pos.side == "sell" and ltp >= pos.stop:
                reason = "stop_hit"
            else:
                continue
            exit_side = "sell" if pos.side == "buy" else "buy"
            fill = self._slip(ltp if reason != "time_exit" else ltp, exit_side)
            if self._close(tid, pos, fill, reason, now):
                actions.append({"exit": tid, "reason": reason, "price": fill})
                self.positions.pop(tid, None)
        return actions

    def _contract_map(self) -> dict[int, str]:
        with fno_session() as s:
            rows = s.execute(select(FnoTrade.id, FnoTrade.contract).where(
                FnoTrade.id.in_(self.positions.keys() or [0]))).all()
        return {r[0]: r[1] for r in rows}

    # ---- atomic DB transitions -------------------------------------------

    def _enter(self, trade_id: int, price: float, now: datetime) -> bool:
        naive = now.replace(tzinfo=None)
        with fno_session() as s:
            res = s.execute(update(FnoTrade).where(FnoTrade.id == trade_id, FnoTrade.status == "waiting")
                            .values(status="entered", entry_ts=naive, entry_price=price, entry_mode="tick"))
            if res.rowcount != 1:
                return False
            s.add(FnoEvent(trade_id=trade_id, ts=naive, kind="entry", price=price, note="tick"))
            return True

    def _expire(self, trade_id: int) -> None:
        with fno_session() as s:
            t = s.get(FnoTrade, trade_id)
            if not t or t.status != "waiting":
                return
            t.status = "expired"
            s.add(FnoOutcome(signal_id=t.signal_id, trade_id=t.id, trade_date=self.day,
                             underlying=t.underlying, setup=t.setup, side=t.side,
                             triggered=False, win=None, exit_reason="expired",
                             resolved_at=datetime.now().replace(tzinfo=None)))

    def _close(self, trade_id: int, pos: OpenPos, price: float, reason: str, now: datetime) -> bool:
        naive = now.replace(tzinfo=None)
        with fno_session() as s:
            t = s.get(FnoTrade, trade_id)
            if not t or t.status != "entered":
                return False
            dirn = 1 if t.side == "buy" else -1
            gross = dirn * (price - t.entry_price) * t.qty_units
            rt = round_trip(t.entry_price, price, t.qty_units, t.side)
            net = gross - rt["total"]
            res = s.execute(update(FnoTrade).where(FnoTrade.id == trade_id, FnoTrade.status == "entered")
                            .values(status=reason, exit_ts=naive, exit_price=price, exit_reason=reason,
                                    gross=gross, costs=rt["total"], cost_breakdown=rt, net=net,
                                    exit_mode="tick"))
            if res.rowcount != 1:
                return False
            s.add(FnoEvent(trade_id=trade_id, ts=naive, kind=reason, price=price))
            s.add(FnoOutcome(signal_id=t.signal_id, trade_id=t.id, trade_date=self.day,
                             underlying=t.underlying, setup=t.setup, side=t.side, triggered=True,
                             win=net > 0, exit_reason=reason, gross=gross, costs=rt["total"],
                             net=net, resolved_at=naive))
            return True


def throttled(session, underlying: str, setup: str, now: datetime) -> bool:
    """True when the last N closed outcomes for (underlying,setup) are net-negative
    and at least throttle_min_n samples exist."""
    cfg = get_fno_settings()
    rows = session.execute(select(FnoOutcome.net).where(
        FnoOutcome.underlying == underlying, FnoOutcome.setup == setup,
        FnoOutcome.net.isnot(None), eligible_outcome(), current_cohort())
        .order_by(FnoOutcome.resolved_at.desc(), FnoOutcome.id.desc())
        .limit(cfg.strategy.throttle_lookback)).scalars().all()
    if len(rows) < cfg.strategy.throttle_min_n:
        return False
    return sum(rows) < 0
