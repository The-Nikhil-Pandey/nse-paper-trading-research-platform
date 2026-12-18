"""Scheduled daily pipeline (live paper trading). All times Asia/Kolkata.

premarket  ~08:30  ingest data, label any unresolved past days, retrain + promotion gate
open       ~09:22  read today's open, generate + FREEZE suggestions with the promoted model
intraday   every 5 min 09:25-15:35  advance paper trades with the latest completed 5m bars
postmarket ~16:05  ingest the full day, final resolution with costs, label all candidates, mistakes, summary
Every job: skipped on NSE holidays/weekends, idempotent via run_job, alerts on failure.
"""
from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta

import pandas as pd
from sqlalchemy import select

from pt.alerts.notify import send
from pt.calendar.trading import IST, get_calendar, sync_calendar_table
from pt.config import get_settings
from pt.costs.factory import get_cost_calculator
from pt.data.factory import get_provider
from pt.data.ingest import run_ingestion
from pt.data.live import bar_problem, quote_problem, read_snapshot, snapshot_path, today_bars
from pt.db.engine import session_scope
from pt.db.models import PaperTrade, Suggestion
from pt.evaluation.mistakes import log_mistakes
from pt.jobs.replay import MarketData
from pt.jobs.runner import job_lock, run_job
from pt.labeling.resolve import bars_from_df
from pt.paper.broker import label_candidates, pending_counts, update_trades

log = logging.getLogger(__name__)
LIVE = "live"


def _now() -> datetime:
    return datetime.now(IST)


def _skip_if_holiday(day: date) -> dict | None:
    if not get_calendar().is_trading_day(day):
        return {"_status": "skipped", "reason": "not a trading day"}
    return None


def _trade_symbols() -> list[str]:
    return [s.code for s in get_settings().symbols]


# ---------------------------------------------------------------- premarket
def premarket(day: date | None = None, retrain: bool = True) -> dict:
    day = day or _now().date()

    def body():
        if (skip := _skip_if_holiday(day)) is not None:
            return skip
        sync_calendar_table(day - timedelta(days=10), day + timedelta(days=60))
        results = run_ingestion()
        failed = [f"{r.symbol}/{r.interval}" for r in results if r.status == "failed"]
        if failed:
            send("data download failures", ", ".join(failed), "warning")
        caught_up = resolve_pending(day)
        out = {"ingest_failed": failed, "caught_up_days": caught_up["completed"], "recovery": caught_up}
        if retrain:
            from pt.model.lifecycle import retrain_and_gate
            r = retrain_and_gate(day)
            out["retrain"] = r
            if not r["promoted"]:
                send("new model NOT promoted (flagged)", r["reason"], "warning")
        return out
    return run_job("premarket", day, body)


def resolve_pending(today: date) -> dict:
    """Final-resolve any past live day whose trades/candidates are not finished (e.g. a missed postmarket)."""
    with job_lock("recovery", LIVE):
        return _resolve_pending(today)


def _resolve_pending(today: date) -> dict:
    from pt.db.models import CandidateOutcome, DailyCandidate
    with session_scope() as s:
        trades = select(PaperTrade.trade_date, PaperTrade.symbol).where(
            PaperTrade.run_mode == LIVE, PaperTrade.final.is_(False), PaperTrade.trade_date < today)
        candidates = select(DailyCandidate.trade_date, DailyCandidate.symbol).outerjoin(
            CandidateOutcome, CandidateOutcome.candidate_id == DailyCandidate.id).where(
            DailyCandidate.run_mode == LIVE, DailyCandidate.trade_date < today, CandidateOutcome.id.is_(None))
        pending = s.execute(trades.union(candidates)).all()
    days = sorted({r[0] for r in pending})
    result = {"completed": [], "progress": [], "pending": [], "errors": {}, "backlog_days": len(days)}
    if not days:
        return result
    path = snapshot_path("recovery")
    state = read_snapshot(path)
    cursor = int(state.get("cursor", 0)) % len(days)
    limit = max(1, int(get_settings().paper.get("pending_recovery_days_per_run", 20)))
    selected = (days[cursor:] + days[:cursor])[:limit]
    symbols = sorted({r[1] for r in pending if r[0] in selected})
    md = MarketData.load(symbols, allow_missing=True)
    for day in selected:
        try:
            recovered = _finalize_day(day, md)
            bucket = "pending" if recovered.get("incomplete") else "completed"
            result[bucket].append(str(day))
            if recovered["trades_updated"] or recovered["candidates_labeled"]:
                result["progress"].append(str(day))
        except Exception as exc:
            log.exception("recovery failed for %s", day)
            result["errors"][str(day)] = type(exc).__name__
    from pt.data.live import write_snapshot
    write_snapshot(path, {"cursor": (cursor + len(selected)) % len(days)})
    return result


# ---------------------------------------------------------------- open
def _today_open(sym: str, day: date, wait_minutes: int = 15) -> float | None:
    """Official opening price (pre-open auction) from today's daily bar - the same field the model was trained on.
    Falls back to the first 5m bar's open. Retries while the provider catches up."""
    cal, provider, cfg = get_calendar(), get_provider(), get_settings()
    sc = cfg.symbol(sym)
    deadline = time.monotonic() + wait_minutes * 60
    while True:
        now = _now()
        try:
            d1 = provider.get_bars(sc, "1d", cal.session_open(day), cal.session_open(day) + timedelta(hours=1))
            d1 = d1[d1["ts"].dt.tz_convert(IST).dt.date == day]
            if len(d1) and pd.notna(d1.iloc[0]["open"]) and d1.iloc[0]["open"] > 0:
                return float(d1.iloc[0]["open"])
            bars = provider.get_bars(sc, "5m", cal.session_open(day), now + timedelta(minutes=1))
            bars = bars[bars["ts"].dt.tz_convert(IST).dt.date == day]
            if len(bars):
                first = bars.iloc[0]
                if first["ts"].tz_convert(IST).time() == cal.open_t:
                    return float(first["open"])
                log.warning("%s: first bar of %s is %s, not 09:15", sym, day, first["ts"])
                return float(first["open"])
        except Exception as e:
            log.warning("%s open fetch failed: %s", sym, e)
        if time.monotonic() > deadline:
            return None
        time.sleep(60)


def open_job(day: date | None = None, run_mode: str = LIVE) -> dict:
    day = day or _now().date()

    def body():
        if (skip := _skip_if_holiday(day)) is not None:
            return skip
        from pt.model.registry import load_promoted
        from pt.strategy.store import freeze_plan
        from pt.strategy.suggest import plan_day
        cfg, cal, calc = get_settings(), get_calendar(), get_cost_calculator()
        version, model = load_promoted()
        syms = _trade_symbols()
        md = MarketData.load(syms)
        opens = {s: _today_open(s, day) for s in syms}
        missing = [s for s, o in opens.items() if o is None]
        if missing:
            send("opening price unavailable", f"{missing}: no suggestions for these symbols today", "warning")
        plan = plan_day(day, md.daily, opens, md.ctx, model, version, cal, cfg.strategy, calc,
                        vwap_maps=md.vwap_maps())
        res = freeze_plan(plan, run_mode, version, model.features)
        if plan.suggestions:
            body_txt = "\n\n".join(
                f"{s['symbol']} {s['side'].upper()} @ {s['entry']:.2f} | T {s['target']:.2f} | SL {s['stop']:.2f} | "
                f"p {s['probability']:.0%} | net EV Rs {s['net_expected']:.0f} | valid until "
                f"{pd.Timestamp(s['valid_until']).tz_localize('UTC').tz_convert(IST):%H:%M}"
                for s in plan.suggestions)
            send(f"{len(plan.suggestions)} paper suggestion(s) for {day}", body_txt, "info")
        else:
            send(f"no trade today ({day})", plan.decision.get("reason", ""), "info")
        return {**res, "opens": opens, "model_version": version}
    return run_job("open", day, body, run_mode=run_mode)


# ---------------------------------------------------------------- intraday
def _live_bars(day: date):
    cal, provider, cfg = get_calendar(), get_provider(), get_settings()
    cache: dict = {}

    def get(sym: str, d: date):
        if sym not in cache:
            df = provider.get_bars(cfg.symbol(sym), "5m", cal.session_open(d), _now() + timedelta(minutes=1))
            df = df[df["ts"].dt.tz_convert(IST).dt.date == d]
            cache[sym] = (bars_from_df(df, "5m", cal.session_close(d)), "5m")
        return cache[sym]
    return get


def _today_bars(day: date) -> dict[str, pd.DataFrame]:
    """Today's 5m bar dataframes per symbol; falls back to yfinance when the primary
    provider is rate-limited/down (paper tracking tolerates yfinance's ~1 min delay)."""
    out, diagnostics = today_bars(day, _now(), get_calendar(), get_settings().symbols)
    for symbol, frame in out.items():
        frame.attrs["feed"] = diagnostics[symbol]
    log.info("live candle sources: %s", diagnostics)
    return out


def _recent_atr(symbol: str, day: date | None = None) -> float | None:
    from pt.data.ingest import load_bars
    d = load_bars(symbol, "1d")
    if not d.empty:
        d = d[d["ts"].dt.tz_convert(IST).dt.date < (day or _now().date())].tail(16)
    if len(d) < 5:
        return None
    pc = d["close"].shift(1)
    tr = pd.concat([d["high"] - d["low"], (d["high"] - pc).abs(), (d["low"] - pc).abs()], axis=1).max(axis=1)
    return float(tr.tail(14).mean())


def intraday(day: date | None = None) -> dict:
    now = _now()
    day = day or now.date()
    slot = now.strftime("%H%M")

    def body():
        if (skip := _skip_if_holiday(day)) is not None:
            return skip
        cal = get_calendar()
        if day != _now().date() or not cal.session_open(day) <= _now() < cal.session_close(day) + timedelta(minutes=5):
            return {"_status": "skipped", "reason": "outside current market session"}
        dfs = _today_bars(day)
        now = _now()
        dfs = {s: df for s, df in dfs.items() if bar_problem(df, day, now, cal) is None}
        before = _statuses(day)
        cache = {s: (bars_from_df(df, "5m", cal.session_close(day)), "5m") for s, df in dfs.items()}
        res = update_trades(day, LIVE, lambda sym, d: cache.get(sym, ([], "5m")), cal,
                            get_cost_calculator(), final=False, now=now)
        # live scalp scan on the same bars (real-time signals, not the pre-frozen plan)
        cfg = get_settings()
        atrs = {s: _recent_atr(s, day) for s in dfs}
        now = _now()
        quotes = read_snapshot(snapshot_path("quotes"))
        blocked = {}
        scan = {}
        for symbol, frame in dfs.items():
            problem = bar_problem(frame, day, now, cal, min_bars=12)
            if problem is None and cfg.paper.get("require_live_quotes", False):
                problem = quote_problem(quotes, symbol, now)
            if problem:
                blocked[symbol] = problem
            else:
                frame.attrs.setdefault("feed", {}).update(observed_at=now.isoformat(),
                                                          quote=quotes.get("quotes", {}).get(symbol))
                scan[symbol] = frame
        opens = {s: float(df.iloc[0]["open"]) for s, df in scan.items()}
        from pt.strategy.scalp import take_scalps
        created = take_scalps(day, now, scan, atrs, opens, get_cost_calculator(),
                              cfg.strategy["capital_per_trade"], cfg.strategy["max_open_trades"],
                              cfg.strategy["entry_cutoff"])
        for c in created:
            send(f"scalp entry {c['symbol']}: {c['side'].upper()} @ {c['entry']:.2f}",
                 c["setup"], "info")
        if res or created:
            for r in res:
                if before.get(r["paper_trade_id"]) != r["status"]:
                    send(f"{r['symbol']} paper trade: {r['status']}",
                         f"net Rs {r['net']:.0f}" if r["net"] is not None else "", "info")
        return {"updated": len(res), "scalps": created, "scan_blocked": blocked,
                "data_unavailable": sorted(set(_trade_symbols()) - set(dfs)),
                "sources": {s: df.attrs.get("feed") for s, df in dfs.items()}}
    return run_job("intraday", day, body, slot=slot)


def _statuses(day: date) -> dict:
    with session_scope() as s:
        return {p.id: p.status for p in s.execute(select(PaperTrade).where(
            PaperTrade.run_mode == LIVE, PaperTrade.trade_date == day)).scalars()}


# ---------------------------------------------------------------- postmarket
def _finalize_day(day: date, md: MarketData | None = None, run_mode: str = LIVE) -> dict:
    with job_lock(f"resolve-{day.isoformat()}", run_mode):
        return _resolve_day(day, md, run_mode)


def _resolve_day(day: date, md: MarketData | None = None, run_mode: str = LIVE) -> dict:
    cal, calc = get_calendar(), get_cost_calculator()
    md = md or MarketData.load(_trade_symbols(), allow_missing=True)

    def get_bars(symbol, trade_day):
        if run_mode != LIVE:
            return md.get_bars(symbol, trade_day)
        frame = getattr(md, "m5", {}).get(symbol, {}).get(trade_day)
        return (bars_from_df(frame, "5m", cal.session_close(trade_day)), "5m") if frame is not None else ([], "5m")

    tr = update_trades(day, run_mode, get_bars, cal, calc, final=True)
    n = label_candidates(day, run_mode, get_bars, cal, calc)
    m = log_mistakes(day, run_mode)
    pending = pending_counts(day) if run_mode == LIVE else {"pending_trades": 0, "pending_candidates": 0}
    return {"trades_updated": sum(not r.get("data_pending", False) for r in tr), "trades_observed": len(tr),
            "candidates_labeled": n, "mistakes": m, "trades": tr, **pending, "incomplete": any(pending.values())}


def postmarket(day: date | None = None) -> dict:
    day = day or _now().date()

    def body():
        if (skip := _skip_if_holiday(day)) is not None:
            return skip
        results = run_ingestion()
        failed = [f"{r.symbol}/{r.interval}" for r in results if r.status == "failed"]
        r = _finalize_day(day)
        recovery = resolve_pending(day)
        if r.get("incomplete"):
            reason = (f"outcomes pending for {day}: {r['pending_trades']} trades, "
                      f"{r['pending_candidates']} candidates; premarket/postmarket recovery will retry")
            send("paper outcomes awaiting data", reason, "warning")
            return {**{k: v for k, v in r.items() if k != "trades"}, "_status": "failed", "reason": reason,
                    "recovery": recovery, "ingest_failed": failed}
        with session_scope() as s:
            rows = s.execute(select(PaperTrade, Suggestion).join(Suggestion, PaperTrade.suggestion_id == Suggestion.id)
                             .where(PaperTrade.run_mode == LIVE, PaperTrade.trade_date == day)).all()
        lines = [f"{sg.symbol} {sg.side.upper()} {pt.status} net Rs {pt.net or 0:.0f}" for pt, sg in rows]
        total = sum((pt.net or 0) for pt, _ in rows)
        send(f"day summary {day}", ("\n".join(lines) or "no paper trades today") + f"\nTotal net Rs {total:.0f}"
             + (f"\nData failures: {failed}" if failed else ""), "info")
        return {**{k: v for k, v in r.items() if k != "trades"}, "ingest_failed": failed,
                "total_net": total, "recovery": recovery}
    return run_job("postmarket", day, body)
