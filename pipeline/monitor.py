"""Read video status and reconcile interrupted jobs when the worker has exited."""
import argparse

from pipeline import db, notify, settings


def recover(vid):
    notices = []
    with db.session() as s:
        jobs = [j for j in s.scalars(db.select(db.Job).order_by(db.Job.id))
                if j.payload.get("video_id") == vid]
        for job in jobs:
            if job.status != "running":
                continue
            # Never replay uploads, human decisions, or Telegram card sends.
            if (job.kind in {"voice_ingest", "render", "verify_upload", "script"}
                    and job.id == jobs[-1].id and job.attempts < job.max_attempts
                    and s.get(db.Video, vid).status in {"awaiting_voice", "rendering", "processing", "scripting"}):
                job.status = "queued"
                job.run_after = db.utcnow()
                notices.append(f"{job.kind} interrupted. Retrying from saved inputs.")
            else:
                job.status = "failed"
                job.last_error = "Worker stopped. Inspect saved output before retrying."
                notices.append(f"{job.kind} interrupted. Manual review required. Check YouTube Studio before retrying an upload.")
    for msg in notices:
        notify.alert(f"{vid} — {msg}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("vid")
    parser.add_argument("--recover", action="store_true")
    args = parser.parse_args()
    settings.load()
    db.init()
    with db.session() as s:
        video = s.get(db.Video, args.vid)
        if video is None:
            raise SystemExit("Unknown video")
        print(video.status)
    if args.recover and video.status != "published":
        recover(args.vid)


if __name__ == "__main__":
    main()
