"""Second LLM pass: fact-checker and policy reviewer. It sees the same sources as the writer
and flags any sentence that isn't supported, plus any policy risk, before you see the script."""
from __future__ import annotations

import json

from pipeline import llm, settings
from pipeline.db import Source
from pipeline.guards import policy
from pipeline.stages.script import writer

_STR = {"type": "string"}
FACTCHECK_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["unsupported", "policy", "title_issues", "thumbnail_issues"],
    "properties": {
        "unsupported": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["scene_id", "sentence", "reason"],
            "properties": {"scene_id": _STR, "sentence": _STR, "reason": _STR}}},
        "policy": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["scene_id", "issue", "severity"],
            "properties": {"scene_id": _STR, "issue": _STR, "severity": {"type": "string", "enum": ["block", "warn"]}}}},
        "title_issues": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["index", "issue"],
            "properties": {"index": {"type": "integer"}, "issue": _STR}}},
        "thumbnail_issues": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["index", "issue"],
            "properties": {"index": {"type": "integer"}, "issue": _STR}}},
    },
}

TASK = """You are now the FACT-CHECKER and POLICY REVIEWER, not the writer. Review the script JSON below \
against the source documents.

1. unsupported: every sentence in any narration that states a fact (number, date, event, cause, \
attribution, superlative) that the sources do not clearly support, or that overstates them. Be strict: \
plausible-but-unsourced counts as unsupported. Opinions framed as such and rhetorical questions are fine.
2. policy: anything that could breach YouTube policy or the channel rules: personalised financial advice \
or buy/sell calls, price predictions stated as fact, medical claims, fabricated or unverifiable quotes, \
synthetic depiction of a real person, copyrighted characters/logos/footage in visual queries, hateful or \
harassing framing, misleading statements. severity=block unless trivially minor.
3. title_issues / thumbnail_issues: any option (0-based index) that promises something the script does \
not deliver, or is clickbait.
Return empty arrays when there is nothing to flag."""


def review(video_id: str, script: dict, sources: list[Source]) -> dict:
    documents = writer.source_blocks(sources)
    # Local context trimming can otherwise remove the passages being checked.
    for src, doc in zip(sources, documents):
        text = doc["source"]["data"]
        spans = []
        for scene in script["scenes"]:
            for claim in scene["claims"]:
                quote = claim["quote"]
                if quote and src.ref in claim["source_refs"] and quote in text:
                    pos = text.index(quote)
                    spans.append((max(0, pos - 150), min(len(text), pos + len(quote) + 150)))
        merged = []
        for start, end in sorted(spans):
            if merged and start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
            else:
                merged.append((start, end))
        if merged and len(text) > 6000:
            doc["source"]["data"] = "\n[…]\n".join([*(text[a:b] for a, b in merged), text])
    content = documents + [
        {"type": "text", "text": TASK + "\n\nSCRIPT:\n" + json.dumps(script, ensure_ascii=False)}]
    return llm.complete("factcheck", system=writer.SYSTEM, content=content, schema=FACTCHECK_SCHEMA,
                        effort=settings.load()["llm"]["claude"]["effort_factcheck"], video_id=video_id,
                        max_tokens=32000)


def assess(video_id: str, script: dict, sources: list[Source]) -> dict:
    """Combine the LLM review with deterministic checks into blocking issues and warnings."""
    llm_review = review(video_id, script, sources)
    supported, total, claim_problems = writer.verify_claims(script, sources)
    blocking: list[str] = []
    warnings: list[str] = []
    blocking += claim_problems
    blocking += [f"scene {u['scene_id']}: unsupported: \"{u['sentence'][:120]}\" ({u['reason']})"
                 for u in llm_review["unsupported"]]
    for p in llm_review["policy"]:
        (blocking if p["severity"] == "block" else warnings).append(f"scene {p['scene_id']}: policy: {p['issue']}")
    for t in llm_review["title_issues"]:
        warnings.append(f"title {t['index'] + 1}: {t['issue']}")
    for t in llm_review["thumbnail_issues"]:
        warnings.append(f"thumbnail {t['index'] + 1}: {t['issue']}")
    rules = policy.check_script_text(writer.narration(script))
    blocking += [f"policy rule: {i}" for i in rules.issues]
    for n, t in enumerate(script["titles"], 1):
        warnings += [f"title {n}: {i}" for i in policy.check_title(t["title"]).issues]
    for n, t in enumerate(script["thumbnail_concepts"], 1):
        warnings += [f"thumbnail {n}: {i}" for i in policy.check_thumbnail_text(t["text"]).issues]
    for sc in script["scenes"]:
        q = sc["visual"]["query"]
        blocking += [f"scene {sc['id']}: {i}" for i in policy.check_visual_query(q).issues]
    warnings += writer.structural_issues(script)
    return {"blocking": blocking, "warnings": warnings, "claims_supported": supported,
            "claims_total": total, "llm_review": llm_review}


def bad_options(review_result: dict) -> tuple[set[int], set[int]]:
    """0-based indexes of title and thumbnail options that failed the review."""
    r = review_result.get("llm_review", {})
    return ({t["index"] for t in r.get("title_issues", [])},
            {t["index"] for t in r.get("thumbnail_issues", [])})
