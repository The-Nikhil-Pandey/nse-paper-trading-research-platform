"""Outcome resolution: certain vs ambiguous ordering, gaps, time exits, short mirroring."""
from datetime import date, datetime, timedelta

from pt.calendar.trading import IST
from pt.labeling.resolve import Bar, day_times, simulate

D = date(2026, 11, 5)
ES, EC, SQ = day_times(D, "09:20", "14:30", "15:15")


def bars(*ohlc, minutes=5, start="09:20"):
    h, m = map(int, start.split(":"))
    t0 = datetime(2026, 11, 5, h, m, tzinfo=IST)
    return [Bar(t0 + timedelta(minutes=i * minutes), t0 + timedelta(minutes=(i + 1) * minutes), *x)
            for i, x in enumerate(ohlc)]


def run(b, side="buy", kind="limit", e=100.0, t=102.0, s=99.0):
    return simulate(b, side, kind, e, t, s, ES, EC, SQ)


def test_no_entry():
    assert run(bars((101, 101.5, 100.5, 101))).exit_reason == "no_entry"


def test_limit_long_target_after_entry_next_bar():
    o = run(bars((101, 101, 99.8, 100.5), (100.5, 102.5, 100.2, 102)))
    assert (o.exit_reason, o.entry_price, o.exit_price, o.ambiguous) == ("target", 100.0, 102.0, False)


def test_limit_long_stop_in_entry_bar_is_certain():
    o = run(bars((101, 101, 98.5, 99.5)))
    assert o.exit_reason == "stop" and not o.ambiguous and o.exit_price == 99.0


def test_limit_long_target_in_entry_bar_certain_only_if_close_beyond():
    assert run(bars((101, 102.5, 99.8, 102.2))).exit_reason == "target"
    o = run(bars((101, 102.5, 99.8, 101.0)))           # touched 102 but closed below: unknown -> keep open
    assert o.exit_reason == "time" and o.ambiguous


def test_both_hit_in_later_bar_is_ambiguous_stop():
    o = run(bars((101, 101, 99.9, 100.2), (100.2, 102.5, 98.5, 100)))
    assert o.exit_reason == "stop" and o.ambiguous and o.note == "bar_both"


def test_gap_through_stop_fills_at_open():
    o = run(bars((101, 101, 99.9, 100.2), (98.0, 98.5, 97.5, 98)))
    assert o.exit_reason == "stop" and o.exit_price == 98.0


def test_stop_breakout_target_in_entry_bar_certain():
    o = run(bars((99.5, 102.5, 99.4, 102)), kind="stop", e=100, t=102, s=99)
    assert o.exit_reason == "target" and not o.ambiguous


def test_stop_breakout_stop_in_entry_bar_unknown_order_is_ambiguous():
    o = run(bars((99.5, 100.5, 98.8, 99.6)), kind="stop", e=100, t=102, s=99)
    assert o.exit_reason == "stop" and o.ambiguous
    o = run(bars((99.5, 100.5, 98.8, 98.9)), kind="stop", e=100, t=102, s=99)   # closed below stop -> certain
    assert o.exit_reason == "stop" and not o.ambiguous


def test_time_exit_at_last_bar_before_square_off():
    b = bars((101, 101, 99.9, 100.2), (100.2, 100.8, 99.5, 100.6), minutes=60, start="13:15")
    b.append(Bar(datetime(2026, 11, 5, 15, 15, tzinfo=IST), datetime(2026, 11, 5, 15, 30, tzinfo=IST),
                 100.6, 105, 100.6, 104))                 # after square-off: ignored
    o = run(b)
    assert o.exit_reason == "time" and o.exit_price == 100.6


def test_no_entry_after_cutoff():
    o = run(bars((101, 101, 99.5, 100), start="14:30"))
    assert o.exit_reason == "no_entry"


def test_bars_before_entry_start_ignored():
    o = run(bars((101, 101, 99.5, 100), start="09:15") + bars((101, 101.5, 100.5, 101), start="09:20"))
    assert o.exit_reason == "no_entry"


def test_short_is_mirror_of_long():
    # sell limit at R1=100, target 98, stop 101
    o = run(bars((99, 100.2, 99, 99.5), (99.5, 99.7, 97.8, 98)), side="sell", e=100, t=98, s=101)
    assert (o.exit_reason, o.entry_price, o.exit_price) == ("target", 100.0, 98.0)
    o = run(bars((99, 101.5, 99, 101)), side="sell", e=100, t=98, s=101)
    assert o.exit_reason == "stop" and o.exit_price == 101.0 and not o.ambiguous


def test_single_daily_bar():
    daily = [Bar(datetime(2026, 11, 5, 9, 15, tzinfo=IST), datetime(2026, 11, 5, 15, 30, tzinfo=IST),
                 101, 103, 99.5, 102.5)]
    assert run(daily).exit_reason == "target"           # touched 100, closed above 102 -> certain
    daily[0] = Bar(daily[0].start, daily[0].end, 101, 103, 98.5, 102.5)
    assert run(daily).exit_reason == "stop"             # stop below entry touched -> certain loss
