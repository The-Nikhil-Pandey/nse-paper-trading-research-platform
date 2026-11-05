"""End-to-end dry run of the live open + final-resolution code path for a PAST day, stored as run_mode=backtest
and cleaned up afterwards. Usage: dry_run_open.py YYYY-MM-DD"""
import json
import sys
from datetime import date

from sqlalchemy import delete, select

from pt.db.engine import session_scope
from pt.db.models import CandidateOutcome, DailyCandidate, DayDecision, JobRun
from pt.jobs.daily import _finalize_day, open_job
from pt.logging_setup import setup_logging

setup_logging()
day, mode = date.fromisoformat(sys.argv[1]), "backtest"


def cleanup():
    with session_scope() as s:
        s.execute(delete(DailyCandidate).where(DailyCandidate.run_mode == mode, DailyCandidate.trade_date == day))
        s.execute(delete(DayDecision).where(DayDecision.run_mode == mode, DayDecision.trade_date == day))
        s.execute(delete(JobRun).where(JobRun.run_mode == mode, JobRun.run_date == day))


cleanup()
try:
    r = open_job(day, run_mode=mode)
    print("OPEN:", json.dumps(r, default=str)[:800])
    f = _finalize_day(day, run_mode=mode)
    print("FINAL:", {k: v for k, v in f.items() if k != "trades"}, f.get("trades"))
    with session_scope() as s:
        dd = s.execute(select(DayDecision).where(DayDecision.run_mode == mode,
                                                 DayDecision.trade_date == day)).scalar_one()
        print("DECISION:", dd.status, "|", dd.reason)
        n = s.execute(select(CandidateOutcome).join(DailyCandidate).where(
            DailyCandidate.run_mode == mode, DailyCandidate.trade_date == day)).scalars().all()
        print("labeled candidates:", len(n), "triggered:", sum(o.triggered for o in n), "wins:", sum(o.win for o in n))
finally:
    cleanup()
    print("cleaned up backtest rows")
