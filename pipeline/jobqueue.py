"""A small DB-backed job queue: durable, retried with exponential backoff, no extra service."""
from __future__ import annotations

import time
import traceback
from datetime import timedelta
from typing import Callable

from sqlalchemy import update

from pipeline import db, logs
from pipeline.db import Job, select, utcnow

log = logs.get(__name__)
Handler = Callable[[dict], None]
_HANDLERS: dict[str, Handler] = {}
_ON_FAILURE: list[Callable[[Job], None]] = []


def handler(kind: str) -> Callable[[Handler], Handler]:
    def deco(fn: Handler) -> Handler:
        _HANDLERS[kind] = fn
        return fn
    return deco


def on_failure(fn: Callable[[Job], None]) -> None:
    _ON_FAILURE.append(fn)


def enqueue(kind: str, payload: dict | None = None, delay_s: int = 0, max_attempts: int = 4) -> int:
    with db.session() as s:
        job = Job(kind=kind, payload=payload or {}, max_attempts=max_attempts,
                  run_after=utcnow() + timedelta(seconds=delay_s))
        s.add(job)
        s.flush()
        return job.id


def _claim() -> Job | None:
    with db.session() as s:
        candidate = s.scalars(
            select(Job).where(Job.status == "queued", Job.run_after <= utcnow())
            .order_by(Job.run_after).limit(1)
        ).first()
        if candidate is None:
            return None
        # Compare-and-set so two workers never run the same job.
        res = s.execute(update(Job).where(Job.id == candidate.id, Job.status == "queued")
                        .values(status="running", attempts=Job.attempts + 1))
        if res.rowcount != 1:
            return None
        s.flush()
        return s.get(Job, candidate.id)


def backoff_seconds(attempt: int) -> int:
    return min(60 * 2 ** (attempt - 1), 6 * 3600)


def run_one() -> bool:
    """Run one due job. Returns False when the queue had nothing due."""
    job = _claim()
    if job is None:
        return False
    fn = _HANDLERS.get(job.kind)
    try:
        if fn is None:
            raise RuntimeError(f"no handler registered for job kind {job.kind!r}")
        fn(dict(job.payload))
    except Exception as exc:  # noqa: BLE001 - the queue must survive any handler failure
        err = logs.redact(f"{exc.__class__.__name__}: {exc}\n{traceback.format_exc(limit=5)}")
        with db.session() as s:
            j = s.get(Job, job.id)
            j.last_error = err[-4000:]
            if j.attempts >= j.max_attempts:
                j.status = "failed"
                log.error("job %s (%s) failed permanently: %s", j.id, j.kind, exc)
                failed = j
            else:
                j.status = "queued"
                j.run_after = utcnow() + timedelta(seconds=backoff_seconds(j.attempts))
                log.warning("job %s (%s) attempt %s failed, retrying: %s", j.id, j.kind, j.attempts, exc)
                failed = None
        if failed is not None:
            for cb in _ON_FAILURE:
                try:
                    cb(failed)
                except Exception:  # noqa: BLE001
                    log.exception("failure callback raised")
        return True
    with db.session() as s:
        s.get(Job, job.id).status = "done"
    return True


def work_forever(poll_s: float = 5.0) -> None:
    log.info("worker started; handlers: %s", ", ".join(sorted(_HANDLERS)))
    while True:
        if not run_one():
            time.sleep(poll_s)
