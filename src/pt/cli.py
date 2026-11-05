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
def model_train(variant: str = typer.Option("B_all_open"), promote: bool = typer.Option(False)) -> None:
    """Train a production model on ALL labeled data and store it as a new version."""
    import json

    from pt.config import get_settings
    from pt.costs.factory import get_cost_calculator
    from pt.model.dataset import build_dataset
    from pt.model.experiment import VARIANTS
    from pt.model.registry import save_version
    from pt.model.train import feature_columns, fit_calibrated, prepare
    cfg = get_settings()
    v = next(x for x in VARIANTS if x.name == variant)
    d = prepare(build_dataset(), get_cost_calculator(), cfg.strategy)
    d = d[d["resolution"].isin(v.train_resolutions)]
    if v.train_years:
        from dateutil.relativedelta import relativedelta
        d = d[d["trade_date"] >= d["trade_date"].max() - relativedelta(months=int(v.train_years * 12))]
    m = fit_calibrated(d, feature_columns(d, v.use_open), calib_method=cfg.model["calibration"])
    metrics = {}
    try:
        with open("reports/phase2_metrics.json", encoding="utf-8") as f:
            r = json.load(f)
        metrics = {"holdout_classification": r["holdout"]["classification"],
                   "holdout_policies": r["holdout"]["policies"], "selected_variant": r["selected_variant"]}
    except FileNotFoundError:
        pass
    ver = save_version(m, v.name, metrics, {"strategy": cfg.strategy, "model": cfg.model}, promote,
                       "initial production model (trained on all data after one-time holdout check)")
    typer.echo(f"saved {ver} (promoted={promote}) trained {m.train_range[0]}..{m.train_range[1]} n={m.n_train}")


if __name__ == "__main__":
    app()
