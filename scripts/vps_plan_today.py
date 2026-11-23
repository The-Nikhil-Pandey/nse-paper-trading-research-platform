"""Regenerate today's plan with the expanded universe + new model.
Honest: uses ONLY the official open + prior-session data (same inputs the 09:22 job uses);
entries that already triggered today are resolved by the normal 5m tracking.
"""
import datetime
import sys

sys.path.insert(0, "src")
import pandas as pd  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

from pt.calendar.trading import IST, get_calendar  # noqa: E402
from pt.config import get_settings  # noqa: E402
from pt.costs.factory import get_cost_calculator  # noqa: E402
from pt.data.factory import get_provider  # noqa: E402
from pt.db.engine import session_scope  # noqa: E402
from pt.db.models import DailyCandidate, DayDecision, PaperTrade  # noqa: E402
from pt.jobs.replay import MarketData  # noqa: E402
from pt.model.registry import load_promoted  # noqa: E402
from pt.strategy.store import freeze_plan  # noqa: E402
from pt.strategy.suggest import plan_day  # noqa: E402

day = datetime.datetime.now(IST).date()
cfg, cal, calc = get_settings(), get_calendar(), get_cost_calculator()
provider = get_provider()
yf = get_provider("yfinance")
version, model = load_promoted()
syms = [s.code for s in cfg.symbols]
md = MarketData.load(syms)


def official_open(sym):
    sc = cfg.symbol(sym)
    for prov in (provider, yf):
        try:
            d1 = prov.get_bars(sc, "1d", cal.session_open(day),
                               cal.session_open(day) + datetime.timedelta(hours=1))
            d1 = d1[d1["ts"].dt.tz_convert(IST).dt.date == day]
            if len(d1) and pd.notna(d1.iloc[0]["open"]) and d1.iloc[0]["open"] > 0:
                return float(d1.iloc[0]["open"])
            b5 = prov.get_bars(sc, "5m", cal.session_open(day), datetime.datetime.now(IST))
            b5 = b5[b5["ts"].dt.tz_convert(IST).dt.date == day]
            if len(b5):
                return float(b5.iloc[0]["open"])
        except Exception as e:
            print(sym, "open fetch failed:", type(e).__name__)
    return None


opens = {s: official_open(s) for s in syms}
print("opens:", opens)

with session_scope() as s:
    n_old = s.execute(select(DailyCandidate).where(DailyCandidate.run_mode == "live",
                                                   DailyCandidate.trade_date == day)).all()
    n_tr = s.execute(select(PaperTrade).where(PaperTrade.run_mode == "live",
                                              PaperTrade.trade_date == day)).all()
    print("existing candidates:", len(n_old), "paper trades:", len(n_tr))
    if not n_old and not n_tr:
        s.execute(delete(DayDecision).where(DayDecision.run_mode == "live", DayDecision.trade_date == day))
        print("old empty decision cleared")
    else:
        print("day already has frozen content; NOT refreezing")

plan = plan_day(day, md.daily, opens, md.ctx, model, version, cal, cfg.strategy, calc,
                vwap_maps=md.vwap_maps())
res = freeze_plan(plan, "live", version, model.features)
print("frozen:", res)
for s in plan.suggestions:
    print(f"  {s['symbol']} {s['side']} @ {s['entry']:.2f} T {s['target']:.2f} SL {s['stop']:.2f} "
          f"p {s['probability']:.0%} EV {s['net_expected']:.0f}")
