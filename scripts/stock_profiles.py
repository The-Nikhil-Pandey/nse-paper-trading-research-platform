"""Generate a knowledge profile per traded symbol from stored bars + labeled outcomes.

Writes reports/stock_profiles/<SYMBOL>.md and summary.md. Re-run any time: data refreshes.
"""
import sys

import pandas as pd
from sqlalchemy import select

from pt.config import ROOT, get_settings
from pt.data.ingest import load_bars
from pt.db.engine import session_scope
from pt.db.models import CandidateOutcome, DailyCandidate

SECTOR = {"HDFCBANK": "Private banking", "ICICIBANK": "Private banking", "KOTAKBANK": "Private banking",
          "AXISBANK": "Private banking", "SBIN": "PSU banking", "INDUSINDBK": "Private banking",
          "INFY": "IT services", "TCS": "IT services", "WIPRO": "IT services", "HCLTECH": "IT services",
          "TECHM": "IT services", "RELIANCE": "Energy/conglomerate", "TATAMOTORS": "Auto",
          "LT": "Capital goods/infra", "MARUTI": "Auto"}


def profile(sym: str) -> str:
    d1 = load_bars(sym, "1d")
    m5 = load_bars(sym, "5m")
    with session_scope() as s:
        rows = s.execute(select(DailyCandidate, CandidateOutcome)
                         .join(CandidateOutcome, CandidateOutcome.candidate_id == DailyCandidate.id)
                         .where(DailyCandidate.symbol == sym, CandidateOutcome.triggered.is_(True))).all()
    oc = pd.DataFrame([{"date": c.trade_date, "setup": c.setup, "pivot": c.pivot_method, "side": c.side,
                        "win": o.win, "net": o.net, "ambiguous": o.ambiguous,
                        "entry_h": (o.entry_ts.hour if o.entry_ts else None)} for c, o in rows])

    out = [f"# {sym} — trading profile\n", f"Sector: **{SECTOR.get(sym, '?')}**\n"]
    if not d1.empty:
        rng = (d1["high"] - d1["low"]) / d1["close"]
        ret = d1["close"].pct_change()
        gap = (d1["open"] / d1["close"].shift(1) - 1).abs()
        turn = (d1["close"] * d1["volume"]).tail(60).mean()
        out += ["## Tape behaviour\n",
                f"- Data: {d1.ts.min().date()} → {d1.ts.max().date()} ({len(d1)} daily bars, "
                f"{len(m5)} 5m bars)\n",
                f"- Avg daily range: **{rng.tail(60).mean():.1%}** (median {rng.median():.1%})\n",
                f"- Avg daily move (|return|): {ret.abs().median():.1%};  big days (>2%): "
                f"{(ret.abs() > 0.02).mean():.0%}\n",
                f"- Avg opening gap: {gap.mean():.2%}\n",
                f"- Avg daily turnover (60d): ₹{turn / 1e7:,.0f} crore\n",
                f"- Volatility regime now vs 1y: {ret.tail(20).std() / ret.tail(250).std():.2f}x\n"]
    if len(oc):
        wr = oc.groupby("setup").agg(n=("win", "size"), win=("win", "mean"),
                                     net=("net", "sum")).query("n>=3").sort_values("net", ascending=False)
        out += ["## What the data says (all triggered setups, after costs)\n",
                f"- Labeled setups: {len(oc)}, win rate {oc['win'].mean():.0%}, "
                f"net ₹{oc['net'].sum():,.0f}, ambiguous {oc['ambiguous'].mean():.0%}\n",
                "- By setup:\n\n| setup | n | win% | net ₹ |\n|---|---|---|---|\n"]
        out += [f"| {i} | {int(r.n)} | {r.win:.0%} | {r.net:,.0f} |\n" for i, r in wr.iterrows()]
        bp = oc.groupby("pivot")["win"].agg(["count", "mean"])
        out += [f"\n- Best pivot method: **{bp['mean'].idxmax()}** ({bp['mean'].max():.0%})\n"]
        eh = oc.dropna(subset=["entry_h"]).groupby("entry_h")["win"].agg(["count", "mean"]).query("count>=3")
        if len(eh):
            out += [f"- Best entry hour: **{int(eh['mean'].idxmax())}:00 IST** ({eh['mean'].max():.0%})\n"]
        dw = oc.assign(dow=pd.to_datetime(oc["date"]).dt.day_name()).groupby("dow")["win"].agg(["count", "mean"])
        out += [f"- Best weekday: **{dw['mean'].idxmax()}** ({dw['mean'].max():.0%})\n",
                f"- Buy side: {oc[oc.side == 'buy']['win'].mean():.0%} | Sell side: "
                f"{oc[oc.side == 'sell']['win'].mean():.0%}\n"]
    else:
        out += ["\n_No labeled outcomes yet — profile fills in as paper trades accumulate._\n"]
    return "".join(out)


def main():
    cfg = get_settings()
    outdir = ROOT / "reports" / "stock_profiles"
    outdir.mkdir(parents=True, exist_ok=True)
    summary = ["# Stock profiles — summary\n\n| symbol | sector |\n|---|---|\n"]
    for s in cfg.symbols:
        (outdir / f"{s.code}.md").write_text(profile(s.code), encoding="utf-8")
        summary.append(f"| [{s.code}]({s.code}.md) | {SECTOR.get(s.code, '')} |\n")
    (outdir / "summary.md").write_text("".join(summary), encoding="utf-8")
    print("wrote", len(cfg.symbols), "profiles to", outdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
