"""Write the long-form script from the stored sources only, with a claim->source sidecar."""
from __future__ import annotations

import difflib
import json
import re
import unicodedata

from pipeline import llm, settings
from pipeline.db import Source
from pipeline.stages.script.sources import load_text

SECTIONS = ["hook", "promise", "body", "pattern_interrupt", "payoff", "end_screen"]
VISUAL_TYPES = ["stock", "chart", "kinetic_text", "diagram", "map", "screenshot"]

_STR = {"type": "string"}
SCRIPT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["scenes", "open_loops", "related_video_hook", "titles", "thumbnail_concepts",
                 "description_summary", "chapters"],
    "properties": {
        "scenes": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["id", "section", "narration", "on_screen_text", "visual", "claims"],
            "properties": {
                "id": _STR,
                "section": {"type": "string", "enum": SECTIONS},
                "narration": _STR,
                "on_screen_text": _STR,
                "visual": {"type": "object", "additionalProperties": False,
                           "required": ["type", "query", "description", "chart"],
                           "properties": {
                               "type": {"type": "string", "enum": VISUAL_TYPES},
                               "query": _STR,
                               "description": _STR,
                               "chart": {"type": "object", "additionalProperties": False,
                                         "required": ["kind", "title", "labels", "values", "unit", "source_ref"],
                                         "properties": {
                                             "kind": {"type": "string", "enum": ["none", "line", "bar"]},
                                             "title": _STR,
                                             "labels": {"type": "array", "items": _STR},
                                             "values": {"type": "array", "items": {"type": "number"}},
                                             "unit": _STR,
                                             "source_ref": _STR}}}},
                "claims": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["text", "source_refs", "quote"],
                    "properties": {"text": _STR, "source_refs": {"type": "array", "items": _STR}, "quote": _STR}}},
            }}},
        "open_loops": {"type": "array", "items": _STR},
        "related_video_hook": _STR,
        "titles": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                              "required": ["title", "why_accurate"],
                                              "properties": {"title": _STR, "why_accurate": _STR}}},
        "thumbnail_concepts": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                                          "required": ["text", "concept"],
                                                          "properties": {"text": _STR, "concept": _STR}}},
        "description_summary": _STR,
        "chapters": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                                "required": ["scene_id", "label"],
                                                "properties": {"scene_id": _STR, "label": _STR}}},
    },
}

# Shared by the writer and the fact-checker so the cached prefix (system + sources) is reused.
SYSTEM = """You work for The Why Ledger, an English YouTube explainer channel about how money, markets and \
businesses really work. Audience: curious adults worldwide; the video will later be dubbed into Hindi, \
Spanish, German and French.

Non-negotiable rules:
- Use ONLY the numbered source documents provided. Every factual statement (numbers, dates, events, \
causal claims, attributions) must be backed by a claim entry citing source refs (S1, S2...) and an exact \
quote copied verbatim from that source. If the sources don't support something, leave it out.
- Never invent quotes. Never attribute words to a real person unless the exact words are in a source.
- No personalised financial advice, no buy/sell recommendations, no price predictions, no medical claims.
- No depictions of real people via AI imagery; visuals must be licensed stock, charts, diagrams, maps or kinetic text.
- Titles and thumbnails must be accurate to what the video actually delivers. No clickbait.
- Keep on-screen text language-neutral: numbers, symbols and at most 5 simple English words."""


def source_blocks(sources: list[Source]) -> list[dict]:
    blocks = []
    for src in sources:
        blocks.append({"type": "document", "title": f"{src.ref}: {src.title}"[:250],
                       "context": f"URL: {src.url}",
                       "source": {"type": "text", "media_type": "text/plain", "data": load_text(src)}})
    blocks[-1]["cache_control"] = {"type": "ephemeral"}
    return blocks


def instructions(topic: str, angle: str, variation: dict, notes: str = "", previous: dict | None = None,
                 feedback: list[str] | None = None) -> str:
    lf = settings.load()["long_form"]
    wpm = lf["words_per_minute"]
    lo, hi = lf["min_minutes"] * wpm, lf["max_minutes"] * wpm
    hook_words = int(lf["hook_seconds"] * wpm / 60)
    gap_lo, gap_hi = (int(s * wpm / 60) for s in lf["pattern_interrupt_every_seconds"])
    parts = [
        f"Write a long-form script.\nTopic: {topic}\nAngle: {angle}",
        f"Structure: {variation['structure']}. Intro style: {variation['intro_style']}. Pacing: {variation['pacing']}.",
        f"Length: {lo}-{hi} words of narration in total (8-12 minutes at {wpm} wpm).",
        f"The first {hook_words} words (hook + promise scenes) must hook the viewer and state the payoff clearly.",
        f"Open at least two loops early and close them later. Insert a pattern_interrupt scene every "
        f"{gap_lo}-{gap_hi} words (a surprising number, a quick question, a change of visual mode).",
        "End with a payoff scene that fully answers the promise, then an end_screen scene pointing to a related "
        "video in the same niche (put the related idea in related_video_hook).",
        "Scenes: 25-60 of them, each 20-80 words. For each scene choose a visual: stock (give a concrete, "
        "searchable stock-footage query without brands or people's names), chart (fill chart.labels/values "
        "with numbers taken from one source and set chart.source_ref; otherwise chart.kind='none' with empty "
        "arrays), kinetic_text, diagram, map, or screenshot (only if a public-domain/licensed screenshot fits).",
        "Give 5 accurate title options (each <= 70 characters) and 3 thumbnail concepts (text <= 4 words, "
        "high contrast, describable as a simple graphic).",
        "description_summary: 2-3 plain sentences. chapters: 5-9 entries keyed to scene ids, first at the first scene.",
    ]
    if notes:
        parts.append(f"The channel owner asked for these changes:\n{notes}")
    if previous is not None:
        parts.append("Previous draft (revise it, keep what works):\n" + json.dumps(previous, ensure_ascii=False))
    if feedback:
        parts.append("The fact-checker flagged these problems. Fix every one (remove or re-source the line):\n- "
                     + "\n- ".join(feedback))
    return "\n\n".join(parts)


def write(video_id: str, topic: str, angle: str, variation: dict, sources: list[Source], notes: str = "",
          previous: dict | None = None, feedback: list[str] | None = None) -> dict:
    content = source_blocks(sources) + [
        {"type": "text", "text": instructions(topic, angle, variation, notes, previous, feedback)}]
    return llm.complete("script", system=SYSTEM, content=content, schema=SCRIPT_SCHEMA,
                        effort=settings.load()["llm"]["claude"]["effort_script"], video_id=video_id)


def narration(script: dict) -> str:
    return "\n\n".join(sc["narration"].strip() for sc in script["scenes"])


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"[‘’“”\"'`]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def quote_in_source(quote: str, source_text: str, threshold: float = 0.92) -> bool:
    q, s = _norm(quote), _norm(source_text)
    if len(q) < 12:
        return False
    if q in s:
        return True
    # Tolerate tiny extraction differences (hyphenation, stray punctuation).
    m = difflib.SequenceMatcher(None, s, q, autojunk=False)
    block = max(m.get_matching_blocks(), key=lambda b: b.size)
    start = max(0, block.a - block.b)
    window = s[start:start + len(q) + 10]
    return difflib.SequenceMatcher(None, window, q).ratio() >= threshold


def structural_issues(script: dict) -> list[str]:
    """Deterministic format checks from section 3 of the brief."""
    lf = settings.load()["long_form"]
    wpm = lf["words_per_minute"]
    issues: list[str] = []
    scenes = script["scenes"]
    words = [len(sc["narration"].split()) for sc in scenes]
    total = sum(words)
    if not lf["min_minutes"] * wpm <= total <= lf["max_minutes"] * wpm * 1.05:
        issues.append(f"narration is {total} words; target {lf['min_minutes'] * wpm}-{lf['max_minutes'] * wpm}")
    if not scenes or scenes[0]["section"] != "hook":
        issues.append("script must open with a hook scene")
    hook_budget = lf["hook_seconds"] * wpm / 60
    used, seen_promise = 0, False
    for sc, w in zip(scenes, words):
        if sc["section"] == "promise":
            seen_promise = True
            break
        used += w
    if not seen_promise or used > hook_budget * 1.2:
        issues.append(f"the promise must land within the first {lf['hook_seconds']}s")
    max_gap = lf["pattern_interrupt_every_seconds"][1] * wpm / 60
    gap = 0
    for sc, w in zip(scenes, words):
        if sc["section"] in {"pattern_interrupt", "hook", "promise", "payoff", "end_screen"}:
            gap = 0
            continue
        gap += w
        if gap > max_gap * 1.25:
            issues.append(f"no pattern interrupt for ~{int(gap / wpm * 60)}s before scene {sc['id']}")
            gap = 0
    if not any(sc["section"] == "payoff" for sc in scenes):
        issues.append("missing payoff scene")
    if scenes and scenes[-1]["section"] != "end_screen":
        issues.append("last scene must be the end_screen pointing to a related video")
    for sc in scenes:
        if len(sc["on_screen_text"].split()) > 6:
            issues.append(f"scene {sc['id']}: on-screen text too long for language-neutral visuals")
        ch = sc["visual"]["chart"]
        if sc["visual"]["type"] == "chart" and (ch["kind"] == "none" or not ch["values"]
                                               or len(ch["labels"]) != len(ch["values"]) or not ch["source_ref"]):
            issues.append(f"scene {sc['id']}: chart without sourced data")
    if len(script["titles"]) != 5:
        issues.append("need exactly 5 title options")
    if len(script["thumbnail_concepts"]) != 3:
        issues.append("need exactly 3 thumbnail concepts")
    return issues


def verify_claims(script: dict, sources: list[Source]) -> tuple[int, int, list[str]]:
    """Every claim must cite known refs and quote them verbatim. Returns (supported, total, problems)."""
    texts = {s.ref: load_text(s) for s in sources}
    supported, total, problems = 0, 0, []
    for sc in script["scenes"]:
        for c in sc["claims"]:
            total += 1
            refs = [r for r in c["source_refs"] if r in texts]
            if not refs:
                problems.append(f"scene {sc['id']}: claim cites unknown source {c['source_refs']}: {c['text'][:80]}")
            elif not any(quote_in_source(c["quote"], texts[r]) for r in refs):
                problems.append(f"scene {sc['id']}: quote not found in {', '.join(refs)}: \"{c['quote'][:80]}\"")
            else:
                supported += 1
        ch = sc["visual"]["chart"]
        if sc["visual"]["type"] == "chart" and ch["source_ref"]:
            if ch["source_ref"] not in texts:
                problems.append(f"scene {sc['id']}: chart cites unknown source {ch['source_ref']}")
            else:
                missing = [v for v in ch["values"] if not number_in_text(v, texts[ch["source_ref"]])]
                if missing:
                    problems.append(f"scene {sc['id']}: chart values {missing[:4]} not found in {ch['source_ref']}")
    return supported, total, problems


def number_in_text(value: float, text: str) -> bool:
    """True if the number appears in the text in a common written form (1200, 1,200, 1.2, 12.0)."""
    forms = {f"{value:g}", f"{value:,.0f}" if float(value).is_integer() else f"{value:,}"}
    if float(value).is_integer():
        forms.add(str(int(value)))
    else:
        forms.update({f"{value:.1f}", f"{value:.2f}"})
    flat = text.replace(" ", " ")
    return any(re.search(rf"(?<![\d.]){re.escape(f)}(?![\d])", flat) for f in forms)
