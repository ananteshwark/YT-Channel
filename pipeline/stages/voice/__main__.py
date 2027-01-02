"""Voice stage: ingest your English recording.

    python -m pipeline.stages.voice --video-id <id> [--file path]
    python -m pipeline.stages.voice --dry-run       # synthetic tone as the 'recording', no Whisper
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from pipeline import db, ffmpeg, jobqueue, llm, logs, notify, settings
from pipeline.db import Script, Video, select
from pipeline.stages.voice import ingest

log = logs.get(__name__)
MIN_MATCH = 0.7   # below this the take strays too far from the fact-checked script


def approved_script(video_id: str) -> dict:
    with db.session() as s:
        sc = s.scalars(select(Script).where(Script.video_id == video_id, Script.lang == "en",
                                            Script.status == "approved").order_by(Script.version.desc())).first()
    if sc is None:
        raise RuntimeError(f"{video_id} has no approved English script")
    return json.loads(Path(sc.json_path).read_text(encoding="utf-8"))


@jobqueue.handler("voice_ingest")
def voice_ingest(payload: dict) -> None:
    vid = payload["video_id"]
    with db.session() as s:
        video = s.get(Video, vid)
        narration = select(db.Approval).where(db.Approval.video_id == vid,
                                               db.Approval.kind == "narration",
                                               db.Approval.decision == "approved")
        if video.status in {"narration_review", "narration_hold"} or s.scalar(narration):
            raise RuntimeError("Cannot overwrite a synthetic narration with a queued recording")
    timing = ingest.ingest(vid, approved_script(vid), payload.get("file"))
    if timing["match_ratio"] < MIN_MATCH:
        notify.send(f"🎙 {vid}: the recording only matches {timing['match_ratio']:.0%} of the approved script. "
                    "Because every line was fact-checked, please re-record closely following the teleprompter.")
        jobqueue.enqueue("request_voice", {"video_id": vid})
        return
    lf = settings.load()["long_form"]
    minutes = timing["total"] / 60
    if not lf["min_minutes"] - 0.5 <= minutes <= lf["max_minutes"] + 0.5:
        notify.send(f"ℹ️ {vid}: the recording runs {minutes:.1f} min (target {lf['min_minutes']}-{lf['max_minutes']}).")
    with db.session() as s:
        s.get(Video, vid).status = "voice_ready"
    jobqueue.enqueue("render", {"video_id": vid})


def synth_recording(path: Path, seconds: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg.run(["-f", "lavfi", "-i", f"sine=frequency=180:duration={seconds}",
                "-f", "lavfi", "-i", f"anoisesrc=amplitude=0.02:duration={seconds}",
                "-filter_complex", "[0][1]amix=inputs=2,volume=0.3", "-ar", "48000", path])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video-id")
    ap.add_argument("--file")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    logs.setup()
    llm.set_dry_run(args.dry_run)
    if args.dry_run:
        script = llm.fixture("script")
        words = sum(len(sc["narration"].split()) for sc in script["scenes"])
        rec = settings.path("output", "dry-voice", "inbox-en.wav")
        synth_recording(rec, round(words / 150 * 60, 1))
        t = ingest.ingest("dry-voice", script, str(rec))
        print(json.dumps(t, indent=2))
        return
    db.init()
    if not args.video_id:
        ap.error("--video-id is required outside --dry-run")
    voice_ingest({"video_id": args.video_id, "file": args.file})


if __name__ == "__main__":
    main()
