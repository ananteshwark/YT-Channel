import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from telegram.error import BadRequest

from pipeline import db, publishing, youtube_login
from pipeline.stages.approval import approvals, bot


def ready():
    with db.session() as s:
        s.add(db.Video(id="v", topic="test", status="approved", chosen_title="Title"))
    aid = approvals.create("publish", video_id="v", payload={"channel": "abc", "body": {}, "handle": "@test"})
    approvals.set_message(aid, 11)
    return aid


def test_publication_must_be_separate_and_single_use():
    aid = ready()
    with pytest.raises(approvals.ApprovalError):
        publishing.decide(aid, "yes", 12)
    with pytest.raises(approvals.ApprovalError):
        approvals.decide_preview(aid, "approved")
    publishing.decide(aid, "yes", 11)
    with pytest.raises(approvals.ApprovalError):
        publishing.decide(aid, "yes", 11)
    with db.session() as s:
        assert s.query(db.Job).one().max_attempts == 1


def test_hold_never_uploads():
    publishing.decide(ready(), "no", 11)
    with db.session() as s:
        assert not s.query(db.Job).count()


def test_wrong_account_fails_closed():
    api = MagicMock()
    api.get.return_value.json.return_value = {"items": [{"id": "wrong", "snippet": {"customUrl": "@other"}}]}
    with pytest.raises(ValueError):
        youtube_login.channel(api)


def test_only_confirmed_unchanged_upload(monkeypatch):
    aid = ready()
    monkeypatch.setenv("PIPELINE_DRY_RUN", "0")
    monkeypatch.setattr(publishing, "session", MagicMock())
    monkeypatch.setattr(publishing, "channel", lambda api: "abc")
    monkeypatch.setattr(publishing.notify, "send", MagicMock())
    upload = MagicMock(return_value="remote")
    monkeypatch.setattr(publishing, "transfer", upload)
    payload = {"video_id": "v", "approval": aid}
    with pytest.raises(ValueError):
        publishing.publish(payload)
    publishing.decide(aid, "yes", 11)
    monkeypatch.setattr(publishing, "release", lambda vid: {"body": {"changed": True}})
    with pytest.raises(ValueError):
        publishing.publish(payload)
    upload.assert_not_called()
    monkeypatch.setattr(publishing, "release", lambda vid: {"body": {}, "handle": "@test"})
    publishing.publish(payload)
    with pytest.raises(ValueError):
        publishing.publish(payload)
    upload.assert_called_once()
    with db.session() as s:
        assert s.get(db.Video, "v").status == "processing"
        assert s.get(db.Approval, aid).payload["youtube_id"] == "remote"


def test_expired_spinner_does_not_drop_decision(monkeypatch):
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    aid = ready()
    callback = SimpleNamespace(answer=AsyncMock(side_effect=BadRequest("Query is too old")),
                               data=f"publish:{aid}:no", edit_message_reply_markup=AsyncMock(),
                               message=SimpleNamespace(message_id=11, reply_text=AsyncMock()))
    asyncio.run(bot.on_button(SimpleNamespace(effective_chat=SimpleNamespace(id=42), callback_query=callback), None))
    with db.session() as s:
        assert s.get(db.Approval, aid).decision == "held"
