import json
import sys

sys.path.insert(0, "src")
from pt.api.queries import overview, trades  # noqa: E402

d = overview("live")
print(json.dumps({k: d[k] for k in ["day", "market_status", "decision", "today", "period_pnl",
                                    "cum_net", "trades"]}, default=str, indent=1))
print("suggestions:", len(d["suggestions"]))
for t in trades("live")[:8]:
    print(t["trade_date"], t["symbol"], t["side"], t["status"], t["net"], "p=", t["probability"])
