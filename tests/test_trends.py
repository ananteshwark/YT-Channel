from datetime import datetime, timedelta, timezone

import httpx
import pytest
import respx

from pipeline import db
from pipeline.db import Idea, Job, QuotaUsage, select
from pipeline.stages.trends import __main__ as trends
from pipeline.stages.trends import scorer
from pipeline.stages.trends.signals import Signal, is_outlier
from pipeline.youtube_api import QuotaExceeded, YouTubeReader, quota_day


def test_outlier_rules():
    assert is_outlier(30_000, 10_000, 1_000_000, 3.0)        # 3x the channel median
    assert is_outlier(5_000, 10_000, 4_000, 3.0)             # more views than subscribers
    assert not is_outlier(20_000, 10_000, 1_000_000, 3.0)


def test_evergreen_scoring():
    assert scorer.evergreen_score("Why inflation happens, explained") > scorer.evergreen_score("Fed announces rates today live")


def test_recency_decays():
    now = datetime(2026, 10, 28, tzinfo=timezone.utc)
    fresh = [Signal("a", "news", "u", published=now)]
    old = [Signal("a", "news", "u", published=now - timedelta(days=14))]
    assert scorer.recency_score(fresh, now) == pytest.approx(1.0)
    assert scorer.recency_score(old, now) == pytest.approx(0.25, abs=0.01)


def test_scorer_drops_off_niche_and_already_made_topics():
    sigs = [Signal("Why interest rates rise", "youtube", "u1", metric=1e6),
            Signal("Football transfer gossip", "google_trends", "u2", metric=1e7),
            Signal("How banks make money", "reddit", "u3", metric=20)]
    out = scorer.score(scorer.cluster(sigs))
    texts = [c.headline for c in out]
    assert "Football transfer gossip" not in texts and len(out) == 2
    made = scorer.embeddings.embed(["Why interest rates rise"]).tolist()
    assert all(c.headline != "Why interest rates rise" for c in scorer.score(scorer.cluster(sigs), made_topics=made))


def test_past_performance_lifts_similar_topics():
    v = scorer.embeddings.embed(["why inflation happens"])[0]
    assert scorer.past_performance(v, [(v.tolist(), 0.9)]) == pytest.approx(0.9)
    assert scorer.past_performance(v, []) == 0.5


def test_dry_run_prints_top_ideas_and_writes_nothing(capsys):
    top = trends.run(dry_run=True)
    assert 0 < len(top) <= 10
    assert "Celebrity" not in capsys.readouterr().out
    with db.session() as s:
        assert s.scalars(select(Idea)).first() is None


def test_live_run_stores_ideas_and_queues_card(monkeypatch):
    from pipeline import llm
    raw = [Signal(**{**d, "published": None}) for d in llm.fixture("signals")]
    monkeypatch.setattr(trends.signals, "collect_all", lambda: raw)
    trends.run(dry_run=False)
    with db.session() as s:
        assert len(s.scalars(select(Idea)).all()) <= 10
        assert s.scalars(select(Job).where(Job.kind == "send_ideas")).first() is not None


@respx.mock
def test_youtube_reader_enforces_daily_budget():
    respx.get("https://www.googleapis.com/youtube/v3/search").mock(
        return_value=httpx.Response(200, json={"items": [{"id": {"videoId": "abc"}}]}))
    r = YouTubeReader(api_key="k", budget=150)
    assert r.search_recent("inflation", "2026-10-01T00:00:00Z", "US", "en") == ["abc"]
    with pytest.raises(QuotaExceeded):
        r.search_recent("inflation", "2026-10-01T00:00:00Z", "US", "en")
    with db.session() as s:
        assert sum(q.units for q in s.scalars(select(QuotaUsage).where(QuotaUsage.day == quota_day()))) == 100


@respx.mock
def test_youtube_reader_treats_missing_chart_as_empty():
    respx.get("https://www.googleapis.com/youtube/v3/videos").mock(return_value=httpx.Response(404, json={}))
    assert YouTubeReader(api_key="k", budget=100).most_popular("DE", "27") == []
