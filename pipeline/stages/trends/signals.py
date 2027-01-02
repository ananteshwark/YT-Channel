"""Collect raw trend signals: YouTube (mostPopular + recent niche search), Google Trends
daily RSS, Reddit RSS and news RSS. Every signal keeps its URL as evidence."""
from __future__ import annotations

import statistics
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import feedparser
import httpx

from pipeline import logs, settings
from pipeline.youtube_api import QuotaExceeded, YouTubeReader

log = logs.get(__name__)
UA = "TheWhyLedgerResearchBot/1.0 (+https://youtube.com/@TheWhyLedgerIn1)"


@dataclass
class Signal:
    text: str
    source: str              # youtube|youtube_outlier|google_trends|reddit|news
    url: str
    lang: str = "en"
    region: str = ""
    metric: float = 0.0       # views, approx traffic, upvotes...
    published: datetime | None = None
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["published"] = self.published.isoformat() if self.published else None
        return d


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            return parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None


def is_outlier(views: int, channel_median: float, subscribers: int, ratio: float) -> bool:
    if channel_median > 0 and views >= ratio * channel_median:
        return True
    return subscribers > 0 and views > subscribers


def youtube_signals(reader: YouTubeReader) -> list[Signal]:
    cfg = settings.load()
    tcfg = cfg["trends"]
    markets = cfg["languages"]["markets"]
    after = (datetime.now(timezone.utc) - timedelta(days=tcfg["lookback_days"])).strftime("%Y-%m-%dT%H:%M:%SZ")
    videos: dict[str, dict] = {}
    try:
        for lang, m in markets.items():
            for region in m["regions"]:
                for v in reader.most_popular(region, cfg["niche"]["youtube_category_id"]):
                    v["_lang"], v["_region"] = lang, region
                    videos[v["id"]] = v
        # Rotate keywords daily so the 100-unit searches cover the whole list over a week.
        kws = tcfg["search_keywords"]
        start = datetime.now().timetuple().tm_yday % max(len(kws), 1)
        todays = (kws[start:] + kws[:start])[: tcfg["max_searches_per_day"]]
        ids: list[str] = []
        lang_of: dict[str, tuple[str, str]] = {}
        for kw in todays:
            lang = _guess_lang(kw)
            region = markets[lang]["regions"][0]
            for vid in reader.search_recent(kw, after, region, markets[lang]["relevance_language"]):
                ids.append(vid)
                lang_of[vid] = (lang, region)
        for v in reader.videos([i for i in ids if i not in videos]):
            v["_lang"], v["_region"] = lang_of.get(v["id"], ("en", ""))
            videos[v["id"]] = v
        medians = _channel_medians(reader, videos.values())
    except QuotaExceeded as exc:
        log.warning("stopping YouTube collection early: %s", exc)
        medians = {}

    out = []
    for v in videos.values():
        sn, st = v.get("snippet", {}), v.get("statistics", {})
        views = int(st.get("viewCount", 0))
        ch = sn.get("channelId", "")
        med, subs = medians.get(ch, (0.0, 0))
        outlier = is_outlier(views, med, subs, tcfg["outlier_views_vs_median"])
        out.append(Signal(
            text=sn.get("title", ""), source="youtube_outlier" if outlier else "youtube",
            url=f"https://www.youtube.com/watch?v={v['id']}", lang=v["_lang"], region=v["_region"],
            metric=views, published=_parse_time(sn.get("publishedAt")),
            extra={"channel_id": ch, "channel_median": med, "subscribers": subs, "outlier": outlier},
        ))
    return out


def _channel_medians(reader: YouTubeReader, videos) -> dict[str, tuple[float, int]]:
    by_views = sorted(videos, key=lambda v: -int(v.get("statistics", {}).get("viewCount", 0)))
    ch_ids = list(dict.fromkeys(v["snippet"]["channelId"] for v in by_views if v.get("snippet")))[:30]
    result = {}
    for ch in reader.channels(ch_ids):
        subs = int(ch.get("statistics", {}).get("subscriberCount", 0) or 0)
        uploads = ch.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
        views = reader.recent_upload_views(uploads) if uploads else []
        result[ch["id"]] = (statistics.median(views) if views else 0.0, subs)
    return result


def _guess_lang(text: str) -> str:
    if any("ऀ" <= c <= "ॿ" for c in text):
        return "hi"
    low = text.lower()
    if any(w in low for w in ("erklärt", "wirtschaft")):
        return "de"
    if any(w in low for w in ("expliquée", "économie")):
        return "fr"
    if any(w in low for w in ("explicada", "economía", "inflación")):
        return "es"
    return "en"


def _feed(url: str, http: httpx.Client):
    resp = http.get(url, headers={"User-Agent": UA}, follow_redirects=True)
    resp.raise_for_status()
    return feedparser.parse(resp.content)


def google_trends_signals(http: httpx.Client) -> list[Signal]:
    """Google Trends' public daily trending-searches RSS. There is no official API we can use."""
    cfg = settings.load()
    region_lang = {r: lang for lang, m in cfg["languages"]["markets"].items() for r in m["regions"]}
    out = []
    for geo in cfg["trends"]["google_trends_rss_geos"]:
        try:
            feed = _feed(f"https://trends.google.com/trending/rss?geo={geo}", http)
        except httpx.HTTPError as exc:
            log.info("trends rss %s failed: %s", geo, exc)
            continue
        for e in feed.entries:
            traffic = str(e.get("ht_approx_traffic", "0")).replace(",", "").replace("+", "")
            out.append(Signal(text=e.get("title", ""), source="google_trends", url=e.get("link", ""),
                              lang=region_lang.get(geo, "en"), region=geo,
                              metric=float(traffic) if traffic.isdigit() else 0.0,
                              published=_parse_time(e.get("published"))))
    return out


def reddit_signals(http: httpx.Client) -> list[Signal]:
    out = []
    for sub in settings.load()["trends"]["reddit_subreddits"]:
        try:
            feed = _feed(f"https://www.reddit.com/r/{sub}/top/.rss?t=week", http)
        except httpx.HTTPError as exc:
            log.info("reddit %s failed: %s", sub, exc)
            continue
        for rank, e in enumerate(feed.entries):
            out.append(Signal(text=e.get("title", ""), source="reddit", url=e.get("link", ""),
                              metric=max(0.0, 25 - rank), published=_parse_time(e.get("updated")),
                              extra={"subreddit": sub}))
    return out


def news_signals(http: httpx.Client) -> list[Signal]:
    out = []
    for url in settings.load()["trends"]["news_rss"]:
        try:
            feed = _feed(url, http)
        except httpx.HTTPError as exc:
            log.info("news feed %s failed: %s", url, exc)
            continue
        for e in feed.entries[:40]:
            out.append(Signal(text=e.get("title", ""), source="news", url=e.get("link", ""),
                              metric=1.0, published=_parse_time(e.get("published"))))
    return out


def collect_all() -> list[Signal]:
    signals: list[Signal] = []
    with httpx.Client(timeout=30) as http:
        for name, fn in (("google_trends", google_trends_signals), ("reddit", reddit_signals),
                         ("news", news_signals)):
            try:
                signals += fn(http)
            except Exception as exc:  # noqa: BLE001 - one dead source mustn't stop research
                log.warning("%s collection failed: %s", name, exc)
    if settings.secret("YOUTUBE_API_KEY", required=False):
        signals += youtube_signals(YouTubeReader())
    else:
        log.warning("YOUTUBE_API_KEY missing: skipping YouTube signals")
    log.info("collected %d signals", len(signals))
    return signals
