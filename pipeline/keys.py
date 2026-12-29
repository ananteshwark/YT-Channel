"""Every environment key the pipeline reads: one registry for .env, .env.example, setup checks,
log redaction and the settings page."""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Key:
    name: str
    label: str
    group: str
    phase: int            # 1 = needed now, 2 = publishing/localization, 0 = infrastructure
    secret: bool
    required: bool        # required for its phase
    help: str
    url: str = ""
    pattern: str = ""     # loose sanity check; a mismatch warns, it doesn't block
    default: str = ""


KEYS: tuple[Key, ...] = (
    Key("ANTHROPIC_API_KEY", "Anthropic API key", "Claude", 1, True, False,
        "Optional. Needed only when a Claude provider is selected.", "https://console.anthropic.com/settings/keys",
        r"^sk-ant-[A-Za-z0-9_\-]{20,}$"),
    Key("TELEGRAM_BOT_TOKEN", "Telegram bot token", "Telegram", 1, True, True,
        "Create a bot with @BotFather and paste the token it gives you.", "https://t.me/BotFather",
        r"^\d{6,12}:[A-Za-z0-9_\-]{30,}$"),
    Key("TELEGRAM_CHAT_ID", "Your Telegram chat ID", "Telegram", 1, False, True,
        "Send /start to your bot, save the token, then use “Find my chat ID”. The bot ignores every other chat.",
        "", r"^-?\d{3,20}$"),
    Key("YOUTUBE_API_KEY", "YouTube Data API key", "YouTube", 1, True, True,
        "Read-only trend research. Google Cloud console → APIs & Services → Credentials → API key "
        "(restrict it to YouTube Data API v3).", "https://console.cloud.google.com/apis/credentials",
        r"^AIza[0-9A-Za-z_\-]{35}$"),
    Key("PEXELS_API_KEY", "Pexels API key", "Stock footage", 1, True, False,
        "Free. Without it, B-roll becomes placeholder cards.", "https://www.pexels.com/api/", r"^[A-Za-z0-9]{40,64}$"),
    Key("PIXABAY_API_KEY", "Pixabay API key", "Stock footage", 1, True, False,
        "Free. Second source for B-roll.", "https://pixabay.com/api/docs/", r"^\d+-[0-9a-f]{20,}$"),
    Key("GEMINI_API_KEY", "Google Gemini API key", "Free & low-cost providers", 1, True, False,
        "Free tier. Only needed if a task is routed to Gemini (Cost & providers tab).",
        "https://aistudio.google.com/apikey", r"^AIza[0-9A-Za-z_\-]{35}$"),
    Key("GROQ_API_KEY", "Groq API key", "Free & low-cost providers", 1, True, False,
        "Free tier. Good for idea angles; too small a token budget for scripts.", "https://console.groq.com/keys",
        r"^gsk_[A-Za-z0-9]{20,}$"),
    Key("OPENROUTER_API_KEY", "OpenRouter API key", "Free & low-cost providers", 1, True, False,
        "Use model IDs ending in :free. 50 free requests a day, 1,000 after a one-off $10 top-up.",
        "https://openrouter.ai/settings/keys", r"^sk-or-"),
    Key("OPENAI_COMPAT_API_KEY", "Custom OpenAI-compatible server key", "Free & low-cost providers", 1, True, False,
        "For LM Studio, vLLM or another server you run (often not needed).", ""),
    Key("TAVILY_API_KEY", "Tavily API key", "Free & low-cost providers", 1, True, False,
        "Free source search: 1,000 credits a month, no card.", "https://app.tavily.com/", r"^tvly-"),
    Key("BRAVE_SEARCH_API_KEY", "Brave Search API key", "Free & low-cost providers", 1, True, False,
        "Source search with $5 of free credit a month (card required to activate).",
        "https://api-dashboard.search.brave.com/"),
    Key("SEARXNG_URL", "SearXNG URL", "Free & low-cost providers", 1, False, False,
        "Your self-hosted SearXNG, e.g. http://searxng:8080 in docker compose. JSON output must be enabled "
        "(the bundled config does this).", "https://docs.searxng.org/", r"^https?://"),
    Key("SEARXNG_SECRET", "SearXNG secret", "Infrastructure", 0, True, False,
        "Only if you run the bundled SearXNG service: any long random string."),
    Key("DATABASE_URL", "Database URL", "Infrastructure", 0, True, False,
        "Empty = SQLite at data/pipeline.db. Postgres: postgresql+psycopg://user:pass@db:5432/pipeline",
        "", r"^(sqlite|postgresql)(\+\w+)?://"),
    Key("POSTGRES_PASSWORD", "Postgres password", "Infrastructure", 0, True, False,
        "Only if you run the optional Postgres service.", "", "", "change-me"),
    Key("OLLAMA_BASE_URL", "Local model server URL", "Infrastructure", 0, False, False,
        "Inside docker compose this is http://ollama:11434; on the host, http://localhost:11434.",
        "", r"^https?://", "http://localhost:11434"),
    Key("YOUTUBE_CLIENT_ID", "YouTube OAuth client ID", "YouTube publishing", 2, False, False,
        "Desktop OAuth client in the same Google project (Phase 2 uploads).",
        "https://console.cloud.google.com/apis/credentials", r"\.apps\.googleusercontent\.com$"),
    Key("YOUTUBE_CLIENT_SECRET", "YouTube OAuth client secret", "YouTube publishing", 2, True, False,
        "Shown once when you create the OAuth client.", "", r"^GOCSPX-"),
    Key("YOUTUBE_REFRESH_TOKEN", "YouTube refresh token", "YouTube publishing", 2, True, False,
        "Created by the Phase 2 authorisation step; you won't need to paste it by hand.", "", r"^1//"),
    Key("INSTAGRAM_ACCESS_TOKEN", "Instagram Graph API token", "Instagram (only if Q11 = B)", 2, True, False,
        "Long-lived token for API posting. Not needed while Q11 = A (you post Reels yourself).", ""),
    Key("INSTAGRAM_BUSINESS_ACCOUNT_ID", "Instagram business account ID", "Instagram (only if Q11 = B)", 2, False, False,
        "Numeric ID of the Instagram professional account.", "", r"^\d+$"),
    Key("R2_ACCOUNT_ID", "Cloudflare R2 account ID", "Instagram (only if Q11 = B)", 2, False, False,
        "Short-lived signed URLs for Reel uploads.", "https://dash.cloudflare.com/"),
    Key("R2_ACCESS_KEY_ID", "R2 access key ID", "Instagram (only if Q11 = B)", 2, False, False, ""),
    Key("R2_SECRET_ACCESS_KEY", "R2 secret access key", "Instagram (only if Q11 = B)", 2, True, False, ""),
    Key("R2_BUCKET", "R2 bucket name", "Instagram (only if Q11 = B)", 2, False, False, ""),
)

BY_NAME = {k.name: k for k in KEYS}


def secret_names() -> tuple[str, ...]:
    return tuple(k.name for k in KEYS if k.secret)


def required(phase: int) -> list[Key]:
    return [k for k in KEYS if k.phase == phase and k.required]


def groups() -> list[tuple[str, list[Key]]]:
    out: dict[str, list[Key]] = {}
    for k in KEYS:
        out.setdefault(k.group, []).append(k)
    return list(out.items())


def looks_valid(name: str, value: str) -> bool:
    k = BY_NAME.get(name)
    return not (k and k.pattern and value) or bool(re.search(k.pattern, value))


def mask(value: str | None) -> str:
    if not value:
        return "not set"
    return "set · ends …" + value[-4:] if len(value) >= 12 else "set"
