"""Run the Phase 2 experiment and write reports/phase2_metrics.json (development helper)."""
import json
import os
import sys

import pandas as pd

from pt.logging_setup import setup_logging
from pt.model.dataset import build_dataset
from pt.model.experiment import dump, run

setup_logging()
os.makedirs("artifacts", exist_ok=True)
os.makedirs("reports", exist_ok=True)
if "--rebuild" in sys.argv or not os.path.exists("artifacts/dataset.pkl"):
    build_dataset().to_pickle("artifacts/dataset.pkl")
ds = pd.read_pickle("artifacts/dataset.pkl")
HOLDOUT = "--holdout" in sys.argv
out = run(ds, evaluate_holdout=HOLDOUT)
dump(out["report"], "reports/phase2_metrics.json" if HOLDOUT else "artifacts/dev_metrics.json")
r = out["report"]
print(json.dumps(r["data"], indent=1, default=str))
for name, v in r["variants"].items():
    c = v["classification"]
    print(f"\n== {name}: n={c['n']} base={c['base_rate']:.3f} auc={c.get('auc', 0):.3f} "
          f"brier={c['brier']:.4f} (baseline {c['brier_baseline']:.4f})")
    for k, t in v["policies"].items():
        if t["trades"]:
            print(f"  {k}: trades={t['trades']} win={t['win_rate']:.3f} ci={[round(x, 3) for x in t['win_rate_ci95']]}"
                  f" avg_net={t['avg_net']:.0f} pf={t['profit_factor']:.2f} dd={t['max_drawdown']:.0f}")
        else:
            print(f"  {k}: no trades")
    b = v["baseline_one_per_symbol_day"]
    print(f"  baseline(1/sym/day): trades={b['trades']} win={b['win_rate']:.3f} avg_net={b['avg_net']:.0f}")
print("\nselected:", r["selected_variant"])
if not HOLDOUT:
    sys.exit(0)
h = r["holdout"]
c = h["classification"]
print(f"HOLDOUT: n={c['n']} base={c['base_rate']:.3f} auc={c.get('auc', 0):.3f} brier={c['brier']:.4f} "
      f"(baseline {c['brier_baseline']:.4f})")
for k, t in h["policies"].items():
    print(" ", k, {kk: (round(vv, 3) if isinstance(vv, float) else vv) for kk, vv in t.items()
                   if kk in ("trades", "win_rate", "win_rate_ci95", "avg_net", "profit_factor", "max_drawdown",
                             "total_net", "p_value_mean_net_gt_0")})
print("calibration holdout:")
for row in h["calibration"]:
    print(f"  {row['bin']}: n={row['n']} pred={row['predicted']:.3f} actual={row['actual']:.3f}")
print("top features:", list(h["feature_importance_top15"])[:10])
