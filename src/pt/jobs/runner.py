"""Job runner: idempotency (one success per job/day/mode/slot), attempt counting, failure alerts.

A job that already succeeded for its key is skipped (re-running never duplicates work). On failure the
exception is re-raised so systemd marks the unit failed and its Restart= policy retries it.
"""
from __future__ import annotations

import logging
import traceback
from collections.abc import Callable
from datetime import UTC, date, datetime

from sqlalchemy import select

from pt.alerts.notify import send
from pt.db.engine import session_scope
from pt.db.models import JobRun

log = logging.getLogger(__name__)


def job_key(name: str, day: date, run_mode: str, slot: str = "") -> str:
    return f"{name}:{run_mode}:{day.isoformat()}" + (f":{slot}" if slot else "")


def run_job(name: str, day: date, fn: Callable[[], dict | None], run_mode: str = "live", slot: str = "",
            force: bool = False) -> dict:
    key = job_key(name, day, run_mode, slot)
    now = datetime.now(UTC).replace(tzinfo=None)
    with session_scope() as s:
        jr = s.execute(select(JobRun).where(JobRun.idempotency_key == key)).scalar_one_or_none()
        if jr and jr.status in ("success", "skipped") and not force:
            log.info("job %s already done (%s); skipping", key, jr.status)
            return {"status": "already_done", "key": key}
        if jr is None:
            jr = JobRun(job_name=name, run_date=day, run_mode=run_mode, idempotency_key=key, status="running",
                        attempts=1)
            s.add(jr)
        else:
            jr.status, jr.attempts, jr.started_at, jr.error = "running", jr.attempts + 1, now, None
    try:
        details = fn() or {}
        status = details.pop("_status", "success")
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
        with session_scope() as s:
            jr = s.execute(select(JobRun).where(JobRun.idempotency_key == key)).scalar_one()
            jr.status, jr.error = "failed", (err + "\n" + traceback.format_exc())[:20000]
            jr.finished_at = datetime.now(UTC).replace(tzinfo=None)
            attempts = jr.attempts
        log.exception("job %s failed", key)
        send(f"job FAILED: {name} ({day})", f"attempt {attempts}: {err[:500]}", "error")
        raise
    with session_scope() as s:
        jr = s.execute(select(JobRun).where(JobRun.idempotency_key == key)).scalar_one()
        jr.status, jr.details = status, _jsonable(details)
        jr.finished_at = datetime.now(UTC).replace(tzinfo=None)
    log.info("job %s %s: %s", key, status, details)
    return {"status": status, "key": key, **details}


def _jsonable(d: dict) -> dict:
    import json
    return json.loads(json.dumps(d, default=str))
