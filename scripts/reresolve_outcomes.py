"""Re-resolve stored candidate outcomes using the best bars now available (Angel 5m).

Earlier outcomes resolved on 60m or 1d bars carry `ambiguous` flags and coarse
entry/exit prices. Now that Angel 5m history (~95d) is merged into the store,
re-simulate every triggered outcome that wasn't resolved on 5m and update it.
Skips days with <90% 5m coverage. Reports: relabeled, ambiguous before/after,
win-flips, net-P&L change.

Run: .venv/bin/python scripts/reresolve_outcomes.py [--apply]
"""
import sys
from collections import Counter
from datetime import date, datetime

from sqlalchemy import select, update

from pt.calendar.trading import IST, get_calendar
from pt.config import get_settings
from pt.costs.factory import get_cost_calculator
from pt.data.ingest import load_bars_day
from pt.data.validation import expected_intraday_bars
from pt.db.engine import session_scope
from pt.db.models import CandidateOutcome, DailyCandidate
from pt.labeling.resolve import bars_from_df
from pt.model.dataset import label_row

APPLY = "--apply" in sys.argv


def main():
    cal, cfg, calc = get_calendar(), get_settings(), get_cost_calculator()
    strat = cfg.strategy
    need = expected_intraday_bars("5m", cal) * 0.9
    stats = Counter()
    flips, ambiguous_flips, pnl_diff = [], [], 0.0

    with session_scope() as s:
        rows = s.execute(
            select(DailyCandidate, CandidateOutcome)
            .join(CandidateOutcome, CandidateOutcome.candidate_id == DailyCandidate.id)
            .where(CandidateOutcome.triggered.is_(True), CandidateOutcome.resolution != "5m")
            .order_by(DailyCandidate.trade_date)).all()

    for c, o in rows:
        df = load_bars_day(c.symbol, "5m", c.trade_date)
        if len(df) < need:
            stats["no_5m"] += 1
            continue
        bars = bars_from_df(df, "5m", cal.session_close(c.trade_date))
        lab = label_row({"side": c.side, "kind": c.kind, "entry": c.entry, "target": c.target,
                         "stop": c.stop, "qty": c.qty}, bars, "5m", c.trade_date, cal, calc, strat)
        if not lab["triggered"]:          # 5m says the entry never triggered -> keep old label, flag it
            stats["trigger_disagreed"] += 1
            continue
        stats["relabeled"] += 1
        if bool(o.ambiguous) and not lab["ambiguous"]:
            ambiguous_flips.append((c.symbol, c.trade_date, c.setup))
        if bool(o.win) != bool(lab["win"]):
            flips.append((c.symbol, c.trade_date, c.setup, o.exit_reason, lab["exit_reason"]))
        if o.net is not None and lab.get("net") is not None:
            pnl_diff += lab["net"] - o.net
        if APPLY:
            with session_scope() as s:
                s.execute(update(CandidateOutcome).where(CandidateOutcome.id == o.id).values(
                    exit_reason=lab["exit_reason"], win=bool(lab["win"]), ambiguous=bool(lab["ambiguous"]),
                    resolution="5m", note=lab["note"] or None,
                    entry_ts=lab["entry_ts"], entry_price=lab["entry_price"],
                    exit_ts=lab["exit_ts"], exit_price=lab["exit_price"],
                    gross=lab.get("gross"), costs=lab.get("costs"), net=lab.get("net"),
                    resolved_at=datetime.utcnow()))

    print(f"mode={'APPLY' if APPLY else 'dry-run'}  {dict(stats)}")
    print(f"ambiguous resolved by 5m: {len(ambiguous_flips)}")
    print(f"win/loss flips: {len(flips)}")
    for f in flips[:15]:
        print("  flip:", f)
    print(f"net P&L correction total: Rs {pnl_diff:,.0f}")


if __name__ == "__main__":
    main()
