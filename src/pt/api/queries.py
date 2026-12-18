"""Read-only queries behind the dashboard. Every function takes run_mode ('live' default, or 'replay')."""
from __future__ import annotations

import io
import json
import math
from datetime import date, datetime

import numpy as np
import pandas as pd
from sqlalchemy import func, select

from pt.calendar.trading import IST, UTC, get_calendar
from pt.config import get_settings
from pt.costs.factory import get_cost_rates
from pt.db.engine import session_scope
from pt.db.models import (
    CandidateOutcome,
    DailyCandidate,
    DayDecision,
    JobRun,
    Mistake,
    ModelVersion,
    PaperTrade,
    Suggestion,
)
from pt.evaluation.forward import forward_cohorts
from pt.evaluation.metrics import calibration_table, trading_metrics, wilson_ci

FILLED = ("target_hit", "stop_hit", "time_exit")


def ttl_cache(seconds: int):
    """Tiny per-process TTL cache for read-only dashboard queries (data changes at most every few minutes)."""
    import functools
    import threading
    import time as _t

    def deco(fn):
        store: dict = {}
        lock = threading.Lock()

        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            key = (args, tuple(sorted(kwargs.items())))
            now = _t.monotonic()
            with lock:
                hit = store.get(key)
                if hit and now - hit[0] < seconds:
                    return hit[1]
            val = fn(*args, **kwargs)
            with lock:
                store[key] = (now, val)
                if len(store) > 256:
                    store.pop(next(iter(store)))
            return val
        wrapper.cache_clear = store.clear
        return wrapper
    return deco


def clean(o):
    """Make any structure JSON-safe (NaN/inf -> None, numpy -> python, dates -> iso)."""
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating, float)):
        f = float(o)
        return None if math.isnan(f) or math.isinf(f) else f
    if isinstance(o, (datetime, date, pd.Timestamp)):
        return o.isoformat()
    if isinstance(o, pd.Interval):
        return f"{o.left:.1f}-{o.right:.1f}"
    return o


def _ist(dt: datetime | None) -> str | None:
    return dt.replace(tzinfo=UTC).astimezone(IST).isoformat() if dt else None


# ------------------------------------------------------------------ trades
def timing_status(run_mode: str, entry: datetime | None, frozen: datetime | None) -> str:
    if run_mode != "live":
        return "replay"
    if entry is None:
        return "not_entered"
    if frozen is None:
        return "unknown"
    return "pre_creation" if entry < frozen else "timing_eligible"


def timing_eligible(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    return df[df["timing_status"].isin(("timing_eligible", "replay"))]


def strategy_engine(version: str | None) -> str:
    if not isinstance(version, str) or not version:
        return "unknown"
    return "scalp_heuristic" if version.startswith("scalp-live-") else "daily_ml"


def execution_view(pt, side: str) -> dict:
    breakdown = getattr(pt, "cost_breakdown", None) or {}
    execution = breakdown.get("execution", {})
    protocol = execution.get("protocol") or {}
    legs = breakdown.get("legs", [])
    entry = legs[0]["price"] if len(legs) == 2 else pt.entry_price
    exit_price = legs[1]["price"] if len(legs) == 2 else pt.exit_price
    error = None
    if all(x is not None for x in (entry, exit_price, pt.net, pt.costs)):
        error = (1 if side == "buy" else -1) * (exit_price - entry) * pt.qty - pt.costs - pt.net
    return {"protocol_id": protocol.get("id"), "policy_hash": protocol.get("hash"),
            "protocol_verified": execution.get("protocol_verified") is True,
            "fill_model": execution.get("fill_model", "legacy/unversioned"),
            "cost_version": execution.get("cost_version"), "slippage_cost": execution.get("slippage_cost"),
            "accounting_entry_price": entry, "accounting_exit_price": exit_price,
            "pnl_reconciliation_error": error}


@ttl_cache(30)
def trades_df(run_mode: str = "live") -> pd.DataFrame:
    with session_scope() as s:
        rows = s.execute(select(PaperTrade, Suggestion).join(Suggestion, PaperTrade.suggestion_id == Suggestion.id)
                         .where(PaperTrade.run_mode == run_mode).order_by(PaperTrade.trade_date)).all()
    return pd.DataFrame([{
        "id": pt.id, "trade_date": pt.trade_date, "symbol": sg.symbol, "side": sg.side, "setup": sg.setup,
        "pivot_method": sg.pivot_method, "entry": sg.entry, "target": sg.target, "stop": sg.stop, "rr": sg.rr,
        "qty": pt.qty, "suggested_qty": sg.qty, "probability": sg.probability, "confidence": sg.confidence,
        "net_expected": sg.net_expected,
        "status": pt.status, "final": pt.final, "entry_price": pt.entry_price, "exit_price": pt.exit_price,
        "entry_time": _ist(pt.entry_ts), "exit_time": _ist(pt.exit_ts), "gross": pt.gross, "costs": pt.costs,
        "net": pt.net, "ambiguous": pt.ambiguous, "resolution": pt.resolution, "reason": sg.reason,
        "valid_from": _ist(sg.valid_from), "valid_until": _ist(sg.valid_until), "model_version": sg.model_version,
        "frozen_at": _ist(sg.frozen_at), "engine": strategy_engine(sg.model_version),
        "probability_basis": "assumed_heuristic" if strategy_engine(sg.model_version) == "scalp_heuristic"
                             else "model_prediction",
        **execution_view(pt, sg.side),
        "timing_status": timing_status(run_mode, pt.entry_ts, sg.frozen_at),
        "win": int(pt.status == "target_hit")} for pt, sg in rows])


def trades(run_mode: str, start: date | None = None, end: date | None = None, symbol: str | None = None,
           side: str | None = None, outcome: str | None = None) -> list[dict]:
    df = trades_df(run_mode)
    if df.empty:
        return []
    if start:
        df = df[df["trade_date"] >= start]
    if end:
        df = df[df["trade_date"] <= end]
    if symbol:
        df = df[df["symbol"] == symbol]
    if side:
        df = df[df["side"] == side]
    if outcome:
        df = df[df["status"] == outcome]
    return clean(df.sort_values(["trade_date", "id"], ascending=False).to_dict("records"))


def trades_csv(run_mode: str, **filters) -> str:
    buf = io.StringIO()
    pd.DataFrame(trades(run_mode, **filters)).to_csv(buf, index=False)
    return buf.getvalue()


# ------------------------------------------------------------------ performance
def execution_report(recorded: pd.DataFrame, filled: pd.DataFrame) -> dict:
    def with_engine(frame):
        if "engine" in frame:
            return frame
        versions = frame.get("model_version", pd.Series(index=frame.index, dtype=object))
        return frame.assign(engine=versions.map(strategy_engine))

    recorded, filled = with_engine(recorded), with_engine(filled)
    engines = []
    for engine in sorted({"daily_ml", "scalp_heuristic"} | set(recorded["engine"])):
        group, all_rows = filled[filled["engine"] == engine], recorded[recorded["engine"] == engine]
        engines.append({"engine": engine, "metrics": trading_metrics(group),
                        "recorded_trades": len(all_rows), "excluded_trades": len(all_rows) - len(group),
                        "recorded_net": float(all_rows["net"].sum()) if len(all_rows) else 0})
    cohorts = []
    if len(filled):
        models = filled.get("fill_model", pd.Series("legacy/unversioned", index=filled.index))
        resolution = filled.get("resolution", pd.Series("unknown", index=filled.index))
        cohorts = filled.assign(fill_model=models, resolution=resolution).groupby(["fill_model", "resolution"]).agg(
            trades=("net", "size"), gross=("gross", "sum"), costs=("costs", "sum"), net=("net", "sum"),
            ambiguous=("ambiguous", "sum")).reset_index().to_dict("records")
    columns = ["qty", "accounting_entry_price", "accounting_exit_price"]
    covered = filled.dropna(subset=columns) if all(c in filled for c in columns) else filled.iloc[:0]
    stress = []
    if len(covered):
        turnover = (covered["qty"] * (covered[columns[1]].abs() + covered[columns[2]].abs())).sum()
        for bps in (1, 3, 5):
            drag = float(turnover * bps / 10000)
            stress.append({"extra_bps_per_leg": bps, "additional_drag": drag,
                           "net": float(covered["net"].sum()) - drag})
    rates = get_cost_rates()
    return {"by_engine": engines, "by_fill_model": cohorts,
            "execution_stress": {"covered_trades": len(covered), "excluded_trades": len(filled) - len(covered),
                                 "scenarios": stress,
                                 "basis": "Additional drag on both legs; fees unchanged; not a fill forecast"},
            "cost_model": {"version": str(rates["version"]), "verification": rates.get("verification"),
                           "limitations": "OHLC fills assume liquidity, no queue/partial fills; slippage is assumed"}}


def performance(run_mode: str = "live") -> dict:
    df = trades_df(run_mode)
    recorded = df[df["status"].isin(FILLED)] if len(df) else df
    filled = timing_eligible(recorded)
    excluded = recorded.loc[~recorded.index.isin(filled.index)]
    integrity = {"recorded_trades": len(recorded), "recorded_net": float(recorded["net"].sum()) if len(recorded) else 0,
                 "excluded_trades": len(excluded), "excluded_net": float(excluded["net"].sum()) if len(excluded) else 0,
                 "eligible_trades": len(filled), "basis": "timing-eligible only; not proof of executable returns"}
    if len(filled):
        filled = filled.sort_values([c for c in ("trade_date", "exit_time", "id") if c in filled])
    execution = execution_report(recorded, filled)
    if filled.empty:
        return clean({"metrics": {"trades": 0}, "integrity": integrity, **execution,
                      "equity": [], "daily": [], "weekly": [], "monthly": [], "by_symbol": [], "by_setup": []})
    daily = filled.groupby("trade_date").agg(net=("net", "sum"), costs=("costs", "sum"), trades=("net", "size"),
                                             wins=("win", "sum")).reset_index()
    daily["equity"] = daily["net"].cumsum()
    daily["drawdown"] = daily["equity"] - daily["equity"].cummax().clip(lower=0)
    wk = filled.assign(week=pd.to_datetime(filled["trade_date"]).dt.to_period("W-FRI").dt.start_time.dt.date)
    weekly = wk.groupby("week").agg(net=("net", "sum"), trades=("net", "size"), wins=("win", "sum")).reset_index()
    mo = filled.assign(month=pd.to_datetime(filled["trade_date"]).dt.to_period("M").dt.start_time.dt.date)
    monthly = mo.groupby("month").agg(net=("net", "sum"), trades=("net", "size"), wins=("win", "sum")).reset_index()
    by = lambda c: (filled.groupby(c).agg(trades=("net", "size"), win_rate=("win", "mean"), net=("net", "sum"))  # noqa: E731
                    .reset_index().to_dict("records"))
    filled = filled.assign(breakeven_p=np.nan)
    return clean({"metrics": trading_metrics(filled.drop(columns=["breakeven_p"])), "integrity": integrity, **execution,
                  "equity": daily.to_dict("records"),
                  "daily": daily[["trade_date", "net", "trades"]].to_dict("records"),
                  "weekly": weekly.to_dict("records"), "monthly": monthly.to_dict("records"),
                  "by_symbol": by("symbol"),
                  "by_setup": by(filled["setup"].str.split("|").str[0].rename("setup"))})


# ------------------------------------------------------------------ calibration / accuracy
def _p_at_entry(c, o):
    from pt.jobs.replay import p_at_entry
    return p_at_entry(c, o)


@ttl_cache(120)
def candidates_outcomes(run_mode: str) -> pd.DataFrame:
    with session_scope() as s:
        rows = s.execute(select(DailyCandidate, CandidateOutcome).join(
            CandidateOutcome, CandidateOutcome.candidate_id == DailyCandidate.id).where(
            DailyCandidate.run_mode == run_mode, CandidateOutcome.triggered.is_(True))).all()
    return pd.DataFrame([{"trade_date": c.trade_date, "symbol": c.symbol, "p": _p_at_entry(c, o), "win": int(o.win),
                          "net": o.net, "engine": strategy_engine(c.model_version)} for c, o in rows])


@ttl_cache(120)
def calibration(run_mode: str = "live") -> dict:
    cands = candidates_outcomes(run_mode)
    tr = trades_df(run_mode)
    filled = timing_eligible(tr[tr["status"].isin(FILLED)]) if len(tr) else tr
    heuristic_candidates = int((cands["engine"] == "scalp_heuristic").sum()) if len(cands) else 0
    heuristic_trades = int((filled["engine"] == "scalp_heuristic").sum()) if len(filled) else 0
    if len(cands):
        cands = cands[cands["engine"] == "daily_ml"].dropna(subset=["p"])
    if len(filled):
        filled = filled[filled["engine"] == "daily_ml"]
    out = {"candidates": [], "suggestions": [], "over_time": [], "n_candidates": int(len(cands)),
           "n_trades": int(len(filled)), "heuristic_candidates_excluded": heuristic_candidates,
           "heuristic_trades_excluded": heuristic_trades, "basis": "daily ML only; heuristic probabilities excluded"}
    if len(cands):
        out["candidates"] = calibration_table(cands["win"].values, cands["p"].values).to_dict("records")
        out["ece"] = float(np.average(np.abs(np.array([r["predicted"] - r["actual"] for r in out["candidates"]])),
                                      weights=[r["n"] for r in out["candidates"]]))
        w = cands.assign(week=pd.to_datetime(cands["trade_date"]).dt.to_period("W-FRI").dt.start_time.dt.date)
        rows = []
        for wk, g in w.groupby("week"):
            lo, hi = wilson_ci(int(g["win"].sum()), len(g))
            rows.append({"week": wk, "n": len(g), "avg_predicted": g["p"].mean(), "actual": g["win"].mean(),
                         "ci_low": lo, "ci_high": hi,
                         "brier": float(((g["p"] - g["win"]) ** 2).mean())})
        out["over_time"] = rows
    if len(filled):
        out["suggestions"] = calibration_table(filled["win"].values, filled["probability"].values, bins=5).to_dict(
            "records")
    return clean(out)


# ------------------------------------------------------------------ mistakes
@ttl_cache(120)
def mistakes(run_mode: str = "live") -> dict:
    from pt.evaluation.mistakes import candidate_patterns
    pat = candidate_patterns(run_mode, min_n=20)
    with session_scope() as s:
        ms = s.execute(select(Mistake).where(Mistake.run_mode == run_mode).order_by(Mistake.net)).scalars().all()
    rows = [{"trade_date": m.trade_date, "symbol": m.symbol, "setup": m.setup, "predicted_p": m.predicted_p,
             "outcome": m.outcome, "net": m.net, "tags": m.tags, "explanation": m.explanation,
             "context": m.context} for m in ms]
    tag_counts = pd.Series([t for r in rows for t in r["tags"]]).value_counts().to_dict() if rows else {}
    return clean({"patterns": pat.to_dict("records") if len(pat) else [], "biggest_losers": rows[:15],
                  "all": rows, "tag_counts": tag_counts})


# ------------------------------------------------------------------ models / health / overview
@ttl_cache(30)
def models() -> list[dict]:
    with session_scope() as s:
        rows = s.execute(select(ModelVersion.version, ModelVersion.created_at, ModelVersion.variant,
                                ModelVersion.algo, ModelVersion.train_from, ModelVersion.train_to,
                                ModelVersion.n_train, ModelVersion.metrics, ModelVersion.status,
                                ModelVersion.status_reason, ModelVersion.promoted_at)
                         .order_by(ModelVersion.id.desc()).limit(200)).all()
    return clean([dict(r._mapping) for r in rows])


@ttl_cache(30)
def health() -> dict:
    from pt.jobs.maintenance import health_report
    r = health_report()
    with session_scope() as s:
        jobs = s.execute(select(JobRun).where(JobRun.run_mode == "live").order_by(JobRun.id.desc()).limit(40)
                         ).scalars().all()
    r["recent_jobs"] = [{"job": j.job_name, "date": j.run_date, "status": j.status, "attempts": j.attempts,
                         "started": _ist(j.started_at), "finished": _ist(j.finished_at),
                         "error": (j.error or "").split("\n")[0][:300]} for j in jobs]
    return clean(r)


def suggestions_for(run_mode: str, day: date) -> list[dict]:
    df = trades_df(run_mode)
    return clean(df[df["trade_date"] == day].to_dict("records")) if len(df) else []


def latest_day(run_mode: str) -> date | None:
    with session_scope() as s:
        return s.execute(select(func.max(DayDecision.trade_date)).where(DayDecision.run_mode == run_mode)).scalar()


def overview(run_mode: str = "live") -> dict:
    cal, cfg = get_calendar(), get_settings()
    now = datetime.now(IST)
    day = now.date() if run_mode == "live" else (latest_day(run_mode) or now.date())
    with session_scope() as s:
        dd = s.execute(select(DayDecision).where(DayDecision.run_mode == run_mode, DayDecision.trade_date == day)
                       ).scalar_one_or_none()
        mv = s.execute(select(ModelVersion.version, ModelVersion.train_to, ModelVersion.metrics)
                       .where(ModelVersion.status == "promoted").order_by(ModelVersion.id.desc())).first()
        n_days = s.execute(select(func.count()).select_from(DayDecision).where(DayDecision.run_mode == run_mode)
                           ).scalar()
    perf = performance(run_mode)
    m = perf["metrics"]
    suggs = suggestions_for(run_mode, day)
    daily = pd.DataFrame(perf["daily"])
    week_start, month_start = day.fromisocalendar(*day.isocalendar()[:2], 1), day.replace(day=1)

    def _sum_since(d0: date) -> float:
        return float(daily.loc[pd.to_datetime(daily["trade_date"]).dt.date >= d0, "net"].sum()) if len(daily) else 0.0

    ml_probabilities = [x["probability"] for x in suggs
                        if x.get("engine") == "daily_ml" and x.get("probability") is not None]
    filled_today = [x for x in suggs if x["status"] in FILLED
                    and x["timing_status"] in ("timing_eligible", "replay")]
    return clean({
        "now": now, "day": day, "market_status": cal.market_status(now) if run_mode == "live" else "replay",
        "next_session": cal.next_trading_day(now.date()) if not cal.is_trading_day(now.date()) else now.date(),
        "period_pnl": {"today": _sum_since(day), "week": _sum_since(week_start), "month": _sum_since(month_start)},
        "today": {"trades": len(filled_today), "wins": sum(x["win"] for x in filled_today),
                  "open": sum(x["status"] in ("entered", "waiting") for x in suggs),
                  "avg_confidence": float(np.mean(ml_probabilities)) if ml_probabilities else None},
        "model": {"version": mv.version, "train_to": mv.train_to,
                  "val_auc": (mv.metrics or {}).get("validation", {}).get("auc")} if mv else None,
        "decision": {"status": dd.status, "reason": dd.reason, "n_candidates": dd.n_candidates,
                     "best_p": dd.best_p} if dd else None,
        "suggestions": suggs,
        "integrity": perf["integrity"],
        "cum_net": m.get("total_net", 0), "trades": m.get("trades", 0), "win_rate": m.get("win_rate"),
        "win_rate_ci95": m.get("win_rate_ci95"), "profit_factor": m.get("profit_factor"),
        "avg_net": m.get("avg_net"), "days_tracked": n_days, "equity": perf["equity"][-60:],
        "thresholds": {"min_probability": cfg.strategy["min_probability"],
                       "min_net_expected_profit": cfg.strategy["min_net_expected_profit"]},
    })


# ------------------------------------------------------------------ charts
@ttl_cache(300)
def _daily_cached(symbol: str) -> pd.DataFrame:
    from pt.data.daily import build_daily
    from pt.data.ingest import load_bars
    return build_daily(load_bars(symbol, "1d"), {}, get_calendar())


@ttl_cache(60)
def chart(symbol: str, day: date | None, run_mode: str = "live", days: int = 120) -> dict:
    from pt.data.ingest import load_bars_day
    from pt.features.pivots import LEVELS, pivot_table
    daily = _daily_cached(symbol)
    day = day or daily.index.max()
    m5, m60 = load_bars_day(symbol, "5m", day), load_bars_day(symbol, "60m", day)
    hist = daily[daily.index <= day].tail(days)
    candles = [{"time": d.isoformat(), "open": r.open, "high": r.high, "low": r.low, "close": r.close}
               for d, r in hist.iterrows()]
    pivots = {}
    full = daily[daily.index <= day]
    if day not in full.index:   # day has no bar yet (e.g. live before close): pivots from the last session
        full = pd.concat([full, pd.DataFrame({"open": [np.nan], "high": [np.nan], "low": [np.nan],
                                              "close": [np.nan], "adj_close": [np.nan], "volume": [np.nan],
                                              "source": ["open_only"]}, index=[day])])
    for method in get_settings().strategy["pivot_methods"]:
        pt_ = pivot_table(full, method)
        if day in pt_.index:
            pivots[method] = {lv: float(pt_.at[day, lv]) for lv in LEVELS}
    intraday = []
    bars = m5[m5["ts"].dt.tz_convert(IST).dt.date == day]
    if bars.empty:
        bars = m60[m60["ts"].dt.tz_convert(IST).dt.date == day]
    for r in bars.itertuples():
        t = int(r.ts.tz_convert(IST).tz_localize(None).timestamp())   # IST wall-clock as epoch for the chart axis
        intraday.append({"time": t, "open": r.open, "high": r.high, "low": r.low, "close": r.close})
    tr = trades_df(run_mode)
    sugg = tr[(tr["trade_date"] == day) & (tr["symbol"] == symbol)] if len(tr) else tr
    return clean({"symbol": symbol, "day": day, "candles": candles, "intraday": intraday, "pivots": pivots,
                  "trades": sugg.to_dict("records") if len(sugg) else []})


# ------------------------------------------------------------------ readiness
@ttl_cache(60)
def forward_evaluation(run_mode: str = "live") -> dict:
    tr = trades_df(run_mode)
    filled = tr[tr["status"].isin(FILLED)] if len(tr) else tr
    if run_mode != "live" or filled.empty:
        return clean(forward_cohorts(filled, {}, run_mode))
    with session_scope() as s:
        models = {r.version: {"train_to": r.train_to, "promoted_at": r.promoted_at,
                               "active": r.status == "promoted"} for r in s.execute(select(
            ModelVersion.version, ModelVersion.train_to, ModelVersion.promoted_at, ModelVersion.status))}
        pending = {r[0] for r in s.execute(select(DailyCandidate.trade_date).outerjoin(
            CandidateOutcome, CandidateOutcome.candidate_id == DailyCandidate.id).where(
            DailyCandidate.run_mode == "live", CandidateOutcome.id.is_(None)).distinct())}
    pending |= set(tr.loc[~tr["final"], "trade_date"])
    return clean(forward_cohorts(filled, models, run_mode, blocked_dates=pending))


def readiness(run_mode: str = "live") -> dict:
    rc = get_settings().model.get("readiness", {})
    report = forward_evaluation(run_mode)
    items = []

    def add(key, label, ok, value, requirement, explain, insufficient=False):
        items.append({"key": key, "label": label, "status": "insufficient" if insufficient else
                      ("pass" if ok else "fail"), "value": value, "requirement": requirement, "explain": explain})

    min_n, min_days = rc.get("min_trades", 100), rc.get("min_trading_days", 20)
    for engine in ("daily_ml", "scalp_heuristic"):
        cohorts = [c for c in report["cohorts"] if c["engine"] == engine and c["current"]]
        enough = len(cohorts) == 1 and cohorts[0]["evidence"]["n"] >= min_n
        evidence = cohorts[0]["evidence"] if len(cohorts) == 1 else {}
        enough = enough and evidence.get("days", 0) >= min_days
        add(engine + "_sample", engine + " current-cohort sample", enough,
            f"{evidence.get('n', 0)} trades / {evidence.get('days', 0)} sessions",
            f">= {min_n} trades and {min_days} sessions", "No pooling across models, strategies or cost protocols.",
            insufficient=not enough)
        low = evidence.get("avg_net_ci95", [None])[0]
        stress, drawdown = evidence.get("stressed_net"), evidence.get("max_drawdown")
        positive = low is not None and low > 0 and stress is not None and stress > 0
        add(engine + "_expectancy", engine + " cost-aware paper evidence", positive,
            f"CI low Rs {low:.2f}; stressed net Rs {stress:.2f}" if low is not None and stress is not None else "-",
            "daily-cluster CI low > 0; extra 3 bps/leg net > 0",
            "Exploratory, not a guarantee: day clustering does not eliminate regime dependence or multiple testing.",
            insufficient=not enough)
        add(engine + "_drawdown", engine + " drawdown", drawdown is not None and -drawdown <= rc["max_drawdown_rs"],
            f"Rs {-drawdown:.0f}" if drawdown is not None else "-", f"<= Rs {rc['max_drawdown_rs']}",
            "Includes the first loss against a zero starting balance.", insufficient=not enough)
        if engine == "daily_ml":
            ece = cohorts[0]["ece"] if len(cohorts) == 1 else None
            add("calibration", "Current daily ML forward calibration", ece is not None and ece <= rc["max_ece"],
                f"{ece:.3f}" if ece is not None else "-", f"ECE <= {rc['max_ece']}",
                "Frozen predictions on this cohort only; historical candidates and heuristic 55% excluded.",
                insufficient=not enough)
    h = health() if run_mode == "live" else {"problems": ["Replay is not forward evidence"]}
    add("ops", "System healthy with no unresolved backlog", not h["problems"], len(h["problems"]), "no open problems",
        "; ".join(h["problems"])[:300] or "No reported operational problems.")
    paper_evidence = all(i["status"] == "pass" for i in items)
    add("execution", "Executable-fill validation", False, "unvalidated", "observed execution evidence",
        report["limitations"])
    return clean({"ready": False, "reliable": False, "paper_evidence_sufficient": paper_evidence,
                  "items": items, "n_trades": report["eligible_trades"], "p_value": None, "forward": report,
                  "message": "Paper research only. Forward cohort evidence is separate from executable profitability; "
                             "real execution remains disabled."})


def dumps(o) -> str:
    return json.dumps(clean(o))
