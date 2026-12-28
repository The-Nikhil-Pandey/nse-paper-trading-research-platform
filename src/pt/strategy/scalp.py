"""Real-time intraday scalp signals, evaluated on each completed 5m bar (live paper only).

Not a pre-frozen plan: fires when the chart condition appears, using only bars already
closed. Creates DailyCandidate + Suggestion + PaperTrade rows the same way freeze_plan does,
tagged model_version='scalp-live-v1' so results are evaluated separately from the daily model.
"""
from __future__ import annotations

import math
from datetime import date, datetime

import pandas as pd
from sqlalchemy import insert, select

from pt.calendar.trading import IST, UTC
from pt.config import get_settings
from pt.db.engine import session_scope
from pt.db.models import DailyCandidate, PaperTrade, Suggestion, TradeEvent
from pt.evaluation.forward import execution_protocol


def _vwap(b: pd.DataFrame) -> pd.Series:
    tp = (b["high"] + b["low"] + b["close"]) / 3
    v = b["volume"].clip(lower=0)
    return (tp * v).cumsum() / v.cumsum().replace(0, pd.NA)


def signals_for(sym: str, bars: pd.DataFrame, atr: float, open_price: float) -> list[dict]:
    """bars: today's completed 5m bars (chronological). Returns scalp signal dicts."""
    if len(bars) < 12 or not (atr > 0):
        return []
    c, h, l, v = bars["close"], bars["high"], bars["low"], bars["volume"]  # noqa: E741
    last, prev = bars.iloc[-1], bars.iloc[-2]
    vwap = _vwap(bars)
    vol_avg = v.iloc[:-1].tail(12).mean()
    vol_surge = bool(v.iloc[-1] > 1.5 * vol_avg) if vol_avg > 0 else False
    orh = h.iloc[:6].max()          # opening range 09:15-09:45
    orl = l.iloc[:6].min()
    v_now = float(vwap.iloc[-1]) if pd.notna(vwap.iloc[-1]) else float("nan")
    out = []

    # 1) ORB momentum: close breaks the opening range with volume, trend continuation
    if vol_surge and prev["close"] <= orh < last["close"]:
        out.append({"setup": "scalp_orb_break", "side": "buy", "entry": float(last["close"]),
                    "stop": float(last["close"]) - 0.35 * atr, "target": float(last["close"]) + 0.5 * atr,
                    "reason": f"ORB breakout above {orh:.1f} on {v.iloc[-1] / max(vol_avg, 1):.1f}x volume"})
    elif vol_surge and prev["close"] >= orl > last["close"]:
        out.append({"setup": "scalp_orb_break", "side": "sell", "entry": float(last["close"]),
                    "stop": float(last["close"]) + 0.35 * atr, "target": float(last["close"]) - 0.5 * atr,
                    "reason": f"ORB breakdown below {orl:.1f} on {v.iloc[-1] / max(vol_avg, 1):.1f}x volume"})

    # 2) VWAP reclaim / rejection: price crosses the running VWAP of the session
    if math.isfinite(v_now):
        below_n = (c.iloc[-4:-1] < vwap.iloc[-4:-1]).sum()
        above_n = (c.iloc[-4:-1] > vwap.iloc[-4:-1]).sum()
        if below_n == 3 and prev["close"] < float(vwap.iloc[-2]) and last["close"] > v_now:
            out.append({"setup": "scalp_vwap_reclaim", "side": "buy", "entry": float(last["close"]),
                        "stop": v_now - 0.25 * atr, "target": float(last["close"]) + 0.35 * atr,
                        "reason": f"reclaimed VWAP {v_now:.1f} after 3 bars below"})
        elif above_n == 3 and prev["close"] > float(vwap.iloc[-2]) and last["close"] < v_now:
            out.append({"setup": "scalp_vwap_reject", "side": "sell", "entry": float(last["close"]),
                        "stop": v_now + 0.25 * atr, "target": float(last["close"]) - 0.35 * atr,
                        "reason": f"lost VWAP {v_now:.1f} after 3 bars above"})

    # 3) Momentum burst: 3 same-direction bars + volume → continuation scalp
    bodies = c.diff()
    if vol_surge and (bodies.iloc[-3:] > 0).all() and last["close"] > h.iloc[-4:-1].max():
        out.append({"setup": "scalp_momentum", "side": "buy", "entry": float(last["close"]),
                    "stop": float(l.iloc[-1]), "target": float(last["close"]) + 0.4 * atr,
                    "reason": "3-bar momentum burst, volume surge"})
    elif vol_surge and (bodies.iloc[-3:] < 0).all() and last["close"] < l.iloc[-4:-1].min():
        out.append({"setup": "scalp_momentum", "side": "sell", "entry": float(last["close"]),
                    "stop": float(h.iloc[-1]), "target": float(last["close"]) - 0.4 * atr,
                    "reason": "3-bar momentum drop, volume surge"})
    return [s for s in out if s["stop"] > 0 and abs(s["target"] - s["entry"]) > 0]


def _closed_scalp_stats(day: date) -> dict[tuple[str, str], list[float]]:
    """Recent closed scalp nets per (symbol, setup) over the last 15 live sessions."""
    from sqlalchemy import desc
    with session_scope() as s:
        rows = s.execute(
            select(Suggestion.symbol, Suggestion.setup, PaperTrade.net)
            .join(PaperTrade, PaperTrade.suggestion_id == Suggestion.id)
            .where(PaperTrade.run_mode == "live", PaperTrade.final.is_(True),
                   PaperTrade.net.is_not(None), PaperTrade.trade_date <= day,
                   Suggestion.model_version.like("scalp-live%"))
            .order_by(desc(PaperTrade.trade_date))).all()
    stats: dict[tuple[str, str], list[float]] = {}
    for sym, setup, net in rows:
        bucket = stats.setdefault((sym, setup), [])
        if len(bucket) < 15:
            bucket.append(float(net))
    return stats


def day_bias(live_bars: dict[str, pd.DataFrame], opens: dict[str, float]) -> str:
    """Session breadth: share of symbols trading above their day open.
    >=0.6 -> long-only, <=0.4 -> short-only, else both."""
    above = [1 for sym, op in opens.items()
             if sym in live_bars and len(live_bars[sym]) and live_bars[sym].iloc[-1]["close"] > op]
    breadth = len(above) / len(opens) if opens else 0.5
    return "long" if breadth >= 0.6 else ("short" if breadth <= 0.4 else "both")


def take_scalps(day: date, now: datetime, live_bars: dict[str, pd.DataFrame], atrs: dict[str, float],
                opens: dict[str, float], calc, notional: float, max_open: int, cutoff: str,
                diag_out: dict | None = None, bias: str = "both", throttle_min: int = 8) -> list[dict]:
    """Create scalp paper trades from live signals. live_bars: {sym: today's 5m df}.

    diag_out, when provided, is filled with per-run diagnostics: how many raw signals each
    symbol produced and how many were skipped for each reason (no_atr, done, qty, rr, ev)."""
    cutoff_t = datetime.strptime(cutoff, "%H:%M").time()
    now = now.astimezone(IST)
    valid_from = pd.Timestamp(now).ceil("5min").to_pydatetime()
    valid_until = datetime.combine(day, cutoff_t, IST)
    if now.date() != day or valid_from >= valid_until:
        return []
    created_at = now.astimezone(UTC).replace(tzinfo=None)
    valid_from = valid_from.astimezone(UTC).replace(tzinfo=None)
    valid_until = valid_until.astimezone(UTC).replace(tzinfo=None)
    with session_scope() as s:
        open_n = s.execute(select(PaperTrade).where(PaperTrade.run_mode == "live",
                                                  PaperTrade.trade_date == day,
                                                  PaperTrade.final.is_(False))).scalars().all()
        done = {(r[0], r[1]) for r in s.execute(
            select(Suggestion.symbol, Suggestion.setup).where(Suggestion.run_mode == "live",
                                                            Suggestion.trade_date == day))}
    created, slots = [], max_open - len(open_n)
    stats = _closed_scalp_stats(day)
    if diag_out is not None:
        diag_out.setdefault("filtered", {})
        diag_out["open_positions"] = len(open_n)
        diag_out["bias"] = bias
    for sym, bars in live_bars.items():
        if slots <= 0:
            break
        atr, op = atrs.get(sym), opens.get(sym)
        if atr is None or op is None:
            if diag_out is not None:
                diag_out.setdefault("skipped", {})[sym] = "no atr/open history"
            continue
        sigs = signals_for(sym, bars, atr, op)
        if diag_out is not None:
            diag_out.setdefault("signals", {})[sym] = len(sigs)
        for sig in sigs:
            if slots <= 0:
                break
            if bias != "both" and ((bias == "long" and sig["side"] != "buy")
                                   or (bias == "short" and sig["side"] != "sell")):
                if diag_out is not None:
                    diag_out["filtered"]["regime_bias"] = \
                        diag_out["filtered"].get("regime_bias", 0) + 1
                continue
            recent = stats.get((sym, sig["setup"]), [])
            if len(recent) >= throttle_min and sum(recent) < 0:
                if diag_out is not None:
                    diag_out["filtered"]["learned_throttle"] = \
                        diag_out["filtered"].get("learned_throttle", 0) + 1
                continue
            if (sym, sig["setup"]) in done:
                if diag_out is not None:
                    diag_out["filtered"]["already_done"] = \
                        diag_out["filtered"].get("already_done", 0) + 1
                continue
            from pt.paper.pnl import quantity_for
            qty = quantity_for(notional, sig["entry"])
            if qty == 0:
                if diag_out is not None:
                    diag_out["filtered"]["qty_zero"] = diag_out["filtered"].get("qty_zero", 0) + 1
                continue
            risk, reward = abs(sig["entry"] - sig["stop"]), abs(sig["target"] - sig["entry"])
            rr = reward / risk if risk else 0
            if rr < 0.3:
                if diag_out is not None:
                    diag_out["filtered"]["low_rr"] = diag_out["filtered"].get("low_rr", 0) + 1
                continue
            from pt.paper.pnl import expected_net
            strat = get_settings().strategy
            ev = expected_net(calc, strat["segment"], sig["side"], "limit", sig["entry"], sig["target"],
                              sig["stop"], qty, 0.55, strat["slippage_bps"])
            if ev["net_expected"] < max(0, strat["min_net_expected_profit"]) or ev["net_win"] <= 0:
                if diag_out is not None:
                    diag_out["filtered"]["negative_ev"] = \
                        diag_out["filtered"].get("negative_ev", 0) + 1
                continue
            with session_scope() as s:
                cid = s.execute(insert(DailyCandidate).values(
                    run_mode="live", trade_date=day, symbol=sym, pivot_method="live",
                    setup=sig["setup"], base_setup=sig["setup"], side=sig["side"], kind="limit",
                    entry_level="LIVE", entry=sig["entry"], target=sig["target"], stop=sig["stop"],
                    atr=atr, open=op, qty=qty, rr=rr,
                    features={"source": "scalp-live", "bars": len(bars), "feed": bars.attrs.get("feed"),
                              "probability_basis": "assumed_heuristic", "fill_model": "strict-bars-v2",
                              "execution_protocol": execution_protocol()},
                    model_version="scalp-live-v1", p=0.55, ev_net=ev["net_expected"])).inserted_primary_key[0]
                sid = s.execute(insert(Suggestion).values(
                    run_mode="live", trade_date=day, symbol=sym, candidate_id=cid, side=sig["side"],
                    setup=sig["setup"], pivot_method="live", entry_level="LIVE", entry=sig["entry"],
                    entry_rule=(f"{sig['side'].upper()} LIMIT @ {sig['entry']:.2f}; "
                                "next eligible 5m bar trade-through only"),
                    target=sig["target"], stop=sig["stop"], rr=rr, qty=qty,
                    gross_expected=ev["gross_expected"], costs_expected=ev["costs_expected"],
                    net_expected=ev["net_expected"],
                    net_if_win=ev["net_win"], net_if_loss=ev["net_loss"],
                    probability=0.55, prob_ci_low=None, prob_ci_high=None, confidence="scalp",
                    reason=sig["reason"], top_features=[],
                    valid_from=valid_from, valid_until=valid_until,
                    model_version="scalp-live-v1", content_hash="")).inserted_primary_key[0]
                pid = s.execute(insert(PaperTrade).values(
                    suggestion_id=sid, run_mode="live", trade_date=day, symbol=sym, status="waiting",
                    qty=qty)).inserted_primary_key[0]
                s.execute(insert(TradeEvent).values(paper_trade_id=pid, ts=created_at, event="created",
                                                    price=sig["entry"]))
            created.append({"symbol": sym, **{k: sig[k] for k in ("setup", "side", "entry")}})
            done.add((sym, sig["setup"]))
            slots -= 1
    return created
