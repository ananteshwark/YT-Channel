import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from pipeline import db, settings
from pipeline.stages.approval import progress


def start(kind):
    with db.session() as s:
        s.add(db.Video(id="video", topic="Inflation"))
        job = db.Job(kind=kind, payload={"video_id": "video"}, status="running", attempts=1)
        s.add(job)
        s.flush()
        return job.id


def test_draft_heartbeat_review_and_retry(monkeypatch):
    monkeypatch.setenv("PIPELINE_DRY_RUN", "0")
    bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=123)))
    jid = start("script")
    asyncio.run(progress.deliver(bot))
    assert "Writing the script" in bot.send_message.call_args.kwargs["text"]
    assert not progress.pending()
    with db.session() as s:
        receipt = s.get(db.ProgressReceipt, jid)
        assert receipt.message_id == 123
        receipt.sent_at -= timedelta(minutes=16)
        s.get(db.Job, jid).updated_at -= timedelta(minutes=16)
    assert "16 min" in progress.pending()[0][2]
    for task, expected in [("script", "Checking claims"), ("factcheck", "Reviewing"),
                           ("script", "Checking claims")]:
        with db.session() as s:
            s.add(db.LlmUsage(task=task, video_id="video", provider="local", model="qwen"))
        asyncio.run(progress.deliver(bot))
        assert expected in bot.send_message.call_args.kwargs["text"]
        assert not progress.pending()
    with db.session() as s:
        job = s.get(db.Job, jid)
        job.status = "queued"
        job.last_error = "private error"
    text = progress.pending()[0][2]
    assert "retry" in text and "private" not in text
    with db.session() as s:
        s.get(db.Job, jid).status = "done"
    assert not progress.pending()


def test_no_delivery_in_dry_run_and_no_receipt_for_failed_send(monkeypatch):
    jid = start("voice_ingest")
    bot = SimpleNamespace(send_message=AsyncMock(side_effect=TimeoutError))
    asyncio.run(progress.deliver(bot))
    bot.send_message.assert_not_called()
    monkeypatch.setenv("PIPELINE_DRY_RUN", "0")
    with pytest.raises(TimeoutError):
        asyncio.run(progress.deliver(bot))
    assert progress.pending()[0][0] == jid
    with db.session() as s:
        assert s.get(db.Job, jid).status == "running"


def test_render_ignores_previous_output():
    jid = start("render")
    out = settings.output_dir("video")
    (out / "master.mp4").write_bytes(b"old")
    with db.session() as s:
        s.get(db.Job, jid).updated_at = db.utcnow() + timedelta(seconds=1)
    assert progress.pending()[0][1] == "1:edit"
    with db.session() as s:
        s.get(db.Job, jid).updated_at = db.utcnow() - timedelta(seconds=1)
    assert progress.pending()[0][1] == "1:preview"


def test_approval_card_does_not_get_duplicate_notice():
    start("send_script")
    assert not progress.pending()
