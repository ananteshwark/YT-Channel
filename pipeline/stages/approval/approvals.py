"""Approval state machine. The only way anything moves forward is a human decision here.
No answer before the deadline means the item expires and nothing is published."""
from __future__ import annotations

import re
from datetime import timedelta

from pipeline import db, jobqueue, logs, notify, settings
from pipeline.db import Approval, Idea, Script, Video, select, utcnow

log = logs.get(__name__)


class ApprovalError(RuntimeError):
    pass


def _deadline(kind: str):
    hours = settings.load()["schedule"]["approval_timeout_hours"]
    if kind in {"voice", "narration"}:
        hours = max(hours, 72)   # recording takes longer than tapping a button
    return utcnow() + timedelta(hours=hours)


def create(kind: str, video_id: str | None = None, ref_id: int | None = None, payload: dict | None = None) -> int:
    with db.session() as s:
        a = Approval(kind=kind, video_id=video_id, ref_id=ref_id, payload=payload or {}, deadline=_deadline(kind))
        s.add(a)
        s.flush()
        return a.id


def set_message(approval_id: int, message_id: int) -> None:
    with db.session() as s:
        s.get(Approval, approval_id).telegram_message_id = message_id


def open_approval(kind: str, video_id: str | None = None) -> Approval | None:
    with db.session() as s:
        q = select(Approval).where(Approval.kind == kind, Approval.decision.is_(None))
        if video_id:
            q = q.where(Approval.video_id == video_id)
        return s.scalars(q.order_by(Approval.requested_at.desc())).first()


def _load_open(s, approval_id: int) -> Approval:
    a = s.get(Approval, approval_id)
    if a is None:
        raise ApprovalError("unknown approval")
    if a.decision is not None:
        raise ApprovalError(f"already {a.decision}")
    if a.deadline < utcnow():
        a.decision, a.decided_at = "expired", utcnow()
        raise ApprovalError("this request expired; nothing was published")
    return a


def slugify(text: str, n: int = 28) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:n].rstrip("-") or "video"


def pick_idea(approval_id: int, idea_id: int) -> str:
    with db.session() as s:
        a = _load_open(s, approval_id)
        if idea_id not in a.payload.get("idea_ids", []):
            raise ApprovalError("that idea is not on this card")
        a.decision, a.decided_at, a.decision_note = "picked", utcnow(), str(idea_id)
        idea = s.get(Idea, idea_id)
        idea.status = "picked"
        for other in s.scalars(select(Idea).where(Idea.id.in_(a.payload["idea_ids"]), Idea.id != idea_id)):
            other.status = "discarded"
        vid = f"{utcnow():%Y%m%d}-{slugify(idea.topic)}"
        if s.get(Video, vid):
            vid = f"{vid}-{idea_id}"
        s.add(Video(id=vid, idea_id=idea_id, topic=idea.topic, angle=idea.angle, status="researching"))
    jobqueue.enqueue("research", {"video_id": vid})
    return vid


def skip_ideas(approval_id: int) -> None:
    with db.session() as s:
        a = _load_open(s, approval_id)
        a.decision, a.decided_at = "rejected", utcnow()
        for idea in s.scalars(select(Idea).where(Idea.id.in_(a.payload.get("idea_ids", [])))):
            idea.status = "discarded"


def decide_script(approval_id: int, decision: str, note: str = "") -> str:
    if decision not in {"approved", "rejected", "edit", "regenerate"}:
        raise ApprovalError(f"bad decision {decision}")
    with db.session() as s:
        a = _load_open(s, approval_id)
        if a.kind != "script":
            raise ApprovalError("expected a script review")
        script = s.get(Script, a.ref_id)
        video = s.get(Video, a.video_id)
        if decision == "approved" and script.status == "blocked":
            raise ApprovalError("this script has unresolved fact-check/policy/similarity flags; edit or regenerate it")
        a.decision, a.decided_at, a.decision_note = decision, utcnow(), note
        if decision == "approved":
            script.status = "approved"
            video.status = "awaiting_voice"
        elif decision == "rejected":
            script.status = "rejected"
            video.status = "rejected"
        else:
            script.status = "rejected"
            video.status = "scripting"
    if decision == "approved":
        jobqueue.enqueue("request_voice", {"video_id": a.video_id})
    elif decision in {"edit", "regenerate"}:
        jobqueue.enqueue("script", {"video_id": a.video_id, "notes": note,
                                    "regenerate": decision == "regenerate"})
    return decision


def decide_preview(approval_id: int, decision: str, title_index: int | None = None,
                   thumb_index: int | None = None, note: str = "") -> str:
    if decision not in {"approved", "rejected", "rerender", "choose"}:
        raise ApprovalError(f"bad decision {decision}")
    with db.session() as s:
        a = _load_open(s, approval_id)
        if a.kind != "preview":
            raise ApprovalError("expected a preview review")
        video = s.get(Video, a.video_id)
        if decision == "choose":
            # Selecting a title/thumbnail is not a decision; the card stays open.
            if title_index is not None:
                a.payload = {**a.payload, "title_index": title_index}
            if thumb_index is not None:
                a.payload = {**a.payload, "thumb_index": thumb_index}
            return "choose"
        if decision == "approved":
            ti, th = a.payload.get("title_index"), a.payload.get("thumb_index")
            if ti is None or th is None:
                raise ApprovalError("pick a title and a thumbnail concept first")
            video.chosen_title = video.title_options[ti]["title"]
            video.notes = (video.notes + f"\nthumbnail concept: {th}").strip()
            video.status = "approved"
        elif decision == "rejected":
            video.status = "rejected"
        else:
            video.status = "rendering"
        a.decision, a.decided_at, a.decision_note = decision, utcnow(), note
    if decision == "approved":
        jobqueue.enqueue("request_publish", {"video_id": a.video_id})
    if decision == "rerender":
        jobqueue.enqueue("render", {"video_id": a.video_id, "new_style": True})
    return decision


def expire_overdue() -> int:
    """Run every 15 minutes. Overdue approvals expire; the video stops. Never auto-approves."""
    n = 0
    with db.session() as s:
        for a in s.scalars(select(Approval).where(Approval.decision.is_(None), Approval.deadline < utcnow())):
            a.decision, a.decided_at = "expired", utcnow()
            n += 1
            if a.kind == "publish":
                notify.send(f"Release request expired for {a.video_id}. Nothing uploaded. "
                            f"Send /release {a.video_id} to request a new confirmation.")
                continue
            if a.kind == "ideas":
                for idea in s.scalars(select(Idea).where(Idea.id.in_(a.payload.get("idea_ids", [])))):
                    idea.status = "expired"
            elif a.video_id:
                v = s.get(Video, a.video_id)
                if v and v.status not in {"approved", "rejected"}:
                    v.status = "expired"
            notify.send(f"⌛ No answer within the deadline: {a.kind} for {a.video_id or 'today'} expired. "
                        "Nothing was published. Send /revive " + (a.video_id or "") + " to restart it.")
    return n


def revive(video_id: str) -> str:
    """Restart an expired video from its last completed step."""
    with db.session() as s:
        v = s.get(Video, video_id)
        if v is None or v.status != "expired":
            raise ApprovalError("only expired videos can be revived")
        latest = s.scalars(select(Approval).where(Approval.video_id == video_id)
                           .order_by(Approval.requested_at.desc())).first()
        kind = latest.kind if latest else "script"
    job = {"script": "send_script", "voice": "request_voice", "narration": "request_voice",
           "preview": "send_preview"}.get(kind, "research")
    with db.session() as s:
        s.get(Video, video_id).status = {"send_script": "script_review", "request_voice": "awaiting_voice",
                                         "send_preview": "preview_review"}.get(job, "researching")
    jobqueue.enqueue(job, {"video_id": video_id})
    return job
