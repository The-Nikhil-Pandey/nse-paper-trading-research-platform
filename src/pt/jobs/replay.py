"""Replay mode: run the complete daily loop over past days quickly.

For each day D: (re)train on labels before D -> plan with history before D + D's open -> freeze ->
paper-resolve on D's bars -> label all candidates -> log mistakes. Results are stored with run_mode='replay'
so they never mix with live paper trading.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date

import pandas as pd
from sqlalchemy import delete, select

from pt.calendar.trading import TradingCalendar, get_calendar
from pt.config import get_settings
from pt.costs.factory import get_cost_calculator
from pt.data.daily import build_daily
from pt.data.ingest import load_bars
from pt.db.engine import session_scope
from pt.db.models import DailyCandidate, DayDecision, PaperTrade
from pt.evaluation.metrics import calibration_table, trading_metrics
from pt.evaluation.mistakes import log_mistakes
from pt.model.dataset import _group_by_day, build_dataset, choose_bars, load_context_eod
from pt.model.production import train_production
from pt.model.train import prepare
from pt.paper.broker import label_candidates, update_trades
from pt.strategy.store import freeze_plan
from pt.strategy.suggest import plan_day

log = logging.getLogger(__name__)


@dataclass
class MarketData:
    cal: TradingCalendar
    symbols: list[str]
    daily: dict = field(default_factory=dict)
    m5: dict = field(default_factory=dict)
    m60: dict = field(default_factory=dict)
    ctx: pd.DataFrame | None = None

    @classmethod
    def load(cls, symbols: list[str], allow_missing: bool = False) -> MarketData:
        md = cls(get_calendar(), symbols)
        for s in symbols:
            d1, m5, m60 = load_bars(s, "1d"), load_bars(s, "5m"), load_bars(s, "60m")
            md.m5[s], md.m60[s] = _group_by_day(m5), _group_by_day(m60)
            if allow_missing and d1.empty:
                md.daily[s] = pd.DataFrame()
                continue
            try:
                md.daily[s] = build_daily(d1, {"5m": m5, "60m": m60}, md.cal)
            except (KeyError, ValueError):
                if not allow_missing:
                    raise
                log.warning("daily history unavailable for recovery symbol %s", s)
                md.daily[s] = pd.DataFrame()
        md.ctx = None if allow_missing else load_context_eod()
        return md

    def open_for(self, sym: str, day: date) -> float | None:
        d = self.daily[sym]
        if day in d.index:
            return float(d.at[day, "open"])
        bars = self.m5[sym].get(day)
        return float(bars["open"].iloc[0]) if bars is not None and len(bars) else None

    def get_bars(self, sym: str, day: date):
        return choose_bars(day, self.m5[sym], self.m60[sym], self.daily[sym].loc[day], self.cal)

    def vwap_maps(self) -> dict[str, dict]:
        from pt.features.market_structure import prev_vwap_map
        return {s: prev_vwap_map(self.m5.get(s) or {}) or prev_vwap_map(self.m60.get(s) or {})
                for s in self.symbols}


def replay(start: date, end: date, run_mode: str = "replay", retrain_every: int = 20,
           dataset: pd.DataFrame | None = None) -> dict:
    if run_mode == "live":
        raise ValueError("replay cannot write run_mode='live'")
    cfg = get_settings()
    cal, calc, strat = get_calendar(), get_cost_calculator(), cfg.strategy
    trade_syms = [s.code for s in cfg.symbols]
    md = MarketData.load(trade_syms)
    dataset = dataset if dataset is not None else build_dataset()
    prepared = prepare(dataset, calc, strat)
    days = [d for d in cal.trading_days(start, end) if all(d in md.daily[s].index for s in trade_syms)]
    model, version, since = None, None, retrain_every
    out = []
    for day in days:
        if model is None or since >= retrain_every:
            model = train_production(dataset, before=day, prepared=prepared)
            version, since = f"replay-{day:%Y%m%d}", 0
            log.info("replay %s: retrained on %s..%s (%d rows)", day, *model.train_range, model.n_train)
        since += 1
        plan = plan_day(day, md.daily, {s: md.open_for(s, day) for s in trade_syms}, md.ctx, model, version, cal,
                        strat, calc, vwap_maps=md.vwap_maps())
        res = freeze_plan(plan, run_mode, version, model.features)
        update_trades(day, run_mode, md.get_bars, cal, calc, final=True)
        label_candidates(day, run_mode, md.get_bars, cal, calc)
        log_mistakes(day, run_mode)
        out.append(res)
    return {"days": len(days), "suggestion_days": sum(1 for r in out if r.get("n_suggestions")),
            "suggestions": sum(r.get("n_suggestions", 0) for r in out),
            "already_frozen": sum(1 for r in out if r["status"] == "already_frozen")}


def reset(run_mode: str = "replay") -> int:
    """Delete stored replay/backtest results (never live). Cascades to suggestions, trades, events, mistakes."""
    if run_mode == "live":
        raise ValueError("live results can never be deleted")
    with session_scope() as s:
        n = s.execute(delete(DailyCandidate).where(DailyCandidate.run_mode == run_mode)).rowcount
        s.execute(delete(DayDecision).where(DayDecision.run_mode == run_mode))
    return n


def p_at_entry(c, o) -> float | None:
    """Model probability for the entry-time bucket in which the candidate actually triggered (the fair number to
    compare with its outcome). Falls back to the stored p when the entry time is unknown."""
    import json
    raw = (c.features or {}).get("p_by_bucket")
    if not raw or not o.triggered or o.entry_ts is None or o.resolution == "1d":
        return c.p
    by = json.loads(raw)
    if "all" in by:
        return by["all"]
    open_utc = pd.Timestamp(o.entry_ts).normalize() + pd.Timedelta(hours=3, minutes=45)   # 09:15 IST in UTC
    m = (pd.Timestamp(o.entry_ts) - open_utc).total_seconds() / 60
    keys = sorted(int(k) for k in by)
    k = max([x for x in keys if x <= m], default=keys[0])
    return by[str(k)]


def report(run_mode: str = "replay", start: date | None = None, end: date | None = None) -> dict:
    from pt.db.models import CandidateOutcome, Suggestion
    with session_scope() as s:
        q = select(PaperTrade, Suggestion).join(Suggestion, PaperTrade.suggestion_id == Suggestion.id).where(
            PaperTrade.run_mode == run_mode)
        trades = pd.DataFrame([{"trade_date": pt.trade_date, "symbol": pt.symbol, "status": pt.status,
                                "net": pt.net, "costs": pt.costs, "p": sg.probability,
                                "win": int(pt.status == "target_hit")} for pt, sg in s.execute(q).all()])
        dd = pd.DataFrame([{"trade_date": r.trade_date, "status": r.status} for r in s.execute(
            select(DayDecision).where(DayDecision.run_mode == run_mode)).scalars()])
        cands = pd.DataFrame([{"p": p_at_entry(c, o), "win": int(o.win), "triggered": o.triggered,
                               "resolution": o.resolution, "net": o.net}
                              for c, o in s.execute(select(DailyCandidate, CandidateOutcome).join(
                                  CandidateOutcome, CandidateOutcome.candidate_id == DailyCandidate.id).where(
                                  DailyCandidate.run_mode == run_mode)).all()])
    if start:
        trades = trades[trades["trade_date"] >= start] if len(trades) else trades
    if end:
        trades = trades[trades["trade_date"] <= end] if len(trades) else trades
    filled = trades[trades["status"].isin(["target_hit", "stop_hit", "time_exit"])] if len(trades) else trades
    trig = cands[cands["triggered"]] if len(cands) else cands
    return {"days": int(len(dd)), "no_trade_days": int((dd["status"] == "no_trade").sum()) if len(dd) else 0,
            "suggestions": int(len(trades)),
            "expired": int((trades["status"] == "expired").sum()) if len(trades) else 0,
            "filled_trades": trading_metrics(filled) if len(filled) else {"trades": 0},
            "candidate_calibration": calibration_table(trig["win"].values, trig["p"].values).to_dict("records")
            if len(trig) else []}
