"""Outcome resolution: did a candidate trigger, and was the target or the stop hit first?

One simulator works on any bar size (5m, 60m, or a single daily bar). Inside one bar only O,H,L,C are
known, so the order of events is inferred only when it is CERTAIN by price continuity; otherwise the
conservative result (stop) is taken and the outcome is flagged `ambiguous`.

Certain-order rules used (long side; short is handled by mirroring prices):
- Limit entry from above (open > entry): the price passed the entry before reaching any lower stop, so a
  stop touched in the entry bar is a certain loss. A target in the entry bar is certain only if the bar
  CLOSES at/above the target (the price went from the entry up to the close); otherwise it is unknown.
- Stop entry from below (open < entry): the price passed the entry before any higher target, so a target in
  the entry bar is certain. A stop touched in the same bar is unknown (could be before the breakout) unless
  the bar closes at/below the stop.
- Later bars: a gap through a level at the bar open is certain; target and stop in the same bar -> stop,
  ambiguous.
- No exit by square-off -> time exit at the close of the last bar that ends by square-off.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time

import pandas as pd

from pt.calendar.trading import IST
from pt.data.base import INTERVAL_MINUTES


@dataclass
class Bar:
    start: datetime
    end: datetime
    o: float
    h: float
    l: float  # noqa: E741
    c: float


@dataclass
class Outcome:
    triggered: bool
    exit_reason: str              # target | stop | time | no_entry
    entry_ts: datetime | None = None
    entry_price: float | None = None
    exit_ts: datetime | None = None
    exit_price: float | None = None
    ambiguous: bool = False
    source: str = ""
    note: str = ""

    @property
    def win(self) -> bool:
        return self.exit_reason == "target"


def _mirror(bars: list[Bar]) -> list[Bar]:
    return [Bar(b.start, b.end, -b.o, -b.l, -b.h, -b.c) for b in bars]


def simulate(bars: list[Bar], side: str, kind: str, entry: float, target: float, stop: float,
             entry_start: datetime, entry_cutoff: datetime, square_off: datetime,
             strict_limits: bool = False) -> Outcome:
    if side == "sell":
        out = simulate(_mirror(bars), "buy", kind, -entry, -target, -stop, entry_start, entry_cutoff, square_off,
                       strict_limits=strict_limits)
        for f in ("entry_price", "exit_price"):
            v = getattr(out, f)
            if v is not None:
                setattr(out, f, -v)
        return out

    E, T, S = entry, target, stop
    pos_open, last_bar, entry_ts, fill = False, None, None, None
    target_unknown = False
    for b in bars:
        if b.start >= square_off:
            break
        if strict_limits and (b.start < entry_start or b.end > square_off):
            continue
        last_bar = b
        if not pos_open:
            if strict_limits and b.end > entry_cutoff:
                continue
            if b.end <= entry_start or b.start >= entry_cutoff:
                continue
            if kind == "limit":
                if b.l > E or (strict_limits and b.l == E):
                    continue
                fill = E if strict_limits else min(E, b.o)
                from_side = b.o >= E if strict_limits else b.o > E
            else:
                if b.h < E:
                    continue
                fill, from_side = max(E, b.o), b.o < E
            pos_open, entry_ts = True, b.start
            hit_t, hit_s = (b.h > T if strict_limits else b.h >= T), b.l <= S
            if not from_side:                       # entered at the bar open (gap through entry)
                if b.o <= S:
                    return Outcome(True, "stop", entry_ts, fill, b.start, b.o, False, note="gap_below_stop")
                if hit_t and hit_s:
                    return Outcome(True, "stop", entry_ts, fill, b.start, S, True, note="entry_bar_both")
                if hit_s:
                    return Outcome(True, "stop", entry_ts, fill, b.start, S)
                if hit_t:
                    return Outcome(True, "target", entry_ts, fill, b.start, T)
                continue
            if kind == "limit":
                if hit_s:
                    return Outcome(True, "stop", entry_ts, fill, b.start, S)
                if b.c > T or (not strict_limits and b.c == T):
                    return Outcome(True, "target", entry_ts, fill, b.start, T)
                target_unknown = target_unknown or hit_t
            else:
                if hit_t and hit_s:
                    return Outcome(True, "stop", entry_ts, fill, b.start, S, True, note="entry_bar_both")
                if hit_t:
                    return Outcome(True, "target", entry_ts, fill, b.start, T)
                if hit_s:
                    return Outcome(True, "stop", entry_ts, fill, b.start, S, ambiguous=b.c > S,
                                   note="" if b.c <= S else "entry_bar_stop_order_unknown")
            continue
        # position open: later bars
        if b.o <= S:
            return Outcome(True, "stop", entry_ts, fill, b.start, b.o, note="gap_through_stop")
        if b.o > T or (not strict_limits and b.o == T):
            return Outcome(True, "target", entry_ts, fill, b.start, T if strict_limits else b.o,
                           note="gap_through_target")
        hit_t, hit_s = (b.h > T if strict_limits else b.h >= T), b.l <= S
        if hit_t and hit_s:
            return Outcome(True, "stop", entry_ts, fill, b.start, S, True, note="bar_both")
        if hit_s:
            return Outcome(True, "stop", entry_ts, fill, b.start, S, target_unknown,
                           note="entry_bar_target_unknown" if target_unknown else "")
        if hit_t:
            return Outcome(True, "target", entry_ts, fill, b.start, T)
    if not pos_open:
        return Outcome(False, "no_entry")
    return Outcome(True, "time", entry_ts, fill, last_bar.end, last_bar.c, target_unknown,
                   note="entry_bar_target_unknown" if target_unknown else "")


def bars_from_df(df: pd.DataFrame, interval: str, session_close: datetime) -> list[Bar]:
    out = []
    for r in df.itertuples(index=False):
        st = r.ts.tz_convert(IST).to_pydatetime()
        en = session_close if interval == "1d" else min(st + pd.Timedelta(minutes=INTERVAL_MINUTES[interval]),
                                                        session_close)
        out.append(Bar(st, en, float(r.open), float(r.high), float(r.low), float(r.close)))
    return out


def day_times(day, entry_start: str, entry_cutoff: str, square_off: str) -> tuple[datetime, datetime, datetime]:
    def at(s: str) -> datetime:
        h, m = (int(x) for x in s.split(":"))
        return datetime.combine(day, time(h, m), IST)
    return at(entry_start), at(entry_cutoff), at(square_off)
