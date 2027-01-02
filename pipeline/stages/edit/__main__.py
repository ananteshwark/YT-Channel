"""Edit stage: build the 1920x1080 master + 720p preview from the approved script and your voice.

    python -m pipeline.stages.edit --video-id <id> [--new-style]
    python -m pipeline.stages.edit --dry-run   # fixture script + synthetic voice, placeholder B-roll
"""
from __future__ import annotations

import argparse
import json

from pipeline import db, jobqueue, llm, logs, settings
from pipeline.db import Video
from pipeline.stages.edit import assemble
from pipeline.stages.script import variation
from pipeline.stages.voice.__main__ import approved_script

log = logs.get(__name__)


@jobqueue.handler("render")
def render(payload: dict) -> None:
    vid = payload["video_id"]
    with db.session() as s:
        v = s.get(Video, vid)
        if v.status in {"narration_review", "narration_hold"}:
            raise RuntimeError("Narration needs approval before rendering")
        if payload.get("new_style"):
            v.visual_style = variation.next_style(v.visual_style)
        v.status = "rendering"
    out = settings.output_dir(vid, "en")
    timing = json.loads((out / "timing.json").read_text(encoding="utf-8"))
    assemble.assemble(vid, approved_script(vid), timing)
    jobqueue.enqueue("send_preview", {"video_id": vid})


def _dry_run() -> None:
    from pipeline.stages.voice import ingest
    from pipeline.stages.voice.__main__ import synth_recording

    db.init("sqlite:///:memory:")
    script = llm.fixture("script")
    vid = "dry-render"
    with db.session() as s:
        s.add(Video(id=vid, topic="Why egg prices spiked", visual_style=next(iter(settings.load()["visual_styles"]))))
    words = sum(len(sc["narration"].split()) for sc in script["scenes"])
    rec = settings.output_dir(vid, "en") / "inbox-en.wav"
    synth_recording(rec, round(words / 150 * 60, 1))
    timing = ingest.ingest(vid, script, str(rec))
    print(json.dumps(assemble.assemble(vid, script, timing), indent=2))
    print(f"preview: {settings.output_dir(vid, 'en') / 'preview.mp4'}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video-id")
    ap.add_argument("--new-style", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    logs.setup()
    llm.set_dry_run(args.dry_run)
    if args.dry_run:
        _dry_run()
        return
    db.init()
    if not args.video_id:
        ap.error("--video-id is required outside --dry-run")
    render({"video_id": args.video_id, "new_style": args.new_style})


if __name__ == "__main__":
    main()
