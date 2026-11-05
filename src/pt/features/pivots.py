"""Pivot levels from the PREVIOUS session's high, low, close (raw split-adjusted prices).

classic:   P=(H+L+C)/3, R1=2P-L, S1=2P-H, R2=P+(H-L), S2=P-(H-L), R3=H+2(P-L), S3=L-2(H-P)
fibonacci: P=(H+L+C)/3, R/S n = P +/- {0.382, 0.618, 1.000} * (H-L)
camarilla: P=(H+L+C)/3, R/S n = C +/- (H-L) * 1.1/{12, 6, 4}   (levels 1..3 of the camarilla set)
"""
from __future__ import annotations

import pandas as pd

LEVELS = ["S3", "S2", "S1", "P", "R1", "R2", "R3"]


def pivot_levels(h: float, l: float, c: float, method: str = "classic") -> dict[str, float]:  # noqa: E741
    p = (h + l + c) / 3.0
    rng = h - l
    if method == "classic":
        return {"P": p, "R1": 2 * p - l, "S1": 2 * p - h, "R2": p + rng, "S2": p - rng,
                "R3": h + 2 * (p - l), "S3": l - 2 * (h - p)}
    if method == "fibonacci":
        return {"P": p, "R1": p + 0.382 * rng, "S1": p - 0.382 * rng, "R2": p + 0.618 * rng,
                "S2": p - 0.618 * rng, "R3": p + rng, "S3": p - rng}
    if method == "camarilla":
        return {"P": p, "R1": c + rng * 1.1 / 12, "S1": c - rng * 1.1 / 12, "R2": c + rng * 1.1 / 6,
                "S2": c - rng * 1.1 / 6, "R3": c + rng * 1.1 / 4, "S3": c - rng * 1.1 / 4}
    raise ValueError(f"unknown pivot method {method!r}")


def pivot_table(daily: pd.DataFrame, method: str = "classic") -> pd.DataFrame:
    """Row for trade_date D holds levels computed from the previous available session (D-1).
    The first row has no previous session and is dropped. Uses only data strictly before D."""
    prev = daily[["high", "low", "close"]].shift(1)
    prev_date = pd.Series(daily.index, index=daily.index).shift(1)
    rows = {}
    for d, r in prev.iloc[1:].iterrows():
        rows[d] = pivot_levels(r["high"], r["low"], r["close"], method)
    out = pd.DataFrame.from_dict(rows, orient="index")[LEVELS]
    out["source_date"] = prev_date.iloc[1:]
    out.index.name = "trade_date"
    return out
