"""CostCalculator interface. Implementations: config-driven (now), Angel One brokerage API (Phase 6)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field

COMPONENTS = ("brokerage", "stt", "exchange_txn", "ipft", "sebi", "stamp_duty", "gst", "dp")


@dataclass
class CostBreakdown:
    brokerage: float = 0.0
    stt: float = 0.0
    exchange_txn: float = 0.0
    ipft: float = 0.0
    sebi: float = 0.0
    stamp_duty: float = 0.0
    gst: float = 0.0
    dp: float = 0.0
    legs: list[dict] = field(default_factory=list)

    @property
    def total(self) -> float:
        return sum(getattr(self, c) for c in COMPONENTS)

    def __add__(self, other: CostBreakdown) -> CostBreakdown:
        out = CostBreakdown(**{c: getattr(self, c) + getattr(other, c) for c in COMPONENTS})
        out.legs = self.legs + other.legs
        return out

    def to_dict(self) -> dict:
        d = asdict(self)
        d["total"] = self.total
        return d


class CostCalculator(ABC):
    name: str

    @abstractmethod
    def order_costs(self, segment: str, side: str, price: float, qty: int) -> CostBreakdown:
        """Charges for one executed order. side: 'buy' | 'sell'."""

    def round_trip(self, segment: str, entry_side: str, entry_price: float, exit_price: float,
                   qty: int) -> CostBreakdown:
        exit_side = "sell" if entry_side == "buy" else "buy"
        return self.order_costs(segment, entry_side, entry_price, qty) + \
            self.order_costs(segment, exit_side, exit_price, qty)
