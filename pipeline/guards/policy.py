"""Deterministic policy checks that run on every idea, script and title, alongside the LLM
reviewer. They are intentionally conservative: a hit blocks approval until you edit it."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from pipeline import embeddings, settings

# Rule 5: no personalised financial advice, medical claims or fabricated certainty.
ADVICE_PATTERNS = [
    r"\byou should (buy|sell|invest|short)\b",
    r"\b(buy|sell) (this|these|the) (stock|share|coin|fund)s?\b",
    r"\bguaranteed (returns?|profits?|income)\b",
    r"\brisk[- ]free (returns?|profits?)\b",
    r"\b(will|is going to) (double|triple|10x) your money\b",
    r"\bget rich\b",
    r"\bnot financial advice,? but\b",
    r"\bcures?\b|\bheals?\b",
]
# Rule 7: clickbait that the video can't deliver.
CLICKBAIT_PATTERNS = [
    r"\byou won'?t believe\b",
    r"\b(doctors|economists|banks) hate\b",
    r"\bshocking\b",
    r"\bgone wrong\b",
    r"\b(100|1000)% (proof|guaranteed)\b",
    r"\bsecret (they|the government) (don'?t|doesn'?t) want\b",
    r"!!+",
]
# Rule 4/5: no copyrighted characters, footage or synthetic depictions of real people.
VISUAL_BLOCKLIST = [
    r"\b(movie|film|tv|television|sports|news) (clip|footage|scene)\b",
    r"\bmusic video\b",
    r"\b(logo|trademark) of\b",
    r"\b(deepfake|face swap|lookalike)\b",
    r"\bai[- ]generated (photo|image|video) of [A-Z]",
]


@dataclass
class PolicyReport:
    ok: bool = True
    issues: list[str] = field(default_factory=list)

    def add(self, issue: str) -> None:
        self.ok = False
        self.issues.append(issue)


def _scan(text: str, patterns: list[str], label: str, report: PolicyReport) -> None:
    for p in patterns:
        m = re.search(p, text, flags=re.IGNORECASE)
        if m:
            report.add(f"{label}: '{m.group(0)}'")


def niche_fit(text: str) -> tuple[bool, float, str]:
    """Rule 1. Returns (fits, embedding score, reason)."""
    n = settings.load()["niche"]
    low = text.lower()
    for kw in n["exclude_keywords"]:
        if kw.lower() in low:
            return False, 0.0, f"excluded keyword '{kw}'"
    keyword_hit = any(re.search(rf"\b{re.escape(kw.lower())}", low) for kw in n["include_keywords"])
    vecs = embeddings.embed([n["description"], text])
    score = embeddings.cosine(vecs[0], vecs[1])
    if keyword_hit or score >= n["embedding_fit_threshold"]:
        return True, score, "keyword" if keyword_hit else "embedding"
    return False, score, f"off-niche (fit {score:.2f})"


def check_script_text(text: str) -> PolicyReport:
    r = PolicyReport()
    _scan(text, ADVICE_PATTERNS, "financial/medical advice", r)
    return r


def check_title(title: str) -> PolicyReport:
    r = PolicyReport()
    _scan(title, CLICKBAIT_PATTERNS, "clickbait", r)
    _scan(title, ADVICE_PATTERNS, "advice", r)
    if len(title) > 100:
        r.add("title longer than YouTube's 100-character limit")
    caps = [w for w in re.findall(r"[A-Za-z]{4,}", title) if w.isupper()]
    if len(caps) > 1:
        r.add("more than one ALL-CAPS word")
    return r


def check_thumbnail_text(text: str) -> PolicyReport:
    r = PolicyReport()
    if len(text.split()) > 4:
        r.add("thumbnail text over 4 words")
    _scan(text, CLICKBAIT_PATTERNS, "clickbait", r)
    return r


def check_visual_query(query: str) -> PolicyReport:
    r = PolicyReport()
    _scan(query, VISUAL_BLOCKLIST, "unlicensable visual", r)
    return r
