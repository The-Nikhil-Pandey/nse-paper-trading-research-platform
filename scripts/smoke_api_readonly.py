"""Read-only smoke test: run every dashboard query against the configured database (SELECTs only).
Usage: smoke_api_readonly.py   Prints per-endpoint status and size; never prints secrets or writes rows."""
import json
import time
from datetime import date

from pt.api import queries as q
from pt.jobs.maintenance import health_report

checks = {
    "overview": lambda: q.overview("live"),
    "trades": lambda: q.trades("live"),
    "trades_csv": lambda: q.trades_csv("live"),
    "performance": lambda: q.performance("live"),
    "calibration": lambda: q.calibration("live"),
    "mistakes": lambda: q.mistakes("live"),
    "models": q.models,
    "health": q.health,
    "readiness": lambda: q.readiness("live"),
    "forward_evaluation": lambda: q.forward_evaluation("live"),
    "suggestions": lambda: q.suggestions_for("live", q.latest_day("live") or date.today()),
    "chart": lambda: q.chart("HDFCBANK", None, "live"),
    "health_report": health_report,
}
failed = 0
for name, fn in checks.items():
    started = time.monotonic()
    try:
        out = fn()
        size = len(out) if isinstance(out, str) else len(json.dumps(q.clean(out), default=str, allow_nan=False))
        print(f"OK   {name:20s} {time.monotonic() - started:6.2f}s {size} bytes")
    except Exception as exc:
        failed += 1
        print(f"FAIL {name:20s} {type(exc).__name__}: {str(exc)[:300]}")
raise SystemExit(1 if failed else 0)
