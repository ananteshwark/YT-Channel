import copy
import json

import httpx
import pytest
import respx

from pipeline import catalog, db, llm, settings
from pipeline.stages.script import sources, writer
from pipeline.stages.visuals import stock

SCRIPT = llm.fixture("script")


def _cfg(**changes):
    cfg = settings.Cfg(copy.deepcopy(dict(settings.load())))
    for path, value in changes.items():
        parts = path.split(".")
        cur = cfg
        for p in parts[:-1]:
            cur = cur[p]
        cur[parts[-1]] = value
    return cfg


# ------------------------------------------------------------------ catalog

def test_every_component_has_a_free_commercial_option():
    for comp in catalog.COMPONENTS:
        assert any(o.cost == "free" and o.commercial_ok for o in catalog.options(comp)), comp


def test_non_commercial_licences_are_refused():
    assert any("can't be used on a monetised channel" in p
               for p in settings.validate(_cfg(**{"phase2.dubbing_engine": "xtts_v2"})))
    assert any("can't be used" in p for p in settings.validate(_cfg(**{"phase2.translation_engine": "nllb"})))
    assert any("can't be used" in p for p in settings.validate(_cfg(**{"phase2.thumbnail_engine": "flux_dev"})))


def test_unknown_or_unsuitable_providers_are_refused():
    assert any("unknown option" in p for p in settings.validate(_cfg(**{"llm.routing.script": "gpt"})))
    assert any("Groq" in p for p in settings.validate(_cfg(**{"llm.routing.script": "groq",
                                                              "llm.hosted.groq.model": "x"})))
    assert any("model is empty" in p for p in settings.validate(_cfg(**{"llm.routing.angles": "gemini"})))
    assert any("at least one" in p for p in settings.validate(_cfg(**{"research.discovery": []})))


def test_cost_estimate_default_vs_zero_cost():
    default = catalog.estimate(settings.load())
    assert default["total"] == 0 and default["has_unknown"]  # local + future voice actors
    assert catalog.estimate(_cfg(**{"llm.routing.script": "claude"}))["total"] > 0
    zero = _cfg()
    for path, value in catalog.PRESETS["zero_cost"]["set"].items():
        cur = zero
        for p in path[:-1]:
            cur = cur.setdefault(p, {})
        cur[path[-1]] = value
    assert settings.validate(zero) == []
    est = catalog.estimate(zero)
    assert est["total"] == 0 and not est["has_unknown"]


# ------------------------------------------------------------------ LLM routing

@pytest.fixture
def live_llm(monkeypatch):
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://ollama:11434")
    monkeypatch.setenv("PIPELINE_DRY_RUN", "0")
    cfg = settings.load()
    saved = copy.deepcopy(dict(cfg["llm"]))
    yield cfg["llm"]
    cfg["llm"].clear()
    cfg["llm"].update(saved)


@respx.mock
def test_script_routed_to_local_model(live_llm):
    live_llm["routing"]["script"] = "local"
    payload = json.dumps(SCRIPT)
    chunks = [{"message": {"content": payload[:13]}, "done": False},
              {"message": {"content": payload[13:]}, "done": False},
              {"done": True, "done_reason": "stop", "prompt_eval_count": 10, "eval_count": 5}]
    route = respx.post("http://ollama:11434/api/chat").mock(
        return_value=httpx.Response(200, text="\n".join(map(json.dumps, chunks))))
    out = llm.complete("script", system="s", content="write", schema=writer.SCRIPT_SCHEMA)
    assert out["scenes"][0]["id"] == "s01"
    body = json.loads(route.calls[0].request.content)
    assert body["stream"] is True
    assert route.calls[0].request.extensions["timeout"]["read"] == 3600
    assert body["model"] == live_llm["local"]["heavy_model"] and body["format"] == writer.SCRIPT_SCHEMA
    assert body["options"]["num_ctx"] == live_llm["local"]["num_ctx"]


@respx.mock
def test_local_output_that_breaks_the_schema_is_rejected(live_llm):
    live_llm["routing"]["script"] = "local"
    respx.post("http://ollama:11434/api/chat").mock(return_value=httpx.Response(200, json={
        "message": {"content": json.dumps({"scenes": []})}, "done": True, "done_reason": "stop"}))
    with pytest.raises(llm.LlmError, match="didn't match the schema"):
        llm.complete("script", system="s", content="write", schema=writer.SCRIPT_SCHEMA)


@pytest.mark.parametrize("chunk, expected", [
    ({"message": {"content": "{}"}, "done": False}, "before completion"),
    ({"error": "model stopped"}, "model stopped"),
    ({"done": True, "done_reason": "length"}, "ran out of room"),
])
@respx.mock
def test_interrupted_ollama_stream(live_llm, chunk, expected):
    respx.post("http://ollama:11434/api/chat").mock(return_value=httpx.Response(200, json=chunk))
    with pytest.raises(llm.LlmError, match=expected):
        llm.complete("script", system="s", content="write", schema=writer.SCRIPT_SCHEMA)


@respx.mock
def test_hosted_provider_falls_back_to_json_mode(live_llm, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    live_llm["routing"]["factcheck"] = "openrouter"
    live_llm["hosted"]["openrouter"]["model"] = "some/model:free"
    from pipeline.stages.script.factcheck import FACTCHECK_SCHEMA

    ok = {"unsupported": [], "policy": [], "title_issues": [], "thumbnail_issues": []}
    route = respx.post("https://openrouter.ai/api/v1/chat/completions").mock(side_effect=[
        httpx.Response(400, json={"error": "response_format json_schema not supported"}),
        httpx.Response(200, json={"choices": [{"message": {"content": "```json\n" + json.dumps(ok) + "\n```"},
                                               "finish_reason": "stop"}], "usage": {"prompt_tokens": 3}}),
    ])
    assert llm.complete("factcheck", system="s", content="check", schema=FACTCHECK_SCHEMA) == ok
    first, second = (json.loads(c.request.content) for c in route.calls)
    assert first["response_format"]["type"] == "json_schema" and second["response_format"]["type"] == "json_object"
    assert route.calls[0].request.headers["Authorization"] == "Bearer sk-or-test"


@respx.mock
def test_free_tier_rate_limit_is_retryable(live_llm, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AIza" + "x" * 35)
    live_llm["routing"]["angles"] = "gemini"
    live_llm["hosted"]["gemini"]["model"] = "gemini-flash"
    respx.post("https://generativelanguage.googleapis.com/v1beta/openai/chat/completions").mock(
        return_value=httpx.Response(429, json={}))
    with pytest.raises(llm.LlmError, match="rate limit"):
        llm.complete("angles", system="s", content="x", schema={"type": "object"})


def test_local_default_and_explicit_claude_override(live_llm, monkeypatch):
    for task in ("angles", "script", "factcheck", "translation"):
        assert live_llm["routing"][task] == "local"
    live_llm["routing"]["script"] = "claude"
    called = {}
    monkeypatch.setattr(llm, "claude", lambda task, **kw: called.setdefault("task", task) and {"ok": 1})
    llm.complete("script", system="s", content="x", schema={"type": "object"})
    assert called["task"] == "script"


def test_flatten_trims_sources_evenly_but_keeps_instructions():
    docs = [{"type": "document", "title": f"S{i}", "context": "URL: u", "source": {"data": "x" * 50_000}}
            for i in range(5)]
    text = llm.flatten(docs + [{"type": "text", "text": "INSTRUCTIONS"}], budget_chars=60_000)
    assert len(text) < 62_000 and text.endswith("INSTRUCTIONS") and text.count("[…]") == 5


# ------------------------------------------------------------------ source discovery

def _wiki_routes():
    respx.get(sources.WIKI_API, params={"action": "query"}).mock(return_value=httpx.Response(200, json={
        "query": {"search": [{"title": "Inflation"}]}}))
    respx.get(sources.WIKI_API, params={"action": "parse"}).mock(return_value=httpx.Response(200, json={
        "parse": {"externallinks": ["https://www.imf.org/en/inflation", "https://randomblog.example/post",
                                    "https://www.bls.gov/cpi/", "//no-scheme.example"]}}))


@respx.mock
def test_wikipedia_discovery_keeps_only_credible_citations():
    _wiki_routes()
    with httpx.Client() as h:
        urls = sources._wikipedia("Inflation", "", "v", h)
    assert "https://www.imf.org/en/inflation" in urls and "https://www.bls.gov/cpi/" in urls
    assert not any("randomblog" in u or "no-scheme" in u for u in urls)
    assert urls[0] == "https://en.wikipedia.org/wiki/Inflation"


@pytest.fixture
def chain(monkeypatch):
    """discovery = tavily (no key) -> wikipedia -> paid Claude search (recorded, not called for real)."""
    monkeypatch.setenv("PIPELINE_DRY_RUN", "0")
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    cfg = settings.load()["research"]
    monkeypatch.setitem(cfg, "discovery", ["tavily", "wikipedia", "claude_web_search"])
    paid = []
    monkeypatch.setitem(sources.DISCOVERY, "claude_web_search",
                        lambda *a: paid.append(1) or ["https://www.imf.org/paid-result"])
    _wiki_routes()
    return cfg, paid


@respx.mock
def test_discovery_stops_before_paid_search_when_free_is_enough(chain, monkeypatch):
    cfg, paid = chain
    monkeypatch.setitem(cfg, "min_sources", -3)      # need 2 candidates; Wikipedia finds 3
    assert len(sources.discover("Inflation", "", "v")) == 3
    assert paid == []


@respx.mock
def test_discovery_falls_through_to_paid_search_when_needed(chain, monkeypatch):
    cfg, paid = chain
    monkeypatch.setitem(cfg, "min_sources", 5)       # need 10; Wikipedia's 3 aren't enough
    urls = sources.discover("Inflation", "", "v")
    assert paid == [1] and urls[-1] == "https://www.imf.org/paid-result"


@respx.mock
def test_tavily_sends_domain_filter(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-test")
    route = respx.post("https://api.tavily.com/search").mock(return_value=httpx.Response(200, json={
        "results": [{"url": "https://www.ecb.europa.eu/x"}]}))
    with httpx.Client() as h:
        assert sources._tavily("Inflation", "", "v", h)[0] == "https://www.ecb.europa.eu/x"
    body = json.loads(route.calls[0].request.content)
    assert "imf.org" in body["include_domains"] and route.calls[0].request.headers["Authorization"] == "Bearer tvly-test"


# ------------------------------------------------------------------ Openverse

def _ov(results):
    return httpx.Response(200, json={"results": results})


def _img(i, lic="by", w=2000, h=1200, mature=False):
    return {"id": f"id{i}", "license": lic, "license_version": "2.0", "width": w, "height": h, "mature": mature,
            "url": f"https://img.example/{i}.jpg", "foreign_landing_url": f"https://flickr.example/{i}",
            "creator": "Someone", "attribution": f'"Photo {i}" by Someone is licensed under CC BY 2.0.'}


@respx.mock
def test_openverse_filters_licences_size_and_mature():
    respx.get(stock.OPENVERSE_API).mock(return_value=_ov([
        _img(1), _img(2, lic="by-sa"), _img(3, w=640), _img(4, mature=True), _img(5, lic="cc0"), _img(6, h=2000)]))
    with httpx.Client() as h:
        clips = stock._openverse("money", h)
    assert [c.provider_id for c in clips] == ["id1", "id5"]
    assert clips[0].licence == "CC BY 2.0" and "licensed under CC BY" in clips[0].attribution
    assert clips[1].licence == "CC0 1.0" and clips[0].kind == "image"


@respx.mock
def test_openverse_is_a_fallback_and_attribution_is_stored(tmp_path, monkeypatch):
    monkeypatch.setenv("PIPELINE_DRY_RUN", "0")
    monkeypatch.delenv("PEXELS_API_KEY", raising=False)
    monkeypatch.delenv("PIXABAY_API_KEY", raising=False)
    cfg = settings.load()["assets"]
    saved = list(cfg["stock_providers"])
    cfg["stock_providers"] = ["pexels", "pixabay", "openverse"]
    respx.get(stock.OPENVERSE_API).mock(return_value=_ov([_img(7)]))
    respx.get("https://img.example/7.jpg").mock(return_value=httpx.Response(200, content=b"\xff\xd8jpeg"))
    try:
        path, clip = stock.fetch("stock market", 3.0, "v", set(), tmp_path)
    finally:
        cfg["stock_providers"] = saved
    assert path.suffix == ".jpg" and clip.provider == "openverse"
    from pipeline.db import Asset, select
    with db.session() as s:
        a = s.scalars(select(Asset)).one()
        assert a.license == "CC BY 2.0" and "Someone" in a.attribution


# ------------------------------------------------------------------ database

def test_new_columns_are_added_to_existing_databases(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE assets (id INTEGER PRIMARY KEY, video_id VARCHAR(40), provider VARCHAR(20), "
                "provider_id VARCHAR(80), url TEXT, author VARCHAR(200), license VARCHAR(100), local_path TEXT, "
                "created_at DATETIME)")
    con.commit()
    con.close()
    db.init(f"sqlite:///{path}")
    cols = [r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(assets)")]
    assert "attribution" in cols
