"""Job runner: idempotency (one success per job/day/mode/slot), attempt counting, failure alerts.

A job that already succeeded for its key is skipped (re-running never duplicates work). On failure the
exception is re-raised so systemd marks the unit failed and its Restart= policy retries it.
"""
from __future__ import annotations

import hashlib
import logging
import signal
import threading
import traceback
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, date, datetime

from sqlalchemy import select, text

from pt.alerts.notify import send
from pt.db.engine import get_engine, session_scope
from pt.db.models import JobRun

log = logging.getLogger(__name__)


def job_key(name: str, day: date, run_mode: str, slot: str = "") -> str:
    return f"{name}:{run_mode}:{day.isoformat()}" + (f":{slot}" if slot else "")


class JobInterrupted(RuntimeError):
    pass


@contextmanager
def termination_guard():
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def interrupted(signum, frame):
        raise JobInterrupted(f"job terminated by signal {signum}")

    previous = signal.signal(signal.SIGTERM, interrupted)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


@contextmanager
def job_lock(name: str, run_mode: str):
    lock = "pt-job:" + hashlib.sha256(f"{name}:{run_mode}".encode()).hexdigest()[:48]
    with get_engine().connect() as conn:
        acquired = conn.execute(text("SELECT GET_LOCK(:lock, 0)"), {"lock": lock}).scalar()
        if acquired != 1:
            raise RuntimeError(f"job {name}/{run_mode} is already running; lock unavailable")
        try:
            yield
        finally:
            conn.execute(text("SELECT RELEASE_LOCK(:lock)"), {"lock": lock})


def run_job(name: str, day: date, fn: Callable[[], dict | None], run_mode: str = "live", slot: str = "",
            force: bool = False) -> dict:
    with job_lock(name, run_mode):
        with session_scope() as s:
            interrupted = s.execute(select(JobRun).where(JobRun.job_name == name, JobRun.run_mode == run_mode,
                                                         JobRun.status == "running")).scalars().all()
            for jr in interrupted:
                jr.status, jr.finished_at = "failed", datetime.now(UTC).replace(tzinfo=None)
                jr.error = "Previous attempt lost its job lock before recording completion; interrupted or disconnected"
                log.warning("recovering interrupted job %s", jr.idempotency_key)
        return _run_job(name, day, fn, run_mode, slot, force)


def _run_job(name: str, day: date, fn: Callable[[], dict | None], run_mode: str, slot: str,
             force: bool) -> dict:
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
            jr.finished_at, jr.details = None, None
    try:
        with termination_guard():
            details = fn() or {}
        status = details.pop("_status", "success")
    except (Exception, KeyboardInterrupt) as e:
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
