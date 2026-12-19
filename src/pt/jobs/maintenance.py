"""Backup and health checks."""
from __future__ import annotations

import gzip
import logging
import os
import shutil
import subprocess
import tempfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select

from pt.alerts.notify import send
from pt.calendar.trading import IST, get_calendar
from pt.config import ROOT, get_secrets, get_settings
from pt.data.live import bar_problem, completed_bars, quote_problem, read_snapshot, snapshot_path
from pt.db.engine import session_scope
from pt.db.models import JobRun, PriceBarRaw
from pt.jobs.runner import run_job
from pt.paper.broker import pending_counts

log = logging.getLogger(__name__)


def backup(day: date | None = None, keep_days: int = 14, force: bool = False) -> dict:
    """mysqldump of the project database only, gzipped, rotated. Credentials passed via a 0600 temp file."""
    day = day or datetime.now(IST).date()

    def body():
        s = get_secrets()
        out_dir = Path(get_settings().paper.get("backup_dir", "backups"))
        out_dir = out_dir if out_dir.is_absolute() else ROOT / out_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        exe = shutil.which("mysqldump") or shutil.which("mariadb-dump")
        if not exe:
            raise RuntimeError("mysqldump/mariadb-dump not found on PATH")
        target = out_dir / f"paper_trading_{datetime.now(IST):%Y%m%d_%H%M}.sql.gz"
        fd, cnf = tempfile.mkstemp(suffix=".cnf")
        try:
            with os.fdopen(fd, "w") as f:
                f.write(f"[client]\nuser={s.db_user}\npassword={s.db_pass.get_secret_value()}\n"
                        f"host={s.db_host}\nport={s.db_port}\n")
            os.chmod(cnf, 0o600)
            proc = subprocess.Popen([exe, f"--defaults-extra-file={cnf}", "--single-transaction", "--routines",
                                     "--triggers", "--no-tablespaces", s.db_name], stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE)
            with gzip.open(target, "wb") as gz:
                shutil.copyfileobj(proc.stdout, gz)
            err = proc.stderr.read().decode(errors="replace")
            if proc.wait() != 0:
                target.unlink(missing_ok=True)
                raise RuntimeError(f"dump failed: {err[:500]}")
        finally:
            os.unlink(cnf)
        cutoff = datetime.now() - timedelta(days=keep_days)
        removed = 0
        for p in out_dir.glob("paper_trading_*.sql.gz"):
            if datetime.fromtimestamp(p.stat().st_mtime) < cutoff:
                p.unlink()
                removed += 1
        return {"file": str(target), "bytes": target.stat().st_size, "removed_old": removed}
    return run_job("backup", day, body, force=force)


# expected job cadence: (job name, latest IST time by which today's success is expected)
EXPECTED = [("premarket", "09:15"), ("open", "09:45"), ("postmarket", "17:30")]


def health_report(now: datetime | None = None) -> dict:
    now = (now or datetime.now(IST)).astimezone(IST)
    cal, cfg = get_calendar(), get_settings()
    problems = []
    last_session = cal.last_completed_session(now)
    with session_scope() as s:
        fresh = {}
        for sym in [x.code for x in cfg.symbols]:
            d = s.execute(select(func.max(PriceBarRaw.trade_date)).where(
                PriceBarRaw.symbol == sym, PriceBarRaw.interval == "5m")).scalar()
            fresh[sym] = str(d) if d else None
            if d is None or d < cal.previous_trading_day(last_session):
                problems.append(f"stale 5m data for {sym}: last {d}, expected {last_session}")
        jobs = {}
        for name, by in EXPECTED:
            jr = s.execute(select(JobRun).where(JobRun.job_name == name, JobRun.run_mode == "live")
                           .order_by(JobRun.id.desc())).scalars().first()
            jobs[name] = {"last_status": jr.status if jr else None, "last_run_date": str(jr.run_date) if jr else None,
                          "finished_at_utc": str(jr.finished_at) if jr and jr.finished_at else None}
            due = cal.is_trading_day(now.date()) and now.strftime("%H:%M") > by
            if due and not (jr and jr.run_date == now.date() and jr.status in ("success", "skipped")):
                problems.append(f"job {name} has not succeeded today (due by {by} IST)")
        since = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=1)
        failed = s.execute(select(JobRun).where(JobRun.status == "failed", JobRun.started_at >= since)).scalars().all()
        problems += [f"failed job in last 24h: {j.idempotency_key}" for j in failed]
    backlog = pending_counts(last_session + timedelta(days=1), before=True)
    if any(backlog.values()):
        problems.append(f"completed-session outcomes pending: {backlog['pending_trades']} trades, "
                        f"{backlog['pending_candidates']} candidates; awaiting data/recovery")
    quotes = read_snapshot(snapshot_path("quotes"))
    feed = {s.code: quote_problem(quotes, s.code, now) for s in cfg.symbols}
    if cfg.paper.get("require_live_quotes", False) and cal.market_status(now) == "open":
        problems += [f"live quote unavailable for {symbol}: {reason}" for symbol, reason in feed.items() if reason]
        if now >= cal.session_open(now.date()) + timedelta(minutes=6):
            import pandas as pd
            cached = read_snapshot(snapshot_path("candles")).get("symbols", {})
            for symbol in cfg.symbols:
                try:
                    frame = completed_bars(pd.DataFrame(cached.get(symbol.code, {}).get("bars", [])),
                                           now.date(), now, cal)
                    problem = bar_problem(frame, now.date(), now, cal)
                except (ValueError, TypeError, KeyError, AttributeError):
                    problem = "invalid candle cache"
                if problem:
                    problems.append(f"live candles unavailable for {symbol.code}: {problem}")
    return {"now": now.isoformat(), "market_status": cal.market_status(now), "data_freshness_5m": fresh,
            "live_quote_problems": feed,
            "jobs": jobs, "provider": cfg.data.provider, "cost_calculator": cfg.costs["calculator"],
            "problems": problems, "ok": not problems}


def health_job() -> dict:
    """Alert only when the set of problems changes (new problem or all clear), not every run."""
    import json
    r = health_report()
    log_dir = Path(get_settings().app.log_dir)
    state = (log_dir if log_dir.is_absolute() else ROOT / log_dir) / "health_state.json"
    prev = set(json.loads(state.read_text())) if state.exists() else set()
    cur = set(r["problems"])
    if cur - prev:
        send("health check problems", "\n".join(sorted(cur)), "warning")
    elif prev and not cur:
        send("health: all clear", "", "info")
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps(sorted(cur)))
    return r
