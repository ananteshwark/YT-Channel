"""Rule 3: reject a script whose cosine similarity to any of the last 30 same-language
scripts exceeds 0.85. Translations of an approved English script are exempt because they
are compared only against other scripts in their own language and never against their source."""
from __future__ import annotations

import argparse
from dataclasses import dataclass

from pipeline import db, embeddings, logs, settings
from pipeline.db import Script, select

log = logs.get(__name__)


@dataclass
class SimilarityResult:
    ok: bool
    max_similarity: float
    closest_video_id: str | None
    vector: list[float]


def check(text: str, lang: str, video_id: str) -> SimilarityResult:
    cfg = settings.load()["embeddings"]
    vec = embeddings.embed([text])[0]
    with db.session() as s:
        recent = s.scalars(
            select(Script)
            .where(Script.lang == lang, Script.video_id != video_id, Script.embedding.is_not(None),
                   Script.status.in_(("approved", "pending")))
            .order_by(Script.created_at.desc())
            .limit(cfg["similarity_window"])
        ).all()
    best, best_vid = 0.0, None
    for sc in recent:
        sim = embeddings.cosine(vec, sc.embedding)
        if sim > best:
            best, best_vid = sim, sc.video_id
    ok = best <= cfg["similarity_reject_threshold"]
    if not ok:
        log.warning("script for %s is %.3f similar to %s: rejected", video_id, best, best_vid)
    return SimilarityResult(ok=ok, max_similarity=best, closest_video_id=best_vid, vector=vec.tolist())


def main() -> None:
    ap = argparse.ArgumentParser(description="Check a script file against recent scripts")
    ap.add_argument("file")
    ap.add_argument("--lang", default="en")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    logs.setup()
    with open(args.file, encoding="utf-8") as fh:
        r = check(fh.read(), args.lang, video_id="__adhoc__")
    print(f"ok={r.ok} max_similarity={r.max_similarity:.3f} closest={r.closest_video_id}")


if __name__ == "__main__":
    main()
