"""Research + script stage.

    python -m pipeline.stages.script --video-id <id>            # research + write for an existing video
    python -m pipeline.stages.script --dry-run                   # fixtures end to end, no API calls, no Telegram
"""
from __future__ import annotations

import argparse
import json

from pipeline import db, jobqueue, llm, logs, notify, settings
from pipeline.db import Script, Source, Video, select
from pipeline.guards import similarity
from pipeline.stages.script import factcheck, sources, variation, writer

log = logs.get(__name__)


@jobqueue.handler("research")
def research(payload: dict) -> None:
    vid = payload["video_id"]
    with db.session() as s:
        v = s.get(Video, vid)
        topic, angle = v.topic, v.angle
    try:
        sources.gather(vid, topic, angle)
    except sources.NotEnoughSources as exc:
        with db.session() as s:
            s.get(Video, vid).status = "failed"
        notify.alert(f"{vid}: {exc}. Pick another idea tomorrow, or add sources by hand (see RUNBOOK).")
        return
    with db.session() as s:
        s.get(Video, vid).status = "scripting"
    jobqueue.enqueue("script", {"video_id": vid})


def _latest_script(vid: str) -> Script | None:
    with db.session() as s:
        return s.scalars(select(Script).where(Script.video_id == vid, Script.lang == "en")
                         .order_by(Script.version.desc())).first()


@jobqueue.handler("script")
def script(payload: dict) -> None:
    vid, notes = payload["video_id"], payload.get("notes", "")
    with db.session() as s:
        v = s.get(Video, vid)
        srcs = s.scalars(select(Source).where(Source.video_id == vid).order_by(Source.id)).all()
        if not v.structure or payload.get("regenerate"):
            choice = variation.pick(exclude_video=vid)
            v.structure, v.intro_style, v.pacing, v.visual_style = (
                choice["structure"], choice["intro_style"], choice["pacing"], choice["visual_style"])
        var = {"structure": v.structure, "intro_style": v.intro_style, "pacing": v.pacing}
        topic, angle = v.topic, v.angle
    prev = _latest_script(vid)
    previous = json.loads(open(prev.json_path, encoding="utf-8").read()) if (prev and notes) else None

    draft = writer.write(vid, topic, angle, var, srcs, notes=notes, previous=previous)
    result = factcheck.assess(vid, draft, srcs)
    if result["blocking"]:
        log.info("%s: %d blocking issues, auto-revising once", vid, len(result["blocking"]))
        draft = writer.write(vid, topic, angle, var, srcs, notes=notes, previous=draft, feedback=result["blocking"])
        result = factcheck.assess(vid, draft, srcs)

    text = writer.narration(draft)
    sim = similarity.check(text, "en", vid)
    if not sim.ok:
        result["blocking"].append(f"too similar ({sim.max_similarity:.2f}) to {sim.closest_video_id}: regenerate "
                                  "with a different angle (rule 3)")
    bad_titles, bad_thumbs = factcheck.bad_options(result)

    version = (prev.version + 1) if prev else 1
    path = settings.output_dir(vid, "en") / f"script.v{version}.json"
    path.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
    sidecar = settings.output_dir(vid, "en") / f"claims.v{version}.json"
    sidecar.write_text(json.dumps(
        [{"scene_id": sc["id"], **c, "source_urls": [src.url for src in srcs if src.ref in c["source_refs"]]}
         for sc in draft["scenes"] for c in sc["claims"]], ensure_ascii=False, indent=2), encoding="utf-8")
    with db.session() as s:
        s.add(Script(video_id=vid, lang="en", version=version, text=text, json_path=str(path),
                     embedding=sim.vector, max_similarity=sim.max_similarity, factcheck=result,
                     status="blocked" if result["blocking"] else "pending"))
        v = s.get(Video, vid)
        v.title_options = [{**t, "flagged": i in bad_titles} for i, t in enumerate(draft["titles"])]
        v.thumbnail_concepts = [{**t, "flagged": i in bad_thumbs} for i, t in enumerate(draft["thumbnail_concepts"])]
        v.status = "script_review"
    jobqueue.enqueue("send_script", {"video_id": vid})


def _dry_run() -> None:
    from pipeline.db import Idea
    from pipeline.stages.approval import cards  # noqa: F401 - registers send_script

    with db.session() as s:
        s.add(Idea(id=1, run_date="dry", topic="Why egg prices spiked", angle="Follow one egg from farm to shelf"))
        s.add(Video(id="dry-egg-prices", idea_id=1, topic="Why egg prices spiked",
                    angle="Follow one egg from farm to shelf"))
    research({"video_id": "dry-egg-prices"})
    while jobqueue.run_one():
        pass
    sc = _latest_script("dry-egg-prices")
    print(f"\nscript v{sc.version}: status={sc.status}, words={len(sc.text.split())}, "
          f"claims {sc.factcheck['claims_supported']}/{sc.factcheck['claims_total']} verified")
    for b in sc.factcheck["blocking"]:
        print("  BLOCK", b)
    for w in sc.factcheck["warnings"]:
        print("  warn ", w)
    print(f"files: {sc.json_path}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--video-id")
    ap.add_argument("--notes", default="")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    logs.setup()
    llm.set_dry_run(args.dry_run)
    if args.dry_run:
        db.init("sqlite:///:memory:")
        _dry_run()
        return
    db.init()
    if not args.video_id:
        ap.error("--video-id is required outside --dry-run")
    research({"video_id": args.video_id})


if __name__ == "__main__":
    main()
