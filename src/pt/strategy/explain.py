"""Plain-language reasons for a suggestion."""
from __future__ import annotations

import pandas as pd

LABELS = {
    "reward_atr": "target distance (in ATRs)", "risk_atr": "stop distance (in ATRs)", "rr": "risk-to-reward",
    "entry_dist_open_atr": "distance of the open from the entry", "entry_minutes": "time of entry",
    "atr_pct": "daily volatility (ATR %)", "vol_10": "10-day volatility", "vol_20": "20-day volatility",
    "vol_ratio_10_60": "short vs long volatility", "range_pct": "yesterday's range", "range_atr": "yesterday's range",
    "body_atr": "yesterday's candle body", "close_loc": "where yesterday closed in its range",
    "volume_chg": "yesterday's volume vs average", "dist_sma20": "price vs 20-day average",
    "dist_sma50": "price vs 50-day average", "sma20_slope5": "20-day trend slope", "rsi14": "RSI(14)",
    "ret_1": "1-day return", "ret_3": "3-day return", "ret_5": "5-day return", "ret_10": "10-day return",
    "pivot_width_atr": "pivot band width", "dow": "day of week", "open_gap_atr": "opening gap",
    "open_gap_pct": "opening gap %", "open_zone": "open position in the pivot zones",
    "nifty_ret_1": "NIFTY 1-day return", "nifty_ret_5": "NIFTY 5-day return",
    "nifty_dist_sma20": "NIFTY vs its 20-day average", "nifty_vol_20": "NIFTY volatility",
    "bank_ret_1": "BANKNIFTY 1-day return", "bank_ret_5": "BANKNIFTY 5-day return",
    "bank_dist_sma20": "BANKNIFTY vs its 20-day average", "bank_vol_20": "BANKNIFTY volatility",
    "vix_level": "India VIX level", "vix_chg_5": "India VIX 5-day change",
    "rel_strength_5": "stock strength vs NIFTY (5d)", "is_buy": "trade direction", "is_limit": "order type",
}

SETUP_TEXT = {
    "s1_bounce": "buy the bounce at support S1", "s2_bounce": "buy the bounce at support S2",
    "r1_reject": "sell the rejection at resistance R1", "r2_reject": "sell the rejection at resistance R2",
    "r1_breakout": "buy the breakout above R1", "s1_breakdown": "sell the breakdown below S1",
}


def label(feature: str) -> str:
    if feature.startswith(("pc_dist_", "open_dist_")):
        lv = feature.split("_")[-1]
        return f"{'yesterday close' if feature.startswith('pc') else 'open'} vs {lv}"
    if "=" in feature:
        k, v = feature.split("=", 1)
        return f"{k.replace('_', ' ')} {v}"
    return LABELS.get(feature, feature)


def top_drivers(contrib: pd.Series, k: int = 3) -> list[dict]:
    c = contrib.sort_values(key=abs, ascending=False).head(k)
    return [{"feature": f, "label": label(f), "effect": "raises" if v > 0 else "lowers", "log_odds": round(float(v), 3)}
            for f, v in c.items()]


def reason_text(row: pd.Series, drivers: list[dict], window: tuple[str, str]) -> str:
    base = row["base_setup"]
    side = "BUY" if row["side"] == "buy" else "SELL"
    lines = [
        f"{side} {row['symbol']}: {SETUP_TEXT.get(base, base)} ({row['pivot_method']} pivots). "
        f"Entry {row['entry']:.2f} ({row['entry_level']}), target {row['target']:.2f} ({row['target_level']}), "
        f"stop {row['stop']:.2f} ({row['risk_atr']:.2f} ATR). Valid {window[0]}-{window[1]} IST.",
        f"Calibrated probability of target before stop: {row['p'] * 100:.0f}%; expected net after costs "
        f"Rs {row['ev_net']:.0f} (win Rs {row['net_win']:.0f} / loss Rs {row['net_loss']:.0f}).",
        "Main factors: " + "; ".join(f"{d['label']} {d['effect']} the probability" for d in drivers) + ".",
    ]
    return " ".join(lines)
