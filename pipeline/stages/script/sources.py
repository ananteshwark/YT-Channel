"""Find, fetch and store credible sources (rule 2). Each source is saved as plain text under
output/<video_id>/research/ with its URL and retrieval time, and logged in the sources table."""
from __future__ import annotations

import hashlib
import urllib.robotparser
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx
import trafilatura

from pipeline import db, llm, logs, settings
from pipeline.db import Source, select

log = logs.get(__name__)
UA = "Mozilla/5.0 (compatible; TheWhyLedgerResearch/1.0; +https://youtube.com/@TheWhyLedgerIn)"
MIN_CHARS = 1200


class NotEnoughSources(RuntimeError):
    pass


@dataclass
class Fetched:
    url: str
    domain: str
    title: str
    text: str


def domain_of(url: str) -> str:
    host = urlparse(url).hostname or ""
    return host.removeprefix("www.")


def is_credible(url: str) -> bool:
    host = domain_of(url)
    return any(host == d or host.endswith("." + d) for d in settings.load()["research"]["credible_domains"])


def discover(topic: str, angle: str, video_id: str) -> list[str]:
    """Ask Claude's web search for authoritative pages; restricted to the credible-domain list."""
    cfg = settings.load()["research"]
    if llm.dry_run():
        return llm.fixture("source_urls")
    prompt = (
        f"Find authoritative, factual sources for an explainer video.\nTopic: {topic}\nAngle: {angle}\n"
        "Prefer primary data (central banks, statistics offices, international organisations), then "
        "reputable reference works and major newspapers. Search in several directions: definitions, "
        "historical data, recent figures, mechanisms. Then list the 10 best URLs, one per line."
    )
    msg = llm.claude(
        "source_discovery", system="You are a meticulous research assistant.", content=prompt,
        effort=settings.load()["llm"]["claude"]["effort_light"], video_id=video_id, max_tokens=8000,
        tools=[{"type": "web_search_20260209", "name": "web_search", "max_uses": cfg["web_search_max_uses"],
                "allowed_domains": cfg["credible_domains"]}],
    )
    urls: list[str] = []
    for block in msg.content:
        if block.type == "web_search_tool_result" and isinstance(block.content, list):
            urls += [r.url for r in block.content if getattr(r, "url", None)]
        elif block.type == "text":
            urls += [w.strip("<>()[],.") for w in block.text.split() if w.startswith("http")]
    return list(dict.fromkeys(u for u in urls if is_credible(u)))


def _robots_ok(url: str, http: httpx.Client) -> bool:
    p = urlparse(url)
    rp = urllib.robotparser.RobotFileParser()
    try:
        r = http.get(f"{p.scheme}://{p.netloc}/robots.txt", headers={"User-Agent": UA}, timeout=10)
        if r.status_code >= 400:
            return True
        rp.parse(r.text.splitlines())
        return rp.can_fetch(UA, url)
    except httpx.HTTPError:
        return True


def fetch(url: str, http: httpx.Client) -> Fetched | None:
    if not _robots_ok(url, http):
        log.info("robots.txt disallows %s", url)
        return None
    try:
        r = http.get(url, headers={"User-Agent": UA}, follow_redirects=True, timeout=30)
        r.raise_for_status()
    except httpx.HTTPError as exc:
        log.info("fetch failed %s: %s", url, exc)
        return None
    if "pdf" in r.headers.get("content-type", ""):
        return None  # PDFs: add a text copy manually via `make add-source` if needed
    text = trafilatura.extract(r.text, include_comments=False, include_tables=True, favor_precision=True) or ""
    if len(text) < MIN_CHARS:
        return None
    meta = trafilatura.extract_metadata(r.text)
    title = (meta.title if meta and meta.title else "") or url
    max_chars = settings.load()["research"]["max_source_chars"]
    return Fetched(url=str(r.url), domain=domain_of(str(r.url)), title=title, text=text[:max_chars])


def gather(video_id: str, topic: str, angle: str) -> list[Source]:
    cfg = settings.load()["research"]
    out_dir = settings.output_dir(video_id, "en").parent / "research"
    out_dir.mkdir(parents=True, exist_ok=True)
    if llm.dry_run():
        fetched = [Fetched(**f) for f in llm.fixture("sources")]
    else:
        fetched = []
        with httpx.Client() as http:
            for url in discover(topic, angle, video_id):
                f = fetch(url, http)
                if f and f.url not in {x.url for x in fetched}:
                    fetched.append(f)
                if len(fetched) >= cfg["min_sources"] + 3:
                    break
    domains = {f.domain for f in fetched}
    if len(fetched) < cfg["min_sources"] or len(domains) < cfg["min_distinct_domains"]:
        raise NotEnoughSources(f"found {len(fetched)} usable sources on {len(domains)} domains; "
                               f"need {cfg['min_sources']} on {cfg['min_distinct_domains']}")
    rows = []
    with db.session() as s:
        for old in s.scalars(select(Source).where(Source.video_id == video_id)):
            s.delete(old)
        for n, f in enumerate(fetched, 1):
            ref = f"S{n}"
            p = out_dir / f"{ref}.txt"
            p.write_text(f"URL: {f.url}\nTITLE: {f.title}\n\n{f.text}", encoding="utf-8")
            row = Source(video_id=video_id, ref=ref, url=f.url, domain=f.domain, title=f.title,
                         text_path=str(p), sha256=hashlib.sha256(f.text.encode()).hexdigest())
            s.add(row)
            rows.append(row)
    log.info("%s: stored %d sources from %d domains", video_id, len(rows), len(domains))
    return rows


def load_text(src: Source) -> str:
    raw = open(src.text_path, encoding="utf-8").read()
    return raw.split("\n\n", 1)[1] if "\n\n" in raw else raw
