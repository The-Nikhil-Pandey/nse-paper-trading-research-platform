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


if __name__ == "__main__":
    app()
