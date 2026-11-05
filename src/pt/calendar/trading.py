"""NSE trading calendar (Asia/Kolkata).

Source: exchange_calendars XBOM (NSE and BSE share holidays and session times), plus manual
overrides from config/holidays.yaml. Dates beyond the library's known range fall back to
"weekdays are trading days" and are logged, so update the library or the override file yearly.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import pandas as pd

from pt.config import get_settings, load_yaml

log = logging.getLogger(__name__)
IST = ZoneInfo("Asia/Kolkata")
UTC = ZoneInfo("UTC")


def _hm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


class TradingCalendar:
    def __init__(self, exchange_code: str, session_open: str, session_close: str, overrides: dict | None = None):
        self._cal = xcals.get_calendar(exchange_code)
        self.open_t, self.close_t = _hm(session_open), _hm(session_close)
        ov = overrides or {}
        self._extra_holidays = {date.fromisoformat(str(d)) for d in ov.get("extra_holidays") or []}
        self._extra_days = {date.fromisoformat(str(d)) for d in ov.get("extra_trading_days") or []}
        self._skip = {date.fromisoformat(str(d)) for d in ov.get("skip_sessions") or []}
        self.first_known: date = self._cal.first_session.date()
        self.last_known: date = self._cal.last_session.date()
        self._warned_beyond = False

    def source(self, d: date) -> str:
        if d in self._extra_holidays or d in self._extra_days or d in self._skip:
            return "override"
        return "exchange_calendars" if self.first_known <= d <= self.last_known else "weekday_fallback"

    def is_trading_day(self, d: date) -> bool:
        if d in self._extra_holidays or d in self._skip:
            return False
        if d in self._extra_days:
            return True
        if self.first_known <= d <= self.last_known:
            return bool(self._cal.is_session(pd.Timestamp(d)))
        if not self._warned_beyond:
            log.warning("calendar: %s is beyond exchange_calendars range (%s); using weekday fallback. "
                        "Update exchange_calendars or config/holidays.yaml.", d, self.last_known)
            self._warned_beyond = True
        return d.weekday() < 5

    def trading_days(self, start: date, end: date) -> list[date]:
        out, d = [], start
        while d <= end:
            if self.is_trading_day(d):
                out.append(d)
            d += timedelta(days=1)
        return out

    def previous_trading_day(self, d: date) -> date:
        d -= timedelta(days=1)
        while not self.is_trading_day(d):
            d -= timedelta(days=1)
        return d

    def next_trading_day(self, d: date) -> date:
        d += timedelta(days=1)
        while not self.is_trading_day(d):
            d += timedelta(days=1)
        return d

    def session_open(self, d: date) -> datetime:
        return datetime.combine(d, self.open_t, IST)

    def session_close(self, d: date) -> datetime:
        return datetime.combine(d, self.close_t, IST)

    def market_status(self, now: datetime | None = None) -> str:
        now = (now or datetime.now(IST)).astimezone(IST)
        d = now.date()
        if not self.is_trading_day(d):
            return "closed_holiday"
        if now < self.session_open(d):
            return "pre_open"
        if now <= self.session_close(d):
            return "open"
        return "closed"

    def last_completed_session(self, now: datetime | None = None) -> date:
        """Most recent session whose close has passed (plus a 15-minute settle buffer)."""
        now = (now or datetime.now(IST)).astimezone(IST)
        d = now.date()
        if self.is_trading_day(d) and now >= self.session_close(d) + timedelta(minutes=15):
            return d
        return self.previous_trading_day(d)


@lru_cache
def get_calendar() -> TradingCalendar:
    m = get_settings().market
    return TradingCalendar(m.calendar, m.session_open, m.session_close, load_yaml("holidays.yaml"))


def sync_calendar_table(start: date, end: date | None = None) -> int:
    """Idempotent upsert of trading_calendar rows."""
    from sqlalchemy.dialects.mysql import insert

    from pt.db.engine import session_scope
    from pt.db.models import TradingDay

    cal = get_calendar()
    end = end or min(cal.last_known, date.today() + timedelta(days=366))
    rows = []
    d = start
    while d <= end:
        td = cal.is_trading_day(d)
        rows.append(dict(
            day=d, is_trading_day=td, source=cal.source(d),
            session_open_utc=cal.session_open(d).astimezone(UTC).replace(tzinfo=None) if td else None,
            session_close_utc=cal.session_close(d).astimezone(UTC).replace(tzinfo=None) if td else None,
            note=None if td else ("weekend" if d.weekday() >= 5 else "holiday"),
        ))
        d += timedelta(days=1)
    stmt = insert(TradingDay).values(rows)
    stmt = stmt.on_duplicate_key_update({c: stmt.inserted[c] for c in
                                         ("is_trading_day", "session_open_utc", "session_close_utc", "note",
                                          "source")})
    with session_scope() as s:
        s.execute(stmt)
    return len(rows)
