"""Licensed stock B-roll from the Pexels and Pixabay APIs (rule 4). Every clip is logged with
its provider, author, URL and licence, and is never reused within one video or the last 10."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import httpx
from sqlalchemy import func

from pipeline import db, ffmpeg, llm, logs, settings
from pipeline.db import Asset, select
from pipeline.guards import policy

log = logs.get(__name__)
LICENSES = {"pexels": "Pexels License (free to use, no attribution required)",
            "pixabay": "Pixabay Content License",
            "openverse": "See the per-image licence"}


@dataclass
class Clip:
    provider: str
    provider_id: str
    url: str          # page URL, for the credits list
    download: str
    author: str
    duration: float
    width: int
    kind: str = "video"       # video | image
    licence: str = ""         # per-item licence (Openverse); empty = the provider's licence
    attribution: str = ""     # credit line that must appear in the description (CC BY)


def _pexels(query: str, http: httpx.Client) -> list[Clip]:
    key = settings.secret("PEXELS_API_KEY", required=False)
    if not key:
        return []
    r = http.get("https://api.pexels.com/videos/search", headers={"Authorization": key},
                 params={"query": query, "orientation": "landscape", "per_page": 15, "size": "medium"})
    r.raise_for_status()
    out = []
    for v in r.json().get("videos", []):
        files = [f for f in v.get("video_files", []) if f.get("width") and f.get("file_type") == "video/mp4"]
        hd = sorted((f for f in files if f["width"] >= 1280), key=lambda f: abs(f["width"] - 1920))
        if hd:
            out.append(Clip("pexels", str(v["id"]), v.get("url", ""), hd[0]["link"],
                            v.get("user", {}).get("name", ""), float(v.get("duration", 0)), hd[0]["width"]))
    return out


def _pixabay(query: str, http: httpx.Client) -> list[Clip]:
    key = settings.secret("PIXABAY_API_KEY", required=False)
    if not key:
        return []
    r = http.get("https://pixabay.com/api/videos/", params={"key": key, "q": query, "per_page": 20,
                                                            "safesearch": "true"})
    r.raise_for_status()
    out = []
    for h in r.json().get("hits", []):
        size = h.get("videos", {}).get("large") or h.get("videos", {}).get("medium") or {}
        if size.get("url") and size.get("width", 0) >= 1280:
            out.append(Clip("pixabay", str(h["id"]), h.get("pageURL", ""), size["url"], h.get("user", ""),
                            float(h.get("duration", 0)), size["width"]))
    return out


OPENVERSE_API = "https://api.openverse.org/v1/images/"
IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp")


def _openverse(query: str, http: httpx.Client) -> list[Clip]:
    """Free, keyless: CC0 / public-domain / CC BY stills that allow commercial use and modification."""
    licences = settings.load()["assets"].get("openverse_licences", ["cc0", "pdm", "by"])
    allowed = {"cc0", "pdm", "by"}
    licences = [x for x in licences if x in allowed]   # never SA/ND/NC, whatever the config says
    r = http.get(OPENVERSE_API, params={"q": query, "license": ",".join(licences), "page_size": 20,
                                        "license_type": "commercial,modification"},
                 headers={"User-Agent": "TheWhyLedgerPipeline/1.0"})
    r.raise_for_status()
    out = []
    for it in r.json().get("results", []):
        w, h = it.get("width") or 0, it.get("height") or 0
        if it.get("mature") or it.get("license") not in licences or w < 1000 or not h or w / h < 1.2:
            continue
        version = it.get("license_version") or ""
        code = it["license"]
        name = {"cc0": "CC0 1.0", "pdm": "Public Domain Mark"}.get(code, f"CC {code.upper()} {version}".strip())
        out.append(Clip("openverse", str(it["id"]), it.get("foreign_landing_url") or it.get("url", ""), it["url"],
                        it.get("creator") or "", 0.0, w, kind="image", licence=name,
                        attribution=it.get("attribution") or ""))
    return out


PROVIDERS = {"pexels": _pexels, "pixabay": _pixabay, "openverse": _openverse}


def recently_used(video_id: str, lookback_videos: int = 10) -> set[tuple[str, str]]:
    with db.session() as s:
        recent_vids = [r[0] for r in s.execute(
            select(Asset.video_id, func.max(Asset.created_at).label("t")).group_by(Asset.video_id)
            .order_by(func.max(Asset.created_at).desc()).limit(lookback_videos)).all()]
        rows = s.execute(select(Asset.provider, Asset.provider_id)
                         .where(Asset.video_id.in_(recent_vids + [video_id]))).all()
    return {(p, i) for p, i in rows}


def _key(query: str, seconds: float) -> str:
    return hashlib.sha1(f"{query}|{seconds:.2f}".encode()).hexdigest()[:12]


def placeholder(query: str, seconds: float, dst: Path) -> Path:
    """Dry-run / no-API-key stand-in: a neutral moving gradient with the query printed on it."""
    font = settings.path(settings.load()["assets"]["fonts_dir"], "DejaVuSans.ttf")
    text = ffmpeg.escape_text(f"STOCK: {query}"[:60])
    ffmpeg.run(["-f", "lavfi", "-i", f"gradients=s=1920x1080:d={seconds}:speed=0.02:c0=0x203040:c1=0x405060",
                "-vf", f"drawtext=fontfile={font}:text='{text}':fontcolor=white:fontsize=48:"
                       "x=(w-tw)/2:y=h-120", "-t", f"{seconds}", *ffmpeg.VIDEO_OUT, dst])
    return dst


def fetch(query: str, seconds: float, video_id: str, used: set[tuple[str, str]], cache_dir: Path) -> tuple[Path, Clip | None]:
    if policy.check_visual_query(query).issues:
        raise ValueError(f"visual query not allowed: {query}")
    if llm.dry_run():
        return placeholder(query, seconds, cache_dir / f"ph-{_key(query, seconds)}.mp4"), None
    with httpx.Client(timeout=60) as http:
        # Providers in order; the next one is asked only if this one has nothing unused.
        # (Openverse's anonymous rate limit is low, so keep it last as a fallback.)
        fresh: list[Clip] = []
        for provider in settings.load()["assets"]["stock_providers"]:
            fn = PROVIDERS.get(provider)
            if fn is None:
                continue
            try:
                fresh = [c for c in fn(query, http) if (c.provider, c.provider_id) not in used]
            except httpx.HTTPError as exc:
                log.warning("%s search failed for %r: %s", provider, query, exc)
                continue
            if fresh:
                break
        if not fresh:
            log.warning("no unused stock for %r; using a placeholder card", query)
            return placeholder(query, seconds, cache_dir / f"ph-{_key(query, seconds)}.mp4"), None
        # Prefer video, then clips long enough to avoid looping, then closest to 1080p.
        clip = sorted(fresh, key=lambda c: (c.kind != "video", c.duration < seconds, abs(c.width - 1920)))[0]
        suffix = ".mp4"
        if clip.kind == "image":
            ext = Path(urlparse(clip.download).path).suffix.lower()
            suffix = ext if ext in IMAGE_SUFFIXES else ".jpg"
        dst = cache_dir / f"{clip.provider}-{clip.provider_id}{suffix}"
        if not dst.exists():
            with http.stream("GET", clip.download, follow_redirects=True,
                             headers={"User-Agent": "TheWhyLedgerPipeline/1.0"}) as r:
                r.raise_for_status()
                with open(dst, "wb") as fh:
                    for chunk in r.iter_bytes():
                        fh.write(chunk)
    used.add((clip.provider, clip.provider_id))
    with db.session() as s:
        s.add(Asset(video_id=video_id, provider=clip.provider, provider_id=clip.provider_id, url=clip.url,
                    author=clip.author, license=clip.licence or LICENSES[clip.provider],
                    attribution=clip.attribution, local_path=str(dst)))
    return dst, clip
