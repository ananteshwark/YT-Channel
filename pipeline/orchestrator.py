"""Worker + scheduler. The worker runs queued jobs; APScheduler adds the daily and periodic ones."""
from __future__ import annotations

import threading

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from pipeline import db, jobqueue, logs, notify, settings
from pipeline.db import Job, Video, select

log = logs.get(__name__)


def register_handlers() -> None:
    import pipeline.publishing  # noqa: F401
    # Importing a stage registers its @jobqueue.handler functions.
    import pipeline.stages.approval.cards  # noqa: F401
    import pipeline.stages.edit.__main__  # noqa: F401
    import pipeline.stages.script.__main__  # noqa: F401
    import pipeline.stages.trends.__main__  # noqa: F401
    import pipeline.stages.voice.__main__  # noqa: F401

    jobqueue.on_failure(lambda job: notify.alert(
        f"Job {job.id} ({job.kind}) failed after {job.attempts} attempts: "
        f"{job.last_error.splitlines()[0] if job.last_error else 'unknown error'}. See docs/RUNBOOK.md."))


def scan_inbox() -> None:
    """Pick up recordings dropped into inbox/<video_id>/ instead of sent via Telegram."""
    from pipeline.stages.approval import approvals
    from pipeline.stages.voice.ingest import AUDIO_EXT

    inbox_root = settings.path(settings.load()["voice"]["inbox_dir"])
    with db.session() as s:
        waiting = [v.id for v in s.scalars(select(Video).where(Video.status == "awaiting_voice"))]
        pending = {j.payload.get("video_id") for j in s.scalars(
            select(Job).where(Job.kind == "voice_ingest", Job.status.in_(("queued", "running"))))}
    for vid in waiting:
        if vid in pending:
            continue
        files = [p for p in (inbox_root / vid).glob("en.*") if p.suffix.lower() in AUDIO_EXT]
        if files:
            a = approvals.open_approval("voice", vid)
            if a is not None:
                with db.session() as s:
                    ap = s.get(type(a), a.id)
                    ap.decision, ap.decided_at = "approved", db.utcnow()
            jobqueue.enqueue("voice_ingest", {"video_id": vid, "file": str(files[0])})
            log.info("picked up %s from the inbox", files[0])


def run() -> None:
    from pipeline.stages.approval import approvals

    cfg = settings.load()
    tz = cfg["schedule"]["timezone"]
    hh, mm = cfg["schedule"]["trend_research_at"].split(":")
    db.init()
    register_handlers()
    threading.Thread(target=jobqueue.work_forever, daemon=True, name="worker").start()
    sched = BlockingScheduler(timezone=tz)
    sched.add_job(lambda: jobqueue.enqueue("trend_research"), CronTrigger(hour=int(hh), minute=int(mm), timezone=tz),
                  id="trend_research", coalesce=True, misfire_grace_time=3600)
    sched.add_job(approvals.expire_overdue, "interval", minutes=15, id="expire")
    sched.add_job(scan_inbox, "interval", minutes=5, id="inbox")
    log.info("scheduler running (%s): trend research daily at %s", tz, cfg["schedule"]["trend_research_at"])
    sched.start()
