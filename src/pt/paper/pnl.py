"""Paper trade P&L after slippage and all costs."""
from __future__ import annotations

import math
from dataclasses import dataclass

from pt.costs.base import CostBreakdown, CostCalculator


@dataclass
class TradePnL:
    qty: int
    entry_fill: float
    exit_fill: float
    gross: float
    costs: CostBreakdown
    net: float


def quantity_for(capital: float, price: float) -> int:
    return max(int(math.floor(capital / price)), 0)


def trade_pnl(calc: CostCalculator, segment: str, side: str, kind: str, entry_price: float, exit_price: float,
              exit_reason: str, qty: int, slippage_bps: float) -> TradePnL:
    """Slippage hits market-type fills only: stop entries, and stop / time exits. Limit fills
    (limit entries, targets) are filled at the limit price."""
    d = 1 if side == "buy" else -1
    slip = slippage_bps / 1e4
    entry_fill = entry_price * (1 + d * slip) if kind == "stop" else entry_price
    exit_fill = exit_price * (1 - d * slip) if exit_reason in ("stop", "time") else exit_price
    gross = d * (exit_fill - entry_fill) * qty
    costs = calc.round_trip(segment, side, entry_fill, exit_fill, qty)
    return TradePnL(qty, entry_fill, exit_fill, gross, costs, gross - costs.total)


def expected_net(calc: CostCalculator, segment: str, side: str, kind: str, entry: float, target: float,
                 stop: float, qty: int, p_win: float, slippage_bps: float) -> dict:
    """Expected net profit = p * net(win) + (1-p) * net(loss). Time exits are not modelled here
    (conservative: a non-win is treated as a full stop-out)."""
    win = trade_pnl(calc, segment, side, kind, entry, target, "target", qty, slippage_bps)
    loss = trade_pnl(calc, segment, side, kind, entry, stop, "stop", qty, slippage_bps)
    exp_costs = p_win * win.costs.total + (1 - p_win) * loss.costs.total
    exp_gross = p_win * win.gross + (1 - p_win) * loss.gross
    return {"net_win": win.net, "net_loss": loss.net, "gross_expected": exp_gross,
            "costs_expected": exp_costs, "net_expected": exp_gross - exp_costs,
            "breakeven_p": -loss.net / (win.net - loss.net) if win.net > loss.net else 1.0}
