"""F&O subsystem database — separate database (config/fno.yaml db_name), separate
tables, separate engine. Shares only connection credentials with the equity DB.
"""
from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from pt.db.engine import admin_url, app_url
from pt.fno.config import get_fno_settings


class FnoBase(DeclarativeBase):
    pass


class FnoSignal(FnoBase):
    __tablename__ = "fno_signals"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_date: Mapped[Date] = mapped_column(Date, index=True)
    underlying: Mapped[str] = mapped_column(String(32), index=True)
    contract: Mapped[str] = mapped_column(String(64))          # e.g. RELIANCE26JANFUT
    token: Mapped[str] = mapped_column(String(16))
    expiry: Mapped[Date] = mapped_column(Date)
    lot_size: Mapped[int] = mapped_column(Integer)
    side: Mapped[str] = mapped_column(String(4))               # buy | sell
    setup: Mapped[str] = mapped_column(String(40))
    entry: Mapped[float] = mapped_column(Float)
    target: Mapped[float] = mapped_column(Float)
    stop: Mapped[float] = mapped_column(Float)
    rr: Mapped[float] = mapped_column(Float)
    qty_lots: Mapped[int] = mapped_column(Integer)
    qty_units: Mapped[int] = mapped_column(Integer)
    probability: Mapped[float] = mapped_column(Float)
    ev_net: Mapped[float] = mapped_column(Float)
    features: Mapped[dict] = mapped_column(JSON, default=dict)
    valid_from: Mapped[DateTime | None] = mapped_column(DateTime, nullable=True)
    valid_until: Mapped[DateTime | None] = mapped_column(DateTime, nullable=True)
    frozen_at: Mapped[DateTime] = mapped_column(DateTime)


class FnoTrade(FnoBase):
    __tablename__ = "fno_trades"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    signal_id: Mapped[int] = mapped_column(ForeignKey("fno_signals.id"), index=True)
    trade_date: Mapped[Date] = mapped_column(Date, index=True)
    underlying: Mapped[str] = mapped_column(String(32), index=True)
    contract: Mapped[str] = mapped_column(String(64))
    token: Mapped[str] = mapped_column(String(16))
    side: Mapped[str] = mapped_column(String(4))
    setup: Mapped[str] = mapped_column(String(40))
    qty_units: Mapped[int] = mapped_column(Integer)
    qty_lots: Mapped[int] = mapped_column(Integer)
    # waiting | entered | target_hit | stop_hit | time_exit | expired
    status: Mapped[str] = mapped_column(String(16), index=True)
    entry_ts: Mapped[DateTime | None] = mapped_column(DateTime, nullable=True)
    entry_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_ts: Mapped[DateTime | None] = mapped_column(DateTime, nullable=True)
    exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_reason: Mapped[str | None] = mapped_column(String(24), nullable=True)
    gross: Mapped[float | None] = mapped_column(Float, nullable=True)
    costs: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_breakdown: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    net: Mapped[float | None] = mapped_column(Float, nullable=True)
    entry_mode: Mapped[str | None] = mapped_column(String(8), nullable=True)   # tick|candle
    exit_mode: Mapped[str | None] = mapped_column(String(8), nullable=True)
    created_at: Mapped[DateTime] = mapped_column(DateTime)


class FnoEvent(FnoBase):
    __tablename__ = "fno_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_id: Mapped[int] = mapped_column(ForeignKey("fno_trades.id"), index=True)
    ts: Mapped[DateTime] = mapped_column(DateTime)
    kind: Mapped[str] = mapped_column(String(24))
    price: Mapped[float | None] = mapped_column(Float, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)


class FnoOutcome(FnoBase):
    """Same-day labels for learning: one row per resolved signal/trade."""
    __tablename__ = "fno_outcomes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    signal_id: Mapped[int] = mapped_column(ForeignKey("fno_signals.id"), index=True)
    trade_id: Mapped[int | None] = mapped_column(ForeignKey("fno_trades.id"), nullable=True)
    trade_date: Mapped[Date] = mapped_column(Date, index=True)
    underlying: Mapped[str] = mapped_column(String(32), index=True)
    setup: Mapped[str] = mapped_column(String(40), index=True)
    side: Mapped[str] = mapped_column(String(4))
    triggered: Mapped[bool] = mapped_column(Boolean)
    win: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    exit_reason: Mapped[str | None] = mapped_column(String(24), nullable=True)
    gross: Mapped[float | None] = mapped_column(Float, nullable=True)
    costs: Mapped[float | None] = mapped_column(Float, nullable=True)
    net: Mapped[float | None] = mapped_column(Float, nullable=True)
    resolved_at: Mapped[DateTime] = mapped_column(DateTime)


class FnoStat(FnoBase):
    """Nightly learned stats per (underlying, setup) — recomputed from all
    resolved outcomes by the fno-learn job; the scan gates signals on these."""
    __tablename__ = "fno_stats"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asof: Mapped[Date] = mapped_column(Date, index=True)
    underlying: Mapped[str] = mapped_column(String(32), index=True)   # "__ALL__" = per-setup global
    setup: Mapped[str] = mapped_column(String(40))
    n: Mapped[int] = mapped_column(Integer)
    wins: Mapped[int] = mapped_column(Integer)
    net: Mapped[float] = mapped_column(Float)
    expectancy: Mapped[float] = mapped_column(Float)                  # avg net per trade
    updated_at: Mapped[DateTime] = mapped_column(DateTime)


class FnoModel(FnoBase):
    __tablename__ = "fno_models"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asof: Mapped[Date] = mapped_column(Date, index=True)
    trained_through: Mapped[Date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    artifact: Mapped[dict] = mapped_column(JSON)
    metrics: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[DateTime] = mapped_column(DateTime)


class FnoShadow(FnoBase):
    __tablename__ = "fno_shadow"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    candidate_key: Mapped[str] = mapped_column(String(160), unique=True)
    trade_date: Mapped[Date] = mapped_column(Date, index=True)
    underlying: Mapped[str] = mapped_column(String(32), index=True)
    setup: Mapped[str] = mapped_column(String(40))
    contract: Mapped[str] = mapped_column(String(64))
    side: Mapped[str] = mapped_column(String(4))
    block_reason: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), index=True)
    snapshot: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[DateTime] = mapped_column(DateTime)
    valid_until: Mapped[DateTime] = mapped_column(DateTime)
    entry_ts: Mapped[DateTime | None] = mapped_column(DateTime, nullable=True)
    exit_ts: Mapped[DateTime | None] = mapped_column(DateTime, nullable=True)
    last_quote_ts: Mapped[float | None] = mapped_column(Float, nullable=True)
    entry_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    gross: Mapped[float | None] = mapped_column(Float, nullable=True)
    costs: Mapped[float | None] = mapped_column(Float, nullable=True)
    net: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_breakdown: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class FnoRecovery(FnoBase):
    __tablename__ = "fno_recovery"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    asof: Mapped[Date] = mapped_column(Date, index=True)
    underlying: Mapped[str] = mapped_column(String(32), index=True)
    setup: Mapped[str] = mapped_column(String(40))
    approved: Mapped[bool] = mapped_column(Boolean)
    attempt_day: Mapped[Date | None] = mapped_column(Date, nullable=True)
    evidence: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[DateTime] = mapped_column(DateTime)


@lru_cache
def fno_engine():
    cfg = get_fno_settings()
    return create_engine(app_url(cfg.db_name), pool_pre_ping=True, pool_recycle=1800, future=True,
                         connect_args={"init_command": "SET time_zone='+00:00'", "connect_timeout": 15})


@lru_cache
def _fno_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=fno_engine(), expire_on_commit=False)


@contextmanager
def fno_session():
    s = _fno_factory()()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def init_fno_db() -> str:
    """Create the F&O database + tables. Needs DB_ADMIN_* in .env for the CREATE DATABASE."""
    cfg = get_fno_settings()
    eng = create_engine(admin_url(), connect_args={"connect_timeout": 15})
    with eng.connect() as c:
        c.execute(text(f"CREATE DATABASE IF NOT EXISTS `{cfg.db_name}` "
                       "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"))
        c.execute(text(f"GRANT ALL PRIVILEGES ON `{cfg.db_name}`.* TO 'pt_app'@'%'"))
    FnoBase.metadata.create_all(fno_engine())
    return cfg.db_name
