"""ORM models. All DATETIME columns are UTC (naive); `trade_date` columns are IST calendar dates.

Schema changes go through Alembic migrations in src/pt/migrations.
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Double,
    Enum,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


RUN_MODES = ("live", "replay", "backtest")


class IngestionRun(Base):
    __tablename__ = "ingestion_runs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(32))
    symbol: Mapped[str] = mapped_column(String(32))
    interval: Mapped[str] = mapped_column(String(8))
    requested_start: Mapped[datetime | None] = mapped_column(DateTime)
    requested_end: Mapped[datetime | None] = mapped_column(DateTime)
    started_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.utc_timestamp())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(Enum("running", "success", "partial", "failed", name="ingest_status"),
                                        default="running")
    rows_fetched: Mapped[int] = mapped_column(Integer, default=0)
    rows_inserted: Mapped[int] = mapped_column(Integer, default=0)
    rows_unchanged: Mapped[int] = mapped_column(Integer, default=0)
    rows_revised: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)


class PriceBarRaw(Base):
    """Append-only, versioned OHLCV. A changed bar (e.g. provider re-adjustment) becomes a new version;
    old versions are never updated or deleted (enforced by DB triggers). Read via the `price_bars` view."""
    __tablename__ = "price_bars_raw"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(32))
    interval: Mapped[str] = mapped_column(String(8))
    provider: Mapped[str] = mapped_column(String(32))
    ts: Mapped[datetime] = mapped_column(DateTime, comment="bar start, UTC")
    trade_date: Mapped[date] = mapped_column(Date, comment="IST session date")
    open: Mapped[float] = mapped_column(Double)
    high: Mapped[float] = mapped_column(Double)
    low: Mapped[float] = mapped_column(Double)
    close: Mapped[float] = mapped_column(Double)
    adj_close: Mapped[float | None] = mapped_column(Double)
    volume: Mapped[int] = mapped_column(BigInteger)
    version: Mapped[int] = mapped_column(Integer, default=1)
    ingestion_id: Mapped[int] = mapped_column(ForeignKey("ingestion_runs.id"))
    ingested_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.utc_timestamp())
    __table_args__ = (
        UniqueConstraint("symbol", "interval", "provider", "ts", "version", name="uq_bar_version"),
        Index("ix_bar_lookup", "symbol", "interval", "trade_date"),
    )


class CorporateAction(Base):
    __tablename__ = "corporate_actions"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(32))
    ex_date: Mapped[date] = mapped_column(Date)
    action_type: Mapped[str] = mapped_column(Enum("dividend", "split", name="ca_type"))
    value: Mapped[float] = mapped_column(Double, comment="dividend INR/share or split ratio new/old")
    provider: Mapped[str] = mapped_column(String(32))
    ingestion_id: Mapped[int] = mapped_column(ForeignKey("ingestion_runs.id"))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.utc_timestamp())
    __table_args__ = (UniqueConstraint("symbol", "ex_date", "action_type", "provider", name="uq_corp_action"),)


class DataQualityIssue(Base):
    __tablename__ = "data_quality_issues"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ingestion_id: Mapped[int | None] = mapped_column(ForeignKey("ingestion_runs.id"))
    symbol: Mapped[str] = mapped_column(String(32))
    interval: Mapped[str] = mapped_column(String(8))
    ts: Mapped[datetime | None] = mapped_column(DateTime)
    check_name: Mapped[str] = mapped_column(String(48))
    severity: Mapped[str] = mapped_column(Enum("info", "warning", "error", name="dq_severity"))
    details: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.utc_timestamp())
    __table_args__ = (Index("ix_dq_symbol", "symbol", "interval", "check_name"),)


class TradingDay(Base):
    __tablename__ = "trading_calendar"
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    is_trading_day: Mapped[bool] = mapped_column(Boolean)
    session_open_utc: Mapped[datetime | None] = mapped_column(DateTime)
    session_close_utc: Mapped[datetime | None] = mapped_column(DateTime)
    note: Mapped[str | None] = mapped_column(String(128))
    source: Mapped[str] = mapped_column(String(32))


class ModelVersion(Base):
    """Every trained model is kept. Only one row per (purpose) has status='promoted' at a time."""
    __tablename__ = "model_versions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version: Mapped[str] = mapped_column(String(48), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.utc_timestamp())
    algo: Mapped[str] = mapped_column(String(32))
    variant: Mapped[str] = mapped_column(String(48))
    train_from: Mapped[date] = mapped_column(Date)
    train_to: Mapped[date] = mapped_column(Date)
    n_train: Mapped[int] = mapped_column(Integer)
    features: Mapped[list] = mapped_column(JSON)
    params: Mapped[dict] = mapped_column(JSON)
    metrics: Mapped[dict | None] = mapped_column(JSON, comment="validation metrics at training time")
    config_snapshot: Mapped[dict | None] = mapped_column(JSON)
    artifact: Mapped[bytes] = mapped_column(LargeBinary(length=2**32 - 1))
    artifact_sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(Enum("candidate", "promoted", "retired", "flagged", name="model_status"),
                                        default="candidate")
    status_reason: Mapped[str | None] = mapped_column(Text)
    promoted_at: Mapped[datetime | None] = mapped_column(DateTime)


def _run_mode():
    return mapped_column(Enum(*RUN_MODES, name="run_mode"), default="live")


class DailyCandidate(Base):
    """Every valid candidate setup for a day, with the model's score. All are labeled after the close."""
    __tablename__ = "daily_candidates"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_mode: Mapped[str] = _run_mode()
    trade_date: Mapped[date] = mapped_column(Date)
    symbol: Mapped[str] = mapped_column(String(32))
    pivot_method: Mapped[str] = mapped_column(String(16))
    setup: Mapped[str] = mapped_column(String(64))
    base_setup: Mapped[str] = mapped_column(String(32))
    side: Mapped[str] = mapped_column(String(4))
    kind: Mapped[str] = mapped_column(String(8))
    entry_level: Mapped[str] = mapped_column(String(8))
    entry: Mapped[float] = mapped_column(Double)
    target: Mapped[float] = mapped_column(Double)
    stop: Mapped[float] = mapped_column(Double)
    atr: Mapped[float] = mapped_column(Double)
    open: Mapped[float] = mapped_column(Double)
    qty: Mapped[int] = mapped_column(Integer)
    rr: Mapped[float] = mapped_column(Double)
    features: Mapped[dict] = mapped_column(JSON)
    model_version: Mapped[str | None] = mapped_column(String(48))
    p: Mapped[float | None] = mapped_column(Double)
    ev_net: Mapped[float | None] = mapped_column(Double)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.utc_timestamp())
    __table_args__ = (UniqueConstraint("run_mode", "trade_date", "symbol", "pivot_method", "setup",
                                       name="uq_candidate"), Index("ix_cand_day", "trade_date", "symbol"))


class CandidateOutcome(Base):
    __tablename__ = "candidate_outcomes"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    candidate_id: Mapped[int] = mapped_column(ForeignKey("daily_candidates.id", ondelete="CASCADE"), unique=True)
    triggered: Mapped[bool] = mapped_column(Boolean)
    exit_reason: Mapped[str] = mapped_column(String(12))
    win: Mapped[bool] = mapped_column(Boolean)
    ambiguous: Mapped[bool] = mapped_column(Boolean)
    resolution: Mapped[str] = mapped_column(String(4))
    note: Mapped[str | None] = mapped_column(String(64))
    entry_ts: Mapped[datetime | None] = mapped_column(DateTime)
    entry_price: Mapped[float | None] = mapped_column(Double)
    exit_ts: Mapped[datetime | None] = mapped_column(DateTime)
    exit_price: Mapped[float | None] = mapped_column(Double)
    gross: Mapped[float | None] = mapped_column(Double)
    costs: Mapped[float | None] = mapped_column(Double)
    net: Mapped[float | None] = mapped_column(Double)
    resolved_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.utc_timestamp())


class Suggestion(Base):
    """Frozen trade suggestion. Immutable after insert (DB trigger blocks UPDATE; DELETE only for non-live)."""
    __tablename__ = "suggestions"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_mode: Mapped[str] = _run_mode()
    trade_date: Mapped[date] = mapped_column(Date)
    symbol: Mapped[str] = mapped_column(String(32))
    candidate_id: Mapped[int] = mapped_column(ForeignKey("daily_candidates.id", ondelete="CASCADE"))
    side: Mapped[str] = mapped_column(String(4))
    setup: Mapped[str] = mapped_column(String(64))
    pivot_method: Mapped[str] = mapped_column(String(16))
    entry_level: Mapped[str] = mapped_column(String(8))
    entry: Mapped[float] = mapped_column(Double)
    entry_rule: Mapped[str] = mapped_column(Text)
    target: Mapped[float] = mapped_column(Double)
    stop: Mapped[float] = mapped_column(Double)
    rr: Mapped[float] = mapped_column(Double)
    qty: Mapped[int] = mapped_column(Integer)
    gross_expected: Mapped[float] = mapped_column(Double)
    costs_expected: Mapped[float] = mapped_column(Double)
    net_expected: Mapped[float] = mapped_column(Double)
    net_if_win: Mapped[float] = mapped_column(Double)
    net_if_loss: Mapped[float] = mapped_column(Double)
    probability: Mapped[float] = mapped_column(Double)
    prob_ci_low: Mapped[float | None] = mapped_column(Double)
    prob_ci_high: Mapped[float | None] = mapped_column(Double)
    confidence: Mapped[str] = mapped_column(String(8))
    reason: Mapped[str] = mapped_column(Text)
    top_features: Mapped[list] = mapped_column(JSON)
    valid_from: Mapped[datetime] = mapped_column(DateTime)
    valid_until: Mapped[datetime] = mapped_column(DateTime)
    model_version: Mapped[str] = mapped_column(String(48))
    frozen_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.utc_timestamp())
    content_hash: Mapped[str] = mapped_column(String(64))
    __table_args__ = (UniqueConstraint("run_mode", "trade_date", "symbol", "pivot_method", "setup",
                                       name="uq_suggestion"),)


class DayDecision(Base):
    __tablename__ = "day_decisions"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_mode: Mapped[str] = _run_mode()
    trade_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(Enum("suggestions", "no_trade", name="day_status"))
    n_candidates: Mapped[int] = mapped_column(Integer)
    n_suggestions: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text)
    best_p: Mapped[float | None] = mapped_column(Double)
    best_ev: Mapped[float | None] = mapped_column(Double)
    model_version: Mapped[str | None] = mapped_column(String(48))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.utc_timestamp())
    __table_args__ = (UniqueConstraint("run_mode", "trade_date", name="uq_day_decision"),)


PAPER_STATUS = ("waiting", "entered", "target_hit", "stop_hit", "time_exit", "expired", "cancelled")


class PaperTrade(Base):
    __tablename__ = "paper_trades"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    suggestion_id: Mapped[int] = mapped_column(ForeignKey("suggestions.id", ondelete="CASCADE"), unique=True)
    run_mode: Mapped[str] = _run_mode()
    trade_date: Mapped[date] = mapped_column(Date)
    symbol: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(Enum(*PAPER_STATUS, name="paper_status"), default="waiting")
    final: Mapped[bool] = mapped_column(Boolean, default=False)
    entry_ts: Mapped[datetime | None] = mapped_column(DateTime)
    entry_price: Mapped[float | None] = mapped_column(Double)
    exit_ts: Mapped[datetime | None] = mapped_column(DateTime)
    exit_price: Mapped[float | None] = mapped_column(Double)
    ambiguous: Mapped[bool] = mapped_column(Boolean, default=False)
    resolution: Mapped[str | None] = mapped_column(String(4))
    qty: Mapped[int] = mapped_column(Integer)
    gross: Mapped[float | None] = mapped_column(Double)
    costs: Mapped[float | None] = mapped_column(Double)
    cost_breakdown: Mapped[dict | None] = mapped_column(JSON)
    net: Mapped[float | None] = mapped_column(Double)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.utc_timestamp(),
                                                 onupdate=func.utc_timestamp())


class TradeEvent(Base):
    __tablename__ = "trade_events"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    paper_trade_id: Mapped[int] = mapped_column(ForeignKey("paper_trades.id", ondelete="CASCADE"))
    ts: Mapped[datetime | None] = mapped_column(DateTime)
    event: Mapped[str] = mapped_column(String(24))
    price: Mapped[float | None] = mapped_column(Double)
    details: Mapped[dict | None] = mapped_column(JSON)
    __table_args__ = (UniqueConstraint("paper_trade_id", "event", name="uq_trade_event"),)


class Mistake(Base):
    __tablename__ = "mistakes"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    paper_trade_id: Mapped[int] = mapped_column(ForeignKey("paper_trades.id", ondelete="CASCADE"), unique=True)
    run_mode: Mapped[str] = _run_mode()
    trade_date: Mapped[date] = mapped_column(Date)
    symbol: Mapped[str] = mapped_column(String(32))
    setup: Mapped[str] = mapped_column(String(64))
    predicted_p: Mapped[float] = mapped_column(Double)
    outcome: Mapped[str] = mapped_column(String(16))
    net: Mapped[float | None] = mapped_column(Double)
    context: Mapped[dict] = mapped_column(JSON)
    tags: Mapped[list] = mapped_column(JSON)
    explanation: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.utc_timestamp())


class JobRun(Base):
    __tablename__ = "job_runs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    job_name: Mapped[str] = mapped_column(String(48))
    run_date: Mapped[date] = mapped_column(Date)
    run_mode: Mapped[str] = mapped_column(Enum(*RUN_MODES, name="run_mode"), default="live")
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    status: Mapped[str] = mapped_column(Enum("running", "success", "failed", "skipped", name="job_status"))
    started_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.utc_timestamp())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    attempts: Mapped[int] = mapped_column(Integer, default=1)
    error: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict | None] = mapped_column(JSON)
