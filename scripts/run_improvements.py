"""Run the improvement ladder on development walk-forward only (development helper)."""
import os
import sys

import pandas as pd

from pt.logging_setup import setup_logging
from pt.model.dataset import build_dataset
from pt.model.experiment import dump, improvement_study

setup_logging()
os.makedirs("artifacts", exist_ok=True)
if "--rebuild" in sys.argv or not os.path.exists("artifacts/dataset_universe.pkl"):
    build_dataset().to_pickle("artifacts/dataset_universe.pkl")
ds = pd.read_pickle("artifacts/dataset_universe.pkl")
print("rows:", len(ds), "triggered:", int(ds.triggered.sum()), "symbols:", ds.symbol.nunique())
r = improvement_study(ds)
dump(r, "reports/phase3_improvements.json")
for name, s in r["steps"].items():
    c = s["classification"]
    print(f"\n== {name}: {s['description']}\n   train rows={s['n_train_rows']} eval n={c['n']} "
          f"auc={c.get('auc', 0):.3f} brier={c['brier']:.4f} (baseline {c['brier_baseline']:.4f}) -> {s['decision']}")
    for k, t in s["policies"].items():
        if t["trades"]:
            print(f"   {k}: trades={t['trades']} win={t['win_rate']:.3f} ci={[round(x, 2) for x in t['win_rate_ci95']]}"
                  f" avg_net={t['avg_net']:.0f} pf={t['profit_factor']:.2f}")
        else:
            print(f"   {k}: no trades")
print("\naccepted configuration:", r["accepted"])
