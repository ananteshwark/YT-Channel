"""Read-only YouTube Data API v3 client with a daily quota ledger (rule 9).

Quota resets at midnight Pacific time, so the ledger keys on the Pacific date.
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func

from pipeline import db, logs, settings
from pipeline.db import QuotaUsage, select

log = logs.get(__name__)
BASE = "https://www.googleapis.com/youtube/v3"
COST = {"search": 100, "videos": 1, "channels": 1, "playlistItems": 1}


class QuotaExceeded(RuntimeError):
    pass


def quota_day() -> str:
    return datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%Y-%m-%d")


def units_used(api: str = "youtube_data") -> int:
    with db.session() as s:
        return int(s.scalar(select(func.coalesce(func.sum(QuotaUsage.units), 0))
                            .where(QuotaUsage.day == quota_day(), QuotaUsage.api == api)) or 0)


class YouTubeReader:
    def __init__(self, api_key: str | None = None, budget: int | None = None, client: httpx.Client | None = None):
        self.api_key = api_key or settings.secret("YOUTUBE_API_KEY")
        self.budget = budget or settings.load()["trends"]["youtube_daily_unit_budget"]
        self.http = client or httpx.Client(timeout=30)

    def _get(self, endpoint: str, **params) -> dict:
        cost = COST[endpoint]
        if units_used() + cost > self.budget:
            raise QuotaExceeded(f"YouTube read budget of {self.budget} units/day reached")
        params["key"] = self.api_key
        resp = self.http.get(f"{BASE}/{endpoint}", params=params)
        with db.session() as s:
            s.add(QuotaUsage(day=quota_day(), api="youtube_data", units=cost))
        if resp.status_code == 403 and "quota" in resp.text.lower():
            raise QuotaExceeded("YouTube API daily quota exhausted")
        resp.raise_for_status()
        return resp.json()

    def most_popular(self, region: str, category_id: str, max_results: int = 50) -> list[dict]:
        try:
            data = self._get("videos", part="snippet,statistics", chart="mostPopular",
                             regionCode=region, videoCategoryId=category_id, maxResults=max_results)
        except httpx.HTTPStatusError as exc:
            # Some regions have no chart for some categories; that's not an error worth retrying.
            log.info("mostPopular %s/%s unavailable: %s", region, category_id, exc.response.status_code)
            return []
        return data.get("items", [])

    def search_recent(self, q: str, published_after: str, region: str, language: str,
                      max_results: int = 25) -> list[str]:
        data = self._get("search", part="id", q=q, type="video", order="viewCount",
                         publishedAfter=published_after, regionCode=region,
                         relevanceLanguage=language, maxResults=max_results)
        return [i["id"]["videoId"] for i in data.get("items", []) if i.get("id", {}).get("videoId")]

    def videos(self, ids: list[str]) -> list[dict]:
        out: list[dict] = []
        for i in range(0, len(ids), 50):
            out += self._get("videos", part="snippet,statistics", id=",".join(ids[i:i + 50])).get("items", [])
        return out

    def channels(self, ids: list[str]) -> list[dict]:
        out: list[dict] = []
        for i in range(0, len(ids), 50):
            out += self._get("channels", part="statistics,contentDetails",
                             id=",".join(ids[i:i + 50])).get("items", [])
        return out

    def recent_upload_views(self, uploads_playlist: str, n: int = 15) -> list[int]:
        items = self._get("playlistItems", part="contentDetails", playlistId=uploads_playlist,
                          maxResults=n).get("items", [])
        ids = [it["contentDetails"]["videoId"] for it in items]
        return [int(v.get("statistics", {}).get("viewCount", 0)) for v in self.videos(ids)] if ids else []
