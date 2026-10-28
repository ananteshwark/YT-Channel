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
    Key("ANTHROPIC_API_KEY", "Anthropic API key", "Claude", 1, True, True,
        "Source search, script writing and fact-checking.", "https://console.anthropic.com/settings/keys",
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
    Key("DATABASE_URL", "Database URL", "Infrastructure", 0, True, False,
        "Empty = SQLite at data/pipeline.db. Postgres: postgresql+psycopg://user:pass@db:5432/pipeline",
        "", r"^(sqlite|postgresql)(\+\w+)?://"),
    Key("POSTGRES_PASSWORD", "Postgres password", "Infrastructure", 0, True, False,
        "Only if you run the optional Postgres service.", "", "", "change-me"),
    Key("OLLAMA_BASE_URL", "Local model server URL", "Infrastructure", 0, False, False,
        "Inside docker compose this is http://ollama:11434; on the host, http://localhost:11434.",
        "", r"^https?://", "http://ollama:11434"),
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
