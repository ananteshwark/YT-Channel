"""Cluster signals into candidate topics and score them.

score = sum(weight * component), each component in [0, 1]:
  demand            views / traffic / upvotes in the cluster (log-scaled), outliers count double
  competition       fewer recent YouTube videos on the topic is better
  recency           exponential decay with a 7-day half-life
  niche_fit         embedding similarity to the niche description (off-niche never reaches here)
  evergreen         explainer phrasing up, breaking-news phrasing down
  past_performance  from the analytics loop (Phase 3); neutral 0.5 until then
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

import numpy as np

from pipeline import embeddings, settings
from pipeline.guards import policy
from pipeline.stages.trends.signals import Signal

EVERGREEN_UP = re.compile(r"\b(why|how|what is|what are|explained|history of|the real reason|works?)\b", re.I)
NEWSY_DOWN = re.compile(r"\b(today|tonight|breaking|live|latest|this week|announces?|says|vs\.?|\d{1,2}:\d{2})\b", re.I)


@dataclass
class Candidate:
    texts: list[str]
    signals: list[Signal] = field(default_factory=list)
    components: dict[str, float] = field(default_factory=dict)
    score: float = 0.0
    topic: str = ""
    angle: str = ""

    @property
    def headline(self) -> str:
        return max(self.signals, key=lambda s: s.metric).text if self.signals else self.texts[0]


def cluster(signals: list[Signal], threshold: float = 0.6) -> list[Candidate]:
    if not signals:
        return []
    vecs = embeddings.embed([s.text for s in signals])
    centroids: list[np.ndarray] = []
    cands: list[Candidate] = []
    order = sorted(range(len(signals)), key=lambda i: -signals[i].metric)
    for i in order:
        v = vecs[i]
        best, best_j = -1.0, -1
        for j, c in enumerate(centroids):
            sim = float(np.dot(v, c))
            if sim > best:
                best, best_j = sim, j
        if best >= threshold:
            cands[best_j].signals.append(signals[i])
            cands[best_j].texts.append(signals[i].text)
            n = len(cands[best_j].signals)
            c = centroids[best_j] * (n - 1) / n + v / n
            centroids[best_j] = c / (np.linalg.norm(c) or 1.0)
        else:
            centroids.append(v)
            cands.append(Candidate(texts=[signals[i].text], signals=[signals[i]]))
    return cands


def evergreen_score(text: str) -> float:
    s = 0.5 + 0.25 * len(EVERGREEN_UP.findall(text)) - 0.2 * len(NEWSY_DOWN.findall(text))
    return max(0.0, min(1.0, s))


def recency_score(sigs: list[Signal], now: datetime | None = None) -> float:
    now = now or datetime.now(timezone.utc)
    ages = []
    for s in sigs:
        if s.published:
            p = s.published if s.published.tzinfo else s.published.replace(tzinfo=timezone.utc)
            ages.append(max(0.0, (now - p).total_seconds() / 86400))
    if not ages:
        return 0.5
    return float(np.mean([math.exp(-math.log(2) * a / 7) for a in ages]))


def _raw_demand(c: Candidate) -> float:
    total = 0.0
    for s in c.signals:
        w = 2.0 if s.source == "youtube_outlier" else 1.0
        if s.source.startswith("youtube"):
            total += w * math.log10(1 + s.metric)
        elif s.source == "google_trends":
            total += math.log10(1 + s.metric)
        elif s.source == "reddit":
            total += 0.1 * s.metric
        else:
            total += 0.5
    # Breadth across markets is a demand signal for a five-language channel.
    total *= 1 + 0.15 * (len({s.lang for s in c.signals}) - 1)
    return total


def past_performance(topic_vec: np.ndarray, history: list[tuple[list[float], float]]) -> float:
    """history: [(topic embedding, normalised performance 0..1)]. Similar winners lift the score."""
    if not history:
        return 0.5
    weights = [(max(0.0, embeddings.cosine(topic_vec, v)), perf) for v, perf in history]
    total_w = sum(w for w, _ in weights)
    return 0.5 if total_w == 0 else sum(w * p for w, p in weights) / total_w


def score(cands: list[Candidate], history: list[tuple[list[float], float]] | None = None,
          made_topics: list[list[float]] | None = None) -> list[Candidate]:
    weights = settings.load()["trends"]["weights"]
    kept: list[Candidate] = []
    for c in cands:
        fits, fit, _ = policy.niche_fit(" ".join(c.texts[:5]))
        if not fits:
            continue
        c.components["niche_fit"] = max(0.0, min(1.0, fit / 0.7))
        kept.append(c)
    if not kept:
        return []
    raw = [_raw_demand(c) for c in kept]
    hi = max(raw) or 1.0
    vecs = embeddings.embed([c.headline for c in kept])
    out = []
    for c, d, v in zip(kept, raw, vecs):
        if made_topics and max(embeddings.cosine(v, m) for m in made_topics) > 0.8:
            continue  # we've already covered this; never repeat a topic
        yt = sum(1 for s in c.signals if s.source.startswith("youtube"))
        c.components.update(
            demand=d / hi,
            competition=1 / (1 + yt / 4),
            recency=recency_score(c.signals),
            evergreen=evergreen_score(" ".join(c.texts[:5])),
            past_performance=past_performance(v, history or []),
        )
        c.score = sum(weights[k] * c.components[k] for k in weights)
        out.append(c)
    return sorted(out, key=lambda c: -c.score)
