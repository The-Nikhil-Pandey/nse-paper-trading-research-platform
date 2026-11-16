"""Compare Angel One candles against stored yfinance bars.

Run on the VPS: .venv/bin/python scripts/compare_providers.py [SYMBOL]
Checks: (a) daily closes match across the Aug-2025 bonus split (adjustment correct),
(b) 5m bars match on overlapping recent days within tolerance.
"""
import sys
from datetime import UTC, datetime, timedelta

from pt.config import get_settings
from pt.data.factory import get_provider
from pt.data.ingest import load_bars

sym_code = sys.argv[1] if len(sys.argv) > 1 else "HDFCBANK"
cfg = get_settings()
sym = cfg.symbol(sym_code)
angel = get_provider("angelone")

now = datetime.now(UTC)

# --- daily, 60 days around and after the 2025-08 bonus --------------------
a = angel.get_bars(sym, "1d", datetime(2025, 7, 20, tzinfo=UTC), now)
y = load_bars(sym.code, "1d", provider="yfinance")
m = a.merge(y[["ts", "close"]], on="ts", suffixes=("_angel", "_yf"))
m["reldiff"] = (m["close_angel"] - m["close_yf"]).abs() / m["close_yf"]
print(f"daily overlap rows={len(m)} max|reldiff|={m['reldiff'].max():.6f} "
      f"median={m['reldiff'].median():.6f}")
print(m.loc[m["reldiff"] > 0.002, ["ts", "close_angel", "close_yf"]].head(10).to_string())

# --- 5m, last 10 days ------------------------------------------------------
a5 = angel.get_bars(sym, "5m", now - timedelta(days=10), now)
y5 = load_bars(sym.code, "5m", provider="yfinance")
m5 = a5.merge(y5[["ts", "close", "volume"]], on="ts", suffixes=("_angel", "_yf"))
m5["reldiff"] = (m5["close_angel"] - m5["close_yf"]).abs() / m5["close_yf"].clip(lower=1e-9)
only_a = len(a5) - len(m5)
only_y = len(y5[y5["ts"] >= a5["ts"].min()]) - len(m5) if not a5.empty else 0
print(f"5m angel_rows={len(a5)} matched={len(m5)} only_angel={only_a} only_yf={only_y} "
      f"max|reldiff|={m5['reldiff'].max():.6f} median={m5['reldiff'].median():.6f}")
print(m5.loc[m5["reldiff"] > 0.005, ["ts", "close_angel", "close_yf"]].head(10).to_string())
