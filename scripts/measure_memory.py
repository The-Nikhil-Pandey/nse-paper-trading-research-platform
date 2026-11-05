"""Peak memory of the heaviest job step (dataset build + two trainings), to size the VPS systemd limits."""
import time
from datetime import date

import psutil

from pt.logging_setup import setup_logging
from pt.model.dataset import build_dataset
from pt.model.production import train_production

setup_logging()
p = psutil.Process()
t = time.time()
ds = build_dataset()
print(f"dataset rows={len(ds)} mem_now={p.memory_info().rss / 2**20:.0f}MB  {time.time() - t:.0f}s")
m = train_production(ds, before=date(2026, 9, 1))
m = train_production(ds)
info = p.memory_info()
peak = getattr(info, "peak_wset", info.rss)
print(f"after training: rss={info.rss / 2**20:.0f}MB peak={peak / 2**20:.0f}MB total {time.time() - t:.0f}s")
