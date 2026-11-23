"""Candidate setups for a trade date, built only from information available before entries start
(pivots from D-1, ATR as of D-1, and D's open)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SetupSpec:
    name: str
    side: str          # buy | sell
    kind: str          # limit | stop
    entry: str         # pivot level name
    target: str
    stop_atr: float


@dataclass
class Candidate:
    symbol: str
    trade_date: object
    setup: str
    side: str
    kind: str
    entry_level: str
    entry: float
    target: float
    stop: float
    atr: float
    open: float

    @property
    def direction(self) -> int:
        return 1 if self.side == "buy" else -1

    @property
    def reward(self) -> float:
        return abs(self.target - self.entry)

    @property
    def risk(self) -> float:
        return abs(self.entry - self.stop)

    @property
    def rr(self) -> float:
        return self.reward / self.risk if self.risk > 0 else 0.0


def parse_specs(cfg: dict) -> list[SetupSpec]:
    """Expand each configured setup into its (target, stop_atr) grid. Name: '<setup>|T=<level>|S=<atr>'."""
    out = []
    for name, v in cfg.items():
        targets = v.get("targets") or [v["target"]]
        stops = v["stop_atr"] if isinstance(v["stop_atr"], list) else [v["stop_atr"]]
        for t in targets:
            for s in stops:
                out.append(SetupSpec(name=f"{name}|T={t}|S={s}", side=v["side"], kind=v["kind"], entry=v["entry"],
                                     target=t, stop_atr=float(s)))
    return out


def make_candidate(spec: SetupSpec, symbol: str, trade_date, levels: dict[str, float], atr: float,
                   open_price: float, min_rr: float = 0.0) -> Candidate | None:
    """Return the candidate if it is valid at the open, else None."""
    if spec.entry not in levels or spec.target not in levels:
        return None                                          # e.g. VWAP setups on days without intraday history
    e, t = levels[spec.entry], levels[spec.target]
    if not (atr > 0) or any(x != x for x in (e, t, open_price)):  # NaN guard
        return None
    d = 1 if spec.side == "buy" else -1
    s = e - d * spec.stop_atr * atr
    if d * (t - e) <= 0 or abs(t - e) / abs(e - s) < min_rr:
        return None
    # open must be on the side from which the order would be triggered later
    if spec.kind == "limit" and not d * (open_price - e) > 0:
        return None
    if spec.kind == "stop" and not d * (e - open_price) > 0:
        return None
    return Candidate(symbol, trade_date, spec.name, spec.side, spec.kind, spec.entry, e, t, s, atr, open_price)
