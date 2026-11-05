"""Print summary tables for the Phase 2 report from reports/phase2_metrics.json + the promoted model."""
import json

import pandas as pd

from pt.model.registry import load_promoted

r = json.load(open("reports/phase2_metrics.json", encoding="utf-8"))
pd.set_option("display.width", 200)
ps = pd.DataFrame(r["per_setup_holdout"])
ps["base"] = ps["setup"].str.split("|").str[0]
w = ps.assign(wn=ps.win_rate * ps.n, nn=ps.avg_net * ps.n)
g = w.groupby("base").agg(n=("n", "sum"), wn=("wn", "sum"), nn=("nn", "sum"))
print("HOLDOUT by base setup (all triggered, no model):")
print((g.assign(win_rate=g.wn / g.n, avg_net=g.nn / g.n)[["n", "win_rate", "avg_net"]]).round(3))
print("\nHOLDOUT by pivot method:")
print(pd.DataFrame(r["pivot_method_holdout"]))
print("\nWF folds (selected):")
print(pd.DataFrame(r["variants"][r["selected_variant"]]["folds"]))
print("\nbaselines holdout:", {k: {kk: round(vv, 3) if isinstance(vv, float) else vv for kk, vv in v.items()
                                   if kk in ("trades", "win_rate", "avg_net", "profit_factor", "max_drawdown",
                                             "total_net", "total_costs")}
                               for k, v in r["holdout"].items() if k.startswith("baseline")})
ver, m = load_promoted()
print("\npromoted:", ver, m.calib_method, m.train_range, "loss factors:", m.loss_factor)
