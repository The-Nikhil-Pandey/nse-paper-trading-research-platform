"""Futures cost model — config-driven, paper-only. Estimates a round trip's
statutory charges so EV gates compare net-of-cost profit honestly."""
from __future__ import annotations

from pt.fno.config import get_fno_settings


def leg_costs(price: float, qty: int, side: str) -> dict:
    """Charges for ONE executed leg. side = 'buy'|'sell'."""
    c = get_fno_settings().costs
    turnover = price * qty
    brokerage = c.brokerage_flat
    stt = turnover * (c.stt_sell_pct if side == "sell" else 0.0)
    txn = turnover * c.txn_pct
    sebi = turnover * c.sebi_pct
    gst = (brokerage + txn + sebi) * c.gst_pct
    stamp = turnover * (c.stamp_buy_pct if side == "buy" else 0.0)
    total = brokerage + stt + txn + sebi + gst + stamp
    return {"brokerage": brokerage, "stt": stt, "txn": txn, "sebi": sebi,
            "gst": gst, "stamp": stamp, "total": total}


def round_trip(entry_price: float, exit_price: float, qty: int, side: str) -> dict:
    """Full trade costs: entry leg + exit leg. side = 'buy'|'sell' of the position."""
    exit_side = "sell" if side == "buy" else "buy"
    en, ex = leg_costs(entry_price, qty, side), leg_costs(exit_price, qty, exit_side)
    total = en["total"] + ex["total"]
    return {"entry": en, "exit": ex, "total": total}
