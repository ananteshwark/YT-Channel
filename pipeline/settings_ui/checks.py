"""Connection tests for the settings page. Each one is read-only (Telegram's test message aside)
and uses the values saved in .env, never the unsaved form."""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass

import httpx

from pipeline import logs, settings
from pipeline.settings_ui import store

TIMEOUT = 15


@dataclass
class Check:
    ok: bool
    message: str

    def to_dict(self) -> dict:
        return {"ok": self.ok, "message": logs.redact(self.message)}


def _env(name: str) -> str:
    return store.read_env().get(name, "")


def _missing(name: str) -> Check:
    return Check(False, f"{name} isn't saved yet.")


def anthropic_check() -> Check:
    key = _env("ANTHROPIC_API_KEY")
    if not key:
        return _missing("ANTHROPIC_API_KEY")
    import anthropic

    try:
        client = anthropic.Anthropic(api_key=key, max_retries=0, timeout=TIMEOUT)
        model = settings.read()["llm"]["claude"]["model"]
        info = client.models.retrieve(model)
        return Check(True, f"Key works. {info.display_name} is available.")
    except anthropic.AuthenticationError:
        return Check(False, "Anthropic rejected the key (401). Create a new one in the console.")
    except anthropic.NotFoundError:
        return Check(False, "The key works, but the configured Claude model isn't available to it.")
    except anthropic.APIError as exc:
        return Check(False, f"Anthropic API error: {exc}")


def _tg(method: str, token: str, **params) -> dict:
    r = httpx.post(f"https://api.telegram.org/bot{token}/{method}", json=params, timeout=TIMEOUT)
    body = r.json()
    if not body.get("ok"):
        raise RuntimeError(body.get("description", f"HTTP {r.status_code}"))
    return body["result"]


def telegram_check() -> Check:
    token = _env("TELEGRAM_BOT_TOKEN")
    if not token:
        return _missing("TELEGRAM_BOT_TOKEN")
    try:
        me = _tg("getMe", token)
    except (RuntimeError, httpx.HTTPError, ValueError) as exc:
        return Check(False, f"Telegram rejected the token: {exc}")
    return Check(True, f"Bot @{me.get('username')} is reachable.")


def telegram_send_test() -> Check:
    token, chat = _env("TELEGRAM_BOT_TOKEN"), _env("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return _missing("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID")
    try:
        _tg("sendMessage", token, chat_id=chat, text="✅ The Why Ledger settings page can reach you here.")
    except (RuntimeError, httpx.HTTPError, ValueError) as exc:
        return Check(False, f"Couldn't message chat {chat}: {exc}. Did you send /start to the bot?")
    return Check(True, "Test message sent. Check Telegram.")


def telegram_find_chats() -> dict:
    """Chats that have messaged the bot recently, to fill in TELEGRAM_CHAT_ID."""
    token = _env("TELEGRAM_BOT_TOKEN")
    if not token:
        return {"ok": False, "message": "Save the bot token first.", "chats": []}
    try:
        updates = _tg("getUpdates", token, limit=50, timeout=0)
    except RuntimeError as exc:
        hint = (" The bot service is running and holding the connection: run `docker compose stop bot`, "
                "try again, then start it." if "terminated by other getUpdates" in str(exc) or "Conflict" in str(exc)
                else "")
        return {"ok": False, "message": logs.redact(f"Telegram: {exc}.{hint}"), "chats": []}
    except httpx.HTTPError as exc:
        return {"ok": False, "message": logs.redact(f"Network error: {exc}"), "chats": []}
    chats: dict[str, dict] = {}
    for u in updates:
        msg = u.get("message") or u.get("edited_message") or {}
        chat = msg.get("chat")
        if chat:
            name = chat.get("title") or " ".join(x for x in (chat.get("first_name"), chat.get("last_name")) if x)
            chats[str(chat["id"])] = {"id": str(chat["id"]), "name": name or chat.get("username", ""),
                                      "type": chat.get("type", "")}
    if not chats:
        return {"ok": False, "message": "No messages yet. Open your bot in Telegram, send /start, then try again.",
                "chats": []}
    return {"ok": True, "message": "Pick your own private chat.", "chats": list(chats.values())}


def youtube_check() -> Check:
    key = _env("YOUTUBE_API_KEY")
    if not key:
        return _missing("YOUTUBE_API_KEY")
    try:
        r = httpx.get("https://www.googleapis.com/youtube/v3/videos", timeout=TIMEOUT,
                      params={"part": "id", "chart": "mostPopular", "regionCode": "US", "maxResults": 1, "key": key})
    except httpx.HTTPError as exc:
        return Check(False, f"Network error: {exc}")
    if r.status_code == 200:
        return Check(True, "Key works (this test used 1 of your 10,000 daily quota units).")
    reason = (r.json().get("error", {}).get("errors") or [{}])[0].get("reason", "") if r.headers.get(
        "content-type", "").startswith("application/json") else ""
    hints = {"keyInvalid": "the key is wrong", "accessNotConfigured": "enable YouTube Data API v3 in the project",
             "quotaExceeded": "today's quota is used up", "forbidden": "the key's restrictions block this API"}
    return Check(False, f"YouTube said {r.status_code} {reason}: {hints.get(reason, 'check the key')}.")


def pexels_check() -> Check:
    key = _env("PEXELS_API_KEY")
    if not key:
        return _missing("PEXELS_API_KEY")
    try:
        r = httpx.get("https://api.pexels.com/videos/search", headers={"Authorization": key},
                      params={"query": "money", "per_page": 1}, timeout=TIMEOUT)
    except httpx.HTTPError as exc:
        return Check(False, f"Network error: {exc}")
    return Check(True, "Pexels key works.") if r.status_code == 200 else Check(False, f"Pexels said {r.status_code}.")


def pixabay_check() -> Check:
    key = _env("PIXABAY_API_KEY")
    if not key:
        return _missing("PIXABAY_API_KEY")
    try:
        r = httpx.get("https://pixabay.com/api/videos/", params={"key": key, "q": "money", "per_page": 3},
                      timeout=TIMEOUT)
    except httpx.HTTPError as exc:
        return Check(False, f"Network error: {exc}")
    return Check(True, "Pixabay key works.") if r.status_code == 200 else Check(False, f"Pixabay said {r.status_code}.")


def ollama_check() -> Check:
    cfg = settings.read()["llm"]["local"]
    base = os.environ.get("OLLAMA_BASE_URL") or _env("OLLAMA_BASE_URL") or cfg["base_url"]
    try:
        r = httpx.get(f"{base}/api/tags", timeout=TIMEOUT)
        r.raise_for_status()
    except httpx.HTTPError as exc:
        return Check(False, f"Can't reach the local model server at {base}: {exc}")
    names = [m.get("name", "") for m in r.json().get("models", [])]
    wanted = [cfg["model"]]
    routing = settings.read()["llm"]["routing"]
    if any(routing.get(t) == "local" for t in ("script", "factcheck", "translation")):
        wanted.append(cfg["heavy_model"])
    missing = [m for m in wanted if not any(n == m or n == m + ":latest" for n in names)]
    if missing:
        return Check(False, "Server is up, but not pulled yet: " + ", ".join(missing) + ". Run: "
                     + "; ".join(f"docker compose exec ollama ollama pull {m}" for m in missing))
    return Check(True, f"Local models ready: {', '.join(wanted)}.")


def _hosted_models(provider: str) -> Check:
    from pipeline.llm import KEY_ENV

    cfg = settings.read()["llm"]["hosted"][provider]
    key = _env(KEY_ENV[provider])
    if not key and provider != "custom":
        return _missing(KEY_ENV[provider])
    try:
        r = httpx.get(cfg["base_url"].rstrip("/") + "/models", timeout=TIMEOUT,
                      headers={"Authorization": f"Bearer {key}"} if key else {})
    except httpx.HTTPError as exc:
        return Check(False, f"Can't reach {cfg['base_url']}: {exc}")
    if r.status_code in (401, 403):
        return Check(False, f"{provider} rejected the key ({r.status_code}).")
    if r.status_code >= 400:
        return Check(False, f"{provider} said {r.status_code}.")
    ids = [m.get("id", "") for m in r.json().get("data", [])]
    if provider == "openrouter":
        ids = [i for i in ids if i.endswith(":free")]
    ids = [i.removeprefix("models/") for i in ids]
    chosen = cfg.get("model") or ""
    head = f"Key works. {'Model ' + chosen + (' is' if chosen in ids else ' is NOT') + ' available. ' if chosen else ''}"
    sample = ", ".join(sorted(ids)[:25]) + (" …" if len(ids) > 25 else "")
    return Check(not chosen or chosen in ids, f"{head}{'Free models' if provider == 'openrouter' else 'Models'}: "
                                              f"{sample or 'none listed'}")


def tavily_check() -> Check:
    key = _env("TAVILY_API_KEY")
    if not key:
        return _missing("TAVILY_API_KEY")
    try:
        r = httpx.post("https://api.tavily.com/search", headers={"Authorization": f"Bearer {key}"},
                       json={"query": "what is inflation", "max_results": 1}, timeout=TIMEOUT)
    except httpx.HTTPError as exc:
        return Check(False, f"Network error: {exc}")
    return (Check(True, "Tavily key works (this test used 1 of your 1,000 monthly credits).") if r.status_code == 200
            else Check(False, f"Tavily said {r.status_code}."))


def brave_check() -> Check:
    key = _env("BRAVE_SEARCH_API_KEY")
    if not key:
        return _missing("BRAVE_SEARCH_API_KEY")
    try:
        r = httpx.get("https://api.search.brave.com/res/v1/web/search", params={"q": "inflation", "count": 1},
                      headers={"X-Subscription-Token": key, "Accept": "application/json"}, timeout=TIMEOUT)
    except httpx.HTTPError as exc:
        return Check(False, f"Network error: {exc}")
    return (Check(True, "Brave key works (1 query used).") if r.status_code == 200
            else Check(False, f"Brave said {r.status_code}: is a plan activated on the key?"))


def searxng_check() -> Check:
    base = _env("SEARXNG_URL")
    if not base:
        return _missing("SEARXNG_URL")
    try:
        r = httpx.get(base.rstrip("/") + "/search", params={"q": "inflation", "format": "json"}, timeout=TIMEOUT)
    except httpx.HTTPError as exc:
        return Check(False, f"Can't reach SearXNG at {base}: {exc}")
    if r.status_code == 403:
        return Check(False, "SearXNG refused JSON output: enable `json` under search.formats in its settings.yml.")
    if r.status_code >= 400:
        return Check(False, f"SearXNG said {r.status_code}.")
    return Check(True, f"SearXNG works ({len(r.json().get('results', []))} results for a test query).")


def wikipedia_check() -> Check:
    from pipeline.stages.script.sources import WIKI_API, WIKI_UA

    try:
        r = httpx.get(WIKI_API, params={"action": "query", "list": "search", "srsearch": "inflation", "srlimit": 1,
                                        "format": "json"}, headers={"User-Agent": WIKI_UA}, timeout=TIMEOUT)
    except httpx.HTTPError as exc:
        return Check(False, f"Network error: {exc}")
    if r.status_code == 429:
        return Check(False, "Wikipedia is rate-limiting this machine right now (429); try again in a few minutes.")
    return Check(r.status_code == 200, "Wikipedia API reachable." if r.status_code == 200
                 else f"Wikipedia said {r.status_code}.")


def openverse_check() -> Check:
    try:
        r = httpx.get("https://api.openverse.org/v1/images/", timeout=TIMEOUT,
                      params={"q": "money", "license": "cc0,pdm,by", "page_size": 1})
    except httpx.HTTPError as exc:
        return Check(False, f"Network error: {exc}")
    if r.status_code == 429:
        return Check(False, "Openverse's anonymous rate limit is reached for now; it resets within the hour.")
    return Check(r.status_code == 200, "Openverse reachable (no key needed)." if r.status_code == 200
                 else f"Openverse said {r.status_code}.")


def tools_check() -> Check:
    missing = [t for t in ("ffmpeg", "ffprobe") if not shutil.which(t)]
    return Check(not missing, "ffmpeg and ffprobe found." if not missing else f"Not installed: {', '.join(missing)}")


CHECKS = {
    "anthropic": anthropic_check, "telegram": telegram_check, "telegram_send": telegram_send_test,
    "youtube": youtube_check, "pexels": pexels_check, "pixabay": pixabay_check, "ollama": ollama_check,
    "tools": tools_check,
    "gemini": lambda: _hosted_models("gemini"), "groq": lambda: _hosted_models("groq"),
    "openrouter": lambda: _hosted_models("openrouter"), "custom": lambda: _hosted_models("custom"),
    "tavily": tavily_check, "brave": brave_check, "searxng": searxng_check, "wikipedia": wikipedia_check,
    "openverse": openverse_check,
}
# Which check button sits next to which key.
KEY_CHECK = {"ANTHROPIC_API_KEY": "anthropic", "TELEGRAM_BOT_TOKEN": "telegram", "TELEGRAM_CHAT_ID": "telegram_send",
             "YOUTUBE_API_KEY": "youtube", "PEXELS_API_KEY": "pexels", "PIXABAY_API_KEY": "pixabay",
             "OLLAMA_BASE_URL": "ollama", "GEMINI_API_KEY": "gemini", "GROQ_API_KEY": "groq",
             "OPENROUTER_API_KEY": "openrouter", "OPENAI_COMPAT_API_KEY": "custom", "TAVILY_API_KEY": "tavily",
             "BRAVE_SEARCH_API_KEY": "brave", "SEARXNG_URL": "searxng"}


def run(name: str) -> dict:
    from pipeline import keys

    env = store.read_env()
    logs.register_secrets(env.get(n) for n in keys.secret_names())
    fn = CHECKS.get(name)
    if fn is None:
        return {"ok": False, "message": "unknown check"}
    try:
        return fn().to_dict()
    except Exception as exc:  # noqa: BLE001 - a broken check must not take the page down
        return {"ok": False, "message": logs.redact(f"{exc.__class__.__name__}: {exc}")}
