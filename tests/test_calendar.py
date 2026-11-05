from datetime import date, datetime

from pt.calendar.trading import IST, TradingCalendar


def test_weekends_and_known_holidays(cal):
    assert not cal.is_trading_day(date(2026, 11, 7))   # Saturday
    assert not cal.is_trading_day(date(2026, 1, 26))   # Republic Day
    assert not cal.is_trading_day(date(2026, 12, 25))  # Christmas
    assert cal.is_trading_day(date(2026, 11, 6))       # Friday


def test_previous_next(cal):
    assert cal.previous_trading_day(date(2026, 11, 9)) == date(2026, 11, 6)   # Mon -> Fri
    assert cal.next_trading_day(date(2026, 12, 24)) == date(2026, 12, 28)     # skips Xmas + weekend


def test_last_completed_session(cal):
    assert cal.last_completed_session(datetime(2026, 11, 6, 15, 0, tzinfo=IST)) == date(2026, 11, 5)
    assert cal.last_completed_session(datetime(2026, 11, 6, 15, 50, tzinfo=IST)) == date(2026, 11, 6)
    assert cal.last_completed_session(datetime(2026, 11, 7, 10, 0, tzinfo=IST)) == date(2026, 11, 6)


def test_market_status(cal):
    assert cal.market_status(datetime(2026, 11, 6, 8, 45, tzinfo=IST)) == "pre_open"
    assert cal.market_status(datetime(2026, 11, 6, 10, 0, tzinfo=IST)) == "open"
    assert cal.market_status(datetime(2026, 11, 6, 16, 0, tzinfo=IST)) == "closed"
    assert cal.market_status(datetime(2026, 11, 7, 10, 0, tzinfo=IST)) == "closed_holiday"


def test_overrides_win():
    c = TradingCalendar("XBOM", "09:15", "15:30",
                        {"extra_holidays": ["2026-11-06"], "extra_trading_days": ["2026-11-07"]})
    assert not c.is_trading_day(date(2026, 11, 6))
    assert c.is_trading_day(date(2026, 11, 7))


def test_beyond_known_range_uses_weekday_fallback(cal):
    far = date(cal.last_known.year + 5, 3, 3)
    assert cal.is_trading_day(far) == (far.weekday() < 5)
    assert cal.source(far) == "weekday_fallback"
