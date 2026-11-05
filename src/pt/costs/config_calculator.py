"""Cost calculator driven entirely by config/costs.yaml. No rate is hard-coded here.

Not modelled (documented): exchange rounding of STT/stamp to the rupee on contract notes,
and per-contract-note aggregation. Effect is a few paise to ~1 rupee per trade.
"""
from __future__ import annotations

from pt.costs.base import CostBreakdown, CostCalculator


def _applies(side_rule: str, side: str) -> bool:
    return side_rule == "both" or side_rule == side


class ConfigCostCalculator(CostCalculator):
    name = "config"

    def __init__(self, rates: dict):
        self.gst_pct = float(rates["gst_pct"])
        self.segments = rates["segments"]
        self.version = str(rates.get("version", ""))

    def order_costs(self, segment: str, side: str, price: float, qty: int) -> CostBreakdown:
        if side not in ("buy", "sell"):
            raise ValueError(f"side must be buy/sell, got {side!r}")
        if price <= 0 or qty <= 0:
            raise ValueError("price and qty must be positive")
        seg = self.segments[segment]
        turnover = price * qty

        b = seg["brokerage"]
        brokerage = float(b["flat_per_order"])
        if b.get("pct_per_order") is not None:
            brokerage = min(brokerage, turnover * float(b["pct_per_order"]) / 100)
        if b.get("min_per_order") is not None:
            brokerage = max(brokerage, float(b["min_per_order"]))

        def pct(key: str) -> float:
            r = seg[key]
            return turnover * float(r["pct"]) / 100 if _applies(r["side"], side) else 0.0

        stt, exch, ipft, stamp = pct("stt"), pct("exchange_txn"), pct("ipft"), pct("stamp_duty")
        sebi = turnover * float(seg["sebi"]["per_crore"]) / 1e7 if _applies(seg["sebi"]["side"], side) else 0.0
        gst = (brokerage + exch + sebi + ipft) * self.gst_pct / 100
        dp = float(seg.get("dp_charge_per_sell_scrip", 0.0)) if side == "sell" else 0.0
        cb = CostBreakdown(brokerage=brokerage, stt=stt, exchange_txn=exch, ipft=ipft, sebi=sebi,
                           stamp_duty=stamp, gst=gst, dp=dp)
        cb.legs = [{"segment": segment, "side": side, "price": price, "qty": qty, "turnover": turnover,
                    "total": cb.total}]
        return cb
