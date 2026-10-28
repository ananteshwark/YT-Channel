"""Connection tests for the settings page. Each one is read-only (Telegram's test message aside)
and uses the values saved in .env, never the unsaved form."""
from __future__ import annotations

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
    base = _env("OLLAMA_BASE_URL") or cfg["base_url"]
    try:
        r = httpx.get(f"{base}/api/tags", timeout=TIMEOUT)
        r.raise_for_status()
    except httpx.HTTPError as exc:
        return Check(False, f"Can't reach the local model server at {base}: {exc}")
    names = [m.get("name", "") for m in r.json().get("models", [])]
    if not any(n == cfg["model"] or n.startswith(cfg["model"] + ":") for n in names):
        return Check(False, f"Server is up, but {cfg['model']} isn't pulled. Run: "
                            f"docker compose exec ollama ollama pull {cfg['model']}")
    return Check(True, f"Local model {cfg['model']} is ready.")


def tools_check() -> Check:
    missing = [t for t in ("ffmpeg", "ffprobe") if not shutil.which(t)]
    return Check(not missing, "ffmpeg and ffprobe found." if not missing else f"Not installed: {', '.join(missing)}")


CHECKS = {
    "anthropic": anthropic_check, "telegram": telegram_check, "telegram_send": telegram_send_test,
    "youtube": youtube_check, "pexels": pexels_check, "pixabay": pixabay_check, "ollama": ollama_check,
    "tools": tools_check,
}
# Which check button sits next to which key.
KEY_CHECK = {"ANTHROPIC_API_KEY": "anthropic", "TELEGRAM_BOT_TOKEN": "telegram", "TELEGRAM_CHAT_ID": "telegram_send",
             "YOUTUBE_API_KEY": "youtube", "PEXELS_API_KEY": "pexels", "PIXABAY_API_KEY": "pixabay",
             "OLLAMA_BASE_URL": "ollama"}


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
