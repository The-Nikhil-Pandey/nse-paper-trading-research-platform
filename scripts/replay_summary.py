"""Print replay report + failure patterns (development helper)."""
import json

import pandas as pd

from pt.evaluation.mistakes import candidate_patterns
from pt.jobs.replay import report

r = report()
print(json.dumps({k: v for k, v in r.items() if k not in ("candidate_calibration",)}, indent=1, default=str)[:1500])
print("candidate calibration (p at actual entry bucket):")
for row in r["candidate_calibration"]:
    print(f"  {row['bin']}: n={row['n']} pred={row['predicted']:.3f} actual={row['actual']:.3f} "
          f"ci=[{row['ci_low']:.2f},{row['ci_high']:.2f}]")
t = candidate_patterns("replay")
with pd.option_context("display.width", 220, "display.max_rows", 200):
    print(t[["factor", "value", "n", "win_rate", "ci_low", "ci_high", "avg_predicted", "model_bias", "avg_net",
             "significant_worse", "significant_better"]].round(3).to_string(index=False))
