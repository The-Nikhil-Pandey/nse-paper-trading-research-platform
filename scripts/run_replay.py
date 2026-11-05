"""Replay using the cached universe dataset (development helper). Usage: run_replay.py START END [--reset]"""
import json
import sys
from datetime import date

import pandas as pd

from pt.jobs.replay import replay, report, reset
from pt.logging_setup import setup_logging

setup_logging()
if "--reset" in sys.argv:
    print("reset:", reset())
start, end = date.fromisoformat(sys.argv[1]), date.fromisoformat(sys.argv[2])
ds = pd.read_pickle("artifacts/dataset_universe.pkl")
print(replay(start, end, dataset=ds))
r = report()
print(json.dumps({k: v for k, v in r.items() if k != "candidate_calibration"}, indent=1, default=str))
for row in r["candidate_calibration"]:
    print(f"  {row['bin']}: n={row['n']} pred={row['predicted']:.3f} actual={row['actual']:.3f}")
