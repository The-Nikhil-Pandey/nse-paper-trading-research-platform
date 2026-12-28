"""Scheduled daily pipeline (live paper trading). All times Asia/Kolkata.

premarket  ~08:30  ingest data, label any unresolved past days, retrain + promotion gate
open       ~09:22  read today's open, generate + FREEZE suggestions with the promoted model
intraday   every 5 min 09:25-15:35  advance paper trades with the latest completed 5m bars
postmarket ~16:05  ingest the full day, final resolution with costs, label all candidates, mistakes, summary
Every job: skipped on NSE holidays/weekends, idempotent via run_job, alerts on failure.
"""
from __future__ import annotations

import logging
import math
import time
from datetime import date, datetime, timedelta
from queue import Empty, Queue
from threading import Event, Thread

import pandas as pd
from sqlalchemy import select

from pt.alerts.notify import send
from pt.calendar.trading import IST, get_calendar, sync_calendar_table
from pt.config import get_settings
from pt.costs.factory import get_cost_calculator
from pt.data.factory import get_provider
from pt.data.ingest import run_ingestion
from pt.data.live import bar_problem, live_providers, quote_problem, read_snapshot, snapshot_path, today_bars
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
def _today_open(sym: str, day: date, provider) -> float | None:
    """Read only the current session's daily open; intraday proxies are not official opening prices."""
    cal, cfg, now = get_calendar(), get_settings(), _now()
    start = cal.session_open(day)
    if now.date() != day or now <= start:
        return None
    d1 = provider.get_bars(cfg.symbol(sym), "1d", start, min(now, start + timedelta(hours=1)))
    if not isinstance(d1, pd.DataFrame) or not {"ts", "open"}.issubset(d1.columns) or d1.empty:
        return None
    stamps = pd.to_datetime(d1["ts"], errors="coerce")
    if stamps.dt.tz is None:
        return None
    rows = d1.loc[stamps.eq(start)]
    if len(rows) != 1:
        return None
    value = rows.iloc[0]["open"]
    if pd.isna(value) or pd.api.types.is_bool_dtype(type(value)):
        return None
    price = float(value)
    return price if math.isfinite(price) and price > 0 else None


def _today_opens(symbols: list[str], day: date, wait_minutes: float = 15, providers: tuple | None = None) -> tuple:
    """One deadline for the batch. The daemon worker performs provider reads, never trading-record writes.
    A stuck SDK cannot hold the CLI job open; late results are discarded and the worker stops after its current read.
    """
    if not math.isfinite(wait_minutes) or not 0 < wait_minutes <= 15:
        raise ValueError("opening fetch budget must be positive and at most 15 minutes")
    started = time.monotonic()
    deadline = started + wait_minutes * 60
    opens = dict.fromkeys(symbols)
    details = {sym: {"observed_attempts": 0, "source": None, "last_problem": "daily open unavailable within budget"}
               for sym in symbols}
    if _now().date() != day:
        for detail in details.values():
            detail["last_problem"] = "not the current session; live opening data cannot be read"
        return opens, {"basis": "current-session provider daily open only; no intraday proxy",
                       "budget_seconds": wait_minutes * 60, "elapsed_seconds": 0.0, "symbols": details,
                       "missing": list(symbols)}
    providers = live_providers() if providers is None else providers
    queue, stop = Queue(), Event()

    def fetch():
        pending = list(opens)
        try:
            while pending and not stop.is_set() and time.monotonic() < deadline:
                for sym in pending[:]:
                    for provider in providers:
                        if stop.is_set() or time.monotonic() >= deadline:
                            return
                        try:
                            price = _today_open(sym, day, provider)
                            problem = None if price is not None else "missing/invalid official daily open"
                        except Exception as exc:
                            price, problem = None, type(exc).__name__
                        if stop.is_set():
                            return
                        queue.put((sym, price, provider.name, problem, _now().isoformat()))
                        if price is not None:
                            pending.remove(sym)
                            break
                if pending:
                    stop.wait(min(60, max(0, deadline - time.monotonic())))
        finally:
            queue.put(None)

    Thread(target=fetch, name="paper-opening-data", daemon=True).start()
    try:
        while any(value is None for value in opens.values()):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                result = queue.get(timeout=remaining)
            except Empty:
                break
            if result is None or time.monotonic() >= deadline:
                break
            sym, price, source, problem, observed = result
            details[sym]["observed_attempts"] += 1
            details[sym]["last_problem"] = problem
            if price is not None:
                opens[sym] = price
                details[sym].update(source=source, observed_at=observed)
    finally:
        stop.set()
    return opens, {"basis": "current-session provider daily open only; no intraday proxy",
                   "budget_seconds": wait_minutes * 60, "elapsed_seconds": time.monotonic() - started,
                   "symbols": details, "missing": [sym for sym, value in opens.items() if value is None]}


def _stored_opens(symbols: list[str], day: date) -> tuple:
    """Non-live dry runs/backtests: the stored official daily bar's open for that past session (never 5m)."""
    from pt.data.ingest import load_bars
    opens, details = {}, {}
    for sym in symbols:
        price, problem = None, "stored daily open missing/invalid"
        try:
            d1 = load_bars(sym, "1d")
            rows = d1.loc[d1["ts"].dt.tz_convert(IST).dt.date == day, "open"] if not d1.empty else d1
            value = float(rows.iloc[0]) if len(rows) == 1 else math.nan
            if math.isfinite(value) and value > 0:
                price, problem = value, None
        except (KeyError, ValueError, TypeError) as exc:
            problem = type(exc).__name__
        opens[sym] = price
        details[sym] = {"source": "stored daily bar" if price is not None else None, "last_problem": problem}
    return opens, {"basis": "stored official daily open (non-live run)", "symbols": details,
                   "missing": [sym for sym, value in opens.items() if value is None]}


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
        opens, opening_data = _today_opens(syms, day) if run_mode == LIVE else _stored_opens(syms, day)
        missing = opening_data["missing"]
        if missing and run_mode == LIVE:
            send("opening price unavailable", f"{missing}: no suggestions for these symbols today", "warning")
        status = {"_status": "failed" if missing else "success", "opens": opens,
                  "opening_data": opening_data, "model_version": version}
        if missing:
            status["reason"] = "official daily opening data unavailable for some symbols"
        available = [s for s in syms if opens[s] is not None]
        if not available:
            return status
        md = MarketData.load(available)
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
        return {**res, **status}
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
        from pt.strategy.scalp import day_bias, take_scalps
        scalp_diag: dict = {}
        created = take_scalps(day, now, scan, atrs, opens, get_cost_calculator(),
                              cfg.strategy["capital_per_trade"], cfg.strategy["max_open_trades"],
                              cfg.strategy["entry_cutoff"], diag_out=scalp_diag,
                              bias=day_bias(scan, opens))
        for c in created:
            send(f"scalp entry {c['symbol']}: {c['side'].upper()} @ {c['entry']:.2f}",
                 c["setup"], "info")
        if res or created:
            for r in res:
                if before.get(r["paper_trade_id"]) != r["status"]:
                    send(f"{r['symbol']} paper trade: {r['status']}",
                         f"net Rs {r['net']:.0f}" if r["net"] is not None else "", "info")
        return {"updated": len(res), "scalps": created, "scan_blocked": blocked,
                "scalp_scan": scalp_diag,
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
