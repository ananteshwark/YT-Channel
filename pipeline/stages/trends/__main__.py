"""Daily trend research: collect, score, write angles, store top 10, ask for a pick.

    python -m pipeline.stages.trends            # live: stores ideas and queues the Telegram card
    python -m pipeline.stages.trends --dry-run  # fixture signals, prints the list, writes nothing
"""
from __future__ import annotations

import argparse
import json
from datetime import date

from pipeline import db, embeddings, jobqueue, llm, logs, settings
from pipeline.db import Idea, Video, select
from pipeline.stages.trends import scorer, signals

log = logs.get(__name__)

ANGLE_SCHEMA = {
    "type": "object",
    "properties": {
        "ideas": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "index": {"type": "integer"},
                    "topic": {"type": "string"},
                    "angle": {"type": "string"},
                    "in_niche": {"type": "boolean"},
                },
                "required": ["index", "topic", "angle", "in_niche"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["ideas"],
    "additionalProperties": False,
}


def angle_prompt(cands: list[scorer.Candidate]) -> str:
    niche = settings.load()["niche"]["description"].strip()
    lines = "\n".join(f"{i}. " + " | ".join(c.texts[:4]) for i, c in enumerate(cands))
    return (
        f"You plan videos for an English explainer channel. Niche: {niche}\n\n"
        "Below are clusters of trending headlines. For each, write:\n"
        "- topic: a short, evergreen video topic (not a news headline, no dates)\n"
        "- angle: ONE line describing a distinct, non-obvious angle the video will take. "
        "No personalised investment advice, no predictions, no clickbait.\n"
        "- in_niche: false if the cluster is not really about money, markets, prices or business.\n\n"
        f"{lines}"
    )


def write_angles(cands: list[scorer.Candidate]) -> list[scorer.Candidate]:
    if llm.dry_run():
        for c in cands:
            c.topic, c.angle = c.headline, "(dry-run: the local model writes a one-line angle here)"
        return cands
    try:
        result = llm.complete("angles", system="You plan videos for an explainer channel. Reply with JSON only.",
                              content=angle_prompt(cands), schema=ANGLE_SCHEMA, effort="low", max_tokens=4000)
    except Exception as exc:  # noqa: BLE001 - fall back to plain headlines
        log.warning("angle writer failed, using headlines: %s", exc)
        for c in cands:
            c.topic, c.angle = c.headline, "Explain the mechanism behind the headline, with data."
        return cands
    by_index = {r["index"]: r for r in result["ideas"]}
    kept = []
    for i, c in enumerate(cands):
        r = by_index.get(i)
        if r is None:
            continue
        if not r["in_niche"]:
            continue
        c.topic, c.angle = r["topic"].strip(), r["angle"].strip()
        kept.append(c)
    return kept


def made_topic_vectors() -> list[list[float]]:
    with db.session() as s:
        topics = [v.topic for v in s.scalars(select(Video)).all()]
    return embeddings.embed(topics).tolist() if topics else []


def run(dry_run: bool = False) -> list[scorer.Candidate]:
    if dry_run:
        raw = [signals.Signal(**{**d, "published": signals._parse_time(d.get("published"))})
               for d in llm.fixture("signals")]
    else:
        raw = signals.collect_all()
    return rank_and_queue(raw, dry_run)


def rank_and_queue(raw: list[signals.Signal], dry_run: bool = False) -> list[scorer.Candidate]:
    cfg = settings.load()
    cands = scorer.score(scorer.cluster(raw), history=None, made_topics=[] if dry_run else made_topic_vectors())
    top = write_angles(cands[: cfg["trends"]["top_n"] * 2])[: cfg["trends"]["top_n"]]
    if dry_run:
        for i, c in enumerate(top, 1):
            print(f"{i:2d}. [{c.score:.2f}] {c.topic}\n    angle: {c.angle}\n    "
                  + json.dumps({k: round(v, 2) for k, v in c.components.items()}))
        return top
    if not top:
        log.warning("No eligible topics, skipping Telegram selection")
        return []
    today = date.today().isoformat()
    ids = []
    with db.session() as s:
        for c in top:
            idea = Idea(run_date=today, topic=c.topic, angle=c.angle, score=c.score,
                        components=c.components,
                        evidence=[{"source": x.source, "url": x.url, "title": x.text, "metric": x.metric}
                                  for x in sorted(c.signals, key=lambda x: -x.metric)[:5]])
            s.add(idea)
            s.flush()
            ids.append(idea.id)
    log.info("stored %d ideas for %s", len(ids), today)
    jobqueue.enqueue("send_ideas", {"run_date": today, "idea_ids": ids})
    return top


@jobqueue.handler("trend_research")
def trend_research(payload: dict) -> None:
    run()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    logs.setup()
    llm.set_dry_run(args.dry_run)
    db.init()
    run(dry_run=args.dry_run)


if __name__ == "__main__":
    main()
