from __future__ import annotations

from functools import lru_cache

import yaml
from pydantic import BaseModel

from pt.config import ROOT


class UnderlyingCfg(BaseModel):
    code: str
    scrip: str                          # scrip-master `name` for FUTSTK/FUTIDX rows


class FnoPaperCfg(BaseModel):
    capital: float = 500000
    margin_pct: float = 0.14
    max_open: int = 3
    max_lots_per_trade: int = 2
    slippage_pct: float = 0.0005
    square_off: str = "15:15"
    require_live_quotes: bool = True
    max_quote_age_s: float = 15


class FnoCostsCfg(BaseModel):
    brokerage_flat: float = 20
    stt_sell_pct: float = 0.0002
    txn_pct: float = 0.0000173
    sebi_pct: float = 0.000001
    gst_pct: float = 0.18
    stamp_buy_pct: float = 0.00002


class FnoStrategyCfg(BaseModel):
    min_bars: int = 12
    orb_bars: int = 6
    vol_surge: float = 1.5
    atr_stop: float = 0.5
    atr_target: float = 1.0
    min_ev: float = 0
    regime_long_pct: float = 0.60
    regime_short_pct: float = 0.40
    throttle_lookback: int = 15
    throttle_min_n: int = 5
    expiry_buffer_days: int = 2
    setup_cooldown_min: int = 45
    max_per_underlying_day: int = 4


class FnoSettings(BaseModel):
    db_name: str = "paper_trading_fo"
    underlyings: dict[str, list[UnderlyingCfg]]
    paper: FnoPaperCfg = FnoPaperCfg()
    costs: FnoCostsCfg = FnoCostsCfg()
    strategy: FnoStrategyCfg = FnoStrategyCfg()

    @property
    def all_underlyings(self) -> list[UnderlyingCfg]:
        return self.underlyings.get("indices", []) + self.underlyings.get("stocks", [])

    def index_codes(self) -> set[str]:
        return {u.code for u in self.underlyings.get("indices", [])}


@lru_cache
def get_fno_settings() -> FnoSettings:
    raw = yaml.safe_load((ROOT / "config" / "fno.yaml").read_text(encoding="utf-8")) or {}
    return FnoSettings.model_validate(raw)
