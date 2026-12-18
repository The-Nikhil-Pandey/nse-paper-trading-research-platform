"""Cost calculator selection by config (`costs.calculator`)."""
from __future__ import annotations

from functools import lru_cache

from pt.config import get_settings, load_yaml
from pt.costs.base import CostCalculator


def get_cost_rates() -> dict:
    return load_yaml(get_settings().costs["file"].split("/")[-1])


@lru_cache
def get_cost_calculator(name: str | None = None) -> CostCalculator:
    cfg = get_settings().costs
    name = name or cfg["calculator"]
    if name == "config":
        from pt.costs.config_calculator import ConfigCostCalculator
        return ConfigCostCalculator(get_cost_rates())
    if name == "angelone":
        raise NotImplementedError("AngelOneCostCalculator is built in Phase 6")
    raise ValueError(f"unknown cost calculator {name!r}")
