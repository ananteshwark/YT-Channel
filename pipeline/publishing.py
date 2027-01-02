"""YouTube upload only after an explicit, time-limited public release decision."""
import hashlib
import json
from urllib.parse import urlsplit

from sqlalchemy import update

from pipeline import db, jobqueue, llm, notify, settings
from pipeline.stages.approval import approvals
from pipeline.youtube_login import TOKEN, channel


def session():
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2.credentials import Credentials
    from dotenv import dotenv_values

    values = dotenv_values(settings.env_path())
    def key(name):
        return values.get(name) or settings.secret(name)
    return AuthorizedSession(Credentials(None, refresh_token=key("YOUTUBE_REFRESH_TOKEN"),
                                         client_id=key("YOUTUBE_CLIENT_ID"),
                                         client_secret=key("YOUTUBE_CLIENT_SECRET"), token_uri=TOKEN))


def metadata(video, script, folder):
    data = json.loads((folder / f"script.v{script.version}.json").read_text(encoding="utf8"))
    credits = []
    for asset in json.loads((folder / "licenses.json").read_text(encoding="utf8")):
        if asset["provider"] in {"own", "generated"}:
            continue
        credits.append(" · ".join(str(asset.get(k)) for k in ("author", "license", "url", "attribution")
                                  if asset.get(k)))
    refs = json.loads((folder / f"claims.v{script.version}.json").read_text(encoding="utf8"))
    urls = list(dict.fromkeys(url for claim in refs for url in claim["source_urls"]))
    description = data["description_summary"] + "\n\nSources\n" + "\n".join(urls)
    if credits:
        description += "\n\nVisual and audio credits (edited for this video)\n" + "\n".join(dict.fromkeys(credits))
    if len(description.encode()) > 5000 or any(c in description for c in "<>"):
        raise ValueError("Review the YouTube description and credits before uploading")
    return {"snippet": {"title": video.chosen_title, "description": description,
                        "categoryId": settings.load()["niche"]["youtube_category_id"], "defaultLanguage": "en"},
            "status": {"privacyStatus": "public", "containsSyntheticMedia": video.uses_synthetic_media,
                       "selfDeclaredMadeForKids": settings.load()["niche"]["made_for_kids"]}}


def release(vid):
    with db.session() as s:
        v = s.get(db.Video, vid)
        script = s.scalars(db.select(db.Script).where(db.Script.video_id == vid,
                           db.Script.lang == "en").order_by(db.Script.version.desc())).first()
        if not v or v.status != "approved" or not v.chosen_title or not script or script.status != "approved":
            raise ValueError("Approved script, title and preview required")
        if script.factcheck.get("blocking") or not s.query(db.Approval).filter_by(
                video_id=vid, kind="preview", decision="approved").count():
            raise ValueError("Missing approval or blocked script")
    folder = settings.output_dir(vid, "en")
    master = folder / "master.mp4"
    with master.open("rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    return {"sha256": digest, "body": metadata(v, script, folder), "handle": settings.load()["brand"]["youtube_handle"]}


@jobqueue.handler("request_publish")
def request_publish(payload):
    vid = payload["video_id"]
    if llm.dry_run():
        return
    if approvals.open_approval("publish", vid):
        return
    spec = release(vid)
    with session() as api:
        spec["channel"] = channel(api)
    aid = approvals.create("publish", video_id=vid, payload=spec)
    snippet = spec["body"]["snippet"]
    try:
        mid = notify.send(f"Publish publicly to YouTube?\n{spec['handle']}\n{snippet['title']}\n\n"
                          f"{snippet['description']}\n\nAudience: not made for kids. "
                          f"Synthetic media disclosure: {spec['body']['status']['containsSyntheticMedia']}. "
                          "This uploads the 1080p master. YouTube may choose the initial "
                          "thumbnail. No upload takes place unless you confirm.",
                          [[("Publish publicly", f"publish:{aid}:yes"), ("Hold", f"publish:{aid}:no")]])
    except Exception:
        with db.session() as s:
            s.get(db.Approval, aid).decision = "undelivered"
        raise
    approvals.set_message(aid, mid)


def decide(aid, choice, message_id):
    with db.session() as s:
        a = approvals._load_open(s, aid)
        if (choice not in ("yes", "no") or a.kind != "publish" or not message_id
                or a.telegram_message_id != message_id or s.get(db.Video, a.video_id).status != "approved"):
            raise approvals.ApprovalError("This release request is no longer valid")
        result = s.execute(update(db.Approval).where(db.Approval.id == aid, db.Approval.decision.is_(None))
                           .values(decision="approved" if choice == "yes" else "held", decided_at=db.utcnow()))
        if result.rowcount != 1:
            raise approvals.ApprovalError("Already answered")
        if choice == "yes":
            s.add(db.Job(kind="publish", payload={"video_id": a.video_id, "approval": aid}, max_attempts=1))


def transfer(api, master, body):
    size = master.stat().st_size
    res = api.post("https://www.googleapis.com/upload/youtube/v3/videos",
                   params={"uploadType": "resumable", "part": "snippet,status"}, json=body,
                   headers={"X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)},
                   timeout=60, allow_redirects=False)
    if res.status_code not in (200, 201):
        raise RuntimeError(f"YouTube rejected upload initialization (HTTP {res.status_code})")
    url = res.headers["Location"]
    loc = urlsplit(url)
    if loc.scheme != "https" or loc.hostname not in {"www.googleapis.com", "youtube.googleapis.com"}:
        raise RuntimeError("Unexpected YouTube upload host")
    try:
        with master.open("rb") as f:
            result = api.put(url, data=f, headers={"Content-Type": "video/mp4", "Content-Length": str(size)},
                             allow_redirects=False, timeout=600)
        if result.status_code in (200, 201):
            return result.json()["id"]
    except Exception:
        pass
    raise RuntimeError("Upload outcome uncertain. Check YouTube Studio before any new upload.")


@jobqueue.handler("publish")
def publish(payload):
    vid = payload["video_id"]
    if llm.dry_run():
        return
    with db.session() as s:
        a = s.get(db.Approval, payload["approval"])
        if (not a or a.video_id != vid or a.kind != "publish" or a.decision != "approved"
                or a.deadline < db.utcnow() or not a.telegram_message_id):
            raise ValueError("Fresh public release authorization required")
        expected = dict(a.payload)
    target = expected.pop("channel")
    if release(vid) != expected:
        raise ValueError("Release changed since confirmation")
    with session() as api:
        if channel(api) != target:
            raise ValueError("YouTube channel changed")
        with db.session() as s:
            from datetime import timedelta
            recent = s.query(db.Video).filter(db.Video.id != vid,
                db.Video.status.in_(("uploading", "processing", "published", "upload_review")),
                db.Video.updated_at >= db.utcnow() - timedelta(days=1)).first()
            if recent:
                raise ValueError("Long-form upload limit reached for the last 24 hours")
            claimed = s.execute(update(db.Video).where(db.Video.id == vid, db.Video.status == "approved")
                                .values(status="uploading"))
            if claimed.rowcount != 1:
                raise ValueError("This upload has already been claimed")
        remote = transfer(api, settings.output_dir(vid) / "master.mp4", expected["body"])
    with db.session() as s:
        a = s.get(db.Approval, payload["approval"])
        a.payload = {**a.payload, "youtube_id": remote}
        s.get(db.Video, vid).status = "processing"
        s.add(db.Job(kind="verify_upload", payload=payload))
    notify.send(f"YouTube received the upload. Checking visibility and processing. https://youtu.be/{remote}")


@jobqueue.handler("verify_upload")
def verify(payload):
    with db.session() as s:
        a = s.get(db.Approval, payload["approval"])
        remote = a.payload["youtube_id"]
    with session() as api:
        res = api.get("https://www.googleapis.com/youtube/v3/videos",
                      params={"part": "status,snippet", "id": remote}, timeout=30)
        res.raise_for_status()
        item = res.json()["items"][0]
    if item["snippet"]["channelId"] != a.payload["channel"]:
        raise ValueError("Unexpected channel")
    status = item["status"]
    if status["uploadStatus"] == "uploaded":
        jobqueue.enqueue("verify_upload", payload, delay_s=120)
        return
    live = status["privacyStatus"] == "public" and status["uploadStatus"] == "processed"
    with db.session() as s:
        s.get(db.Video, a.video_id).status = "published" if live else "upload_review"
    label = "Published" if live else "Not public. Check YouTube Studio before taking further action"
    notify.send(f"{label} · {a.payload['handle']}\nhttps://youtu.be/{remote}")
