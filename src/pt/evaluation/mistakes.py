"""Mistake logging and pattern analysis.

Every losing, time-exited-at-a-loss or ambiguous paper trade gets a context record and rule-based tags.
Patterns are reported with sample sizes and confidence intervals so noise is not mistaken for a lesson.
"""
from __future__ import annotations

from datetime import date

import pandas as pd
from sqlalchemy import insert, select

from pt.calendar.trading import IST, UTC
from pt.db.engine import session_scope
from pt.db.models import DailyCandidate, Mistake, PaperTrade, Suggestion
from pt.evaluation.metrics import wilson_ci

CONTEXT_KEYS = ("atr_pct", "vol_ratio_10_60", "open_gap_atr", "dist_sma20", "rsi14", "nifty_ret_5",
                "nifty_dist_sma20", "vix_level", "vix_chg_5", "rel_strength_5", "dow", "entry_minutes")


def tag_mistake(side: str, ctx: dict, entry_min: float | None, hold_min: float | None, outcome: str,
                ambiguous: bool) -> list[str]:
    d = 1 if side == "buy" else -1
    tags = []
    if (ctx.get("vol_ratio_10_60") or 0) > 1.25:
        tags.append("high_volatility_regime")
    if d * (ctx.get("open_gap_atr") or 0) < -0.3:
        tags.append("gap_against_trade")
    if d * (ctx.get("dist_sma20") or 0) < 0:
        tags.append("against_20d_trend")
    if d * (ctx.get("nifty_dist_sma20") or 0) < 0:
        tags.append("against_market_trend")
    if (ctx.get("vix_chg_5") or 0) > 0.10:
        tags.append("vix_rising")
    if entry_min is not None and entry_min >= 225:
        tags.append("late_entry_after_13h")
    if hold_min is not None and hold_min <= 30 and outcome == "stop":
        tags.append("stopped_within_30min")
    if outcome == "time":
        tags.append("no_follow_through_time_exit")
    if ambiguous:
        tags.append("ambiguous_resolution")
    return tags


def explain(sg: Suggestion, outcome: str, tags: list[str], net: float | None) -> str:
    what = {"stop": "the stop was hit", "time": "neither level was reached and it was squared off at 15:15",
            "expired": "entry never triggered"}.get(outcome, outcome)
    t = ", ".join(x.replace("_", " ") for x in tags) or "no specific warning sign"
    return (f"Predicted {sg.probability:.0%} for {sg.symbol} {sg.setup}; {what} (net Rs {net or 0:.0f}). "
            f"Context: {t}.")


def log_mistakes(day: date, run_mode: str) -> int:
    n = 0
    with session_scope() as s:
        rows = s.execute(select(PaperTrade, Suggestion, DailyCandidate)
                         .join(Suggestion, PaperTrade.suggestion_id == Suggestion.id)
                         .join(DailyCandidate, Suggestion.candidate_id == DailyCandidate.id)
                         .where(PaperTrade.trade_date == day, PaperTrade.run_mode == run_mode,
                                PaperTrade.final.is_(True))).all()
        out = []
        for pt, sg, c in rows:
            if pt.status == "target_hit" or pt.status == "expired":
                continue
            if pt.status == "time_exit" and (pt.net or 0) > 0 and not pt.ambiguous:
                continue
            outcome = {"stop_hit": "stop", "time_exit": "time"}.get(pt.status, pt.status)
            ctx = {k: c.features.get(k) for k in CONTEXT_KEYS}
            open_ist = pd.Timestamp(day).tz_localize(IST) + pd.Timedelta(hours=9, minutes=15)
            entry_min = ((pd.Timestamp(pt.entry_ts).tz_localize(UTC) - open_ist).total_seconds() / 60
                         if pt.entry_ts else None)
            hold = ((pt.exit_ts - pt.entry_ts).total_seconds() / 60) if pt.exit_ts and pt.entry_ts else None
            tags = tag_mistake(sg.side, ctx, entry_min, hold, outcome, pt.ambiguous)
            ctx.update(entry_minutes_actual=entry_min, hold_minutes=hold, pivot_level=sg.entry_level,
                       pivot_method=sg.pivot_method, resolution=pt.resolution,
                       exit_time_ist=(pd.Timestamp(pt.exit_ts).tz_localize(UTC).tz_convert(IST).strftime("%H:%M")
                                      if pt.exit_ts else None))
            out.append({"paper_trade_id": pt.id, "run_mode": run_mode, "trade_date": day, "symbol": sg.symbol,
                        "setup": sg.setup, "predicted_p": sg.probability, "outcome": outcome, "net": pt.net,
                        "context": ctx, "tags": tags, "explanation": explain(sg, outcome, tags, pt.net)})
        if out:
            s.execute(insert(Mistake).prefix_with("IGNORE"), out)
            n = len(out)
    return n


def candidate_patterns(run_mode: str, min_n: int = 30) -> pd.DataFrame:
    """Where does the model fail? Uses every triggered, labeled candidate of `run_mode` (far more data than
    suggested trades). Compares the actual win rate with the model's average prediction per bucket."""
    from pt.db.models import CandidateOutcome
    with session_scope() as s:
        rows = s.execute(select(DailyCandidate, CandidateOutcome).join(
            CandidateOutcome, CandidateOutcome.candidate_id == DailyCandidate.id).where(
            DailyCandidate.run_mode == run_mode, CandidateOutcome.triggered.is_(True))).all()
    from pt.jobs.replay import p_at_entry
    df = pd.DataFrame([{"win": int(o.win), "net": o.net, "p": p_at_entry(c, o), "setup": c.base_setup,
                        "level": c.entry_level,
                        "method": c.pivot_method, "symbol": c.symbol, "side": c.side,
                        "vol_ratio": c.features.get("vol_ratio_10_60"), "gap": c.features.get("open_gap_atr"),
                        "trend": c.features.get("dist_sma20"), "dow": c.features.get("dow"),
                        "entry_ts_utc": o.entry_ts,
                        "ambiguous": o.ambiguous} for c, o in rows])
    if df.empty:
        return df
    d = df.assign(
        volatility=pd.cut(df["vol_ratio"], [0, 0.8, 1.2, 10], labels=["calm", "normal", "high"]),
        gap_bucket=pd.cut(df["gap"] * df["side"].map({"buy": 1, "sell": -1}), [-10, -0.3, 0.3, 10],
                          labels=["against", "small", "with"]),
        trend_bucket=pd.cut(df["trend"] * df["side"].map({"buy": 1, "sell": -1}), [-1, 0, 1],
                            labels=["against_trend", "with_trend"]),
        weekday=df["dow"].map({0: "Mon", 1: "Tue", 2: "Wed", 3: "Thu", 4: "Fri"}),
        # entry_ts is stored in UTC; IST = UTC + 5:30, bucket by IST hour of the entry bar
        entry_time=pd.to_datetime(df["entry_ts_utc"]).dt.tz_localize("UTC").dt.tz_convert(IST).dt.strftime("%Hh")
        if "entry_ts_utc" in df else None)
    t = pattern_table(d, ["setup", "level", "method", "volatility", "gap_bucket", "trend_bucket", "weekday",
                          "entry_time", "symbol"], min_n)
    if not t.empty:
        pred = []
        for r in t.itertuples():
            pred.append(d.loc[d[r.factor].astype(str) == str(r.value), "p"].mean())
        t["avg_predicted"] = pred
        t["model_bias"] = t["avg_predicted"] - t["win_rate"]   # > 0: model too optimistic in this bucket
    return t


def pattern_table(trades: pd.DataFrame, group_cols: list[str], min_n: int = 10) -> pd.DataFrame:
    """Win rate by group vs overall. trades: one row per resolved trade with `win` (0/1), `net` and group columns.
    `significant_worse` = the group's 95% CI upper bound is below the overall win rate."""
    overall = trades["win"].mean() if len(trades) else float("nan")
    out = []
    for col in group_cols:
        for val, g in trades.groupby(col, dropna=False, observed=True):
            if len(g) < min_n:
                continue
            lo, hi = wilson_ci(int(g["win"].sum()), len(g))
            out.append({"factor": col, "value": val, "n": len(g), "win_rate": g["win"].mean(), "ci_low": lo,
                        "ci_high": hi, "avg_net": g["net"].mean(), "overall_win_rate": overall,
                        "significant_worse": hi < overall, "significant_better": lo > overall})
    return pd.DataFrame(out)
