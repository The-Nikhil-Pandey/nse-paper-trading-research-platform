"""Download -> drop incomplete bars -> validate -> append-only versioned insert.

Idempotent: re-running with unchanged provider data inserts nothing. A bar whose values changed
(e.g. provider re-adjusted history after a split) is stored as a new version; old versions remain.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime, timedelta

import pandas as pd
from sqlalchemy import insert, select, text

from pt.calendar.trading import IST, UTC, get_calendar
from pt.config import SymbolCfg, get_settings
from pt.data.bars import drop_incomplete
from pt.data.factory import get_provider
from pt.data.validation import Issue, validate_bars
from pt.db.engine import session_scope
from pt.db.models import CorporateAction, DataQualityIssue, IngestionRun, PriceBarRaw

log = logging.getLogger(__name__)
REL_TOL = 1e-6
CHUNK = 1000


@dataclass
class IngestResult:
    symbol: str
    interval: str
    status: str
    rows_fetched: int = 0
    rows_inserted: int = 0
    rows_unchanged: int = 0
    rows_revised: int = 0
    issues: dict | None = None


def _naive_utc(ts: pd.Timestamp) -> datetime:
    return ts.tz_convert("UTC").tz_localize(None).to_pydatetime()


def _differs(a: float | None, b: float | None) -> bool:
    a_nan = a is None or (isinstance(a, float) and math.isnan(a))
    b_nan = b is None or (isinstance(b, float) and math.isnan(b))
    if a_nan or b_nan:
        return a_nan != b_nan
    return abs(a - b) > REL_TOL * max(abs(a), abs(b), 1e-9)


def diff_against_current(fetched: pd.DataFrame, current: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, int]:
    """Split fetched bars into (new, revised-with-next-version, unchanged_count). Pure function."""
    if current.empty:
        new = fetched.copy()
        new["version"] = 1
        return new, new.iloc[0:0], 0
    cur = current.set_index("ts")
    new_rows, revised_rows, unchanged = [], [], 0
    for r in fetched.itertuples(index=False):
        key = _naive_utc(r.ts)
        if key not in cur.index:
            new_rows.append({**r._asdict(), "version": 1})
            continue
        c = cur.loc[key]
        changed = any(_differs(getattr(r, k), c[k]) for k in ("open", "high", "low", "close", "adj_close")) \
            or int(r.volume) != int(c["volume"])
        if changed:
            revised_rows.append({**r._asdict(), "version": int(c["version"]) + 1,
                                 "prev_values": {k: (None if pd.isna(c[k]) else float(c[k]))
                                           for k in ("open", "high", "low", "close", "adj_close", "volume")}})
        else:
            unchanged += 1
    cols = list(fetched.columns) + ["version"]
    return (pd.DataFrame(new_rows, columns=cols),
            pd.DataFrame(revised_rows, columns=cols + ["prev_values"]), unchanged)


def _load_current(s, symbol: str, interval: str, provider: str | None) -> pd.DataFrame:
    q = ("SELECT ts, open, high, low, close, adj_close, volume, version, provider FROM price_bars "
         "WHERE symbol=:s AND `interval`=:i")
    params = {"s": symbol, "i": interval}
    if provider:
        q += " AND provider=:p"
        params["p"] = provider
    rows = s.execute(text(q), params).all()
    return pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "adj_close", "volume",
                                       "version", "provider"])


def _issue_rows(issues: list[Issue], run_id: int, symbol: str, interval: str) -> list[dict]:
    return [dict(ingestion_id=run_id, symbol=symbol, interval=interval,
                 ts=(i.ts.astimezone(UTC).replace(tzinfo=None) if i.ts else None),
                 check_name=i.check, severity=i.severity, details=i.details) for i in issues]


def _bar_rows(df: pd.DataFrame, symbol: str, interval: str, provider: str, run_id: int) -> list[dict]:
    out = []
    for r in df.itertuples(index=False):
        out.append(dict(symbol=symbol, interval=interval, provider=provider, ts=_naive_utc(r.ts),
                        trade_date=r.ts.tz_convert(IST).date(), open=float(r.open), high=float(r.high),
                        low=float(r.low), close=float(r.close),
                        adj_close=None if pd.isna(r.adj_close) else float(r.adj_close),
                        volume=int(r.volume), version=int(r.version), ingestion_id=run_id))
    return out


def _providers_for(sym: SymbolCfg) -> tuple[object, object | None]:
    """(primary, fallback) for a symbol. Indices have no Angel instrument in our config,
    so they stay on yfinance; Angel failures fall back to yfinance for resilience."""
    primary = get_provider()
    if sym.is_index or primary.name == "yfinance":
        return get_provider("yfinance") if sym.is_index else primary, None
    return primary, get_provider("yfinance")


def ingest_one(sym: SymbolCfg, interval: str, now: datetime | None = None) -> IngestResult:
    cfg, cal = get_settings(), get_calendar()
    provider, fallback = _providers_for(sym)
    now = now or datetime.now(IST)
    icfg = cfg.data.intervals[interval]
    lookback = timedelta(days=icfg.lookback_days or 365 * cfg.data.history_years)
    start = now - lookback
    with session_scope() as s:
        run = IngestionRun(provider=provider.name, symbol=sym.code, interval=interval, status="running",
                           requested_start=start.astimezone(UTC).replace(tzinfo=None),
                           requested_end=now.astimezone(UTC).replace(tzinfo=None))
        s.add(run)
        s.flush()
        run_id = run.id
    res = IngestResult(sym.code, interval, "running")
    try:
        actions = provider.get_corporate_actions(sym)
        split_dates = set(actions.loc[actions["action_type"] == "split", "ex_date"]) if not actions.empty else set()

        try:
            fetched = provider.get_bars(sym, interval, start, now)
        except Exception:
            if fallback is None:
                raise
            log.warning("%s %s: %s failed, falling back to %s", sym.code, interval,
                        provider.name, fallback.name, exc_info=True)
            provider = fallback
            fetched = provider.get_bars(sym, interval, start, now)
            with session_scope() as s2:
                s2.get(IngestionRun, run_id).provider = provider.name
        res.rows_fetched = len(fetched)
        fetched, n_partial = drop_incomplete(fetched, interval, now, cal)
        if n_partial:
            log.info("%s %s: dropped %d still-forming bar(s)", sym.code, interval, n_partial)

        first_day = fetched["ts"].min().tz_convert(IST).date() if not fetched.empty else None
        exp_range = (first_day, cal.last_completed_session(now)) if first_day else None
        clean, issues = validate_bars(fetched, interval, cal, cfg.data.validation, split_dates, exp_range,
                                      check_volume=not sym.is_index)

        with session_scope() as s:
            current = _load_current(s, sym.code, interval, provider.name).drop(columns="provider")
            new, revised, unchanged = diff_against_current(clean, current)
            if len(revised):
                sample = [{"ts": r.ts.isoformat(), "prev": r.prev_values, "new_close": float(r.close),
                           "new_volume": int(r.volume)} for r in revised.head(5).itertuples()]
                issues.append(Issue("bars_revised", "warning", details={
                    "count": len(revised), "first": revised["ts"].min().isoformat(),
                    "last": revised["ts"].max().isoformat(), "sample": sample}))
            rows = _bar_rows(pd.concat([new, revised.drop(columns="prev_values", errors="ignore")], ignore_index=True),
                             sym.code, interval, provider.name, run_id)
            for i in range(0, len(rows), CHUNK):
                s.execute(insert(PriceBarRaw), rows[i:i + CHUNK])
            if not actions.empty:
                s.execute(insert(CorporateAction).prefix_with("IGNORE"),
                          [dict(symbol=sym.code, ex_date=a.ex_date, action_type=a.action_type, value=a.value,
                                provider=provider.name, ingestion_id=run_id) for a in actions.itertuples()])
            if issues:
                s.execute(insert(DataQualityIssue), _issue_rows(issues, run_id, sym.code, interval))
            res.rows_inserted, res.rows_revised, res.rows_unchanged = len(new), len(revised), unchanged
            res.issues = _summarize(issues)
            res.status = "partial" if any(i.severity == "error" for i in issues) else "success"
            r = s.get(IngestionRun, run_id)
            r.status, r.finished_at = res.status, datetime.now(UTC).replace(tzinfo=None)
            r.rows_fetched, r.rows_inserted = res.rows_fetched, res.rows_inserted
            r.rows_unchanged, r.rows_revised = res.rows_unchanged, res.rows_revised
        for i in issues:
            if i.severity != "info":
                log.log(logging.ERROR if i.severity == "error" else logging.WARNING,
                        "%s %s data issue %s %s %s", sym.code, interval, i.check, i.ts or "", i.details)
    except Exception as e:
        log.exception("ingestion failed for %s %s", sym.code, interval)
        res.status = "failed"
        with session_scope() as s:
            r = s.get(IngestionRun, run_id)
            r.status, r.error = "failed", f"{type(e).__name__}: {e}"[:5000]
            r.finished_at = datetime.now(UTC).replace(tzinfo=None)
    return res


def _summarize(issues: list[Issue]) -> dict:
    out: dict[str, int] = {}
    for i in issues:
        k = f"{i.severity}:{i.check}"
        out[k] = out.get(k, 0) + 1
    return out


def run_ingestion(symbols: list[str] | None = None, intervals: list[str] | None = None) -> list[IngestResult]:
    cfg = get_settings()
    syms = [cfg.symbol(c) for c in symbols] if symbols else cfg.symbols + cfg.training_symbols + cfg.context_symbols
    ivs = intervals or list(cfg.data.intervals)
    # context series (indices) are daily-only
    return [ingest_one(sym, iv) for sym in syms for iv in ivs if not (sym.is_index and iv != "1d")]


def _prefer_provider(df: pd.DataFrame, preferred: str) -> pd.DataFrame:
    """When two providers cover the same ts, keep the preferred provider's bar."""
    if df.empty or "provider" not in df:
        return df
    pref = (df["provider"] == preferred).astype(int)
    return (df.assign(_p=pref).sort_values(["ts", "_p"])
              .drop_duplicates("ts", keep="last").drop(columns=["_p", "provider"]))


def load_bars(symbol: str, interval: str, provider: str | None = None) -> pd.DataFrame:
    """Current-version bars from the DB with ts as tz-aware UTC.

    provider=None -> merge across providers, preferring the configured provider's bars
    where timestamps overlap (deep yfinance history + Angel's fresher intraday)."""
    with session_scope() as s:
        df = _load_current(s, symbol, interval, provider)
    if provider is None:
        df = _prefer_provider(df, get_provider().name)
    elif "provider" in df:
        df = df.drop(columns="provider")
    if not df.empty:
        df["ts"] = pd.to_datetime(df["ts"]).dt.tz_localize("UTC")
    return df.sort_values("ts").reset_index(drop=True)


def load_bars_day(symbol: str, interval: str, day, provider: str | None = None) -> pd.DataFrame:
    """Current-version bars of one session, read from the raw table with an indexed filter (fast)."""
    if provider:
        rows_q = ("SELECT ts, open, high, low, close, adj_close, volume, version, provider FROM price_bars_raw "
                  "WHERE symbol=:s AND `interval`=:i AND provider=:p AND trade_date=:d")
        params = {"s": symbol, "i": interval, "p": provider, "d": day}
    else:
        rows_q = ("SELECT ts, open, high, low, close, adj_close, volume, version, provider FROM price_bars_raw "
                  "WHERE symbol=:s AND `interval`=:i AND trade_date=:d")
        params = {"s": symbol, "i": interval, "d": day}
    with session_scope() as s:
        rows = s.execute(text(rows_q), params).all()
    df = pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "adj_close", "volume",
                                     "version", "provider"])
    if df.empty:
        return df.drop(columns="provider")
    df = df.sort_values("version").drop_duplicates(["ts", "provider"], keep="last")
    if provider is None:
        df = _prefer_provider(df, get_provider().name)
    df["ts"] = pd.to_datetime(df["ts"]).dt.tz_localize("UTC")
    return df.sort_values("ts").reset_index(drop=True)


def revalidate_stored(symbols: list[str] | None = None, intervals: list[str] | None = None) -> list[str]:
    cfg, cal = get_settings(), get_calendar()
    out = []
    with session_scope() as s:
        for sym in [cfg.symbol(c) for c in symbols] if symbols else cfg.symbols:
            splits = set(r[0] for r in s.execute(select(CorporateAction.ex_date).where(
                CorporateAction.symbol == sym.code, CorporateAction.action_type == "split")))
            for iv in intervals or list(cfg.data.intervals):
                df = load_bars(sym.code, iv)
                if df.empty:
                    out.append(f"{sym.code} {iv}: no data")
                    continue
                first = df["ts"].min().tz_convert(IST).date()
                _, issues = validate_bars(df[["ts", "open", "high", "low", "close", "adj_close", "volume"]], iv,
                                          cal, cfg.data.validation, splits, (first, cal.last_completed_session()))
                out.append(f"{sym.code} {iv}: {len(df)} bars {first}..{df['ts'].max().tz_convert(IST).date()} "
                           f"issues={_summarize(issues)}")
    return out
