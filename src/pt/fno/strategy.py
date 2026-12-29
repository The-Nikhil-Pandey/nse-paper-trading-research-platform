"""Futures scalp signals from tick-built 5m candles: ORB break + VWAP reclaim/reject.
Gated by session-regime breadth, EV-after-costs, and a learned per-(underlying,setup)
throttle. Paper-only signals; execution is simulated by the tick watcher.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from pt.fno.config import FnoSettings
from pt.fno.costs import round_trip
from pt.fno.instruments import FuturesContract
from pt.fno.tickbars import atr, opening_present

SETUPS = {"fno_orb_break", "fno_orb_break_dn", "fno_vwap_reclaim", "fno_vwap_reject"}
PROB = 0.55                       # heuristic, like equity scalp-live-v1


@dataclass
class Signal:
    underlying: str
    contract: FuturesContract
    side: str
    setup: str
    entry: float
    target: float
    stop: float
    qty_lots: int
    qty_units: int
    ev_net: float
    reason: str


def _vwap(frame: pd.DataFrame) -> float:
    tp = (frame["high"] + frame["low"] + frame["close"]) / 3
    vol = frame["volume"].clip(lower=1)
    return float((tp * vol).sum() / vol.sum())


def regime_bias(frames: dict[str, pd.DataFrame], cfg: FnoSettings) -> str:
    """'long' | 'short' | 'both' from breadth of underlyings above their day open."""
    ups = tot = 0
    for frame in frames.values():
        if len(frame) >= 2 and opening_present(frame, 1):
            tot += 1
            ups += int(frame.iloc[-1]["close"] > frame.iloc[0]["open"])
    if not tot:
        return "both"
    frac = ups / tot
    if frac >= cfg.strategy.regime_long_pct:
        return "long"
    if frac <= cfg.strategy.regime_short_pct:
        return "short"
    return "both"


def _size(entry: float, lot: int, cfg: FnoSettings) -> tuple[int, int]:
    budget = cfg.paper.capital / cfg.paper.max_open
    per_lot_margin = entry * lot * cfg.paper.margin_pct
    lots = min(cfg.paper.max_lots_per_trade, int(budget // per_lot_margin))
    return lots, lots * lot


def _check(sig_side: str, entry: float, a: float, cfg: FnoSettings,
           contract: FuturesContract) -> Signal | None:
    if a <= 0:
        return None
    if sig_side == "buy":
        target, stop = entry + cfg.strategy.atr_target * a, entry - cfg.strategy.atr_stop * a
    else:
        target, stop = entry - cfg.strategy.atr_target * a, entry + cfg.strategy.atr_stop * a
    lots, units = _size(entry, contract.lot_size, cfg)
    if lots <= 0:
        return None
    dirn = 1 if sig_side == "buy" else -1
    gross = dirn * (target - entry) * units
    net = gross - round_trip(entry, target, units, sig_side)["total"]
    if net <= cfg.strategy.min_ev:
        return None
    rr = abs(target - entry) / max(abs(entry - stop), 1e-9)
    return Signal(underlying=contract.underlying, contract=contract, side=sig_side,
                  setup="", entry=entry, target=target, stop=stop, qty_lots=lots,
                  qty_units=units, ev_net=net, reason=f"rr={rr:.2f}")


def signal_for(frame: pd.DataFrame, contract: FuturesContract, cfg: FnoSettings,
               bias: str) -> Signal | None:
    if len(frame) < cfg.strategy.min_bars:
        return None
    a = atr(frame)
    if a <= 0:
        return None
    last = frame.iloc[-1]
    orb = frame.iloc[:cfg.strategy.orb_bars]
    orb_valid = opening_present(frame, cfg.strategy.orb_bars)
    vol_avg = frame["volume"].iloc[-13:-1].mean() if len(frame) > 13 else frame["volume"].mean()
    vwap = _vwap(frame) if opening_present(frame, len(frame)) else None
    entry = float(last["close"])
    surge = last["volume"] >= cfg.strategy.vol_surge * vol_avg

    cand: tuple[str, str] | None = None
    if orb_valid and entry > orb["high"].max() and surge:
        cand = ("buy", "fno_orb_break")
    elif orb_valid and entry < orb["low"].min() and surge:
        cand = ("sell", "fno_orb_break_dn")
    elif (vwap is not None and len(frame) >= 3 and frame.iloc[-2]["close"] < vwap <= entry
          and last["low"] > frame["low"].iloc[-3:-1].min()):
        cand = ("buy", "fno_vwap_reclaim")
    elif (vwap is not None and len(frame) >= 3 and frame.iloc[-2]["close"] > vwap >= entry
          and last["high"] < frame["high"].iloc[-3:-1].max()):
        cand = ("sell", "fno_vwap_reject")
    if cand is None:
        return None
    side, setup = cand
    if bias == "long" and side != "buy":
        return None
    if bias == "short" and side != "sell":
        return None
    sig = _check(side, entry, a, cfg, contract)
    if sig:
        sig.setup = setup
        sig.reason = f"{setup} {sig.reason}"
    return sig
