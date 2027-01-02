"""Observe the worker without blocking production or altering approval state."""
from __future__ import annotations

import asyncio
from datetime import timedelta, timezone

from sqlalchemy import func

from pipeline import db, llm, logs, notify, settings
from pipeline.db import Job, LlmUsage, ProgressReceipt, Source, Video, select

log = logs.get(__name__)
STAGES = {
    "trend_research": "Collecting and ranking topic ideas",
    "send_ideas": "Sending the topic selection card",
    "research": "Researching sources",
    "script": "Writing the script",
    "send_script": "Sending the script for review",
    "request_voice": "Preparing the recording request",
    "voice_ingest": "Cleaning the recording",
    "render": "Preparing visuals and rendering shots",
    "send_preview": "Uploading the preview for review",
    "request_publish": "Verifying the YouTube channel and preparing a confirmation",
    "publish": "Uploading the approved video to YouTube",
    "verify_upload": "Checking YouTube visibility and processing",
}
CARDS = {"send_ideas", "send_script", "request_voice", "send_preview"}


def detail(s, job: Job, vid: str) -> tuple[str, str]:
    if job.status == "queued":
        return "retry", (f"{STAGES[job.kind]} failed on attempt {job.attempts} of {job.max_attempts}. "
                         f"Automatic retry scheduled for {job.run_after:%H:%M} UTC.")
    if job.kind == "script":
        calls = list(s.scalars(select(LlmUsage.task).where(
            LlmUsage.video_id == vid, LlmUsage.ts >= job.updated_at,
            LlmUsage.task.in_(("script", "factcheck"))).order_by(LlmUsage.id)))
        if calls:
            if calls[-1] == "script":
                return f"check-{len(calls)}", "Draft generated. Checking claims, sources and channel rules."
            return f"review-{len(calls)}", "Fact-check response received. Reviewing the results and revising if needed."
        count = s.scalar(select(func.count()).select_from(Source).where(Source.video_id == vid))
        action = "Revising the script" if job.payload.get("notes") else "Writing the script"
        return "draft", f"Research complete. {action} using {count} sources."
    if vid and job.kind in ("voice_ingest", "render"):
        out = settings.path(settings.load()["paths"]["output_dir"], vid, "en")
        start = job.updated_at.replace(tzinfo=timezone.utc).timestamp()

        def fresh(name):
            try:
                stat = (out / name).stat()
                return stat.st_size > 0 and stat.st_mtime >= start
            except FileNotFoundError:
                return False

        if job.kind == "voice_ingest":
            if fresh("captions.en.srt"):
                return "align", "Captions generated. Matching the recording to the script."
            if fresh("voice.wav"):
                return "voice", "Processing the cleaned audio and generating captions with Whisper."
        else:
            if fresh("master.mp4"):
                return "preview", "Finishing the 1080p master and preparing the Telegram preview."
            if fresh("video_only.mp4"):
                return "mix", "Shots rendered. Assembling the edit and mixing audio."
            if fresh("shots/000.mp4"):
                return "shots", "Rendering the visual sequence, including graphics and on-screen text."
            return "edit", "Recording and captions ready. Planning shots and preparing visuals."
    return "start", STAGES[job.kind] + "."


def pending():
    now = db.utcnow()
    updates = []
    with db.session() as s:
        jobs = s.scalars(select(Job).where(Job.kind.in_(STAGES), Job.status.in_(("running", "queued")),
                                           Job.attempts > 0).order_by(Job.id))
        for job in jobs:
            # Approval cards and the bot's selection reply already announce these steps.
            if job.status == "running" and job.attempts == 1 and job.kind in CARDS | {"research"}:
                if now - job.updated_at < timedelta(minutes=2):
                    continue
            vid = job.payload.get("video_id")
            video = s.get(Video, vid) if vid else None
            title = video.topic if video else vid or "The Why Ledger"
            step, text = detail(s, job, vid)
            marker = f"{job.attempts}:{step}"
            receipt = s.get(ProgressReceipt, job.id)
            if receipt and receipt.marker == marker:
                if job.status != "running" or now - receipt.sent_at < timedelta(minutes=15):
                    continue
                minutes = int((now - job.updated_at).total_seconds() / 60)
                text = f"Still in progress after {minutes} min. {text}"
            updates.append((job.id, marker, f"{title}\n{text}"))
    return updates


async def deliver(bot):
    if llm.dry_run():
        return
    for job_id, marker, text in pending():
        message = await bot.send_message(chat_id=notify.chat_id(), text=text, disable_web_page_preview=True)
        with db.session() as s:
            s.merge(ProgressReceipt(job_id=job_id, marker=marker, message_id=message.message_id,
                                    sent_at=db.utcnow()))


async def watch(bot):
    while True:
        try:
            await deliver(bot)
        except Exception as exc:
            # Never log a token-bearing URL or retry a production job for a Telegram failure.
            log.warning("Progress update unavailable (%s)", type(exc).__name__)
            await asyncio.sleep(30)
        await asyncio.sleep(4)
