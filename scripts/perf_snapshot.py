"""Read-only snapshot of recorded live paper performance (SELECTs only). Usage: perf_snapshot.py OUT.json"""
import json
import sys

from pt.api import queries as q

out = {"performance": q.clean(q.performance("live")), "readiness": q.clean(q.readiness("live")),
       "forward": q.clean(q.forward_evaluation("live"))}
with open(sys.argv[1], "w", encoding="utf-8") as f:
    json.dump(out, f, default=str, indent=1)
print(json.dumps(out, default=str)[:6000])
