"""Command-line entry point: `pt <group> <command>`."""
from __future__ import annotations

import logging
from datetime import date

import typer

from pt.logging_setup import setup_logging

app = typer.Typer(no_args_is_help=True, add_completion=False)
db_app = typer.Typer(no_args_is_help=True, help="Database setup and migrations")
data_app = typer.Typer(no_args_is_help=True, help="Market data download and validation")
app.add_typer(db_app, name="db")
app.add_typer(data_app, name="data")

log = logging.getLogger("pt.cli")


@app.callback()
def _main() -> None:
    from pt.safety import assert_paper_only
    setup_logging()
    assert_paper_only()


@db_app.command("bootstrap")
def db_bootstrap(app_host: str = typer.Option("%", help="Host part of the app user, e.g. your public IP")) -> None:
    """Create the project database and limited app user (idempotent, uses DB_ADMIN_* once)."""
    from pt.db.bootstrap import bootstrap
    bootstrap(app_host)


@db_app.command("upgrade")
def db_upgrade(revision: str = "head") -> None:
    """Apply Alembic migrations."""
    from alembic import command

    from pt.db.migrate import alembic_config
    command.upgrade(alembic_config(), revision)


@db_app.command("check")
def db_check() -> None:
    """Verify the app user can connect and list project tables."""
    from sqlalchemy import inspect

    from pt.db.engine import get_engine
    tables = inspect(get_engine()).get_table_names()
    typer.echo(f"connected OK; {len(tables)} tables: {', '.join(sorted(tables))}")


@data_app.command("calendar")
def data_calendar(start: str = "2019-01-01", end: str | None = None) -> None:
    """Populate the trading_calendar table (idempotent)."""
    from pt.calendar.trading import sync_calendar_table
    n = sync_calendar_table(date.fromisoformat(start), date.fromisoformat(end) if end else None)
    typer.echo(f"calendar rows upserted: {n}")


@data_app.command("download")
def data_download(
    symbol: list[str] = typer.Option(None, help="Symbol code(s); default all from config"),
    interval: list[str] = typer.Option(None, help="Interval(s) e.g. 1d 60m 5m; default all from config"),
) -> None:
    """Download OHLCV from the configured provider, validate, and append to MySQL."""
    from pt.data.ingest import run_ingestion
    results = run_ingestion(symbols=symbol or None, intervals=interval or None)
    for r in results:
        typer.echo(f"{r.symbol:9s} {r.interval:4s} status={r.status:8s} fetched={r.rows_fetched:6d} "
                   f"new={r.rows_inserted:6d} unchanged={r.rows_unchanged:6d} revised={r.rows_revised:4d} "
                   f"issues={r.issues}")
    if any(r.status == "failed" for r in results):
        raise typer.Exit(1)


@data_app.command("validate")
def data_validate(symbol: list[str] = typer.Option(None), interval: list[str] = typer.Option(None)) -> None:
    """Re-run validation on the stored current bars and print a summary."""
    from pt.data.ingest import revalidate_stored
    for line in revalidate_stored(symbols=symbol or None, intervals=interval or None):
        typer.echo(line)


model_app = typer.Typer(no_args_is_help=True, help="Dataset, experiments and model versions")
app.add_typer(model_app, name="model")


@model_app.command("experiment")
def model_experiment(holdout: bool = typer.Option(False, help="Also evaluate the untouched final 6 months")) -> None:
    """Walk-forward model selection on the development period (and optionally the one-time holdout)."""
    import os

    from pt.model.dataset import build_dataset
    from pt.model.experiment import dump, run
    os.makedirs("reports", exist_ok=True)
    out = run(build_dataset(), evaluate_holdout=holdout)
    path = "reports/phase2_metrics.json" if holdout else "reports/dev_metrics.json"
    dump(out["report"], path)
    typer.echo(f"selected variant: {out['report']['selected_variant']}; report: {path}")


@model_app.command("train")
def model_train(promote: bool = typer.Option(False), reason: str = typer.Option("manual training")) -> None:
    """Train a model with the production configuration (config model.production) on ALL labeled data and
    store it as a new version."""
    import json

    from pt.config import get_settings
    from pt.model.dataset import build_dataset
    from pt.model.production import train_production
    from pt.model.registry import save_version
    cfg = get_settings()
    m = train_production(build_dataset())
    metrics = {}
    try:
        with open("reports/phase3_improvements.json", encoding="utf-8") as f:
            r = json.load(f)
        acc = r["accepted"]["name"]
        metrics = {"dev_walk_forward": r["steps"][acc]["classification"], "ladder_step": acc}
    except FileNotFoundError:
        pass
    ver = save_version(m, "production", metrics, {"strategy": cfg.strategy, "model": cfg.model}, promote, reason)
    typer.echo(f"saved {ver} (promoted={promote}) trained {m.train_range[0]}..{m.train_range[1]} n={m.n_train}")


job_app = typer.Typer(no_args_is_help=True, help="Scheduled jobs (run by systemd timers on the VPS)")
app.add_typer(job_app, name="job")


def _day(d: str | None):
    return date.fromisoformat(d) if d else None


def _echo(r) -> None:
    import json
    typer.echo(json.dumps(r, indent=1, default=str)[:4000])


@job_app.command("premarket")
def job_premarket(day: str = typer.Option(None), no_retrain: bool = typer.Option(False)) -> None:
    """~08:30: ingest data, catch up unresolved days, retrain + promotion gate."""
    from pt.jobs.daily import premarket
    _echo(premarket(_day(day), retrain=not no_retrain))


@job_app.command("open")
def job_open(day: str = typer.Option(None)) -> None:
    """~09:22: read today's open and freeze today's suggestions."""
    from pt.jobs.daily import open_job
    _echo(open_job(_day(day)))


@job_app.command("feed")
def job_feed() -> None:
    from pt.jobs.feed import run_feed
    run_feed()


@job_app.command("fno-feed")
def job_fno_feed() -> None:
    from pt.fno.feed import run_fno_feed
    run_fno_feed()


@job_app.command("fno-scan")
def job_fno_scan() -> None:
    """Every minute in market hours: F&O scalp signals from tick candles."""
    from pt.fno.jobs import scan
    _echo(scan())


@job_app.command("fno-learn")
def job_fno_learn(day: str = typer.Option(None)) -> None:
    """~16:20: rebuild per-(underlying, setup) stats from all resolved outcomes."""
    from pt.fno.learn import learn
    _echo(learn(_day(day) if day else None))


@db_app.command("fno-upgrade")
def db_fno_upgrade() -> None:
    from pt.fno.models import FnoBase, fno_engine
    FnoBase.metadata.create_all(fno_engine())
    typer.echo("Missing F&O tables created; existing tables and history unchanged.")


@db_app.command("fno-init")
def db_fno_init() -> None:
    """Create the F&O database + tables (idempotent, uses DB_ADMIN_*)."""
    from pt.fno.models import init_fno_db
    typer.echo(f"fno database ready: {init_fno_db()}")


@job_app.command("intraday")
def job_intraday() -> None:
    """Every 5 min in market hours: advance live paper trades."""
    from pt.jobs.daily import intraday
    _echo(intraday())


@job_app.command("postmarket")
def job_postmarket(day: str = typer.Option(None)) -> None:
    """~16:05: ingest full day, final resolution with costs, label candidates, mistakes, summary."""
    from pt.jobs.daily import postmarket
    _echo(postmarket(_day(day)))


@job_app.command("backup")
def job_backup(force: bool = typer.Option(False, help="Dump again even if today's backup succeeded")) -> None:
    """Daily gzipped mysqldump of the project database (rotated)."""
    from pt.jobs.maintenance import backup
    _echo(backup(force=force))


@job_app.command("health")
def job_health() -> None:
    """Data freshness + job status check; alerts when problems change."""
    from pt.jobs.maintenance import health_job
    _echo(health_job())


@job_app.command("unit-failed")
def job_unit_failed(unit: str) -> None:
    """Called by systemd OnFailure: alert that a unit failed (covers crashes before the job runner starts)."""
    from pt.alerts.notify import send
    send(f"systemd unit failed: {unit}", f"check: journalctl -u {unit} -n 100", "error")


@job_app.command("alert-test")
def job_alert_test() -> None:
    """Send a test alert (checks Telegram configuration)."""
    from pt.alerts.notify import send
    typer.echo("telegram sent" if send("test alert", "If you see this, alerts work.") else
               "logged only (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set or unreachable)")


@app.command("dashboard")
def dashboard() -> None:
    """Run the dashboard API + web app on 127.0.0.1 (port paper.dashboard_port, default 8501)."""
    from pt.api.app import run
    run()


replay_app = typer.Typer(no_args_is_help=True, help="Replay the full daily loop over past days")
app.add_typer(replay_app, name="replay")


@replay_app.command("run")
def replay_run(start: str, end: str,
               retrain_every: int = typer.Option(20, help="retrain every N trading days")) -> None:
    from pt.jobs.replay import replay
    typer.echo(replay(date.fromisoformat(start), date.fromisoformat(end), retrain_every=retrain_every))


@replay_app.command("report")
def replay_report() -> None:
    import json

    from pt.jobs.replay import report
    typer.echo(json.dumps(report(), indent=1, default=str))


@replay_app.command("patterns")
def replay_patterns(run_mode: str = "replay", min_n: int = 30) -> None:
    """Where the model fails: win rate vs prediction by volatility, gap, trend, weekday, entry time, level."""
    import pandas as pd

    from pt.evaluation.mistakes import candidate_patterns
    t = candidate_patterns(run_mode, min_n)
    if t.empty:
        typer.echo("no labeled candidates yet")
        return
    with pd.option_context("display.width", 200, "display.max_rows", 200):
        typer.echo(t[["factor", "value", "n", "win_rate", "ci_low", "ci_high", "avg_predicted", "model_bias",
                      "avg_net", "significant_worse", "significant_better"]].round(3).to_string(index=False))


@replay_app.command("reset")
def replay_reset(yes: bool = typer.Option(False, "--yes", help="confirm deletion of replay results")) -> None:
    """Delete replay results only (live results are protected in code and by DB triggers)."""
    if not yes:
        typer.echo("Refusing without --yes")
        raise typer.Exit(1)
    from pt.jobs.replay import reset
    typer.echo(f"deleted {reset()} replay candidates (and their suggestions/trades)")


if __name__ == "__main__":
    app()
