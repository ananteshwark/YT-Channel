"""Find, fetch and store credible sources (rule 2). Each source is saved as plain text under
output/<video_id>/research/ with its URL and retrieval time, and logged in the sources table."""
from __future__ import annotations

import hashlib
import time
import urllib.robotparser
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx
import trafilatura

from pipeline import db, llm, logs, settings
from pipeline.db import Source, select

log = logs.get(__name__)
UA = "Mozilla/5.0 (compatible; TheWhyLedgerResearch/1.0; +https://youtube.com/@TheWhyLedgerIn1)"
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


def queries(topic: str, angle: str) -> list[str]:
    return [topic, f"{topic} data statistics", f"{topic} history explained"]


def discover(topic: str, angle: str, video_id: str) -> list[str]:
    """Candidate source URLs on credible domains, from the providers in research.discovery, in order.
    Later (possibly paid) providers run only if the earlier ones didn't find enough."""
    cfg = settings.load()["research"]
    if llm.dry_run():
        return llm.fixture("source_urls")
    target = cfg["min_sources"] + 5
    found: list[str] = []
    with httpx.Client(timeout=30, headers={"User-Agent": UA}) as http:
        for name in cfg.get("discovery", ["claude_web_search"]):
            fn = DISCOVERY.get(name)
            if fn is None:
                continue
            try:
                urls = fn(topic, angle, video_id, http)
            except MissingKey as exc:
                log.info("skipping %s: %s", name, exc)
                continue
            except (httpx.HTTPError, llm.LlmError, KeyError, ValueError) as exc:
                log.warning("source discovery via %s failed: %s", name, logs.redact(str(exc)))
                continue
            before = len(found)
            found += [u for u in dict.fromkeys(urls) if is_credible(u) and u not in found]
            log.info("%s: %s found %d new credible candidates", video_id, name, len(found) - before)
            if len(found) >= target:
                break
    return found


class MissingKey(RuntimeError):
    pass


def _need(name: str) -> str:
    value = settings.secret(name, required=False)
    if not value:
        raise MissingKey(f"{name} not set")
    return value


def _claude_web_search(topic: str, angle: str, video_id: str, http: httpx.Client) -> list[str]:
    cfg = settings.load()["research"]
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
    return urls


WIKI_API = "https://en.wikipedia.org/w/api.php"
# Wikimedia's User-Agent policy wants a named tool with a contact URL.
WIKI_UA = "TheWhyLedgerPipeline/1.0 (https://github.com/ananteshwark/YT-Channel)"


def _wiki_get(http: httpx.Client, params: dict) -> dict:
    for attempt in range(2):
        r = http.get(WIKI_API, params={**params, "format": "json", "maxlag": 5}, headers={"User-Agent": WIKI_UA})
        if r.status_code == 429 and attempt == 0:
            time.sleep(min(float(r.headers.get("Retry-After", "5") or 5), 30))
            continue
        r.raise_for_status()
        return r.json()
    return {}


def _wikipedia(topic: str, angle: str, video_id: str, http: httpx.Client) -> list[str]:
    """Free: the top Wikipedia articles for the topic, plus the external sources they cite."""
    n = settings.load()["research"].get("discovery_results_per_query", 10)
    found = _wiki_get(http, {"action": "query", "list": "search", "srsearch": topic, "srlimit": 3})
    titles = [h["title"] for h in found.get("query", {}).get("search", [])]
    urls: list[str] = []
    for title in titles:
        urls.append("https://en.wikipedia.org/wiki/" + title.replace(" ", "_"))
        links = _wiki_get(http, {"action": "parse", "page": title, "prop": "externallinks"}).get(
            "parse", {}).get("externallinks", [])
        urls += [u for u in links if u.startswith("http") and is_credible(u)][: n * 2]
    return urls


def _tavily(topic: str, angle: str, video_id: str, http: httpx.Client) -> list[str]:
    key = _need("TAVILY_API_KEY")
    cfg = settings.load()["research"]
    urls: list[str] = []
    for q in queries(topic, angle)[:2]:
        r = http.post("https://api.tavily.com/search", headers={"Authorization": f"Bearer {key}"},
                      json={"query": q, "search_depth": "basic", "max_results": cfg.get("discovery_results_per_query", 10),
                            "include_domains": cfg["credible_domains"]})
        r.raise_for_status()
        urls += [x["url"] for x in r.json().get("results", []) if x.get("url")]
    return urls


def _brave(topic: str, angle: str, video_id: str, http: httpx.Client) -> list[str]:
    key = _need("BRAVE_SEARCH_API_KEY")
    n = settings.load()["research"].get("discovery_results_per_query", 10)
    urls: list[str] = []
    for q in queries(topic, angle):
        r = http.get("https://api.search.brave.com/res/v1/web/search", params={"q": q, "count": min(n * 2, 20)},
                     headers={"X-Subscription-Token": key, "Accept": "application/json"})
        r.raise_for_status()
        urls += [x["url"] for x in r.json().get("web", {}).get("results", []) if x.get("url")]
    return urls


def _searxng(topic: str, angle: str, video_id: str, http: httpx.Client) -> list[str]:
    base = _need("SEARXNG_URL").rstrip("/")
    urls: list[str] = []
    for q in queries(topic, angle):
        r = http.get(f"{base}/search", params={"q": q, "format": "json"})
        r.raise_for_status()
        urls += [x["url"] for x in r.json().get("results", []) if x.get("url")]
    return urls


DISCOVERY = {"claude_web_search": _claude_web_search, "wikipedia": _wikipedia, "tavily": _tavily,
             "brave": _brave, "searxng": _searxng}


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
