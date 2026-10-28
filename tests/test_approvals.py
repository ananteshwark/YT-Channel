from datetime import timedelta

import pytest

from pipeline import db
from pipeline.db import Approval, Idea, Job, Script, Video, select
from pipeline.stages.approval import approvals, cards


def _ideas(n=3):
    with db.session() as s:
        ideas = [Idea(run_date="d", topic=f"Why prices rise {i}", angle="a", score=1) for i in range(n)]
        s.add_all(ideas)
        s.flush()
        return [i.id for i in ideas]


def _jobs(kind):
    with db.session() as s:
        return s.scalars(select(Job).where(Job.kind == kind)).all()


def test_picking_an_idea_creates_video_and_starts_research():
    ids = _ideas()
    aid = approvals.create("ideas", payload={"idea_ids": ids})
    vid = approvals.pick_idea(aid, ids[1])
    with db.session() as s:
        assert s.get(Video, vid).status == "researching"
        assert [i.status for i in s.scalars(select(Idea).order_by(Idea.id))] == ["discarded", "picked", "discarded"]
    assert _jobs("research")[0].payload == {"video_id": vid}
    with pytest.raises(approvals.ApprovalError):
        approvals.pick_idea(aid, ids[0])          # one decision per card


def test_cannot_pick_an_idea_from_another_card():
    ids = _ideas()
    aid = approvals.create("ideas", payload={"idea_ids": ids[:1]})
    with pytest.raises(approvals.ApprovalError):
        approvals.pick_idea(aid, ids[2])


def _script(status="pending"):
    with db.session() as s:
        s.add(Video(id="v1", topic="t", status="script_review"))
        sc = Script(video_id="v1", text="x", json_path="x", status=status)
        s.add(sc)
        s.flush()
        return approvals.create("script", video_id="v1", ref_id=sc.id)


def test_blocked_script_cannot_be_approved():
    aid = _script(status="blocked")
    with pytest.raises(approvals.ApprovalError, match="unresolved"):
        approvals.decide_script(aid, "approved")
    assert approvals.decide_script(aid, "edit", note="fix scene 3") == "edit"
    assert _jobs("script")[0].payload["notes"] == "fix scene 3"


def test_approved_script_requests_voice():
    approvals.decide_script(_script(), "approved")
    with db.session() as s:
        assert s.get(Video, "v1").status == "awaiting_voice"
    assert _jobs("request_voice")


def test_no_answer_expires_and_never_auto_approves():
    aid = _script()
    with db.session() as s:
        s.get(Approval, aid).deadline = db.utcnow() - timedelta(minutes=1)
    assert approvals.expire_overdue() == 1
    with db.session() as s:
        assert s.get(Approval, aid).decision == "expired"
        assert s.get(Video, "v1").status == "expired"
    with pytest.raises(approvals.ApprovalError):
        approvals.decide_script(aid, "approved")
    assert not _jobs("request_voice")


def test_revive_restarts_from_last_step():
    aid = _script()
    with db.session() as s:
        s.get(Approval, aid).deadline = db.utcnow() - timedelta(minutes=1)
    approvals.expire_overdue()
    assert approvals.revive("v1") == "send_script"


def test_preview_needs_title_and_thumbnail_choice():
    with db.session() as s:
        s.add(Video(id="v2", topic="t", status="preview_review",
                    title_options=[{"title": "A"}, {"title": "B"}], thumbnail_concepts=[{"text": "x", "concept": "c"}]))
    aid = approvals.create("preview", video_id="v2")
    with pytest.raises(approvals.ApprovalError, match="pick a title"):
        approvals.decide_preview(aid, "approved")
    approvals.decide_preview(aid, "choose", title_index=1)
    approvals.decide_preview(aid, "choose", thumb_index=0)
    assert approvals.decide_preview(aid, "approved") == "approved"
    with db.session() as s:
        v = s.get(Video, "v2")
        assert v.status == "approved" and v.chosen_title == "B"


def test_ideas_card_lists_ideas_with_buttons(capsys):
    cards.send_ideas({"idea_ids": _ideas(7)})
    out = capsys.readouterr().out
    assert "Why prices rise 6" in out and "Skip today" in out


def test_inbox_drop_is_picked_up_once():
    from pipeline import orchestrator, settings

    with db.session() as s:
        s.add(Video(id="v3", topic="t", status="awaiting_voice"))
    aid = approvals.create("voice", video_id="v3")
    inbox = settings.path(settings.load()["voice"]["inbox_dir"], "v3")
    inbox.mkdir(parents=True)
    (inbox / "en.wav").write_bytes(b"RIFF")
    orchestrator.scan_inbox()
    orchestrator.scan_inbox()
    assert len(_jobs("voice_ingest")) == 1
    with db.session() as s:
        assert s.get(Approval, aid).decision == "approved"
