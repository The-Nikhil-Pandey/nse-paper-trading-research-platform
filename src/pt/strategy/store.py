"""Freeze a day's plan in MySQL (idempotent: a day that is already frozen is never touched again)."""
from __future__ import annotations

import math

from sqlalchemy import insert, select

from pt.db.engine import session_scope
from pt.db.models import DailyCandidate, DayDecision, PaperTrade, Suggestion, TradeEvent
from pt.evaluation.forward import execution_protocol
from pt.strategy.suggest import DayPlan

CAND_FIELDS = ("symbol", "pivot_method", "setup", "base_setup", "side", "kind", "entry_level", "entry", "target",
               "stop", "atr", "open", "qty", "rr")


def _clean(v):
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if hasattr(v, "item"):
        v = v.item()
        return None if isinstance(v, float) and not math.isfinite(v) else v
    return v


def freeze_plan(plan: DayPlan, run_mode: str, version: str, feature_names: list[str]) -> dict:
    with session_scope() as s:
        if s.execute(select(DayDecision.id).where(DayDecision.run_mode == run_mode,
                                                  DayDecision.trade_date == plan.day)).first():
            return {"status": "already_frozen", "day": str(plan.day)}
        if not plan.candidates.empty:
            protocol = execution_protocol()
            feats = [f for f in feature_names if f in plan.candidates.columns and "=" not in f]
            rows = []
            for r in plan.candidates.to_dict("records"):
                fj = {f: _clean(r[f]) for f in feats}
                fj["p_by_bucket"] = r.get("p_by_bucket")
                fj["execution_protocol"] = protocol
                fj["window_from_min"], fj["window_until_min"] = _clean(r["window_from_min"]), _clean(
                    r["window_until_min"])
                rows.append({**{k: _clean(r[k]) for k in CAND_FIELDS}, "run_mode": run_mode, "trade_date": plan.day,
                             "features": fj, "model_version": version, "p": _clean(r["p"]),
                             "ev_net": _clean(r["ev_net"])})
            s.execute(insert(DailyCandidate), rows)
        ids = {(c.symbol, c.pivot_method, c.setup): c.id for c in s.execute(
            select(DailyCandidate).where(DailyCandidate.run_mode == run_mode,
                                         DailyCandidate.trade_date == plan.day)).scalars()}
        for sg in plan.suggestions:
            row = {k: v for k, v in sg.items() if not k.startswith("_")}
            row.update(run_mode=run_mode, candidate_id=ids[sg["_candidate_key"]])
            sid = s.execute(insert(Suggestion).values(**row)).inserted_primary_key[0]
            pid = s.execute(insert(PaperTrade).values(suggestion_id=sid, run_mode=run_mode, trade_date=plan.day,
                                                      symbol=sg["symbol"], status="waiting", qty=sg["qty"])
                            ).inserted_primary_key[0]
            s.execute(insert(TradeEvent).values(paper_trade_id=pid, ts=sg["valid_from"], event="created",
                                                price=sg["entry"]))
        s.add(DayDecision(run_mode=run_mode, trade_date=plan.day, model_version=version, **plan.decision))
    return {"status": plan.decision.get("status"), "day": str(plan.day), "n_suggestions": len(plan.suggestions),
            "n_candidates": int(len(plan.candidates))}
